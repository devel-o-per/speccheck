"""check_submittal end to end with a fake LLM: canned answers, no API calls, nothing written to any cache.
Documents: the synthetic Riverside spec (Section 26 32 13 excerpt) and Vendor C's synthetic submittal."""
import re
from pathlib import Path

import pytest

from speccheck import llm as L
from speccheck.s1_compliance import SECOND_LOOK, _MatchPlan, check_submittal
from speccheck.schemas import SpecExtraction, SubmittalExtraction


@pytest.fixture(autouse=True)
def _fact_list_judge(monkeypatch):
    """These tests check the default fact-list judge; the page judge (S1_JUDGE=pages) has its own tests."""
    monkeypatch.delenv("S1_JUDGE", raising=False)

SPEC = Path("data/specs/spec_synthetic_generator_riverside_263213.pdf")
SUB = Path("data/submittals/ds_generator_synthetic_riverside_vendorc.pdf")
pytestmark = pytest.mark.skipif(not (SPEC.exists() and SUB.exists()), reason="Riverside documents missing")


def _req(param, op, quote, value=None, unit=None, text=None):
    return {"req_id": "", "parameter": param, "operator": op, "value": value, "unit": unit, "value_text": text,
            "citation": {"doc_id": SPEC.name, "page": 1, "quote": quote}}


def _fact(param, quote, value=None, unit=None, page=2):
    return {"parameter": param, "value": value, "unit": unit, "value_text": quote,
            "citation": {"doc_id": SUB.name, "page": page, "quote": quote}}


SPEC_ANSWER = SpecExtraction.model_validate({"equipment_type": "generator", "spec_style": "US", "requirements": [
    _req("emissions certification", "present", "The engine shall be EPA Tier 3 certified for stationary emergency use.",
         text="EPA Tier 3"),
    _req("main line circuit breaker current", "==", "The main line circuit breaker shall be 400 A, 100% rated.", 400, "A"),
    _req("remote annunciator", "present", "A remote annunciator meeting NFPA 110 Level 1 shall be provided.",
         text="remote annunciator meeting NFPA 110 Level 1"),
    _req("warranty", "present", "Warranty shall be 5 years or 2,500 hours, parts, labor and travel, starting at Owner "
         "acceptance.", text="5 years or 2,500 hours, parts, labor and travel, starting at Owner acceptance"),
    _req("sub-base fuel tank runtime at full load", ">=", "The UL 142 double-wall sub-base fuel tank shall hold at least "
         "24 hours of operation at full load.", 24, "hours")]})
SUB_ANSWER = SubmittalExtraction.model_validate({"manufacturer": None, "model_number": "Z-200C",
                                                 "equipment_type": "generator", "facts": [
    _fact("emission certification", "Z-T2 EPA Tier 2 certified, stationary emergency"),
    _fact("main line circuit breaker", "Z-CB400 Main line circuit breaker 400 A, 100% rated", 400, "A"),
    _fact("standard warranty", "Z-WSTD Standard warranty 2 years / 1,500 hours"),
    _fact("sub-base tank", "Z-T48 UL 142 double-wall sub-base tank, 48-hour capacity at full load", 48, "hours")]})
# parameter -> (fact index or None, judgement, product value, product unit)
MATCHES = {"emissions certification": (0, "unclear", None, None),
           "main line circuit breaker current": (1, "complies", 400, "A"),
           "remote annunciator": (None, "missing", None, None),
           "warranty": (2, "deviates", None, None),
           "sub-base fuel tank runtime at full load": (3, "complies", 48, "hours")}


