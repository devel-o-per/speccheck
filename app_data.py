"""Data side of the SpecCheck app (no Streamlit here, so it can be tested on its own).

Owner: Person B. Reads saved results only; never changes a verdict, a number or a quote.

  load_manifest(root)        -> the sample packages listed in samples/samples.json
  load_entry(root, entry)    -> one package as plain dicts, checked against the frozen schemas
  product_counts(report)     -> verdict counts for one ComplianceReport (blocked quotes separate)
  title_block(view)          -> the facts shown in the header strip

Rules kept here:
  * only files inside samples/ (or out/ for live runs) are read; nothing under a 'heldout' path
  * every result is validated with speccheck.schemas, so a broken file shows an error, not wrong data
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from speccheck.schemas import ComplianceReport, PackageReport

SAMPLES_DIR = "samples"
MANIFEST = "samples.json"

# Verdict words shown to people. needs_review is a hand-off to a person, not a failure.
VERDICTS = [
    ("deviates", "Deviates"),
    ("needs_review", "Needs review"),
    ("complies", "Complies"),
    ("missing", "Not on data sheet"),
]
VERDICT_LABEL = dict(VERDICTS)


class SampleError(Exception):
    """A sample file is missing, outside the allowed folder, or not in the schema format."""


class ResultMissing(SampleError):
    """The result file for a sample has not been generated (or copied into samples/) yet."""


def _safe_path(root: Path, rel: str) -> Path:
    base = (root / SAMPLES_DIR).resolve()
    p = (base / rel).resolve()
    if "heldout" in p.as_posix().lower():
        raise SampleError(f"refused: held-out data is never shown ({rel})")
    if base not in p.parents:
        raise SampleError(f"refused: {rel} is outside {SAMPLES_DIR}/")
    if not p.is_file():
        raise ResultMissing(f"{SAMPLES_DIR}/{rel}")
    return p


def load_manifest(root: Path) -> list[dict]:
    path = root / SAMPLES_DIR / MANIFEST
    if not path.is_file():
        raise SampleError(f"missing {SAMPLES_DIR}/{MANIFEST}")
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data.get("packages") or []
    for e in entries:
        if not e.get("id") or e.get("kind") not in ("package", "compliance"):
            raise SampleError(f"bad entry in {MANIFEST}: {e}")
    return entries


def _read_json(p: Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def load_entry(root: Path, entry: dict) -> dict:
    """One sample as {'id','title','kind','about','report','s2','files'}; 'report' is a PackageReport dict."""
    files = []
    s2 = None
    if entry["kind"] == "package":
        p = _safe_path(root, entry["package"])
        files.append(p)
        try:
            report = PackageReport.model_validate(_read_json(p))
        except Exception as e:
            raise SampleError(f"{p.name} is not a valid PackageReport: {e}") from e
        if entry.get("s2_report"):
            p2 = _safe_path(root, entry["s2_report"])
            files.append(p2)
            s2 = _read_json(p2)  # extra S2 fields (notes, clarifications, lead_times); not in the frozen schema
    else:
        reports = []
        for rel in entry.get("reports") or []:
            p = _safe_path(root, rel)
            files.append(p)
            try:
                reports.append(ComplianceReport.model_validate(_read_json(p)))
            except Exception as e:
                raise SampleError(f"{p.name} is not a valid ComplianceReport: {e}") from e
        # S1-only sample: wrap in a PackageReport with no bids; the review count is the needs_review findings
        report = PackageReport(
            package_name=entry["id"], compliance=reports,
            review_queue_count=sum(1 for r in reports for f in r.findings if f.verdict == "needs_review"),
        )
    return {
        "id": entry["id"], "title": entry.get("title") or entry["id"], "kind": entry["kind"],
        "about": entry.get("about", ""), "banner": entry.get("banner", ""),
        "report": report.model_dump(mode="json"), "s2": s2,
        "files": [str(f.relative_to(root)) for f in files],
    }


def product_counts(c: dict) -> dict:
    """Verdict counts for one ComplianceReport dict, counted from the findings themselves.
    blocked    = the Evidence Gate's own count (counts['citations_blocked'] in the report)
    unverified = findings shown here that carry at least one quote not verified on its page"""
    counts = {v: 0 for v, _ in VERDICTS}
    unverified = 0
    for f in c.get("findings") or []:
        counts[f["verdict"]] = counts.get(f["verdict"], 0) + 1
        cits = [f["requirement"]["citation"]] + ([f["product_fact"]["citation"]] if f.get("product_fact") else [])
        if not all(x.get("verified") for x in cits):
            unverified += 1
    return {"total": len(c.get("findings") or []), "counts": counts,
            "blocked": int((c.get("counts") or {}).get("citations_blocked", 0)), "unverified": unverified}


VERDICT_ORDER = {v: i for i, (v, _) in enumerate(VERDICTS)}


def _num(x) -> str | None:
    if x is None:
        return None
    return str(int(x)) if float(x).is_integer() else f"{x:g}"


def req_text(r: dict) -> str:
    """What the spec requires, in plain words (formatting only)."""
    u = f" {r['unit']}" if r.get("unit") else ""
    op, v, vx, vt = r.get("operator"), _num(r.get("value")), _num(r.get("value_max")), r.get("value_text")
    if op == "range":
        return f"{v} to {vx}{u}" + (f" ({vt})" if vt else "")
    if op == "one_of":
        return "one of: " + (vt or "").replace("|", ", ")
    if op == "present":
        return "must be provided" + (f": {vt}" if vt else "")
    word = {">=": "at least ", "<=": "at most "}.get(op, "")
    if v is None and vt and r.get("unit") and vt.rstrip().lower().endswith(r["unit"].lower()):
        u = ""  # the text already ends with its unit ("12.47GrdY/7.2 kV")
    return word + (f"{v}{u}" if v is not None else f"{vt or ''}{u}")


def fact_text(f: dict | None) -> str:
    """What the data sheet offers (formatting only)."""
    if not f:
        return "Not stated"
    u = f" {f['unit']}" if f.get("unit") else ""
    if f.get("value_text"):
        return f["value_text"]
    v, vx = _num(f.get("value")), _num(f.get("value_max"))
    if v is not None and vx is not None:
        return f"{v} to {vx}{u}"
    if v is not None:
        return f"{v}{u}"
    if vx is not None:
        return f"up to {vx}{u}"
    return f.get("parameter") or "—"


def _req_key(req_id: str) -> tuple:
    digits = "".join(ch for ch in req_id if ch.isdigit())
    return (int(digits) if digits else 10**9, req_id)


def finding_rows(c: dict) -> list[dict]:
    """Findings of one ComplianceReport as table rows, most important first (deviates, review, complies, missing)."""
    rows = []
    for f in c.get("findings") or []:
        r = f["requirement"]
        rows.append({
            "id": r["req_id"], "requirement": r["parameter"] + ("" if r.get("mandatory", True) else " (optional)"),
            "requires": req_text(r), "offers": fact_text(f.get("product_fact")),
            "verdict": f["verdict"], "verdict_label": VERDICT_LABEL.get(f["verdict"], f["verdict"]),
            "confidence": round(float(f["gate"]["confidence"]), 2), "finding": f,
        })
    rows.sort(key=lambda x: (VERDICT_ORDER.get(x["verdict"], 9), _req_key(x["id"])))
    return rows


def fmt_date(s: str | None) -> str:
    if not s:
        return "—"
    d = date.fromisoformat(s)
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def fmt_money(x: float | None, currency: str = "") -> str:
    if x is None:
        return "—"
    return f"{currency + ' ' if currency else ''}{x:,.0f}"


def title_block(view: dict) -> list[tuple[str, str]]:
    r = view["report"]
    comp = r.get("compliance") or []
    specs = sorted({Path(c["spec_doc"]).name for c in comp})
    products = [c.get("model_number") or c.get("vendor") or Path(c["submittal_doc"]).stem for c in comp]
    rows = [("Spec", ", ".join(specs) or "—"), ("Products", ", ".join(products) or "—")]
    if r.get("bids"):
        risk = (r.get("risks") or [{}])[0]
        rows += [("Bids", str(len(r["bids"]))),
                 ("PO date", fmt_date(risk.get("order_date"))),
                 ("Need-by", fmt_date(risk.get("need_by")))]
    else:
        rows += [("Bids", "None (compliance check only)")]
    return rows


# ---------------------------------------------------------------------------
# Bids, delivery and the Ripple Check (formatting only; every value comes from the reports)
# ---------------------------------------------------------------------------
RISK_LABEL = {"low": "Low risk", "medium": "Medium risk", "high": "High risk", "unknown": "Risk unknown"}


def sync_issues(report: dict, s2: dict | None) -> list[str]:
    """Leveled prices that differ between the package report and the S2 report file."""
    if not s2:
        return []
    pk = {b["vendor"]: b.get("leveled_price") for b in report.get("bids") or []}
    out = []
    for b in s2.get("bids") or []:
        if b["vendor"] in pk and pk[b["vendor"]] != b.get("leveled_price"):
            out.append(f"{b['vendor']}: package report {fmt_money(pk[b['vendor']])}, "
                       f"S2 report {fmt_money(b.get('leveled_price'))}")
    return out


def date_range(a: str | None, b: str | None) -> str:
    """'Apr 5 to Apr 19, 2027'; one date when both ends are the same."""
    if not a or not b or a == b:
        return fmt_date(a or b)
    da, db = fmt_date(a), fmt_date(b)
    return f"{da[:-6] if da[-4:] == db[-4:] else da} to {db}"


def day_range(lo, hi) -> str:
    """Days of slack before the need-by date, in words: '21 to 35 days spare', '49 to 91 days late'."""
    if lo is None and hi is None:
        return "—"
    if hi is None or lo is None or lo == hi:
        x = lo if lo is not None else hi
        return "on time" if x == 0 else (f"{-x} days late" if x < 0 else f"{x} days spare")
    if lo >= 0:
        return f"{lo} to {hi} days spare"
    if hi <= 0:
        return f"{-hi} to {-lo} days late"
    return f"{-lo} days late to {hi} days spare"


def clean_vendor(name: str | None) -> str:
    """Vendor name for display: the '(synthetic)' tag is already in the sample's banner."""
    return (name or "").replace(" (synthetic)", "")


