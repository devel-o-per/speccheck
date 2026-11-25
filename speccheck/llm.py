"""
One small wrapper around the LLM, so the rest of the code never talks to a
provider directly. Swap providers by changing LLM_PROVIDER in .env.

Every call:
  - asks for JSON matching a Pydantic model,
  - validates it (and retries once if the model returns broken JSON),
  - records tokens, cost and time in a RunMeta,
  - caches the result on disk, so re-running on the same document is free.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Type, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

from speccheck.schemas import RunMeta

load_dotenv()

T = TypeVar("T", bound=BaseModel)

PROVIDER = os.getenv("LLM_PROVIDER", "gemini")
MODEL = os.getenv("LLM_MODEL", "gemini-3.8-flash")
# Used automatically if the main model stays busy (503) or out of quota (429) after retries
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "gemini-3.5-flash")
RETRY_WAITS = [3, 8, 20]  # seconds to wait between retries on busy/quota errors
PRICE_IN = float(os.getenv("PRICE_PER_M_INPUT_USD", "0"))   # fill from the provider's pricing page
PRICE_OUT = float(os.getenv("PRICE_PER_M_OUTPUT_USD", "0"))
CACHE_DIR = Path(os.getenv("LLM_CACHE_DIR", ".cache/llm"))
USE_CACHE = os.getenv("LLM_CACHE", "1") == "1"

SYSTEM_RULES = (
    "You extract facts from construction documents. Rules: "
    "1) Only use information printed in the provided text. Never guess or use outside knowledge. "
    "2) Every item must include a citation with the exact page number and a short quote copied "
    "word for word from that page. "
    "3) If something is not stated, leave it out (or null). Never invent vendors, products, "
    "model numbers, values or sources. "
    "4) Return only JSON matching the schema."
)


class LLMError(RuntimeError):
    pass


class LLM:
    def __init__(self, meta: RunMeta | None = None):
        self.meta = meta or RunMeta(model=f"{PROVIDER}:{MODEL}")
        self._client = None
        self._lock = threading.Lock()  # chunks may be extracted in parallel

    # -- public -------------------------------------------------------------
    def extract(self, prompt: str, schema: Type[T]) -> T:
        """Ask the model to fill `schema` from `prompt`. Returns a validated object."""
        key = self._cache_key(prompt, schema)
        if USE_CACHE and (cached := self._cache_get(key)) is not None:
            return schema.model_validate(cached)

        last_err = None
        for attempt in range(2):  # one retry on invalid JSON
            p = prompt if attempt == 0 else (
                prompt + f"\n\nYour previous answer was not valid for the schema: {last_err}. "
                "Return corrected JSON only."
            )
            raw = self._call(p, schema)
            try:
                obj = schema.model_validate_json(raw)
                if USE_CACHE:
                    self._cache_put(key, obj.model_dump(mode="json"))
                return obj
            except ValidationError as e:
                last_err = str(e)[:500]
        raise LLMError(f"Model returned invalid output twice: {last_err}")

    # -- providers ----------------------------------------------------------
    def _call(self, prompt: str, schema: Type[BaseModel]) -> str:
        t0 = time.time()
        if PROVIDER == "gemini":
            text, tin, tout = self._call_gemini(prompt, schema)
        else:
            raise LLMError(f"Provider '{PROVIDER}' not implemented yet (add it in llm.py)")
        with self._lock:
            self.meta.llm_calls += 1
            self.meta.input_tokens += tin
            self.meta.output_tokens += tout
            self.meta.cost_usd += tin / 1e6 * PRICE_IN + tout / 1e6 * PRICE_OUT
            self.meta.seconds += time.time() - t0  # sum of call times (wall time is shorter when parallel)
        return text

    def _call_gemini(self, prompt: str, schema: Type[BaseModel]):
        """Call Gemini; on busy (503) or quota (429) errors wait and retry,
        then try the fallback model. Records which model actually answered."""
        models = [MODEL] + ([FALLBACK_MODEL] if FALLBACK_MODEL and FALLBACK_MODEL != MODEL else [])
        last = None
        for model in models:
            for wait in [0] + RETRY_WAITS:
                if wait:
                    print(f"  [llm] {model} busy, retrying in {wait}s ...")
                    time.sleep(wait)
                try:
                    out = self._call_gemini_once(prompt, schema, model)
                    if model != MODEL:
                        print(f"  [llm] answered by fallback model {model}")
                        self.meta.model = f"{PROVIDER}:{MODEL} (fallback used: {model})"
                    return out
                except Exception as e:
                    code = getattr(e, "code", None) or getattr(e, "status_code", None)
                    if code in (429, 500, 503, 504) or "UNAVAILABLE" in str(e) or "RESOURCE_EXHAUSTED" in str(e):
                        last = e
                        continue  # retry / next model
                    raise  # real error (bad key, bad request): stop immediately
        raise LLMError(f"All models busy or out of quota. Last error: {str(last)[:300]}")

    def _call_gemini_once(self, prompt: str, schema: Type[BaseModel], model: str):
        from google import genai
        from google.genai import types

        with self._lock:
            if self._client is None:
                key = os.getenv("GEMINI_API_KEY")
                if not key:
                    raise LLMError("GEMINI_API_KEY is missing. Put it in .env")
                self._client = genai.Client(api_key=key)

        try:
            resp = self._client.models.generate_content(
                model=model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_RULES,
                    temperature=0,
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
            )
        except Exception as e:  # some SDK versions reject parts of a Pydantic schema
            if "schema" not in str(e).lower():
                raise
            # Fallback: describe the schema in the prompt, still force JSON output
            schema_text = json.dumps(schema.model_json_schema())
            resp = self._client.models.generate_content(
                model=model,
                contents=f"{prompt}\n\nReturn JSON matching this JSON Schema:\n{schema_text}",
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_RULES,
                    temperature=0,
                    response_mime_type="application/json",
                ),
            )
        usage = getattr(resp, "usage_metadata", None)
        tin = getattr(usage, "prompt_token_count", 0) or 0
        tout = getattr(usage, "candidates_token_count", 0) or 0
        return resp.text or "", tin, tout

    # -- cache --------------------------------------------------------------
    def _cache_key(self, prompt: str, schema: Type[BaseModel]) -> str:
        h = hashlib.sha256()
        h.update(f"{PROVIDER}|{MODEL}|{schema.__name__}|{prompt}".encode())
        return h.hexdigest()[:32]

    def _cache_get(self, key: str):
        f = CACHE_DIR / f"{key}.json"
        return json.loads(f.read_text()) if f.exists() else None

    def _cache_put(self, key: str, data) -> None:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        (CACHE_DIR / f"{key}.json").write_text(json.dumps(data, indent=2))