"""Review queue: S1's "needs a person" items, grouped and ranked so the important ones come first.

Owner: Person A. Uses only the frozen schema (ComplianceReport / PackageReport); changes no verdict.

Ranking (1 = look first):
  1  Possible deviation  - the AI and the code disagree, a different quantity was printed, the required variant is
                           only an option, a catalog maximum only, an impedance tolerance, a spec contradiction.
                           These are the items that could change the award (S2) and the delivery date (S3).
  2  Number to confirm   - a numeric requirement that code could not settle from the data sheet.
  3  Feature to confirm  - a text requirement with some evidence on the data sheet.
  4  Not on data sheet   - nothing on the data sheet is about it (ask the supplier for a letter or a sheet).

Grouping: items with the same rank and the same quantity word ("alarm", "voltage", "enclosure") become one group,
so "12 alarms not on the data sheet" is one line for the procurement manager instead of 12.

  review_queue(report, verdicts=("needs_review",))      -> list[dict]  (groups, most important first)
  review_summary(report, top=10)                         -> dict        (totals + the top groups)
  package_review_summary(package_report, top=10)         -> dict        (one summary per vendor)
"""
from __future__ import annotations

import re
from typing import Iterable

from speccheck.s1_compliance import _head
from speccheck.schemas import ComplianceReport, Finding, PackageReport

LABELS = {1: "Possible deviation", 2: "Number to confirm", 3: "Feature to confirm", 4: "Not on data sheet"}

_POSSIBLE_DEVIATION = re.compile(
    r"ai said deviates|code says deviates|different things|different quantit|offered as an? option|only an option|"
    r"optional|catalog maximum|tolerance|contradict|text-read deviation|deviation", re.I)


def _rank(f: Finding) -> int:
    text = " ".join(f.gate.reasons) + " " + f.explanation
    if _POSSIBLE_DEVIATION.search(text):
        return 1
    if f.product_fact is None:
        return 4
    if f.requirement.value is not None:
        return 2
    return 3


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
        word = _head(f.requirement.parameter) or f.requirement.parameter.lower()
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