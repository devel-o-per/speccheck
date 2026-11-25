"""S1 verdict logic + Evidence Gate on the real VRE spec and Cummins C60D6C data sheet.
The AI matcher is replaced by fixed answers, so these tests check OUR code's decisions."""
from pathlib import Path

import pytest

from speccheck.pdf_reader import read_pdf
from speccheck.s1_compliance import _decide, _Match
from speccheck.schemas import ProductFact, Requirement

SPEC = Path("data/specs/spec_generator_us_vre.pdf")
SUB = Path("data/submittals/ds_generator_cummins_c60d6c_60hz.pdf")
pytestmark = pytest.mark.skipif(not (SPEC.exists() and SUB.exists()), reason="test PDFs missing")

LINE = "5. 60kW, 208/120V, 3-phase, 4-wire, 60Hz."


@pytest.fixture(scope="module")
def pages():
    return read_pdf(SPEC), read_pdf(SUB)


def req(param, op, value=None, unit=None, text=None, quote=LINE, page=4):
    return Requirement(req_id="R1", parameter=param, operator=op, value=value, unit=unit, value_text=text,
                       citation={"doc_id": SPEC.name, "page": page, "quote": quote})


def fact(param, quote, page, value=None, unit=None, text=None):
    return ProductFact(parameter=param, value=value, unit=unit, value_text=text,
                       citation={"doc_id": SUB.name, "page": page, "quote": quote})


STANDBY = fact("standby rating 60 hz", "C60D6C 60 75 54 68", 1, value=60, unit="kW")
PRIME = fact("prime rating 60 hz", "C60D6C 60 75 54 68", 1, value=54, unit="kW")


def m(**kw):
    base = dict(req_id="R1", judgement="complies", reason="r")
    base.update(kw)
    return _Match(**base)


def test_numeric_complies_by_code(pages):
    f = _decide(req("rated power", "==", 60, "kW"), m(fact_ids=[0], product_value=60, product_unit="kW"),
                [STANDBY], *pages)
    assert f.verdict == "complies" and f.gate.passed and f.gate.confidence >= 0.9


def test_numeric_deviates_by_code(pages):
    f = _decide(req("rated power", ">=", 60, "kW"), m(judgement="deviates", product_value=54, product_unit="kW"),
                [PRIME], *pages)
    assert f.verdict == "deviates" and f.gate.passed


def test_value_not_printed_goes_to_review(pages):
    f = _decide(req("rated power", "==", 60, "kW"), m(product_value=65, product_unit="kW"), [STANDBY], *pages)
    assert f.verdict == "needs_review"


def test_code_and_ai_disagree_goes_to_review(pages):
    f = _decide(req("rated power", "==", 60, "kW"), m(judgement="deviates", product_value=60, product_unit="kW"),
                [STANDBY], *pages)
    assert f.verdict == "needs_review" and "Proposed: complies" in f.explanation


def test_voltage_options_checked_by_code(pages):
    volts = fact("available voltages", "• 120/240 • 120/208 • 120/240 • 277/480 • 347/600 • 127/220", 2,
                 text="120/240 | 120/208 | 277/480 | 347/600 | 127/220", unit="V")
    f = _decide(req("rated voltage", "==", text="208/120", unit="V"), m(), [volts], *pages)
    assert f.verdict == "complies" and "voltage options checked by code" in f.gate.reasons


def test_optional_feature_goes_to_review(pages):
    ul = fact("optional ul listing", "The generator set is available Listed to UL 2200", 5, text="UL 2200")
    f = _decide(req("standards compliance", "present", text="UL 2200", quote="4. Standards: UL 2200.", page=4),
                m(reason="Listed to UL 2200 only offered as an option."), [ul], *pages)
    assert f.verdict == "needs_review" and "option" in f.explanation


def test_missing_when_no_fact(pages):
    f = _decide(req("fuel tank capacity", "==", 100, "gallon"), m(judgement="missing", reason="Not stated."), [], *pages)
    assert f.verdict == "missing" and f.gate.passed


def test_unverifiable_spec_quote_blocked(pages):
    f = _decide(req("rated power", "==", 60, "kW", quote="Generator shall be rated 75 kW prime"),
                m(product_value=60, product_unit="kW"), [STANDBY], *pages)
    assert f.verdict == "needs_review" and not f.gate.citations_verified


# --- Day 3 fixes ---------------------------------------------------------------
from speccheck.s1_compliance import _decide_model_list, _model_fact  # noqa: E402

LIST = "Bobcat PG70|Generac MDG75DF4|Cummins C60D6C|Atlas Copco QAS-70|Multiquip DCA85US"


def model_req():
    return Requirement(req_id="R9", parameter="acceptable manufacturers", operator="one_of", value_text=LIST,
                       citation={"doc_id": SPEC.name, "page": 3, "quote": "c. Cummins C60D6C"})


def test_acceptable_model_complies(pages):
    spec_pages, sub_pages = pages
    mf = _model_fact("C60D6C", sub_pages)
    assert mf is not None and mf.citation.page == 1
    f = _decide_model_list(model_req(), mf, spec_pages, sub_pages)
    assert f.verdict == "complies" and f.gate.passed


def test_model_not_on_list_deviates(pages):
    spec_pages, sub_pages = pages
    mf = _model_fact("C80D6C", sub_pages)          # printed in the series table, but not on the list
    f = _decide_model_list(model_req(), mf, spec_pages, sub_pages)
    assert f.verdict == "deviates"


def test_model_not_printed_goes_to_review(pages):
    spec_pages, sub_pages = pages
    assert _model_fact("XYZ999", sub_pages) is None
    f = _decide_model_list(model_req(), None, spec_pages, sub_pages)
    assert f.verdict == "needs_review"


def test_opinion_without_evidence_goes_to_review(pages):
    f = _decide(req("number of phases", "==", 3), m(judgement="complies", reason="3-phase per voltages"), [], *pages)
    assert f.verdict == "needs_review"