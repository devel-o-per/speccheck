"""Audit log: one JSON line per tool call (JSONL).

Every MCP tool call is recorded with: time, tool, inputs, a short summary of the
output, the AI model, token counts, cost, run time and any error. The log is
append-only, so a run can always be traced afterwards.

Default file: out/audit_log.jsonl (out/ is git-ignored). Override with the
AUDIT_LOG_PATH environment variable.

Usage in mcp_server.py:
    from speccheck.audit_log import log_call
    start = time.perf_counter()
    report = check_submittal(spec_path, submittal_path, model)
    log_call("check_submittal", {"spec_path": spec_path, ...}, report,
             seconds=time.perf_counter() - start)

Show the last entries:
    python -m speccheck.audit_log          (last 20)
    python -m speccheck.audit_log 50       (last 50)
"""
from __future__ import annotations

import json
import os
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "out" / "audit_log.jsonl"
SECRET_WORDS = ("key", "token", "secret", "password")
MAX_TEXT = 300  # longer input strings are shortened in the log

_lock = threading.Lock()


def log_path() -> Path:
    env = os.getenv("AUDIT_LOG_PATH")
    return Path(env) if env else DEFAULT_PATH


def _to_plain(obj: Any) -> Any:
    """Pydantic model -> dict; anything else unchanged."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json")
    return obj


def _clean_inputs(value: Any, name: str = "") -> Any:
    """Hide secrets, shorten long text, keep the structure."""
    if name and any(w in name.lower() for w in SECRET_WORDS):
        return "***"
    value = _to_plain(value)
    if isinstance(value, dict):
        return {str(k): _clean_inputs(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean_inputs(v) for v in value]
    if isinstance(value, str) and len(value) > MAX_TEXT:
        return value[:MAX_TEXT] + f"... ({len(value)} chars)"
    if isinstance(value, (int, float, bool)) or value is None or isinstance(value, str):
        return value
    return str(value)


def summarize_output(output: Any) -> dict:
    """Short description of a tool result (never the full result)."""
    output = _to_plain(output)
    if output is None:
        return {"type": "none"}
    if isinstance(output, dict):
        if "findings" in output:  # ComplianceReport
            return {"type": "ComplianceReport",
                    "spec_doc": output.get("spec_doc"),
                    "submittal_doc": output.get("submittal_doc"),
                    "model_number": output.get("model_number"),
                    "findings": len(output.get("findings") or []),
                    "counts": output.get("counts") or {}}
        if "package_name" in output:  # PackageReport
            return {"type": "PackageReport",
                    "package_name": output.get("package_name"),
                    "compliance_reports": len(output.get("compliance") or []),
                    "bids": len(output.get("bids") or []),
                    "risks": len(output.get("risks") or []),
                    "conflicts": len(output.get("conflicts") or []),
                    "review_queue_count": output.get("review_queue_count"),
                    "recommendation": output.get("recommendation")}
        return {"type": "dict", "keys": sorted(map(str, output.keys()))[:20]}
    if isinstance(output, (list, tuple)):
        items = [_to_plain(x) for x in output]
        kinds = sorted({type(x).__name__ for x in output})
        summary = {"type": "list", "items": len(items), "item_types": kinds}
        vendors = [x.get("vendor") for x in items if isinstance(x, dict) and x.get("vendor")]
        if vendors:
            summary["vendors"] = vendors
        return summary
    text = str(output)
    return {"type": type(output).__name__, "preview": text[:MAX_TEXT]}


def _model_from_env() -> str | None:
    provider, model = os.getenv("LLM_PROVIDER"), os.getenv("LLM_MODEL")
    if provider and model:
        return f"{provider}:{model}"
    return model or provider


def log_call(tool: str, inputs: dict | None = None, output: Any = None, *,
             seconds: float | None = None, model: str | None = None,
             llm_calls: int | None = None, input_tokens: int | None = None,
             output_tokens: int | None = None, cost_usd: float | None = None,
             meta: Any = None, error: str | BaseException | None = None,
             path: str | Path | None = None) -> dict:
    """Append one entry to the audit log and return it.

    meta: optional RunMeta (or dict with the same fields); its values fill in
    model, llm_calls, tokens, cost and seconds when those are not given.
    Logging never raises: if the file cannot be written, a warning goes to stderr.
    """
    m = _to_plain(meta) or {}
    if not isinstance(m, dict):
        m = {}
    entry = {
        "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tool": tool,
        "status": "error" if error else "ok",
        "inputs": _clean_inputs(inputs or {}),
        "output": None if error else summarize_output(output),
        "error": (f"{type(error).__name__}: {error}" if isinstance(error, BaseException) else error),
        "model": model or m.get("model") or _model_from_env(),
        "llm_calls": llm_calls if llm_calls is not None else m.get("llm_calls"),
        "input_tokens": input_tokens if input_tokens is not None else m.get("input_tokens"),
        "output_tokens": output_tokens if output_tokens is not None else m.get("output_tokens"),
        "cost_usd": cost_usd if cost_usd is not None else m.get("cost_usd"),
        "seconds": round(seconds, 2) if seconds is not None else m.get("seconds"),
    }
    target = Path(path) if path else log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(entry, ensure_ascii=False, default=str)
        with _lock, open(target, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as e:
        print(f"[audit_log] could not write {target}: {e}", file=sys.stderr)
    return entry


def read_log(path: str | Path | None = None, last: int | None = None) -> list[dict]:
    """Read entries (oldest first). Broken lines are skipped."""
    target = Path(path) if path else log_path()
    if not target.exists():
        return []
    entries = []
    with open(target, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return entries[-last:] if last else entries


def _main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    last = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 20
    entries = read_log(last=last)
    print(f"Audit log: {log_path()}  ({len(entries)} entries shown)")
    for e in entries:
        out = e.get("output") or {}
        what = out.get("counts") if out.get("type") == "ComplianceReport" else out.get("type")
        secs = e.get("seconds")
        print(f"{e.get('time')}  {e.get('tool'):<22} {e.get('status'):<5} "
              f"{(str(secs) + 's') if secs is not None else '-':>8}  {e.get('model') or '-'}  "
              f"{e.get('error') or what}")


if __name__ == "__main__":
    _main()
