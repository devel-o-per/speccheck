"""Review queue: grouping and ranking of 'needs a person' items (no AI calls, no PDFs)."""
from speccheck.review_queue import review_queue, review_summary
from speccheck.schemas import ComplianceReport, Finding, GateResult, ProductFact, Requirement


def _f(rid, param, reasons, expl="e", value=None, fact=True, verdict="needs_review"):
    req = Requirement(req_id=rid, parameter=param, operator="==" if value is not None else "present", value=value,
                      unit="V" if value is not None else None, citation={"doc_id": "spec", "page": 3, "quote": f"{param} q"})
    pf = ProductFact(parameter=param, citation={"doc_id": "ds", "page": 1, "quote": "fact q"}) if fact else None
    return Finding(requirement=req, product_fact=pf, verdict=verdict, explanation=expl,
                   gate=GateResult(citations_verified=True, confidence=0.5, passed=False, reasons=reasons))


def _report(findings):
    return ComplianceReport(spec_doc="spec", submittal_doc="ds", vendor="V", model_number="M", findings=findings)


def test_possible_deviations_come_first_and_alarms_are_grouped():
    rep = _report([
        _f("R1", "low fuel level alarm", ["text requirement judged by AI"], fact=False),
        _f("R2", "high coolant temperature alarm", ["text requirement judged by AI"], fact=False),
        _f("R3", "low oil pressure alarm", ["text requirement judged by AI"], fact=False),
        _f("R4", "rated voltage", ["numeric check by code", "code says complies but AI said deviates"], value=480),
        _f("R5", "battery charger output current", ["number requirement not checked by code"], value=10),
        _f("R6", "enclosure finish", ["text requirement judged by AI"]),
        _f("R7", "rated frequency", ["numeric check by code"], verdict="complies"),       # not a review item
    ])
    q = review_queue(rep)
    assert [g["group"] for g in q] == ["Possible deviation", "Number to confirm", "Feature to confirm",
                                       "Not on data sheet"]
    alarms = q[-1]   # 'not on data sheet' is ONE group: one compliance letter from the supplier clears it
    assert alarms["count"] == 3 and alarms["quantity"] == "not on data sheet" and "3 items" in alarms["title"]
    assert all(i["spec"].startswith("p.3:") for i in alarms["items"])          # every item keeps its citation
    s = review_summary(rep, top=2)
    assert s["items_to_review"] == 6 and s["groups"] == 4 and len(s["top"]) == 2
    assert s["top"][0]["priority"] == "Possible deviation"


def test_required_feature_only_optional_is_its_own_group():
    """B (P16 msg, item 13): 33 of 35 'Possible deviation' items were option-only; they get their own group."""
    rep = _report([_f("R1", "permanent magnet generator", ["text requirement judged by AI"],
                      expl="The PMG is only offered as an option."),
                   _f("R2", "coolant heater", ["met only by an optional feature"], expl="Only offered as an option."),
                   _f("R3", "rated voltage", ["code says complies but AI said deviates"], value=480)])
    q = review_queue(rep)
    assert q[0]["rank"] == 1 and q[0]["items"][0]["req_id"] == "R3"
    assert q[1]["group"] == "Option only: confirm it is ordered" and q[1]["count"] == 2


def test_review_count_breakdown_adds_up():
    """B: review_queue_count (122) was more than the needs_review findings (117): the rest are conflicts, S2 gaps
    and high-risk deliveries. The breakdown must add up to the package count."""
    import json
    from pathlib import Path
    import pytest
    from speccheck.review_queue import review_count_breakdown
    from speccheck.schemas import PackageReport
    # a report saved by a local run in out/, else the committed sample (a fresh clone has no out/ reports)
    paths = sorted(Path("out").glob("package_*.json")) + sorted(Path("samples").glob("*/package_*.json"))
    if not paths:
        pytest.skip("no saved package report in out/ or samples/")
    pkg = PackageReport.model_validate(json.loads(paths[0].read_text(encoding="utf-8")))
    b = review_count_breakdown(pkg)
    assert b["total"] == pkg.review_queue_count, b