def short_list(text: str, keep: int = 2) -> str:
    """'a; b; c; d' -> 'a; b; +2 more' so a table cell stays readable."""
    parts = [p.strip() for p in text.split(";") if p.strip()]
    if len(parts) <= keep:
        return "; ".join(parts)
    return "; ".join(parts[:keep]) + f"; +{len(parts) - keep} more"


def deviation_names(report: dict, vendor: str) -> str:
    """Names of a vendor's deviations, in the coordinator's or S2's own words."""
    for c in report.get("conflicts") or []:
        if c.get("vendor") == vendor and ": " in c.get("description", ""):
            return c["description"].split(": ", 1)[-1]
    for line in report.get("recommendation_reasons") or []:
        if line.startswith(f"Ripple Check: {vendor}:"):
            m = re.search(r"deviation\(s\) on \S+ \((.*?)\) ->", line)
            if m:
                return re.sub(r", spec p\.\d+", "", m.group(1))
    return ""


def winner(report: dict) -> str | None:
    """The vendor named first in the coordinator's recommendation (its words, not ours)."""
    rec = report.get("recommendation") or ""
    head = rec.split("Conditional:")[0]
    found = [(head.find(b["vendor"]), b["vendor"]) for b in report.get("bids") or [] if b["vendor"] in head]
    return min(found)[1] if found else None