class FakeLLM:
    """Answers by schema and prompt; counts the questions; never touches a cache or the network."""

    def __init__(self):
        self.asked = []

    def extract(self, prompt, schema):
        self.asked.append(schema.__name__)
        if schema is SpecExtraction:
            return SpecExtraction(equipment_type="generator", spec_style="US", requirements=[]) \
                if "SECOND LOOK:" in prompt else SPEC_ANSWER.model_copy(deep=True)
        if schema is SubmittalExtraction:
            return SUB_ANSWER.model_copy(deep=True)
        if schema is _MatchPlan:
            if SECOND_LOOK.splitlines()[0] in prompt:
                return _MatchPlan(matches=[])
            out = []
            for rid, param in re.findall(r"^(R\d+) \| ([^|]+?) \|", prompt, re.M):
                if param in MATCHES:
                    i, j, v, u = MATCHES[param]
                    out.append({"req_id": rid, "fact_ids": [] if i is None else [i], "product_value": v,
                                "product_unit": u, "reason": "canned answer", "judgement": j})
            return _MatchPlan.model_validate({"matches": out})
        raise AssertionError(f"unexpected question: {schema.__name__}")


def test_check_submittal_end_to_end_with_a_fake_llm(monkeypatch):
    def no_real_llm(*a, **k):
        raise AssertionError("a real LLM call or cache write happened")
    monkeypatch.setattr(L.LLM, "_call", no_real_llm)
    monkeypatch.setattr(L.LLM, "_cache_put", no_real_llm)
    monkeypatch.setattr(L.LLM, "extract", no_real_llm)
    fake = FakeLLM()
    rep = check_submittal(SPEC, SUB, "Z-200C", fake)
    by = {f.requirement.parameter: f for f in rep.findings}

    assert by["emissions certification"].verdict == "deviates"             # Tier 2 < Tier 3
    assert by["main line circuit breaker current"].verdict == "complies"     # 400 A
    assert by["circuit breaker percent rating"].verdict == "complies"        # added by code; '400 A, 100% rated'
    assert by["remote annunciator"].verdict == "deviates"                    # 'NO REMOTE ANNUNCIATOR'
    assert "NO REMOTE ANNUNCIATOR" in by["remote annunciator"].product_fact.citation.quote
    assert by["warranty"].verdict == "deviates"                              # 2 years < 5 years
    assert by["sub-base fuel tank runtime at full load"].verdict == "complies"   # 48 h >= 24 h
    start = by["warranty start date"]                                         # added by code; no start stated
    assert start.verdict == "needs_review" and "Added by code" in start.explanation
    for f in rep.findings:   # every decided finding keeps verified citations
        if f.verdict in ("complies", "deviates"):
            assert f.gate.citations_verified and f.requirement.citation.quote, f
    assert set(fake.asked) <= {"SpecExtraction", "SubmittalExtraction", "_MatchPlan"}


def test_a_page_not_read_blocks_missing_and_is_counted(monkeypatch):
    """A submittal page nobody could read may hold the item: 'missing' is never concluded, the page is named."""
    from speccheck import s1_compliance
    def no_real_llm(*a, **k):
        raise AssertionError("a real LLM call or cache write happened")
    monkeypatch.setattr(L.LLM, "_call", no_real_llm)
    monkeypatch.setattr(L.LLM, "_cache_put", no_real_llm)
    wind = SpecExtraction.model_validate({"equipment_type": "generator", "spec_style": "US", "requirements": [
        _req("enclosure wind load rating", ">=", "The enclosure shall be rated for wind loads of at least 150 mph.",
             150, "mph")]}).requirements[0]
    monkeypatch.setattr(SPEC_ANSWER, "requirements", SPEC_ANSWER.requirements + [wind])
    monkeypatch.setitem(MATCHES, "enclosure wind load rating", (None, "missing", None, None))
    plain = check_submittal(SPEC, SUB, "Z-200C", FakeLLM())
    assert "pages_not_read" not in plain.counts and plain.counts.get("missing", 0) >= 1

    real = s1_compliance.read_pdf

    def with_unread_page(path, **kw):
        pages = real(path, **kw)
        if Path(path).name == SUB.name:
            pages[-1].unread = True
        return pages
    monkeypatch.setattr(s1_compliance, "read_pdf", with_unread_page)
    rep = check_submittal(SPEC, SUB, "Z-200C", FakeLLM())
    assert rep.counts["pages_not_read"] == 1 and "missing" not in rep.counts
    held = [f for f in rep.findings if "submittal pages not read: missing not concluded" in f.gate.reasons]
    assert held and all(f.verdict == "needs_review" and "were not read" in f.explanation for f in held)
