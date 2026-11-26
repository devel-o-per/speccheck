"""SpecCheck MCP server: exposes SpecCheck's agents as tools for Amber / Claude Desktop.

Tools (more are added as the agents are built):
    check_submittal(spec_path, submittal_path, model=None) -> ComplianceReport JSON   (S1)
    list_documents()                                       -> available documents

Run (stdio, as Claude Desktop starts it):
    python mcp_server.py

Every call is written to the audit log (out/audit_log.jsonl). Results of
check_submittal are also saved to out/<spec>__<submittal>.compliance.json,
the same place scripts/day3_check.py uses, so eval/score.py can score them.

Note: the MCP protocol uses stdout. Anything the agents print during a tool
call is sent to stderr instead, so it cannot break the connection.
"""
from __future__ import annotations

import contextlib
import json
import os
import sys
import threading
import time
from pathlib import Path

import anyio

try:  # MCP Python SDK 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # MCP Python SDK 1.x
    from mcp.server.fastmcp import FastMCP as _Server

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)  # the agents use paths relative to the repo root (out/, cache, .env)

from speccheck.audit_log import log_call  # noqa: E402

DOC_FOLDERS = {
    "specs": "data/specs",
    "submittals": "data/submittals",
    "bids": "data/bids",
    "heldout": "data/heldout",
}
DOC_TYPES = {".pdf", ".xlsx", ".csv"}

server = _Server(
    "speccheck",
    instructions=(
        "SpecCheck checks construction equipment documents (switchgear, generators, "
        "transformers) for procurement teams. check_submittal compares a product data sheet "
        "against a specification and returns one verdict per requirement (complies, deviates, "
        "missing, needs_review), each with page-cited quotes from both documents and a "
        "confidence score. Items marked needs_review must be checked by a person. Use "
        "list_documents to see which files are available. File names alone are accepted."
    ),
)

# One agent call at a time: protects the free AI quota and keeps stdout redirection safe.
_agent_lock = threading.Lock()


class ToolInputError(ValueError):
    """A problem with the tool inputs (shown to the caller as a plain message)."""


def resolve_doc(value: str, label: str) -> Path:
    """Accept an absolute path, a path relative to the repo, or just a file name in data/."""
    if not value or not str(value).strip():
        raise ToolInputError(f"{label} is empty")
    p = Path(str(value).strip().strip('"'))
    candidates = [p] if p.is_absolute() else [ROOT / p] + [ROOT / f / p.name for f in DOC_FOLDERS.values()]
    for c in candidates:
        if c.is_file():
            return c.resolve()
    raise ToolInputError(f"{label} not found: {value}. Call list_documents to see the available files.")


def _run_agent(fn, *args):
    """Run a blocking agent call with its printed output sent to stderr."""
    with _agent_lock, contextlib.redirect_stdout(sys.stderr):
        return fn(*args)


def _error(tool: str, inputs: dict, err: BaseException, start: float) -> dict:
    log_call(tool, inputs, error=err, seconds=time.perf_counter() - start)
    kind = "input_error" if isinstance(err, ToolInputError) else "agent_error"
    return {"error": str(err), "error_type": kind, "tool": tool}


@server.tool()
async def check_submittal(spec_path: str, submittal_path: str, model: str | None = None) -> dict:
    """Check a product data sheet (submittal) against a specification.

    Args:
        spec_path: the specification PDF (file name, e.g. 'spec_generator_us_vre.pdf', or a path).
        submittal_path: the product data sheet PDF (file name or path).
        model: the exact model offered, e.g. 'C60D6C'. Recommended, because one data sheet
            often covers several models; ratings are then taken only for this model.

    Returns a ComplianceReport: spec_doc, submittal_doc, vendor, model_number, findings
    (requirement, product_fact, verdict, explanation, gate with confidence) and counts.
    Every finding cites document, page and an exact quote. On a problem it returns
    {"error": ..., "error_type": ..., "tool": "check_submittal"}.
    """
    tool = "check_submittal"
    model = (model or "").strip() or None
    inputs = {"spec_path": spec_path, "submittal_path": submittal_path, "model": model}
    start = time.perf_counter()
    try:
        spec = resolve_doc(spec_path, "spec_path")
        sheet = resolve_doc(submittal_path, "submittal_path")
        from speccheck.s1_compliance import check_submittal as s1_check  # Person A's S1
        report = await anyio.to_thread.run_sync(_run_agent, s1_check, str(spec), str(sheet), model)
        result = report.model_dump(mode="json")
    except Exception as e:  # always answer with JSON, never crash the server
        return _error(tool, inputs, e, start)

    seconds = time.perf_counter() - start
    try:  # same file name as scripts/day3_check.py, so eval/score.py can read it
        out = ROOT / "out" / f"{spec.stem}__{sheet.stem}.compliance.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        print(f"[mcp_server] could not save report: {e}", file=sys.stderr)
    log_call(tool, inputs, result, seconds=seconds, meta=getattr(report, "meta", None))
    return result


@server.tool()
async def list_documents() -> dict:
    """List the documents SpecCheck can use: specifications, product data sheets
    (submittals) and bids, by folder. Pass a file name from this list to the other tools."""
    start = time.perf_counter()
    docs = {}
    for kind, folder in DOC_FOLDERS.items():
        if kind == "heldout":  # reserved for the final evaluation
            continue
        d = ROOT / folder
        docs[kind] = sorted(p.name for p in d.iterdir()
                            if p.is_file() and p.suffix.lower() in DOC_TYPES) if d.is_dir() else []
    log_call("list_documents", {}, docs, seconds=time.perf_counter() - start)
    return docs


if __name__ == "__main__":
    server.run()