def condition(report: dict) -> str:
    rec = report.get("recommendation") or ""
    return rec.split("Conditional:", 1)[1].strip() if "Conditional:" in rec else ""


def ripple_rows(report: dict) -> list[dict]:
    """One row per bid, cheapest after leveling first. Each step is a value from S2, S1 or S3."""
    risks = {r["vendor"]: r for r in report.get("risks") or []}
    conflicts = {c.get("vendor"): c for c in report.get("conflicts") or []}
    win = winner(report)
    cond = condition(report)
    rows = []
    for b in report.get("bids") or []:
        v, rk, cf = b["vendor"], risks.get(b["vendor"]), conflicts.get(b["vendor"])
        dev = b.get("deviations") or 0
        names = deviation_names(report, v)
        assum = (rk or {}).get("assumptions") or []
        level = (rk or {}).get("risk_level", "unknown")
        steps = [
            ("n", fmt_money(b.get("leveled_price"), b.get("currency", "")),
             "" if b.get("quoted_price") == b.get("leveled_price") else f"quoted {fmt_money(b.get('quoted_price'))}"),
            ("bad" if dev else "ok", f"{dev} deviation{'' if dev == 1 else 's'}",
             short_list(names) if names else ("see the Compliance tab" if dev else "none found")),
            ("warn" if assum else "ok",
             f"+{_num(assum[0]['value_min'])} to {_num(assum[0]['value_max'])} {assum[0]['unit']}" if assum else "No delay",
             "assumption" if assum else "nothing to resubmit"),
            ("n", date_range(rk.get("expected_delivery_earliest"), rk.get("expected_delivery_latest")) if rk else "—",
             f"need-by {fmt_date(rk.get('need_by'))}" if rk else ""),
            ({"high": "bad", "medium": "warn", "low": "ok"}.get(level, "n"),
             day_range(rk.get("slack_days_min"), rk.get("slack_days_max")) if rk else "—",
             RISK_LABEL.get(level, level)),
            ("win" if v == win else "n", "Award" if v == win else "Not awarded", "on condition" if v == win and cond else ""),
        ]
        rows.append({"vendor": v, "steps": steps, "is_winner": v == win, "leveled": b.get("leveled_price") or 0})
    rows.sort(key=lambda r: r["leveled"])
    return rows


