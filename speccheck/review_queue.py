"""Review queue: S1's "needs a person" items, grouped and ranked so the important ones come first.

Owner: Person A. Uses only the frozen schema (ComplianceReport / PackageReport); changes no verdict.

Ranking (1 = look first):
  1  Possible deviation  - the AI and the code disagree, a different quantity was printed, a catalog maximum only,
                           an impedance tolerance, a spec contradiction, a substitution, conflicting values.
                           These are the items that could change the award (S2) and the delivery date (S3).
  2  Option only         - the required feature is only offered as an option: confirm it is on the order.
  3  Number to confirm   - a numeric requirement that code could not settle from the data sheet.
  4  Feature to confirm  - a text requirement with some evidence on the data sheet.
  5  Not on data sheet   - nothing on the data sheet is about it (ask the supplier for a letter or a sheet).

Grouping: ranks 1, 3 and 4 group by the quantity word ("voltage", "enclosure"). Ranks 2 and 5 are ONE group each,
because one answer from the supplier (the order's option list, a compliance letter) clears all of them.

  review_queue(report, verdicts=("needs_review",))      -> list[dict]  (groups, most important first)
  review_summary(report, top=10)                         -> dict        (totals + the top groups)
  package_review_summary(package_report, top=10)         -> dict        (one summary per vendor)
  review_count_breakdown(package_report)                 -> dict        (what review_queue_count adds up)
"""
from __future__ import annotations

import re
from typing import Iterable

from speccheck.s1_compliance import _head
from speccheck.schemas import ComplianceReport, Finding, PackageReport

LABELS = {1: "Possible deviation", 2: "Option only: confirm it is ordered", 3: "Number to confirm",
          4: "Feature to confirm", 5: "Not on data sheet"}

_POSSIBLE_DEVIATION = re.compile(
    r"ai said deviates|code says deviates|different things|different quantit|catalog maximum|tolerance|contradict|"
    r"text-read deviation|deviation|substitution|not consistent|another value", re.I)
_OPTION_ONLY = re.compile(r"offered as an? option|only an option|optional|met only by an optional|"
                          r"only as options", re.I)


def _rank(f: Finding) -> int:
    text = " ".join(f.gate.reasons) + " " + f.explanation
    if _POSSIBLE_DEVIATION.search(text.replace("Proposed: deviates", "")) or "Proposed: deviates" in text:
        return 1
    if _OPTION_ONLY.search(text):
        return 2
    if f.product_fact is None:
        return 5
    if f.requirement.value is not None:
        return 3
    return 4


def _cite(c, n=110) -> str:
    q = re.sub(r"\s+", " ", c.quote or "").strip()
    return f"p.{c.page}: {q[:n]}{'…' if len(q) > n else ''}"


def review_queue(report: ComplianceReport, verdicts: Iterable[str] = ("needs_review",)) -> list[dict]:
    """Groups of findings a person must look at, most important first. Every item keeps its citations."""
    groups: dict[tuple[int, str], dict] = {}
    for f in report.findings:
        if f.verdict not in verdicts:
            continue
        rank = _rank(f)
        word = LABELS[rank].split(":")[0].lower() if rank in (2, 5) else \
            (_head(f.requirement.parameter) or f.requirement.parameter.lower())
        g = groups.setdefault((rank, word), {"rank": rank, "group": LABELS[rank], "quantity": word, "items": []})
        g["items"].append({
            "req_id": f.requirement.req_id,
            "parameter": f.requirement.parameter,
            "verdict": f.verdict,
            "spec": _cite(f.requirement.citation),
            "product": _cite(f.product_fact.citation) if f.product_fact else None,
            "why": f.explanation[:220],
            "confidence": round(f.gate.confidence, 2),
        })
    out = list(groups.values())
    for g in out:
        g["count"] = len(g["items"])
        g["title"] = (f"{g['items'][0]['parameter']}" if g["count"] == 1
                      else f"{g['count']} items about '{g['quantity']}'")
    # rank first; inside a rank, bigger groups first (one answer from the supplier clears more items)
    out.sort(key=lambda g: (g["rank"], -g["count"], g["quantity"]))
    return out


def review_summary(report: ComplianceReport, top: int = 10) -> dict:
    q = review_queue(report)
    by_rank = {LABELS[r]: sum(g["count"] for g in q if g["rank"] == r) for r in LABELS}
    return {
        "vendor": report.vendor, "model_number": report.model_number,
        "items_to_review": sum(g["count"] for g in q), "groups": len(q), "by_priority": by_rank,
        "top": [{"priority": g["group"], "title": g["title"], "count": g["count"],
                 "example": g["items"][0]} for g in q[:top]],
    }


def package_review_summary(pkg: PackageReport, top: int = 10) -> list[dict]:
    """One short summary per vendor, for the MCP review_package summary view and the UI."""
    return [review_summary(r, top) for r in pkg.compliance]


def review_count_breakdown(pkg: PackageReport) -> dict:
    """What PackageReport.review_queue_count adds up (B's question: 122 items but only 117 needs_review findings).
    The count is everything a person must act on before the award, not only S1 findings."""
    out = {
        "s1_needs_review": sum(r.counts.get("needs_review", 0) for r in pkg.compliance),
        "conflicts": len(pkg.conflicts),
        "s2_unpriced_gaps": sum(len(b.unpriced_gaps) for b in pkg.bids),
        "s3_high_or_unknown_risk": sum(1 for r in pkg.risks if r.risk_level in ("high", "unknown")),
    }
    out["total"] = sum(out.values())
    return out
