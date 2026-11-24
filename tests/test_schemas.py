"""Day 1 sanity tests: the shared forms accept good data and reject bad data."""
import pytest
from pydantic import ValidationError

from speccheck.schemas import (
    BidExtraction, Citation, Finding, GateResult, PackageReport, Requirement, SpecExtraction,
)

CIT = {"doc_id": "spec_switchgear_us.pdf", "page": 3, "quote": "rated 480Y/277 V, 3-phase, 4-wire, 60 Hz"}


def test_requirement_roundtrip():
    r = Requirement(req_id="R1", parameter="rated voltage", operator="==", value=480, unit="V", citation=CIT)
    assert r.citation.verified is False  # only our checker may set this
    again = Requirement.model_validate_json(r.model_dump_json())
    assert again == r


def test_bad_operator_rejected():
    with pytest.raises(ValidationError):
        Requirement(req_id="R1", parameter="x", operator="about", citation=CIT)


def test_spec_extraction_from_llm_style_json():
    raw = {
        "equipment_type": "switchgear",
        "spec_style": "US",
        "requirements": [
            {"req_id": "R1", "parameter": "short-circuit rating", "operator": ">=", "value": 65, "unit": "kA", "citation": CIT},
            {"req_id": "R2", "parameter": "listing", "operator": "present", "value_text": "UL 891", "citation": CIT},
        ],
    }
    s = SpecExtraction.model_validate(raw)
    assert len(s.requirements) == 2


def test_confidence_bounds():
    with pytest.raises(ValidationError):
        GateResult(citations_verified=True, confidence=1.5, passed=True)


def test_finding_and_package():
    req = Requirement(req_id="R1", parameter="frequency", operator="==", value=50, unit="Hz", citation=CIT)
    f = Finding(requirement=req, verdict="needs_review", explanation="quote not verified",
                gate=GateResult(citations_verified=False, confidence=0.4, passed=False, reasons=["quote not on page"]))
    p = PackageReport(package_name="Switchgear - Project Alpha", review_queue_count=1)
    assert f.verdict == "needs_review" and p.review_queue_count == 1


def test_bid_extraction_defaults():
    b = BidExtraction(vendor="Vendor A (synthetic)", currency="INR")
    assert b.exclusions == [] and b.claims_full_compliance is False
