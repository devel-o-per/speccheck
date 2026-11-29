"""SpecCheck MCP server: exposes SpecCheck's agents as tools for Amber / Claude Desktop.

Tools (more are added as the agents are built):
    check_submittal(spec_path, submittal_path, model=None) -> ComplianceReport JSON   (S1)
    level_bids(spec_path, bid_paths)                       -> S2 report JSON          (S2)
    assess_delivery_risk(spec_path, bid_paths, schedule_path, ...) -> risks JSON      (S3)
    review_package(spec_path, submittals, bid_paths, schedule_path, ..., detail="summary")
                                                           -> short summary (default) or
                                                              the full PackageReport JSON (all)
    list_documents()                                       -> available documents

Run (stdio, as Claude Desktop starts it):
    python mcp_server.py

Every call is written to the audit log (out/audit_log.jsonl). Results of
check_submittal are also saved to out/<spec>__<submittal>.compliance.json,
the same place scripts/day3_check.py uses, so eval/score.py can score them.
level_bids reuses those saved S1 reports for the same spec, so run
check_submittal for each offered product first to get deviations and conflicts.

Note: the MCP protocol uses stdout. Anything the agents print during a tool
call is sent to stderr instead, so it cannot break the connection.
"""
from __future__ import annotations

import contextlib
import functools
import json
import os
import sys
import threading
import time
from pathlib import Path

import anyio
from pydantic import BaseModel, Field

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
    "schedules": "data/schedules",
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
        "confidence score. Items marked needs_review must be checked by a person. "
        "level_bids compares supplier bids for the same spec on a common scope: it finds "
        "excluded scope (including fine print), prices it from another bidder's quoted price, "
        "flags bids that claim full compliance although check_submittal found deviations, and "
        "recommends an award. Run check_submittal for each offered product before level_bids. "
        "assess_delivery_risk compares each bid's lead time with the schedule's need-by date "
        "(slack as a range, labeled assumptions). review_package runs everything for one "
        "package (compliance -> bids -> delivery) and returns the Ripple Check: how a "
        "deviation changes the award and the delivery date, conflicts and the review queue. "
        "Use list_documents to see which files are available. File names alone are accepted."
    ),
)

REVIEW_TOP = 10  # review_package summary: how many review-queue groups to show per product


def _money(x):
    return None if x is None else round(float(x), 2)


def package_summary(result: dict, top: int = REVIEW_TOP, saved_to: str | None = None) -> dict:
    """Short view of a full PackageReport (as JSON) for Amber: the award, the Ripple Check,
    each bid and delivery risk in one line, conflicts, and the review queue ranked and
    grouped (top groups only). Changes no verdict and no number; the full report is saved
    to disk and is also returned with detail="full"."""
    from speccheck.review_queue import package_review_summary  # Person A's review queue
    from speccheck.schemas import PackageReport

    pkg = PackageReport.model_validate(result)
    review = package_review_summary(pkg, top=top)
    bids = [{
        "vendor": b.get("vendor"),
        "quoted_price": _money(b.get("quoted_price")),
        "leveled_price": _money(b.get("leveled_price")),
        "currency": b.get("currency"),
        "plugs": [f"{p.get('scope')}: +{_money(p.get('amount'))} (from {p.get('source_vendor')})"
                  for p in b.get("plugs") or []],
        "unpriced_gaps": b.get("unpriced_gaps") or [],
        "deviations": b.get("deviations"),
        "lead_time_weeks": [b.get("lead_time_weeks_min"), b.get("lead_time_weeks_max")],
    } for b in result.get("bids") or []]
    risks = [{
        "vendor": r.get("vendor"),
        "risk_level": r.get("risk_level"),
        "delivery": [r.get("expected_delivery_earliest"), r.get("expected_delivery_latest")],
        "need_by": r.get("need_by"),
        "slack_days": [r.get("slack_days_min"), r.get("slack_days_max")],
        "actions": r.get("actions") or [],
    } for r in result.get("risks") or []]
    return {
        "view": "summary",
        "package_name": result.get("package_name"),
        "recommendation": result.get("recommendation"),
        "recommendation_reasons": result.get("recommendation_reasons") or [],
        "bids": bids,
        "delivery_risks": risks,
        "conflicts": [{"vendor": c.get("vendor"), "kind": c.get("kind"), "description": c.get("description")}
                      for c in result.get("conflicts") or []],
        "compliance": [{
            "vendor": c.get("vendor"), "model_number": c.get("model_number"),
            "submittal_doc": c.get("submittal_doc"), "counts": c.get("counts"),
        } for c in result.get("compliance") or []],
        "review_queue_total": result.get("review_queue_count"),
        "review_queue": review,
        "meta": result.get("meta"),
        "full_report_saved_to": saved_to,
        "note": (f"Review queue: the {top} most important groups per product are shown, possible "
                 "deviations first; similar items are grouped. Every finding, with page-cited quotes, "
                 "is in the full report (call again with detail='full', or open the saved file)."),
    }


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


