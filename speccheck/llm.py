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

import base64
import hashlib
import json
import os
import urllib.error
import urllib.request
import threading
import time
from pathlib import Path
from typing import Type, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel, ValidationError

from speccheck.schemas import RunMeta

load_dotenv(override=True)  # .env always wins over old values left in the terminal

T = TypeVar("T", bound=BaseModel)

PROVIDER = os.getenv("LLM_PROVIDER", "gemini")  # "gemini", "nvidia" or "anthropic"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
NVIDIA_BASE_URL = os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1")
MODEL = os.getenv("LLM_MODEL", "gemini-3.8-flash")
# Used automatically if the main model stays busy (503) or out of quota (429) after retries
FALLBACK_MODEL = os.getenv("LLM_FALLBACK_MODEL", "gemini-3.5-flash")
def _is_network_error(e: Exception) -> bool:
    """A dropped connection or timeout (not an HTTP answer): safe to retry, the request may simply not have arrived."""
    if isinstance(e, _HTTPError):   # the server answered: handled by its HTTP code instead
        return False
    if isinstance(e, (urllib.error.URLError, ConnectionError, TimeoutError)):
        return True
    t = str(e)
    return any(x in t for x in ("10054", "10060", "Connection reset", "forcibly closed", "timed out",
                                "RemoteDisconnected", "IncompleteRead"))


RETRY_WAITS = [3, 8, 20]        # seconds between retries when the model is busy (503)
NETWORK_WAITS = [5, 15, 30, 60, 90]   # dropped connection (e.g. WinError 10054): wait longer, it is usually the line
QUOTA_WAITS = [20, 40, 65]
# Free tier allows only a few requests per minute: space calls out so we never hit the per-minute limit.
MAX_RPM = int(os.getenv("LLM_MAX_RPM", "0"))  # 0 = no limit (paid tier); e.g. 5 or 15 on the Free tier      # longer waits for quota errors (429): per-minute limits reset after ~60 s
PRICE_IN = float(os.getenv("PRICE_PER_M_INPUT_USD", "0"))   # fill from the provider's pricing page
PRICE_OUT = float(os.getenv("PRICE_PER_M_OUTPUT_USD", "0"))
CACHE_DIR = Path(os.getenv("LLM_CACHE_DIR", ".cache/llm"))
# Shared, committed answers (scripts/share_cache.py): read FIRST, so every laptop gets the same
# result for the same document and prompt (Claude has no temperature setting). Never written to.
SHARED_CACHE_DIR = Path(os.getenv("LLM_SHARED_CACHE_DIR", "data/llm_cache"))
# LLM_FRESH=1 (set in the terminal, never in .env) = no saved answers are read or written: for cost/time
# measurements and held-out runs. LLM_CACHE in .env cannot do this from the terminal, because .env overrides it.
FRESH = os.getenv("LLM_FRESH", "0") == "1"
# LLM_RUN_CACHE=<folder> (terminal only) together with LLM_FRESH=1: a fresh run keeps ITS OWN answers in that
# folder and reads only from there. Old saved answers are still never used, but an interrupted fresh run
# (laptop asleep, network lost) resumes where it stopped instead of paying for every call again.
RUN_CACHE = Path(os.environ["LLM_RUN_CACHE"]) if FRESH and os.getenv("LLM_RUN_CACHE") else None
USE_CACHE = (os.getenv("LLM_CACHE", "1") == "1" and not FRESH) or RUN_CACHE is not None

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


class _HTTPError(Exception):
    """HTTP error with a .code, so the retry loop treats 429/503 the same for every provider."""
    def __init__(self, code: int, text: str):
        super().__init__(text)
        self.code = code


def _extract_json(text: str) -> str:
    """Models without strict JSON mode may wrap JSON in ```json fences or add a sentence. Keep only the JSON."""
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    start = min([i for i in (t.find("{"), t.find("[")) if i >= 0], default=-1)
    end = max(t.rfind("}"), t.rfind("]"))
    return t[start:end + 1] if start >= 0 and end > start else t


def _is_open_model(model: str) -> bool:
    """Gemma (open-weight) models: no system instructions / strict JSON mode on the API, so we use plain prompts."""
    return model.lower().startswith("gemma")


class _RateLimiter:
    """Allows at most MAX_RPM calls in any 60-second window (shared by all threads)."""
    def __init__(self, rpm: int):
        self.rpm, self.calls, self.lock = rpm, [], threading.Lock()

    def wait(self) -> None:
        if self.rpm <= 0:
            return
        while True:
            with self.lock:
                now = time.time()
                self.calls = [t for t in self.calls if now - t < 60]
                if len(self.calls) < self.rpm:
                    self.calls.append(now)
                    return
                sleep_for = 60 - (now - self.calls[0]) + 0.5
            print(f"  [llm] pacing: {self.rpm} requests/minute limit, waiting {sleep_for:.0f}s ...")
            time.sleep(sleep_for)


