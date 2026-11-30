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


def fact(param, quote, page, value=None, unit=None, text=None, value_max=None):
    return ProductFact(parameter=param, value=value, value_max=value_max, unit=unit, value_text=text,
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
    """R14: '60 Hz' must not be 'proven' by a 60 kW number when no Hz is printed anywhere in the fact."""
    kw = fact("standby rating", "C60D6C 60 75 54 68", 1, value=60, unit="kW")
    f = _decide(req("rated frequency", "==", 60, "Hz"), m(fact_ids=[0], product_value=60, product_unit="Hz"),
                [kw], *pages)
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


# --- Day 4, part 2: Haiku run findings -----------------------------------------------
from speccheck.s1_compliance import _is_contractor_item, _same_item  # noqa: E402


def test_ai_cannot_pass_a_number_requirement_alone(pages):
    """C60D6R R36: 'complies' from the AI with no number checked by code must not pass."""
    txt = fact("number of cranking cycles", "C60D6C 60 75 54 68", 1, text="one")
    f = _decide(req("cranking termination means", ">=", 2), m(fact_ids=[0]), [txt], *pages)
    assert f.verdict == "needs_review" and any("not checked by code" in r for r in f.gate.reasons)


def test_code_reads_number_from_fact_when_ai_gave_none(pages):
    """R23: AI gave no number; code reads ± 0.50% from the matched fact and decides."""
    rnd = fact("random frequency variation", "Random frequency variation ± 0.50%", 2, text="± 0.50%")
    r = req("governor speed control accuracy", "<=", 1, "% of rated speed", page=5,
            quote="speed control within 1% of rated speed, complete with panel-mounted electronic assembly with")
    f = _decide(r, m(fact_ids=[0], judgement="deviates"), [rnd], *pages)
    assert any(r.startswith("product number read by code") for r in f.gate.reasons)
    assert f.verdict == "needs_review"          # code says complies, AI said deviates -> human looks
    f2 = _decide(r, m(fact_ids=[0]), [rnd], *pages)
    assert f2.verdict == "complies" and f2.gate.passed


def test_code_reads_the_right_unit_from_text(pages):
    """Temperature rise: from '60 Hz ... 120 ºC' code must take 120 ºC, never 60."""
    tr = fact("standard temperature rise", "Standard temperature rise 120 ºC (248 °F) standby", 2,
              text="Standby 60 Hz 120 ºC")
    r = req("temperature rise", "<=", 130, "degrees C", quote=LINE)
    f = _decide(r, m(fact_ids=[0]), [tr], *pages)
    assert f.verdict == "complies" and f.gate.passed


def R(param, op, value=None, unit=None, text=None, page=4):
    return Requirement(req_id="R", parameter=param, operator=op, value=value, unit=unit, value_text=text,
                       citation={"doc_id": "x", "page": page, "quote": "q"})


def test_duplicates_merged():
    assert _same_item(R("generator rating", "==", 60, "kW"), R("rated power", "==", 60, "kW"))
    assert _same_item(R("listing", "present", text="UL 2200, Standard for Stationary Engine Generator Assemblies"),
                      R("standard compliance", "one_of", text="UL 2200"))
    assert _same_item(R("day tank leak detection", "present", text="Leak detection alarm with remote contacts"),
                      R("day tank leak detection", "present", text="day tank leak alarm"))


def test_different_requirements_not_merged():
    assert not _same_item(R("cycle crank automatic crank period", "==", 15, "seconds"),
                          R("cycle crank rest period", "==", 15, "seconds"))
    assert not _same_item(R("voltage regulator type", "present", text="SCR type"),
                          R("voltage regulator type", "present", text="volts per hertz type"))
    assert not _same_item(R("rated power", "==", 60, "kW"), R("rated frequency", "==", 60, "Hz"))
    assert not _same_item(R("listing", "present", text="UL 2200"), R("listing", "present", text="UL 891"))


def test_contractor_items_filtered():
    for p in ("spare parts supply period", "sound measuring instrument standard", "operator training"):
        assert _is_contractor_item(R(p, "present")), p
    # Mon Nov 30: real submittals state tests ('Loadbank Testing Hours - 2', P19-09) and load banks are products
    # (P16-34 'Simplex MARS 900'): kept
    for p in ("rated power", "impulse test voltage", "power frequency withstand test voltage", "load bank test duration",
              "load bank make and model", "minimum efficiency", "warranty period", "battery charger output current"):
        assert not _is_contractor_item(R(p, "present")), p



# --- Day 4, part 3: re-run findings ------------------------------------------------------
Q1 = "Battery capacity 850 amps per battery at ambient temperature of 0 °C (32 °F)"  # a real line, page 2


def test_text_number_needs_ai_agreement(pages):
    """C60D6R R19: code read '6%' (the 50 Hz droop) while the AI said unclear -> review, not a false deviation."""
    gov = fact("governor", Q1, 2, text="6% Droop for 50 Hz and Isochronous for 60 Hz")
    r = req("governor speed control accuracy", "<=", 1, "%", page=5,
            quote="speed control within 1% of rated speed, complete with panel-mounted electronic assembly with")
    f = _decide(r, m(fact_ids=[0], judgement="unclear"), [gov], *pages)
    assert f.verdict == "needs_review"


def test_option_list_takes_the_matching_value(pages):
    """C60D6R R17: '50 Hz or 60 Hz' meets '== 60 Hz' (code picks the 60, not the first number)."""
    hz = fact("frequency", Q1, 2, text="50 Hz or 60 Hz")
    f = _decide(req("frequency", "==", 60, "Hz"), m(fact_ids=[0]), [hz], *pages)
    assert f.verdict == "complies" and f.gate.passed


def test_text_range_read_as_one_range(pages):
    """'-40°C to +70°C' is one range: it covers a 0-100 °F site (with AI agreement)."""
    amb = fact("ambient operation", Q1, 2, text="ambient temperatures from -40°C to +70°C")
    f = _decide(ambient_req(), m(fact_ids=[0]), [amb], *pages)
    assert f.verdict == "complies" and f.gate.passed


def test_count_word_read_from_text(pages):
    """R18: '4-cycle' meets '== 4 cycle'; R27: '4 pole' meets '== 4 poles'."""
    cyc = fact("engine design", Q1, 2, text="Rugged 4-cycle industrial diesel")
    f = _decide(req("engine cycle", "==", 4, "cycle"), m(fact_ids=[0]), [cyc], *pages)
    assert f.verdict == "complies" and f.gate.passed
    pol = fact("alternator design", Q1, 2, text="Brushless, 4 pole, drip proof, revolving field")
    f = _decide(req("number of poles", "==", 4, "poles"), m(fact_ids=[0]), [pol], *pages)
    assert f.verdict == "complies" and f.gate.passed


def test_site_elevation_is_a_limit_not_an_exact_value(pages):
    """R8: site at 35 ft, product rated to 13,000 ft -> complies (was a false deviation)."""
    alt = fact("maximum altitude", Q1, 2, value=13000, unit="feet")
    r = Requirement(req_id="R8", parameter="site elevation", operator="==", value=35, unit="feet above sea level",
                    citation={"doc_id": SPEC.name, "page": 3, "quote": "1. Site Elevation: 35 feet above sea level."})
    f = _decide(r, m(fact_ids=[0], product_value=13000, product_unit="feet"), [alt], *pages)
    assert f.verdict == "complies" and f.gate.passed



# --- Day 4, part 4 ----------------------------------------------------------------------------
def test_different_counted_things_go_to_review(pages):
    """C60D6R R59: '1-7 start cycles' does not answer 'cranking termination means >= 2'."""
    cyc = fact("start attempts", Q1, 2, value=1, value_max=7, unit="cycles")
    f = _decide(req("cranking termination means", ">=", 2), m(fact_ids=[0]), [cyc], *pages)
    assert f.verdict == "needs_review"
    f = _decide(req("cranking termination means", ">=", 2),
                m(fact_ids=[0], product_value=1, product_value_max=7, product_unit="cycles"), [cyc], *pages)
    assert f.verdict == "needs_review" and any("different things counted" in r for r in f.gate.reasons)


def test_range_uses_full_printed_range(pages):
    """C60D6R R49: product 0-3600 s adjustable covers a 0-15 min requirement (AI gave only 3600)."""
    cd = fact("cooldown time delay", Q1, 2, value=0, value_max=3600, unit="sec")
    r = Requirement(req_id="R49", parameter="cool down time delay", operator="range", value=0, value_max=15,
                    unit="minutes", citation={"doc_id": SPEC.name, "page": 4, "quote": LINE})
    f = _decide(r, m(fact_ids=[0], product_value=3600, product_unit="sec"), [cd], *pages)
    assert f.verdict == "complies" and "code used the full printed range" in f.gate.reasons


def test_wrong_unit_number_replaced_from_text(pages):
    """P01-01: AI took 60 kW for '60 Hz'; the fact's own text says 'standby rating 60 hz' -> 60 Hz."""
    f = _decide(req("rated frequency", "==", 60, "Hz"), m(fact_ids=[0], product_value=60, product_unit="Hz"),
                [STANDBY], *pages)
    assert f.verdict == "complies" and f.gate.passed


def test_unprinted_standard_is_review_not_deviation(pages):
    """C60D6R R10: sheet prints only 'EPA Tier 3'; Subpart IIII not printed is not proof of a deviation."""
    r = req("exhaust emissions compliance", "present", text="USEPA NSPS, 40 CFR Part 60, Subpart IIII",
            quote="(NSPS), 40 CFR Part 60, Subpart IIII.", page=4)
    tier = fact("emissions", "EPA Tier 3 emissions", 1, text="EPA Tier 3")
    f = _decide(r, m(fact_ids=[0], judgement="deviates", reason="Tier 3, not NSPS."), [tier], *pages)
    assert f.verdict == "needs_review" and "Subpart IIII" in f.explanation



def test_placeholder_model_is_not_a_model():
    from speccheck.s1_compliance import _real
    assert _real("<UNKNOWN>") is None and _real("not stated") is None and _real(" N/A ") is None
    assert _real("C2250 D5 P") == "C2250 D5 P"