# ---------------------------------------------------------------------------
# Review decisions: out/review_decisions.json (one record per package, product and requirement)
# ---------------------------------------------------------------------------
# Engineer review stamps -> the verdict they mean
OUTCOMES = {
    "No exceptions taken": "complies",
    "Approved as noted": "complies",
    "Revise and resubmit": "deviates",
    "Not reviewed": "needs_review",
}
DECISIONS_FILE = Path("out") / "review_decisions.json"


def decision_key(package_id: str, product: str, req_id: str) -> str:
    return f"{package_id}|{product}|{req_id}"


def load_decisions(root: Path) -> dict:
    p = root / DECISIONS_FILE
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {d["key"]: d for d in data.get("decisions", []) if "key" in d}


def save_decision(root: Path, record: dict) -> dict:
    """Add or replace one decision. The file keeps every decision; the audit log keeps every click."""
    decisions = load_decisions(root)
    decisions[record["key"]] = record
    p = root / DECISIONS_FILE
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"decisions": list(decisions.values())}, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)
    return record


# ---------------------------------------------------------------------------
# "Needs review", explained: lead with what is decided, then group what needs a person by reason
# ---------------------------------------------------------------------------
# (plain title, words looked for in the finding's gate reasons and explanation), most important first.
# The words come from the reasons S1 already writes; nothing is re-judged here.
REVIEW_REASONS = [
    ("Possible deviation — a person confirms", ("a person confirms", "catalog maximum", "contradict", "tolerance")),
    ("Documents disagree", ("code says", "ai said", "did not confirm", "standard in one place, optional",
                            "conflict", "disagree")),
    ("Option only — confirm it's ordered", ("offered as an option", "only an option", "optional")),
    ("Referenced section not supplied", ("referenced section", "per section")),
    ("Matched detail may be a different thing", ("may not be the same quantity", "different things counted",
                                                  "wrong fact matched")),
    ("Number not comparable by code", ("not checked by code", "could not be compared", "not printed in the matched",
                                       "no comparable")),
    ("Quote could not be checked", ("not found in", "citation not verified")),
    ("Model not stated in the submittal", ("model not stated",)),
    ("Detail not clearly stated in the submittal", ("judgement without matching", "not assessed", "judged by ai")),
]
OTHER_REASON = "Other — needs your decision"
_OPTION = REVIEW_REASONS[2]


def review_reason(f: dict) -> str:
    """Plain reason for a needs_review finding. The gate's own reasons decide first; the explanation is only
    used to tell an option-only item from a detail the submittal does not state."""
    reasons = " ".join(f["gate"].get("reasons") or []).lower()
    expl = (f.get("explanation") or "").lower()
    for title, words in REVIEW_REASONS[:-1]:
        if any(w in reasons for w in words):
            return title
    if any(w in expl for w in _OPTION[1]):
        return _OPTION[0]
    if any(w in reasons for w in REVIEW_REASONS[-1][1]):
        return REVIEW_REASONS[-1][0]
    return OTHER_REASON


def review_groups(c: dict) -> list[dict]:
    """needs_review findings of one ComplianceReport, grouped by plain reason, in the order of REVIEW_REASONS."""
    order = {t: i for i, (t, _) in enumerate(REVIEW_REASONS)}
    groups: dict[str, list] = {}
    for f in c.get("findings") or []:
        if f["verdict"] == "needs_review":
            groups.setdefault(review_reason(f), []).append(f)
    out = [{"title": t, "count": len(fs), "findings": sorted(fs, key=lambda f: _req_key(f["requirement"]["req_id"]))}
           for t, fs in groups.items()]
    out.sort(key=lambda g: (order.get(g["title"], 99), -g["count"]))
    return out