def _run_agent(fn, *args, **kwargs):
    """Run a blocking agent call with its printed output sent to stderr."""
    with _agent_lock, contextlib.redirect_stdout(sys.stderr):
        return fn(*args, **kwargs)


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


def load_compliance_reports(spec: Path) -> list:
    """Saved S1 reports (out/*.compliance.json) for this spec, as ComplianceReport objects."""
    from speccheck.schemas import ComplianceReport
    reports = []
    for path in sorted((ROOT / "out").glob("*.compliance.json")):
        try:
            report = ComplianceReport.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception as e:  # a broken or old file must not stop the tool
            print(f"[mcp_server] skipped {path.name}: {e}", file=sys.stderr)
            continue
        if Path(report.spec_doc).name == spec.name:
            reports.append(report)
    return reports


@server.tool()
async def level_bids(spec_path: str, bid_paths: list[str]) -> dict:
    """Level supplier bids for one specification (bid leveling).

    Args:
        spec_path: the specification PDF (file name, e.g. 'spec_generator_us_vre.pdf', or a path).
        bid_paths: the bid PDFs to compare (file names or paths), e.g.
            ['bid_vregen_vendora_synthetic.pdf', 'bid_vregen_vendorb_synthetic.pdf'].

    Uses the check_submittal results already saved for this spec, so run check_submittal
    for each offered product first. Returns the S2 report: each bid's quoted and leveled
    price, plugs for excluded scope (priced from another bidder, cited), unpriced gaps,
    lead time, the common scope table, the recommendation with reasons, conflicts (e.g. a
    bid claims full compliance but deviations were found) and labeled assumptions.
    On a problem it returns {"error": ..., "error_type": ..., "tool": "level_bids"}.
    """
    tool = "level_bids"
    inputs = {"spec_path": spec_path, "bid_paths": bid_paths}
    start = time.perf_counter()
    try:
        if isinstance(bid_paths, str):  # tolerate a single name or a comma-separated string
            bid_paths = [b for b in bid_paths.split(",") if b.strip()]
        if not bid_paths:
            raise ToolInputError("bid_paths is empty: give at least one bid file")
        spec = resolve_doc(spec_path, "spec_path")
        bids = [str(resolve_doc(b, "bid_paths")) for b in bid_paths]
        reports = load_compliance_reports(spec)
        from speccheck.s2_bids import level_bids_report  # Person A's S2
        report = await anyio.to_thread.run_sync(_run_agent, level_bids_report, str(spec), bids, reports)
        result = report.model_dump(mode="json")
    except Exception as e:  # always answer with JSON, never crash the server
        return _error(tool, inputs, e, start)
    inputs["compliance_reports_used"] = len(reports)
    log_call(tool, inputs, result, seconds=time.perf_counter() - start, meta=getattr(report, "meta", None))
    return result


def _optional_doc(value: str | None, label: str) -> str | None:
    value = (value or "").strip()
    return str(resolve_doc(value, label)) if value else None


def _bid_list(bid_paths) -> list[str]:
    if isinstance(bid_paths, str):  # tolerate a single name or a comma-separated string
        bid_paths = [b for b in bid_paths.split(",") if b.strip()]
    if not bid_paths:
        raise ToolInputError("bid_paths is empty: give at least one bid file")
    return [str(resolve_doc(b, "bid_paths")) for b in bid_paths]


@server.tool()
async def assess_delivery_risk(spec_path: str, bid_paths: list[str], schedule_path: str,
                               equipment_tag: str | None = None,
                               submittal_log_path: str | None = None) -> dict:
    """Delivery risk for each bid: quoted lead time vs the schedule's need-by date.

    Args:
        spec_path: the specification PDF (file name or path).
        bid_paths: the bid PDFs (file names or paths).
        schedule_path: the project schedule CSV with the need-by date, e.g.
            'schedule_vregen_synthetic.csv'.
        equipment_tag: the schedule's equipment tag, e.g. 'GEN-1' (optional).
        submittal_log_path: the submittal log CSV (optional), e.g.
            'submittal_log_vregen_synthetic.csv'.

    Levels the bids first (using saved check_submittal results), then returns
    {"risks": [...]}: per vendor the expected delivery range, slack in days (worst and
    best case; negative means late), risk level, drivers, actions and labeled assumptions.
    """
    tool = "assess_delivery_risk"
    inputs = {"spec_path": spec_path, "bid_paths": bid_paths, "schedule_path": schedule_path,
              "equipment_tag": equipment_tag, "submittal_log_path": submittal_log_path}
    start = time.perf_counter()
    try:
        spec = resolve_doc(spec_path, "spec_path")
        bids = _bid_list(bid_paths)
        schedule = str(resolve_doc(schedule_path, "schedule_path"))
        log = _optional_doc(submittal_log_path, "submittal_log_path")
        tag = (equipment_tag or "").strip() or None
        reports = load_compliance_reports(spec)
        from speccheck.s2_bids import level_bids_report  # Person A's S2
        from speccheck.s3_delivery import assess_delivery_risk as s3_assess  # Person A's S3

        def run():
            s2 = level_bids_report(str(spec), bids, reports)
            return s3_assess(s2, schedule, equipment_tag=tag, submittal_log_path=log)

        risks = await anyio.to_thread.run_sync(_run_agent, run)
        result = {"risks": [r.model_dump(mode="json") for r in risks]}
    except Exception as e:  # always answer with JSON, never crash the server
        return _error(tool, inputs, e, start)
    log_call(tool, inputs, result["risks"], seconds=time.perf_counter() - start)
    return result