_LIMITER = _RateLimiter(MAX_RPM)


_IMAGE = threading.local()   # the page picture for the call running on THIS thread (extract_image)


def _user_content(prompt: str):
    png = getattr(_IMAGE, "png", None)
    if not png:
        return prompt
    return [{"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": base64.b64encode(png).decode()}},
            {"type": "text", "text": prompt}]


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
                obj = schema.model_validate_json(_extract_json(raw))
                if USE_CACHE:
                    self._cache_put(key, obj.model_dump(mode="json"))
                return obj
            except ValidationError as e:
                last_err = str(e)[:500]
        raise LLMError(f"Model returned invalid output twice: {last_err}")

    def extract_image(self, prompt: str, png: bytes, schema: Type[T]) -> T:
        """Like extract(), with one page picture (PNG) sent to the model too. Claude provider only.
        The picture's fingerprint is part of the cache key, so a changed page is never answered from the cache."""
        if PROVIDER != "anthropic":
            raise LLMError("Reading a page picture needs the Claude provider (LLM_PROVIDER=anthropic)")
        digest = hashlib.sha256(png).hexdigest()[:16]
        _IMAGE.png = png
        try:
            return self.extract(f"{prompt}\n[page picture sha256:{digest}]", schema)
        finally:
            _IMAGE.png = None

    # -- providers ----------------------------------------------------------
    def _call(self, prompt: str, schema: Type[BaseModel]) -> str:
        t0 = time.time()
        if PROVIDER in ("gemini", "nvidia", "anthropic"):  # same retry/fallback loop for all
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
        """Call Gemini. Busy (503): short waits. Over quota (429): longer waits (per-minute limits).
        Then try the fallback model. Records which model actually answered."""
        # a fallback model only makes sense on the same provider (a Gemini name sent to Claude can only fail)
        same_provider = FALLBACK_MODEL and (("claude" in FALLBACK_MODEL) == (PROVIDER == "anthropic"))
        models = [MODEL] + ([FALLBACK_MODEL] if same_provider and FALLBACK_MODEL != MODEL else [])
        last = None
        for model in models:
            busy_left, quota_left, net_left = list(RETRY_WAITS), list(QUOTA_WAITS), list(NETWORK_WAITS)
            while True:
                try:
                    out = self._call_gemini_once(prompt, schema, model)
                    if model != MODEL:
                        print(f"  [llm] answered by fallback model {model}")
                        self.meta.model = f"{PROVIDER}:{MODEL} (fallback used: {model})"
                    return out
                except Exception as e:
                    code = getattr(e, "code", None) or getattr(e, "status_code", None)
                    text = str(e)
                    if code == 429 or "RESOURCE_EXHAUSTED" in text:
                        waits, kind = quota_left, "over quota"
                    elif code in (500, 503, 504) or "UNAVAILABLE" in text:
                        waits, kind = busy_left, "busy"
                    elif _is_network_error(e):
                        waits, kind = net_left, "network error"   # e.g. WinError 10054 connection reset
                    else:
                        raise  # real error (bad key, bad request): stop immediately
                    last = e
                    if not waits:
                        break  # this model is done; try the fallback model
                    wait = waits.pop(0)
                    print(f"  [llm] {model} {kind}, retrying in {wait}s ...")
                    time.sleep(wait)
        raise LLMError(
            "All models busy or out of quota. If this repeats, the daily Free-tier quota is used up: check "
            "https://ai.dev/rate-limit, wait for the reset, or enable billing. Last error: " + str(last)[:700])

    def _call_gemini_once(self, prompt: str, schema: Type[BaseModel], model: str):
        _LIMITER.wait()
        if PROVIDER == "nvidia":
            return self._call_nvidia_once(prompt, schema, model)
        if PROVIDER == "anthropic":
            return self._call_anthropic_once(prompt, schema, model)
        from google import genai
        from google.genai import types

        with self._lock:
            if self._client is None:
                key = os.getenv("GEMINI_API_KEY")
                if not key:
                    raise LLMError("GEMINI_API_KEY is missing. Put it in .env")
                self._client = genai.Client(api_key=key)

        if _is_open_model(model):
            schema_text = json.dumps(schema.model_json_schema())
            resp = self._client.models.generate_content(
                model=model,
                contents=(f"{SYSTEM_RULES}\n\n{prompt}\n\nReturn ONLY one JSON object (no markdown, no comments) "
                          f"that is valid for this JSON Schema:\n{schema_text}"),
                config=types.GenerateContentConfig(temperature=0),
            )
            usage = getattr(resp, "usage_metadata", None)
            return (resp.text or "", getattr(usage, "prompt_token_count", 0) or 0,
                    getattr(usage, "candidates_token_count", 0) or 0)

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

    def _call_nvidia_once(self, prompt: str, schema: Type[BaseModel], model: str):
        """NVIDIA API catalog (build.nvidia.com): OpenAI-compatible chat completions.
        Asks for JSON that follows our schema; if the model rejects that option, asks in the prompt instead."""
        key = os.getenv("NVIDIA_API_KEY")
        if not key:
            raise LLMError("NVIDIA_API_KEY is missing. Put it in .env")
        schema_json = schema.model_json_schema()
        body = {
            "model": model,
            "temperature": 0,
            "max_tokens": int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "16000")),
            "messages": [{"role": "system", "content": SYSTEM_RULES}, {"role": "user", "content": prompt}],
            "response_format": {"type": "json_schema",
                                "json_schema": {"name": schema.__name__, "schema": schema_json}},
            # "thinking" (step-by-step reasoning before answering): slower; off by default for form filling
            "chat_template_kwargs": {"enable_thinking": os.getenv("LLM_THINKING", "0") == "1"},
        }
        try:
            data = self._post_nvidia(body, key)
        except _HTTPError as e:
            if e.code != 400:
                raise
            body.pop("response_format")  # model does not support schema output: ask in the prompt instead
            body["messages"][1]["content"] = (f"{prompt}\n\nReturn ONLY one JSON object valid for this JSON Schema:\n"
                                              f"{json.dumps(schema_json)}")
            data = self._post_nvidia(body, key)
        msg = (data.get("choices") or [{}])[0].get("message", {})
        usage = data.get("usage") or {}
        return msg.get("content") or "", usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)

    def _call_anthropic_once(self, prompt: str, schema: Type[BaseModel], model: str):
        """Claude API (Messages). Structured output via a forced tool call whose input schema is our form,
        so the answer is always JSON in our format."""
        # Named CLAUDE_API_KEY (not ANTHROPIC_API_KEY) on purpose: if ANTHROPIC_API_KEY ends up in the terminal,
        # Claude Code would bill API credits instead of the Claude Pro subscription.
        key = os.getenv("CLAUDE_API_KEY")
        if not key:
            raise LLMError("CLAUDE_API_KEY is missing. Put it in .env")
        tool = {"name": "fill_form", "description": f"Return the {schema.__name__} form.",
                "input_schema": schema.model_json_schema()}
        body = {
            "model": model,
            "max_tokens": int(os.getenv("LLM_MAX_OUTPUT_TOKENS", "16000")),
            # no "temperature": newer Claude models reject it (400 "temperature is deprecated")
            "system": SYSTEM_RULES,
            "messages": [{"role": "user", "content": _user_content(prompt)}],
            "tools": [tool],
            "tool_choice": {"type": "tool", "name": "fill_form"},
        }
        req = urllib.request.Request(
            ANTHROPIC_URL, data=json.dumps(body).encode(), method="POST",
            headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=int(os.getenv("LLM_TIMEOUT_S", "600"))) as r:
                data = json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            code = 503 if e.code == 529 else e.code  # 529 = overloaded: treat like busy
            raise _HTTPError(code, f"{e.code} {e.read().decode(errors='ignore')[:500]}") from None
        block = next((b for b in data.get("content", []) if b.get("type") == "tool_use"), None)
        text = json.dumps(block["input"]) if block else "".join(
            b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
        usage = data.get("usage") or {}
        return text, usage.get("input_tokens", 0), usage.get("output_tokens", 0)

    @staticmethod
    def _post_nvidia(body: dict, key: str) -> dict:
        req = urllib.request.Request(
            f"{NVIDIA_BASE_URL}/chat/completions", data=json.dumps(body).encode(), method="POST",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=int(os.getenv("LLM_TIMEOUT_S", "600"))) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="ignore")[:500]
            raise _HTTPError(e.code, f"{e.code} {detail}") from None

    # -- cache --------------------------------------------------------------
    def _cache_key(self, prompt: str, schema: Type[BaseModel]) -> str:
        h = hashlib.sha256()
        h.update(f"{PROVIDER}|{MODEL}|{schema.__name__}|{prompt}".encode())
        return h.hexdigest()[:32]

    def _cache_get(self, key: str):
        for d in ((RUN_CACHE,) if RUN_CACHE else (SHARED_CACHE_DIR, CACHE_DIR)):
            f = d / f"{key}.json"
            if f.exists():
                return json.loads(f.read_text(encoding="utf-8"))
        return None

    def _cache_put(self, key: str, data) -> None:
        d = RUN_CACHE or CACHE_DIR
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{key}.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
