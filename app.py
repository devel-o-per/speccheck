"""SpecCheck demo app: a window into the same agents Amber calls over MCP.

Owner: Person B.   Run:  venv\\Scripts\\python.exe -m streamlit run app.py

Opens saved results from samples/ (instant, no AI cost, safe for the video). "Run live" re-runs
S2, S3 and the coordinator for a full package (reusing its saved S1 results) and saves the result
to out/. The app shows only what is in the reports: no verdict, number or quote is changed or
invented, and nothing from data/heldout/ is ever read.

Add a sample: copy its result files into samples/<folder>/ and add an entry to samples/samples.json.
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from string import Template

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parent
os.chdir(ROOT)  # the agents read .env, data/ and out/ relative to the repo root

import importlib  # noqa: E402

import app_data  # noqa: E402

importlib.reload(app_data)  # pick up edits to app_data.py without restarting Streamlit
from app_data import (ACCURACY_COLUMNS, ACCURACY_METHOD, OUTCOMES, RISK_LABEL, VERDICTS,  # noqa: E402
                      ResultMissing, SampleError, condition, date_range, day_range, decision_key, finding_rows,
                      fmt_date, fmt_money,
                      load_accuracy, load_decisions, load_entry, load_manifest, product_counts, review_groups,
                      ripple_impact, ripple_rows, save_decision, summary_sentence, sync_issues, timeline,
                      title_block, winner, clean_vendor)

import theme  # noqa: E402

importlib.reload(theme)  # pick up edits to theme.py without restarting Streamlit
from theme import CHART, PALETTE, VERDICT, apply_theme, logo_html, stat_html  # noqa: E402

st.set_page_config(page_title="SpecCheck", page_icon="✅", layout="wide", initial_sidebar_state="expanded")
apply_theme()

# ---------------------------------------------------------------------------
# Look: light page, blue sidebar and blue cards (colours from the team status page)
# ---------------------------------------------------------------------------
APP_CSS = Template("""
[data-testid="stMainBlockContainer"], .block-container { padding-top:2rem; max-width:1400px; }
#MainMenu, footer { visibility:hidden; }
.sc-side-sub { color:$side_ink; font-size:12.5px; margin:-6px 0 14px; }
section[data-testid="stSidebar"] [data-testid="stCaptionContainer"],
section[data-testid="stSidebar"] [data-testid="stCaptionContainer"] p { color:$side_ink !important; opacity:1; }
section[data-testid="stSidebar"] .sc-stat-label { color:$side_ink; font-weight:500; }
.sc-kicker { font-size:13px; font-weight:600; color:$muted; margin:0; }
.sc-title { font-family:'Plus Jakarta Sans',Arial,sans-serif; font-weight:800; font-size:32px; color:$ink; margin:2px 0 4px; line-height:1.1; }
.sc-about { color:$body; font-size:14px; margin:0 0 14px; }
.sc-banner { background:$r_tint; color:$r_ontint; border:1px solid $r_solid; border-radius:8px; padding:10px 16px; margin:0 0 14px; font-weight:600; font-size:14.5px; }
.sc-tb { display:flex; flex-wrap:wrap; background:$card_alt; border:1px solid $border; border-radius:10px; overflow:hidden; margin-bottom:8px; }
.sc-tb div { flex:1 1 auto; min-width:110px; padding:10px 16px; border-right:1px solid $border; }
.sc-tb small { display:block; color:$muted; font-size:12px; }
.sc-tb strong { color:$ink; font-weight:600; font-size:14px; overflow-wrap:anywhere; }
.sc-card { background:$card; color:$ink; border:1px solid $border; border-radius:10px; padding:18px 20px; margin-bottom:14px; }
.sc-card h3 { color:$ink; margin:0 0 4px; font-size:19px; font-family:'Plus Jakarta Sans',Arial,sans-serif; }
.sc-card p { color:$body; margin:0; font-size:13.5px; }
.sc-empty { background:$card; border:1.5px dashed $border; border-radius:10px; padding:28px; text-align:center; color:$muted; }
.sc-bar { display:flex; height:10px; border-radius:6px; overflow:hidden; background:$card_alt; margin:14px 0 10px; }
.sc-legend { display:flex; flex-wrap:wrap; gap:6px 18px; font-size:13.5px; color:$ink; }
.sc-dot { display:inline-block; width:9px; height:9px; border-radius:3px; margin-right:6px; }
.v-deviates { background:$d_solid; } .v-needs_review { background:$r_solid; } .v-complies { background:$c_solid; } .v-missing { background:$m_solid; }
.sc-muted { color:$muted; font-size:12.5px; margin-top:10px; }
.sc-award { border:2px solid $accent; }
.sc-award .who { font-family:'Plus Jakarta Sans',Arial,sans-serif; font-weight:800; font-size:30px; color:$ink; margin:2px 0 12px; }
.sc-facts { display:flex; flex-wrap:wrap; gap:8px 32px; }
.sc-facts small { display:block; color:$muted; font-size:12px; } .sc-facts b { font-size:18px; color:$ink; }
.sc-cond { margin-top:14px; background:$r_tint; color:$r_ontint; border-radius:8px; padding:10px 14px; font-size:14px; }
.sc-ripwrap { overflow-x:auto; } .sc-ripin { min-width:760px; }
.sc-riphead, .sc-rip { display:grid; grid-template-columns:140px repeat(6,minmax(0,1fr)); gap:6px; }
.sc-riphead { padding:0 10px 8px; font-size:12px; font-weight:600; color:$muted; }
.sc-rip { position:relative; padding:10px; border-radius:10px; background:$card; border:1px solid $border; margin-bottom:8px; align-items:stretch; }
.sc-rip.win { border:2px solid $accent; }
.sc-rip .line { position:absolute; left:156px; right:20px; top:50%; height:2px; background:$border; }
.sc-rip .vend { position:relative; color:$ink; font-weight:700; font-size:14px; }
.sc-rip .tag { display:inline-block; margin-top:4px; background:$ink; color:$card; border-radius:999px; padding:1px 9px; font-size:11.5px; font-weight:600; }
.sc-step { position:relative; border-radius:8px; padding:7px 8px; min-width:0; }
.sc-step b { display:block; font-size:13.5px; } .sc-step span { display:block; font-size:11.5px; opacity:.95; overflow-wrap:anywhere; }
.st-ok { background:$c_solid; color:$c_on; } .st-bad { background:$d_solid; color:$d_on; } .st-warn { background:$r_solid; color:$r_on; }
.st-n { background:$card_alt; color:$ink; } .st-win { background:$accent; color:$card; }
.sc-ev h3 { font-size:20px; margin:2px 0 0; }
.sc-evh { display:flex; flex-wrap:wrap; justify-content:space-between; gap:12px; align-items:flex-start; margin-bottom:14px; }
.sc-evh > div:first-child { flex:1 1 200px; min-width:0; }
.sc-evh small { color:$muted; font-size:12.5px; font-weight:600; font-family:'JetBrains Mono',monospace; }
.sc-stamp { border:3px double currentColor; border-radius:8px; padding:6px 12px; text-align:center; font-weight:800;
  font-family:'Plus Jakarta Sans',Arial,sans-serif; font-size:15px; white-space:nowrap; }
