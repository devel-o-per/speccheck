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


# --- Day 4 fixes (from Person B's scoring run on P01) ------------------------------
from speccheck.s1_compliance import _standard_ids  # noqa: E402
from speccheck.units import upper_limit_covers  # noqa: E402


def test_hz_requirement_not_answered_by_kw_number(pages):
    """R14: '60 Hz' must not be 'proven' by the 60 kW standby rating."""
    f = _decide(req("rated frequency", "==", 60, "Hz"), m(fact_ids=[0], product_value=60, product_unit="Hz"),
                [STANDBY], *pages)
    assert f.verdict == "needs_review" and any("printed in kW" in r for r in f.gate.reasons)


def test_citation_shows_the_fact_that_holds_the_number(pages):
    """R16: the shown citation must be '± 0.50%', not 'Isochronous'."""
    iso = fact("frequency regulation", "Frequency regulation Isochronous", 2, text="Isochronous")
    rnd = fact("random frequency variation", "Random frequency variation ± 0.50%", 2, value=0.5, unit="%")
    r = req("speed regulation", "<=", 1, "%", page=5,
            quote="speed control within 1% of rated speed, complete with panel-mounted electronic assembly with")
    f = _decide(r, m(fact_ids=[0, 1], product_value=0.5, product_unit="%"), [iso, rnd], *pages)
    assert f.verdict == "complies" and f.product_fact.parameter == "random frequency variation"


def ambient_req():
    return Requirement(req_id="R8", parameter="ambient air temperature", operator="range", value=0, value_max=100,
                       unit="degrees F", citation={"doc_id": SPEC.name, "page": 3, "quote": "3. Maximum: 100 degrees F."})


AMB_QUOTE = "fully integrated power generation systems provides reliable running at up to 50 °C (122 °F)"


def test_ambient_upper_limit_covered_lower_unknown(pages):
    """R8: 'runs up to 50 °C' covers the 100 °F maximum; the 0 °F minimum is not stated -> review, not deviates."""
    amb = fact("maximum ambient temperature", AMB_QUOTE, 1, value=50, unit="°C")
    f = _decide(ambient_req(), m(fact_ids=[0], product_value=50, product_unit="°C"), [amb], *pages)
    assert f.verdict == "needs_review" and "lower limit not stated" in " ".join(f.gate.reasons)


def test_ambient_limit_below_site_max_deviates():
    assert upper_limit_covers(100, "degrees F", 30, "°C") is False      # 30 °C = 86 °F < 100 °F
    assert upper_limit_covers(100, "degrees F", 50, "°C") is True
    assert upper_limit_covers(1000, "m", 3000, "ft") is False           # 3000 ft = 914 m
    assert upper_limit_covers(100, "degrees F", 50, "kW") is None       # never compare different things


def test_standard_ids_normalised():
    assert _standard_ids("40 CFR Part 60, Subpart IIII") == {"40 CFR 60", "Subpart IIII"}
    assert _standard_ids("EPA SI Stationary Emission Regulation 40 CFR, Part 60") == {"40 CFR 60"}
    assert _standard_ids("Listed to UL2200") == _standard_ids("UL 2200") == {"UL 2200"}


def test_wrong_emissions_subpart_goes_to_review(pages):
    """Trap P01-05: spec needs Subpart IIII (diesel); sheet only prints 40 CFR Part 60 (its SI = spark ignition)."""
    r = req("emissions compliance", "present", text="40 CFR Part 60, Subpart IIII",
            quote="(NSPS), 40 CFR Part 60, Subpart IIII.", page=4)
    epa = fact("emissions compliance", "Emission Regulation 40 CFR, Part 60.", 5,
               text="U.S. EPA SI Stationary Emission Regulation 40 CFR, Part 60")
    f = _decide(r, m(fact_ids=[0], reason="Complies with 40 CFR Part 60."), [epa], *pages)
    assert f.verdict == "needs_review" and "Subpart IIII" in f.explanation