def summary_sentence(c: dict) -> str:
    pc = product_counts(c)
    k = pc["counts"]
    return (f"{pc['total']} requirements checked: {k['complies']} comply, {k['deviates']} deviate, "
            f"{k['needs_review']} need review, {k['missing']} not on the data sheet.")


def ripple_impact(report: dict, model: str | None) -> list[str]:
    """The coordinator's own Ripple Check lines that mention this product's model (its words, unchanged)."""
    if not model:
        return []
    return [r[len("Ripple Check: "):] if r.startswith("Ripple Check: ") else r
            for r in report.get("recommendation_reasons") or [] if r.startswith("Ripple Check") and model in r]


# ---------------------------------------------------------------------------
# Accuracy panel: held-out results only, filled in by Person B in samples/accuracy.json
# ---------------------------------------------------------------------------
ACCURACY_FILE = "accuracy.json"
ACCURACY_COLUMNS = [("round", "Round"), ("date", "Date"), ("rows", "Rows"), ("s1_accuracy", "S1 accuracy"),
                    ("deviations_caught", "Deviations caught"),
                    ("deviations_marked_complies", "Deviations marked complies"),
                    ("review_rate_vs_answer_sheet", "Review rate vs answer sheet"),
                    ("s2_checks_passed", "S2 checks passed"), ("result", "PASS / MISS")]
ACCURACY_METHOD = ("Accuracy is measured on real public specs, real submittals and real vendor bids SpecCheck never saw "
                   "while being built. Each test round is used once. Every answer has a quote and page checked against "
                   "the document.")


def load_accuracy(root: Path) -> list[dict]:
    """Held-out rounds exactly as Person B wrote them; [] means 'pending'. Values are shown as written."""
    p = root / SAMPLES_DIR / ACCURACY_FILE
    if not p.is_file():
        return []
    try:
        rounds = json.loads(p.read_text(encoding="utf-8")).get("heldout_rounds") or []
    except (OSError, json.JSONDecodeError, AttributeError):
        return []
    return [r for r in rounds if isinstance(r, dict)]


# ---------------------------------------------------------------------------
# Chart geometry for the HTML bars (positions only; values come from the reports)
# ---------------------------------------------------------------------------
def _month_start(d: date) -> date:
    return date(d.year, d.month, 1)


def _next_month(d: date) -> date:
    return date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def timeline(risks: list[dict]) -> dict:
    """Left/width in % for each vendor's delivery range, the PO and need-by lines, and month ticks."""
    days = [date.fromisoformat(x) for r in risks for x in (r.get("order_date"), r.get("need_by"),
            r.get("expected_delivery_earliest"), r.get("expected_delivery_latest")) if x]
    if not days:
        return {"rows": [], "ticks": [], "lines": []}
    t0, t1 = _month_start(min(days)), _next_month(_next_month(max(days)))
    span = (t1 - t0).days

    def pct(d: date) -> float:
        return 100 * (d - t0).days / span

    rows = []
    for r in risks:
        e, l = r.get("expected_delivery_earliest"), r.get("expected_delivery_latest") or r.get("expected_delivery_earliest")
        if not e:
            rows.append({"vendor": r["vendor"], "level": r.get("risk_level", "unknown"), "left": None})
            continue
        left, right = pct(date.fromisoformat(e)), pct(date.fromisoformat(l))
        rows.append({"vendor": r["vendor"], "level": r.get("risk_level", "unknown"), "left": left,
                     "width": max(right - left, 1.2), "range": date_range(e, l),
                     "slack": day_range(r.get("slack_days_min"), r.get("slack_days_max"))})
    months, m = [], t0
    while m < t1:
        months.append(m)
        m = _next_month(m)
    step = 1 if len(months) <= 9 else 2
    ticks = [{"left": pct(m), "label": m.strftime("%b %Y")} for m in months[::step]]
    first = risks[0]
    lines = [{"left": pct(date.fromisoformat(first[k])), "label": f"{lbl} {fmt_date(first[k])}", "kind": k}
             for k, lbl in (("order_date", "PO"), ("need_by", "Need-by")) if first.get(k)]
    return {"rows": rows, "ticks": ticks, "lines": lines}