.sc-stamp small { display:block; font-family:'Inter',Arial,sans-serif; font-weight:600; font-size:11.5px; color:inherit; opacity:.9; }
.s-deviates { color:$d_solid; } .s-needs_review { color:$r_ontint; } .s-complies { color:$c_solid; } .s-missing { color:$m_ontint; }
.sc-q { margin:0 0 14px; }
.sc-qh { display:flex; flex-wrap:wrap; justify-content:space-between; gap:4px 12px; font-size:12.5px; color:$muted; }
.sc-qh span:first-child { color:$ink; font-weight:600; font-size:13.5px; }
.sc-q blockquote { margin:6px 0 0; padding:10px 14px; background:$page; border-left:3px solid; border-radius:6px;
  color:$ink; font-style:italic; font-size:14.5px; line-height:1.5; }
.sc-none { margin-top:6px; padding:10px 14px; border:1.5px dashed $border; border-radius:6px; color:$muted; font-size:13.5px; }
.sc-ok { color:$c_solid; font-weight:600; margin-left:6px; } .sc-bad { color:$d_solid; font-weight:600; margin-left:6px; }
.sc-why { color:$ink !important; font-size:14px !important; margin:2px 0 12px !important; }
.sc-gate { background:$page; border-radius:8px; padding:10px 14px; font-size:13px; color:$body; }
.sc-gate b { color:$ink; } .sc-gate ul { margin:6px 0 0; padding-left:18px; }
.sc-impact { background:$d_tint; border-radius:8px; padding:10px 14px; font-size:13px; color:$d_ontint; margin-bottom:12px; }
.sc-impact b { color:$d_ontint; }
.sc-lq { margin:4px 0 10px; padding:8px 12px; background:$card; border:1px solid $border; border-left:3px solid $link; border-radius:6px; color:$ink; font-style:italic; font-size:14px; }
.sc-lq small { display:block; font-style:normal; color:$muted; font-size:12px; margin-bottom:2px; }
.sc-flag { background:$d_tint; color:$d_ontint; border-radius:8px; padding:10px 14px; margin:0 0 10px; font-size:14px; }
.sc-note { background:$r_tint; color:$r_ontint; border-radius:8px; padding:8px 12px; margin:0 0 8px; font-size:13.5px; }
.sc-asm { border:1.5px dashed $need_by; border-radius:8px; padding:8px 12px; margin:0 0 8px; font-size:13.5px; color:$ink; background:$r_tint; }
.sc-plain { border:1px solid $border; border-radius:8px; padding:8px 12px; margin:0 0 8px; font-size:13.5px; color:$ink; background:$card; }
.sc-sum { font-size:16px; color:$ink; margin:4px 0 12px; } .sc-sum b { color:$ink; }
.sc-grp { background:$card; border:1px solid $border; border-radius:10px; padding:10px 14px; margin:10px 0 4px; }
.sc-grp b { color:$ink; font-size:15px; } .sc-grp .n { color:$muted; font-weight:600; margin-left:6px; }
.sc-grp .eg { display:block; color:$muted; font-size:13px; font-style:italic; margin-top:2px; overflow-wrap:anywhere; }
.sc-key { display:flex; flex-wrap:wrap; gap:4px 16px; font-size:12.5px; color:$muted; margin:8px 0 12px; }
.sc-key i { display:inline-block; width:11px; height:11px; border-radius:3px; margin-right:6px; vertical-align:-1px; }
.sc-brow { display:grid; grid-template-columns:minmax(120px,190px) 1fr minmax(90px,120px); gap:12px; align-items:center; padding:9px 0; border-top:1px solid $border; }
.sc-brow .who { font-weight:600; font-size:14px; color:$ink; }
.sc-brow .who span { display:inline-block; margin-left:6px; background:$c_solid; color:$c_on; border-radius:999px; padding:0 8px; font-size:11.5px; }
.sc-track { display:flex; height:20px; border-radius:5px; overflow:hidden; background:$card_alt; }
.sc-brow .val { text-align:right; font-weight:700; color:$ink; font-variant-numeric:tabular-nums; }
.sc-brow .val small { display:block; font-weight:400; font-size:11.5px; color:$muted; }
.sc-tl { position:relative; margin-left:170px; padding-top:22px; }
.sc-tlrow { display:flex; align-items:center; height:46px; border-top:1px solid $border; }
.sc-tlrow .who { width:170px; margin-left:-170px; flex:none; font-size:13.5px; font-weight:600; color:$ink; padding-right:10px; }
.sc-tlrow .lane { position:relative; flex:1; height:100%; }
.sc-tlrow .bar { position:absolute; top:12px; height:22px; border-radius:5px; }
.sc-ticks { position:relative; height:24px; border-top:1px solid $border; }
.sc-ticks span { position:absolute; top:6px; font-size:11.5px; color:$muted; transform:translateX(-50%); white-space:nowrap; }
.sc-vline { position:absolute; top:0; bottom:24px; border-left:2px dashed $po; pointer-events:none; }
.sc-vline.need { border-left:3px solid $need_by; }
.sc-vline span { position:absolute; top:2px; left:5px; font-size:11.5px; font-weight:700; white-space:nowrap; color:$muted; }
.sc-vline.need span { color:$r_ontint; } .sc-vline.flip span { left:auto; right:5px; }
.r-low { background:$early; } .r-medium { background:$r_solid; } .r-high { background:$late; } .r-unknown { background:$m_solid; }
""")


def _css_values() -> dict:
    v = dict(PALETTE)
    for key, pre in (("complies", "c"), ("deviates", "d"), ("needs_review", "r"), ("missing", "m")):
        c = VERDICT[key]
        v.update({f"{pre}_solid": c["solid"], f"{pre}_on": c["on"], f"{pre}_tint": c["tint"], f"{pre}_ontint": c["on_tint"]})
    v.update(CHART)
    return v


st.markdown("<style>" + APP_CSS.substitute(_css_values()) + "</style>", unsafe_allow_html=True)


def esc(x) -> str:
    return html.escape(str(x if x is not None else "—"))


def md(s: str) -> None:
    # one line of HTML, never indented: Markdown would turn indented HTML into a code block
    st.markdown(s, unsafe_allow_html=True)


def cite_light(c: dict | None, prefix: str = "") -> str:
    if not c:
        return ""
    ok = "verified on the page" if c.get("verified") else "not verified"
    return (f'<div class="sc-lq"><small>{esc(prefix)}{esc(Path(c["doc_id"]).name)}, page {esc(c["page"])}, {ok}</small>'
            f'{esc(c["quote"])}</div>')


def empty(msg: str, sub: str = "") -> None:
    md(f'<div class="sc-empty"><b>{esc(msg)}</b>' + (f"<br>{esc(sub)}" if sub else "") + "</div>")


def assumption(a: dict) -> str:
    return (f'<div class="sc-asm"><b>Assumption:</b> {esc(a["name"])}, {a["value_min"]:g} to {a["value_max"]:g} '
            f'{esc(a["unit"])}. {esc(a.get("note", ""))}</div>')


# ---------------------------------------------------------------------------
# Data (cached; reloads when a sample file changes)
# ---------------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def _manifest(stamp: float) -> list[dict]:
    return load_manifest(ROOT)


@st.cache_data(show_spinner="Opening saved results…")
def _entry(entry: dict, stamp: float) -> dict:
    return load_entry(ROOT, entry)


def _stamp(*rel: str | None) -> float:
    return sum((ROOT / "samples" / r).stat().st_mtime for r in rel if r and (ROOT / "samples" / r).exists())


def run_live(entry: dict, saved: dict) -> dict:
    """S2 + S3 + coordinator again for a full package, reusing its saved S1 results. Saved to out/."""
    from speccheck.audit_log import log_call
    from speccheck.coordinator import review_package
    from speccheck.schemas import ComplianceReport
    cfg = entry["live"]
    d = ROOT / "data"
    spec, schedule = d / "specs" / cfg["spec"], d / "schedules" / cfg["schedule"]
    subs = [(d / "submittals" / s["path"], s.get("model")) for s in cfg["submittals"]]
    bids = [d / "bids" / b for b in cfg["bids"]]
    log = d / "schedules" / cfg["submittal_log"] if cfg.get("submittal_log") else None
    for p in [spec, schedule, *[s for s, _ in subs], *bids, *([log] if log else [])]:
        if "heldout" in p.as_posix().lower() or not p.is_file():
            raise FileNotFoundError(f"not found or not allowed: {p.relative_to(ROOT)}")
    compliance = [ComplianceReport.model_validate(c) for c in saved["report"]["compliance"]]
    inputs = {"package": entry["id"], **cfg, "compliance_reused": True}
    t0 = time.perf_counter()
    try:
        rep = review_package(str(spec), [(str(s), m) for s, m in subs], [str(b) for b in bids], str(schedule),
                             submittal_log_path=str(log) if log else None, equipment_tag=cfg.get("equipment_tag"),
                             package_name=f"{entry['id']}_live", compliance=compliance)
    except Exception as e:
        log_call("app_run_live", inputs, error=e, seconds=time.perf_counter() - t0)
        raise
    result = rep.model_dump(mode="json")
    out = ROOT / "out" / f"package_{entry['id']}_live.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    log_call("app_run_live", inputs, result, seconds=time.perf_counter() - t0, meta=rep.meta)
    return {**saved, "report": result, "s2": None, "files": [str(out.relative_to(ROOT))]}


UPLOAD_ID = "__upload__"
UPLOAD_MAX_PAGES, UPLOAD_MAX_MB = 120, 25


@st.cache_resource
def _upload_lock() -> threading.Lock:
    return threading.Lock()  # one uploaded check at a time on this server


def _pdf_pages(data: bytes) -> int:
    try:
        import pymupdf
    except ImportError:  # older PyMuPDF
        import fitz as pymupdf
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        return doc.page_count


def _safe_name(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).name).strip("._")
    return (stem or "document")[:80] + ("" if stem.lower().endswith(".pdf") else ".pdf")


def run_upload(spec_file, sheet_file, model: str | None) -> dict:
    """S1 (the same check_submittal the MCP tool runs) on two uploaded PDFs. Files are kept under out/uploads/."""
    from speccheck.llm import LLM
    from speccheck.s1_compliance import check_submittal
    from speccheck.schemas import PackageReport
    folder = ROOT / "out" / "uploads" / datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    paths = []
    for sub, f in (("spec", spec_file), ("submittal", sheet_file)):
        p = folder / sub / _safe_name(f.name)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(f.getvalue())
        paths.append(p)
    llm = LLM()
    t0 = time.perf_counter()
    with _upload_lock():
        rep = check_submittal(paths[0], paths[1], model or None, llm=llm)
    meta = llm.meta.model_copy()
    meta.seconds = round(time.perf_counter() - t0, 1)
    pkg = PackageReport(package_name="your_documents", compliance=[rep], meta=meta,
                        review_queue_count=sum(1 for f in rep.findings if f.verdict == "needs_review"))
    try:
        from speccheck.audit_log import log_call
        log_call("app_upload_check", {"spec": paths[0].name, "submittal": paths[1].name, "model": model},
                 seconds=meta.seconds, meta=meta)
    except Exception:
        pass
    return {"id": UPLOAD_ID, "title": "Your documents", "kind": "compliance",
            "about": f"{paths[0].name} checked against {paths[1].name}" + (f" (model {model})." if model else "."),
            "banner": "Live result on your documents. Every finding cites a page and quote; anything the Evidence "
                      "Gate is not sure about is in the Review queue. \"Not on data sheet\" means the submittal does "
                      "not state that item.",
            "report": pkg.model_dump(mode="json"), "s2": None, "files": []}


def upload_form() -> None:
    st.markdown("Upload a specification and the product data sheet or submittal offered against it (PDF). "
                "S1 checks every requirement it finds in the spec and cites the page and quote for each finding. "
                "Anything it cannot confirm goes to the Review queue.")
    with st.form("upload_form"):
        c1, c2 = st.columns(2)
        spec_f = c1.file_uploader("Specification (PDF)", type=["pdf"], key="up_spec")
        sheet_f = c2.file_uploader("Data sheet or submittal (PDF)", type=["pdf"], key="up_sheet")
        model = st.text_input("Model offered (optional)", placeholder="for example C60D6C",
                              help="One data sheet often covers several models. With the model, ratings are "
                                   "taken only for that model.")
        go = st.form_submit_button("Check the documents", type="primary")
    st.caption(f"Up to {UPLOAD_MAX_PAGES} pages and {UPLOAD_MAX_MB} MB per file. A short pair takes about a minute; "
               "a 100-page pair can take several minutes (about $0.25). Runs Claude Haiku 5.5; the files are sent "
               "to the Claude API for the check. Bids and delivery risk: see the sample packages.")
    if not go:
        return
    if not spec_f or not sheet_f:
        st.error("Please upload both files: the specification and the data sheet or submittal.")
        return
    for label, f in (("Specification", spec_f), ("Data sheet", sheet_f)):
        data = f.getvalue()
        if len(data) > UPLOAD_MAX_MB * 1024 * 1024:
            st.error(f"{label} is larger than {UPLOAD_MAX_MB} MB.")
            return
        try:
            pages = _pdf_pages(data)
        except Exception:
            st.error(f"{label} could not be opened as a PDF.")
            return
        if pages > UPLOAD_MAX_PAGES:
            st.error(f"{label} has {pages} pages; the limit here is {UPLOAD_MAX_PAGES}. "
                     "Upload the relevant section instead.")
            return
    try:
        with st.spinner("Reading both documents and checking each requirement. This can take a few minutes…"):
            st.session_state["upload_view"] = run_upload(spec_f, sheet_f, (model or "").strip())
        st.rerun()
    except Exception as e:  # show the problem instead of a crash
        st.error(f"The check stopped: {type(e).__name__}: {e}")


def money(x: float) -> str:
    return "under $0.01" if 0 < x < 0.01 else f"${x:.2f}"


try:
    entries = _manifest(_stamp("samples.json"))
except SampleError as e:
    st.error(f"Could not open the samples: {e}")
    st.stop()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    md(logo_html() + '<p class="sc-side-sub">Procurement review for Amber</p>')
    by_id = {e["id"]: e for e in entries}
    by_id[UPLOAD_ID] = {"id": UPLOAD_ID, "title": "Check your own documents", "kind": "upload"}
    pick = st.selectbox("Package", list(by_id), format_func=lambda i: by_id[i]["title"], key="pick")
    if pick != UPLOAD_ID:
        st.button("Check your own documents", width="stretch", on_click=st.session_state.update,
                  kwargs={"pick": UPLOAD_ID}, help="Upload a spec and a data sheet (PDF) and run S1 live.")
    entry = by_id[pick]
    missing = None
    if pick == UPLOAD_ID:
        saved = st.session_state.get("upload_view")
    else:
        try:
            saved = _entry(entry, _stamp(entry.get("package"), entry.get("s2_report"), *(entry.get("reports") or [])))
        except ResultMissing as e:
            missing, saved = str(e), None
        except SampleError as e:
            st.error(str(e))
            st.stop()
    if missing:
        st.caption("This sample's result has not been generated yet.")

    live_key = f"live_{pick}"
    view = saved
    if missing:
        pass
    elif live_key in st.session_state:
        which = st.segmented_control("Results", ["Saved", "Live run"], default="Live run", key=f"which_{pick}")
        view = st.session_state[live_key] if which == "Live run" else saved
    else:
        pass

    if entry.get("live") and not missing:
        with st.popover("Run live", width="stretch"):
            st.markdown("Runs bid leveling, delivery risk and the coordinator again with your `CLAUDE_API_KEY`. "
                        "The saved compliance results are reused. The result is saved to `out/`.")
            if st.button("Start the run", type="primary"):
                try:
                    with st.spinner("Running S2, S3 and the coordinator…"):
                        st.session_state[live_key] = run_live(entry, saved)
                    st.rerun()
                except Exception as e:  # show the problem, keep the saved results on screen
                    st.error(f"The live run stopped: {type(e).__name__}: {e}")
    elif pick != UPLOAD_ID:
        st.button("Run live", width="stretch", disabled=True,
                  help="Live runs are set up for full packages (with bids and a schedule).")

    meta = view["report"].get("meta") if view else None
    if meta and meta.get("llm_calls"):
        model = "Claude Haiku 5.5" if "haiku-5-5" in str(meta["model"]) else str(meta["model"]).split(":")[-1]
        md(stat_html("Cost of this run", money(meta['cost_usd'])) + stat_html("Time", f"{meta['seconds']:.0f} s")
           + stat_html("Model", model) + stat_html("AI calls", meta["llm_calls"]))

if missing:
    md(f'<p class="sc-kicker">Package review</p><div class="sc-title">{esc(entry.get("title") or pick)}</div>')
    if entry.get("banner"):
        md(f'<div class="sc-banner">{esc(entry["banner"])}</div>')
    st.info(f"Result not generated yet — run {entry.get('make') or 'the script that makes it'}\n\n(missing: {missing})")
    st.stop()

if pick == UPLOAD_ID and not view:
    md('<p class="sc-kicker">Your documents</p><div class="sc-title">Check your own documents</div>')
    upload_form()
    st.stop()

report = view["report"]
s2 = view.get("s2")
has_bids = bool(report.get("bids"))

# ---------------------------------------------------------------------------
# Header
# ---------------------------------------------------------------------------
md(f'<p class="sc-kicker">{"Check your own documents" if pick == UPLOAD_ID else "Package review"}</p><div class="sc-title">{esc(view["title"])}</div>'
   f'<p class="sc-about">{esc(view["about"])}</p>')
if view.get("banner"):
    md(f'<div class="sc-banner">{esc(view["banner"])}</div>')
md('<div class="sc-tb">' + "".join(f"<div><small>{esc(k)}</small><strong>{esc(v)}</strong></div>"
                                    for k, v in title_block(view)) + "</div>")

if pick == UPLOAD_ID:
    with st.expander("Check other documents"):
        upload_form()

tab_pkg, tab_comp, tab_bids, tab_del, tab_rev = st.tabs(["Package", "Compliance", "Bids", "Delivery", "Review queue"])


def product_card(c: dict) -> str:
    pc = product_counts(c)
    bar = "".join(f'<div class="v-{v}" style="width:{100 * pc["counts"][v] / max(pc["total"], 1):.2f}%"></div>'
                  for v, _ in VERDICTS)
    legend = "".join(f'<span><span class="sc-dot v-{v}"></span>{esc(lbl)} <b>{pc["counts"][v]}</b></span>'
                     for v, lbl in VERDICTS)
    name = c.get("model_number") or Path(c["submittal_doc"]).stem
    blocked = f' Quotes blocked by the citation checker: {pc["blocked"]}.' if pc["blocked"] else ""
    return (f'<div class="sc-card"><h3>{esc(name)}</h3><p>{esc(clean_vendor(c.get("vendor")))}</p>'
            f'<div class="sc-bar">{bar}</div><div class="sc-legend">{legend}</div>'
            f'<div class="sc-muted">{esc(summary_sentence(c))}{blocked}</div></div>')


def product_picker(comp: list[dict], key: str, start: int = 0) -> int:
    names = [c.get("model_number") or Path(c["submittal_doc"]).stem for c in comp]
    if len(comp) < 2:
        return 0
    choice = st.segmented_control("Product", list(range(len(comp))), format_func=lambda i: names[i],
                                  default=start, key=key)
    return start if choice is None else choice


# ---------------------------------------------------------------------------
# Package tab: the award and the Ripple Check
# ---------------------------------------------------------------------------
with tab_pkg:
    if has_bids:
        win = winner(report)
        wb = next((b for b in report["bids"] if b["vendor"] == win), None)
        wr = next((r for r in report.get("risks") or [] if r["vendor"] == win), None)
        facts = ""
        if wb:
            facts += f'<div><small>Leveled price</small><b>{esc(fmt_money(wb.get("leveled_price"), wb.get("currency", "")))}</b></div>'
            facts += f'<div><small>Spec deviations</small><b>{esc(wb.get("deviations", 0))}</b></div>'
        if wr:
            facts += f'<div><small>Delivery risk</small><b>{esc(RISK_LABEL.get(wr["risk_level"], wr["risk_level"]))}</b></div>'
            facts += f'<div><small>Against need-by date</small><b>{esc(day_range(wr.get("slack_days_min"), wr.get("slack_days_max")))}</b></div>'
        cond = condition(report)
        md(f'<div class="sc-card sc-award"><p>Recommended award</p><div class="who">{esc(clean_vendor(win) or report.get("recommendation") or "No award")}</div>'
           f'<div class="sc-facts">{facts}</div>'
           + (f'<div class="sc-cond"><b>Before you award:</b> {esc(cond)}</div>' if cond else "") + "</div>")

        rows = ripple_rows(report)
        head = "".join(f"<span>{h}</span>" for h in ["Vendor", "Leveled price", "Spec deviations", "Resubmittal delay",
                                                       "Expected delivery", "Against need-by", "Award"])
        body = ""
        for i, r in enumerate(rows):
            tag = '<span class="tag">Cheapest after leveling</span>' if i == 0 and len(rows) > 1 else ""
            steps = "".join(f'<div class="sc-step st-{cls}"><b>{esc(t)}</b><span>{esc(sub)}</span></div>'
                            for cls, t, sub in r["steps"])
            body += (f'<div class="sc-rip{" win" if r["is_winner"] else ""}"><div class="line"></div>'
                     f'<div class="vend">{esc(clean_vendor(r["vendor"]))}<br>{tag}</div>{steps}</div>')
        md(f'<div class="sc-card"><h3>Ripple Check</h3><p>A deviation means a resubmittal, which can push delivery past the '
           f'need-by date. Bids are sorted from cheapest.</p><div style="height:14px"></div>'
           f'<div class="sc-ripwrap"><div class="sc-ripin"><div class="sc-riphead">{head}</div>{body}</div></div></div>')

        with st.expander("How the coordinator reached this, with page citations"):
            for line in report.get("recommendation_reasons") or []:
                st.markdown(f"- {clean_vendor(line).replace(' (synthetic)', '').replace(' -> ', ' → ').replace('deviation(s)', 'deviations')}")
        if report.get("conflicts"):
            n = len(report["conflicts"])
            with st.expander(f"Sent to a person: {n} conflict{'' if n == 1 else 's'} between the agents"):
                for cf in report["conflicts"]:
                    md(f'<div class="sc-flag">{esc(cf["description"])}</div>')
                    for c in cf.get("citations") or []:
                        md(cite_light(c))
        with st.expander("Products checked"):
            for c in report.get("compliance") or []:
                md(product_card(c))
    else:
        for c in report.get("compliance") or []:
            md(product_card(c))
        st.caption("This is a compliance check only: no bids, so no award or delivery risk.")

    with st.expander("How accurate is SpecCheck?"):
        rounds = load_accuracy(ROOT)
        if rounds:
            for r in rounds:
                st.markdown(f"**{r.get('round', 'Final test')}**, {r.get('date', '')}")
                shown = [("S1 accuracy, all requirements", r.get("s1_accuracy")),
                         ("S1 accuracy on the requirements it decided itself", r.get("accuracy_on_answered_rows")),
                         ("Real deviations marked complies", r.get("deviations_marked_complies")),
                         ("Deviations caught", r.get("deviations_caught")),
                         ("False alarms", r.get("false_alarms")),
                         ("Sent to review vs answer sheet", r.get("review_rate_vs_answer_sheet")),
                         ("Bid checks passed (S2)", r.get("s2_checks_passed")),
                         ("Result", r.get("result"))]
                st.dataframe(pd.DataFrame([{"Measure": k, "Result": v} for k, v in shown if v not in (None, "")]),
                             hide_index=True, width="stretch")
        else:
            st.markdown("**Held-out result: pending**")
        st.markdown(ACCURACY_METHOD)
        st.caption("Illustrative and catalog samples in this app are never used for an accuracy number.")

# ---------------------------------------------------------------------------
# Compliance tab: every requirement with its evidence
# ---------------------------------------------------------------------------
VERDICT_CELL = {  # table cells: the verdict's soft tint with its dark text (the word is always shown too)
    v: f"background-color:{c['tint']};color:{c['on_tint']};font-weight:600" for v, c in VERDICT.items()
}
LABEL_TO_VERDICT = {lbl: v for v, lbl in VERDICTS}


def quote_block(title: str, cit: dict | None, accent: str) -> str:
    if not cit:
        return (f'<div class="sc-q"><div class="sc-qh"><span>{esc(title)}</span></div>'
                f'<div class="sc-none">The data sheet does not state this, so there is no product quote.</div></div>')
    badge = ('<span class="sc-ok">Verified on the page</span>' if cit.get("verified")
             else '<span class="sc-bad">Not verified</span>')
    return (f'<div class="sc-q"><div class="sc-qh"><span>{esc(title)}</span>'
            f'<span>{esc(Path(cit["doc_id"]).name)}, page {esc(cit["page"])} {badge}</span></div>'
            f'<blockquote style="border-left-color:{accent}">{esc(cit["quote"])}</blockquote></div>')


def evidence_card(row: dict, impact: list[str] | None = None) -> str:
    f = row["finding"]
    g = f["gate"]
    gate = "Passed the Evidence Gate" if g["passed"] else "Sent to a person: the Evidence Gate was not sure enough"
    reasons = "" if g["passed"] else "".join(f"<li>{esc(x)}</li>" for x in g.get("reasons") or [])
    return (f'<div class="sc-card sc-ev">'
            f'<div class="sc-evh"><div><small>{esc(row["id"])}</small><h3>{esc(row["requirement"])}</h3></div>'
            f'<div class="sc-stamp s-{row["verdict"]}">{esc(row["verdict_label"])}<small>confidence {g["confidence"]:.2f}</small></div></div>'
            + quote_block(f'Spec requires: {row["requires"]}', f["requirement"]["citation"], PALETTE["link"])
            + quote_block(f'Product offers: {row["offers"]}', (f.get("product_fact") or {}).get("citation"), CHART["quoted"])
            + f'<p class="sc-why">{esc(f["explanation"])}</p>'
            + "".join(f'<div class="sc-impact"><b>Ripple Check:</b> this affects '
                      f'{esc(clean_vendor(x.split(":", 1)[0]))}\'s award and delivery date (see the Package tab).</div>'
                      for x in (impact or []))
            + f'<div class="sc-gate"><b>{esc(gate)}</b>{"<ul>" + reasons + "</ul>" if reasons else ""}</div></div>')


with tab_comp:
    comp = report.get("compliance") or []
    if not comp:
        empty("No compliance check in this package.")
    else:
        start = max(range(len(comp)), key=lambda i: product_counts(comp[i])["counts"]["deviates"])
        idx = product_picker(comp, f"prod_{pick}", start)
        c = comp[idx]
        pc = product_counts(c)
        rows = finding_rows(c)
        filters = ["All"] + [lbl for v, lbl in VERDICTS if pc["counts"][v]]
        flt = st.segmented_control(
            "Show", filters, default="All", key=f"flt_{pick}_{idx}",
            format_func=lambda x: f"{x} {pc['total'] if x == 'All' else pc['counts'][LABEL_TO_VERDICT[x]]}") or "All"
        shown = rows if flt == "All" else [r for r in rows if r["verdict_label"] == flt]
        md(f'<p class="sc-sum"><b>{esc(summary_sentence(c))}</b></p>')
        note = ""
        if pc["blocked"]:
            note += f" {pc['blocked']} quote{'s' if pc['blocked'] != 1 else ''} blocked by the citation checker."
        if note.strip():
            st.caption(note.strip())

        left, right = st.columns([3, 2], gap="medium")
        with left:
            df = pd.DataFrame([{k: r[k] for k in ("id", "requirement", "verdict_label", "confidence", "requires", "offers")}
                               for r in shown])
            styled = df.style.map(lambda v: VERDICT_CELL.get(LABEL_TO_VERDICT.get(v, ""), ""), subset=["verdict_label"])
            event = st.dataframe(
                styled, hide_index=True, height=560, on_select="rerun", selection_mode="single-row",
                key=f"tbl_{pick}_{idx}_{flt}",
                column_config={
                    "id": st.column_config.TextColumn("ID", width="small"),
                    "requirement": st.column_config.TextColumn("Requirement", width="medium"),
                    "requires": st.column_config.TextColumn("Spec requires", width="medium"),
                    "offers": st.column_config.TextColumn("Product offers", width="medium"),
                    "verdict_label": st.column_config.TextColumn("Verdict", width="small"),
                    "confidence": st.column_config.NumberColumn("Confidence", format="%.2f", width="small"),
                })
            st.caption("Click a row to see its evidence.")
        with right:
            sel = event.selection.rows if event is not None else []
            if shown:
                row = shown[sel[0]] if sel else shown[0]
                impact = ripple_impact(report, c.get("model_number")) if row["verdict"] == "deviates" else []
                md(evidence_card(row, impact))

# ---------------------------------------------------------------------------
# Bids tab: from quoted price to leveled price
# ---------------------------------------------------------------------------
with tab_bids:
    if not has_bids:
        empty("No bids in this package.", "This sample is a compliance check only.")
    else:
        for issue in sync_issues(report, s2):
            st.warning(f"The two result files disagree. {issue}. This page uses the package report; "
                       "re-run the package before the demo.")
        win = winner(report)
        lead = {lt["vendor"]: lt for lt in (s2 or {}).get("lead_times") or []}
        table = []
        top = max((b.get("leveled_price") or 0) for b in report["bids"]) or 1
        cur = report["bids"][0].get("currency", "")
        rows_html = ""
        for b in report["bids"]:
            q, lv = b.get("quoted_price") or 0, b.get("leveled_price") or 0
            add = max(lv - q, 0)
            lt = lead.get(b["vendor"])
            weeks = (f"{lt['weeks_after_po_min']:g} to {lt['weeks_after_po_max']:g} weeks after PO" if lt else
                     f"{b.get('lead_time_weeks_min') or 0:g} to {b.get('lead_time_weeks_max') or 0:g} weeks")
            table.append({"Vendor": clean_vendor(b["vendor"]) + ("  (award)" if b["vendor"] == win else ""),
                          "Quoted": fmt_money(b.get("quoted_price"), b.get("currency", "")),
                          "Added by leveling": fmt_money(add),
                          "Leveled": fmt_money(b.get("leveled_price"), b.get("currency", "")),
                          "Spec deviations": b.get("deviations", 0),
                          "Lead time": weeks})
            rows_html += (f'<div class="sc-brow"><div class="who">{esc(clean_vendor(b["vendor"]))}'
                          + ('<span>Award</span>' if b["vendor"] == win else "") + '</div>'
                          f'<div class="sc-track"><div style="width:{100 * q / top:.2f}%;background:{CHART["quoted"]}"></div>'
                          f'<div style="width:{100 * add / top:.2f}%;background:{CHART["leveled_add"]}"></div></div>'
                          f'<div class="val">{esc(fmt_money(lv))}' + ("" if q == lv else f'<small>quoted {esc(fmt_money(q))}</small>') + '</div></div>')
        md(f'<div class="sc-card sc-chart"><h3>From quoted price to leveled price</h3>'
           f'<p>Leveled price = quoted price plus anything the bid left out, priced from another bid ({esc(cur)}).</p>'
           f'<div class="sc-key"><span><i style="background:{CHART["quoted"]}"></i>Quoted</span>'
           f'<span><i style="background:{CHART["leveled_add"]}"></i>Added by leveling</span></div>{rows_html}</div>')
        st.dataframe(pd.DataFrame(table), hide_index=True)
        if report.get("recommendation"):
            st.markdown(f"**Recommendation:** {clean_vendor(report['recommendation']).replace(' (synthetic)', '').replace('deviation(s)', 'deviations')}")

        st.markdown("#### Each bid in detail")
        conflicts = {cf.get("vendor"): cf for cf in report.get("conflicts") or []}
        notes = (s2 or {}).get("notes") or []
        clar = (s2 or {}).get("clarifications") or {}
        for b in report["bids"]:
            v = b["vendor"]
            flags = []
            if v in conflicts:
                flags.append("claims full compliance, S1 found deviations")
            if b.get("unpriced_gaps"):
                k = len(b["unpriced_gaps"])
                flags.append(f"{k} unpriced gap{'s' if k != 1 else ''}")
            if any(n.startswith(v) and "but the total says" in n for n in notes):
                flags.append("total does not match its line items")
            label = f"{clean_vendor(v)}: {fmt_money(b.get('leveled_price'), b.get('currency', ''))}" + (f" ({'; '.join(flags)})" if flags else "")
            with st.expander(label):
                if v in conflicts:
                    md(f'<div class="sc-flag"><b>Claims full compliance, but S1 found deviations.</b> {esc(conflicts[v]["description"])}</div>')
                    for c in conflicts[v].get("citations") or []:
                        md(cite_light(c))
                for p in b.get("plugs") or []:
                    md(f'<p><b>Hidden exclusion priced in:</b> {esc(p.get("scope"))}, +{esc(fmt_money(p.get("amount")))} '
                       f'from {esc(p.get("source_vendor"))}. {esc(p.get("why", ""))}. Rule: {esc(p.get("rule", ""))}.</p>')
                    md(cite_light(p.get("citation"), "Price from: ") + cite_light(p.get("spec_citation"), "Spec: "))
                for gap in b.get("unpriced_gaps") or []:
                    md(f'<div class="sc-flag"><b>Nobody priced this.</b> {esc(gap)}</div>')
                for n in notes:
                    if n.startswith(v) and "line items" in n:
                        md(f'<div class="{"sc-note" if "but the total says" in n else "sc-plain"}">{esc(n)}</div>')
                lt = lead.get(v)
                if lt:
                    md(f'<p><b>Lead time:</b> {esc(lt.get("how"))}</p>' + cite_light(lt.get("citation")))
                if clar.get(v):
                    st.markdown("**Ask the bidder before award**\n" + "\n".join(f"- {q}" for q in clar[v]))
                if not s2:
                    st.caption("Notes, lead-time working and questions come from the S2 report file, which this run did not save.")

# ---------------------------------------------------------------------------
# Delivery tab: expected delivery against the need-by date
# ---------------------------------------------------------------------------
with tab_del:
    risks = report.get("risks") or []
    if not risks:
        empty("No bids in this package.", "Delivery risk needs bids and a schedule.")
    else:
        tl = timeline(risks)
        ticks = "".join(f'<span style="left:{t["left"]:.2f}%">{esc(t["label"])}</span>' for t in tl["ticks"])
        vlines = "".join(f'<div class="sc-vline{" need" if ln["kind"] == "need_by" else ""}{" flip" if ln["left"] > 70 else ""}" '
                         f'style="left:{ln["left"]:.2f}%">'
                         f'<span>{esc(ln["label"])}</span></div>' for ln in tl["lines"])
        rows_html = "".join(
            f'<div class="sc-tlrow"><div class="who">{esc(clean_vendor(r["vendor"]))}</div><div class="lane">'
            + (f'<div class="bar r-{r["level"]}" style="left:{r["left"]:.2f}%;width:{r["width"]:.2f}%" '
               f'title="{esc(r["range"])}, slack {esc(r["slack"])}"></div>' if r["left"] is not None else "")
            + '</div></div>' for r in tl["rows"])
        md(f'<div class="sc-card sc-chart"><h3>Expected delivery against the need-by date</h3>'
           f'<p>Each bar runs from the earliest to the latest expected delivery, including any resubmittal delay.</p>'
           f'<div class="sc-key"><span><i class="r-low"></i>Low risk</span><span><i class="r-medium"></i>Medium risk</span>'
           f'<span><i class="r-high"></i>High risk</span></div>'
           f'<div class="sc-ripwrap"><div style="min-width:640px"><div class="sc-tl">'
           f'{rows_html}<div class="sc-ticks">{ticks}</div>{vlines}</div></div></div></div>')
        st.dataframe(pd.DataFrame([{"Vendor": clean_vendor(r["vendor"]),
                                    "Expected delivery": date_range(r.get("expected_delivery_earliest"), r.get("expected_delivery_latest")),
                                    "Against need-by": day_range(r.get("slack_days_min"), r.get("slack_days_max")),
                                    "Risk": RISK_LABEL.get(r["risk_level"], r["risk_level"])} for r in risks]),
                     hide_index=True)

        st.markdown("#### What drives each date")
        for r in risks:
            with st.expander(f"{clean_vendor(r['vendor'])}: {RISK_LABEL.get(r['risk_level'], r['risk_level']).lower()}"):
                for d in r.get("drivers") or []:
                    st.markdown(f"- {d}")
                for a in r.get("assumptions") or []:
                    md(assumption(a))
                if r.get("actions"):
                    st.markdown("**What to do**\n" + "\n".join(f"- {x}" for x in r["actions"]))
        if (s2 or {}).get("assumptions"):
            with st.expander("Assumptions used for lead times"):
                for a in s2["assumptions"]:
                    md(assumption(a))

# ---------------------------------------------------------------------------
# Review queue: the Evidence Gate's hand-off to a person
# ---------------------------------------------------------------------------
with tab_rev:
    comp = report.get("compliance") or []
    mine = {k: d for k, d in load_decisions(ROOT).items() if k.startswith(f"{pick}|")}
    total = sum(product_counts(c)["counts"]["needs_review"] for c in comp)
    st.markdown(f"#### {len(mine)} of {total} reviewed")
    st.progress(min(len(mine) / total, 1.0) if total else 0.0)
    st.caption("When the Evidence Gate is not sure, it hands the item to a person instead of guessing. Items are "
               "grouped by the reason they need a person. Each decision is saved and logged.")
    if not comp:
        empty("Nothing to review.")
    else:
        start = max(range(len(comp)), key=lambda i: (product_counts(comp[i])["counts"]["deviates"],
                                                     product_counts(comp[i])["counts"]["needs_review"]))
        idx = product_picker(comp, f"rprod_{pick}", start)
        c = comp[idx]
        product = c.get("model_number") or Path(c["submittal_doc"]).stem
        md(f'<p class="sc-sum"><b>{esc(summary_sentence(c))}</b></p>')
        for g in review_groups(c):
            ex = g["findings"][0]
            q = (ex.get("product_fact") or {}).get("citation") or ex["requirement"]["citation"]
            quote = q["quote"] if len(q["quote"]) <= 140 else q["quote"][:140] + "…"
            md(f'<div class="sc-grp"><b>{esc(g["title"])}</b><span class="n">{g["count"]}</span>'
               f'<span class="eg">e.g. {esc(ex["requirement"]["req_id"])} {esc(ex["requirement"]["parameter"])}: '
               f'“{esc(quote)}” ({esc(Path(q["doc_id"]).name)}, page {esc(q["page"])})</span></div>')
            with st.expander(f"Open the {g['count']} item{'s' if g['count'] != 1 else ''}"):
                for f in g["findings"]:
                    req = f["requirement"]
                    key = decision_key(pick, product, req["req_id"])
                    d = mine.get(key)
                    status = (d["outcome"] + (f" ({d['note']})" if d.get("note") else "")) if d else "Open"
                    st.markdown(f"**{req['req_id']} {req['parameter']}**, {status}")
                    st.caption(f["explanation"])
                    md(cite_light(req.get("citation"), "Spec: ")
                       + cite_light((f.get("product_fact") or {}).get("citation"), "Submittal: "))
                    with st.popover("Record a review decision"):
                        outcome = st.radio("Review outcome", list(OUTCOMES), key=f"o_{key}",
                                           index=list(OUTCOMES).index(d["outcome"]) if d else 0)
                        note = st.text_input("Note (optional)", value=(d or {}).get("note", ""), key=f"n_{key}")
                        if st.button("Save decision", type="primary", key=f"s_{key}"):
                            from speccheck.audit_log import log_call
                            rec = {"key": key, "package": pick, "product": product, "req_id": req["req_id"],
                                   "parameter": req["parameter"], "reason": g["title"], "outcome": outcome,
                                   "verdict_after": OUTCOMES[outcome], "verdict_before": f["verdict"],
                                   "note": note.strip(), "time": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                            save_decision(ROOT, rec)
                            log_call("review_decision", {k: rec[k] for k in ("package", "product", "req_id", "outcome", "note")},
                                     {"saved_to": "out/review_decisions.json", "verdict_after": rec["verdict_after"]})
                            st.toast(f"Saved: {req['req_id']} {outcome}")
                            st.rerun()
                    st.divider()