class SubmittalInput(BaseModel):
    """One offered product: its data sheet and, if the sheet covers several models, the model."""
    path: str = Field(description="Data sheet PDF, file name or path, e.g. 'ds_generator_cummins_c60d6c_60hz.pdf'")
    model: str | None = Field(default=None, description="Exact model offered, e.g. 'C60D6C'")


@server.tool()
async def review_package(spec_path: str, submittals: list[SubmittalInput], bid_paths: list[str],
                         schedule_path: str, submittal_log_path: str | None = None,
                         equipment_tag: str | None = None, package_name: str | None = None,
                         detail: str = "summary") -> dict:
    """Full review of one procurement package: compliance -> bid leveling -> delivery risk.

    Args:
        spec_path: the specification PDF (file name or path).
        submittals: the offered products, each {"path": data sheet, "model": exact model}.
        bid_paths: the bid PDFs (file names or paths).
        schedule_path: the project schedule CSV with the need-by date.
        submittal_log_path: the submittal log CSV (optional).
        equipment_tag: the schedule's equipment tag, e.g. 'GEN-1' (optional).
        package_name: a short name for the package, e.g. 'vregen' (optional).
        detail: "summary" (default) returns a short view: the award and the Ripple Check, one
            line per bid and delivery risk, conflicts, and the review queue ranked and grouped
            (top 10 groups per product). "full" returns every finding (can be very long).

    Reuses saved check_submittal results when every offered product has one; otherwise
    runs S1 first (uses the AI). Returns the PackageReport: compliance per product,
    leveled bids, delivery risks, conflicts, the recommendation with reasons (the Ripple
    Check), the review queue count and run cost/time. The full report is always saved to
    out/package_<name>.json.
    """
    tool = "review_package"
    inputs = {"spec_path": spec_path, "submittals": [s.model_dump() if hasattr(s, "model_dump") else s
                                                     for s in submittals],
              "bid_paths": bid_paths, "schedule_path": schedule_path,
              "submittal_log_path": submittal_log_path, "equipment_tag": equipment_tag,
              "package_name": package_name, "detail": detail}
    start = time.perf_counter()
    try:
        detail = (detail or "summary").strip().lower()
        if detail not in ("summary", "full"):
            raise ToolInputError("detail must be 'summary' or 'full'")
        spec = resolve_doc(spec_path, "spec_path")
        if not submittals:
            raise ToolInputError("submittals is empty: give at least one data sheet")
        pairs = []
        for s in submittals:
            s = s if isinstance(s, SubmittalInput) else SubmittalInput.model_validate(s)
            pairs.append((str(resolve_doc(s.path, "submittals")), (s.model or "").strip() or None))
        bids = _bid_list(bid_paths)
        schedule = str(resolve_doc(schedule_path, "schedule_path"))
        log = _optional_doc(submittal_log_path, "submittal_log_path")
        tag = (equipment_tag or "").strip() or None
        name = (package_name or "").strip() or None

        # reuse saved S1 results only if every offered product has one
        wanted = {Path(p).name for p, _ in pairs}
        saved = [r for r in load_compliance_reports(spec) if Path(r.submittal_doc).name in wanted]
        compliance = saved if {Path(r.submittal_doc).name for r in saved} == wanted else None
        inputs["compliance_reused"] = compliance is not None

        from speccheck.coordinator import review_package as run_review  # Person A's coordinator
        call = functools.partial(run_review, str(spec), pairs, bids, schedule,
                                 submittal_log_path=log, equipment_tag=tag,
                                 package_name=name, compliance=compliance)
        report = await anyio.to_thread.run_sync(_run_agent, call)
        result = report.model_dump(mode="json")
    except Exception as e:  # always answer with JSON, never crash the server
        return _error(tool, inputs, e, start)

    saved_to = None
    try:  # keep the full result for the UI and the demo
        stem = name or spec.stem
        out = ROOT / "out" / f"package_{stem}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        saved_to = str(out.relative_to(ROOT))
    except OSError as e:
        print(f"[mcp_server] could not save package report: {e}", file=sys.stderr)
    log_call(tool, inputs, result, seconds=time.perf_counter() - start, meta=getattr(report, "meta", None))
    if detail == "full":
        return result
    try:
        return package_summary(result, saved_to=saved_to)
    except Exception as e:  # a summary problem must never hide the review itself
        print(f"[mcp_server] summary failed, returning the full report: {e}", file=sys.stderr)
        return result


@server.tool()
async def list_documents() -> dict:
    """List the documents SpecCheck can use: specifications, product data sheets
    (submittals), bids and schedules, by folder. Pass a file name from this list to the
    other tools."""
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
