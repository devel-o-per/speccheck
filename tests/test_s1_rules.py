"""Domain rules found on the dev set (Thu Nov 26), tested on the real PDFs with fixed AI answers.
Quotes are copied from eval/dev_labels.csv and the S1 output (machine-checked on their pages)."""
from pathlib import Path

import pytest

from speccheck.pdf_reader import read_pdf
from speccheck.s1_compliance import _decide, _Match, _spec_contradictions
from speccheck.schemas import ProductFact, Requirement

D = Path("data")
DOCS = {
    "aiims": D / "specs/spec_generator_in_aiims.pdf", "d5p": D / "submittals/ds_generator_cummins_c2250d5p_50hz.pdf",
    "iitk": D / "specs/spec_switchgear_in_iitk.pdf", "iem": D / "submittals/ds_switchboard_iem_ul891.pdf",
    "siemens": D / "submittals/ds_transformer_siemens_geafol_50hz.pdf",
    "snopud": D / "specs/spec_transformer_us_snopud.pdf", "eaton": D / "submittals/ds_transformer_eaton_padmount.pdf",
    "cws": D / "submittals/ds_transformer_cws_750kva_60hz.pdf",
    "vre": D / "specs/spec_generator_us_vre.pdf", "c60c": D / "submittals/ds_generator_cummins_c60d6c_60hz.pdf",
    "c60r": D / "submittals/ds_generator_cummins_c60d6r_60hz.pdf",
    "columbus": D / "specs/spec_transformer_us_columbus.pdf", "ermco": D / "submittals/ds_transformer_ermco_padmount.pdf",
    "prolec": D / "submittals/ds_transformer_prolecge_padmount.pdf",
    "abb": D / "submittals/ds_switchboard_abb_tmaxlink.pdf",
    "d500": D / "submittals/ds_generator_cat_d500gc_60hz.pdf",
    "dfek": D / "submittals/ds_generator_cummins_dfek_submittal_60hz.pdf",
    "c150": D / "submittals/ds_generator_cummins_c150n6_csdg_record.pdf",
    "d200": D / "submittals/ds_generator_cat_d200gc_csdg_submittal.pdf",
    "ng150": D / "specs/spec_synthetic_generator_ng150.pdf",
    "dsl200": D / "specs/spec_synthetic_generator_diesel200.pdf",
}
pytestmark = pytest.mark.skipif(not all(p.exists() for p in DOCS.values()), reason="dev PDFs missing")
_pages: dict = {}


def pages(k):
    if k not in _pages:
        _pages[k] = read_pdf(DOCS[k])
    return _pages[k]


def req(doc, page, quote, param, op, value=None, unit=None, text=None, value_max=None, rid="R1"):
    return Requirement(req_id=rid, parameter=param, operator=op, value=value, value_max=value_max, unit=unit,
                       value_text=text, citation={"doc_id": DOCS[doc].name, "page": page, "quote": quote})


def fact(doc, page, quote, param, value=None, unit=None, text=None):
    return ProductFact(parameter=param, value=value, unit=unit, value_text=text,
                       citation={"doc_id": DOCS[doc].name, "page": page, "quote": quote})


def m(**kw):
    base = dict(req_id="R1", fact_ids=[0], judgement="complies", reason="r")
    base.update(kw)
    return _Match(**base)


def test_plus_minus_limit_is_at_most():
    """P03-04: '+/- 1%' required, product '± 0.5%' -> complies (was a false deviation)."""
    r = req("aiims", 39, "Voltage Regulation : +/- 1%", "voltage regulation", "==", 1, "%")
    f = fact("d5p", 3, "Voltage Regulation ± 0.5% ± 0.5% ± 0.5% ± 0.5%", "voltage regulation", 0.5, "%")
    out = _decide(r, m(product_value=0.5, product_unit="%"), [f], pages("aiims"), pages("d5p"))
    assert out.verdict == "complies" and out.gate.passed, out


def test_fault_level_mva_converted_to_ka():
    """P05-04: 31 MVA at 415 V = 43.1 kA; product 200 kA -> complies, with the conversion shown."""
    r = req("iitk", 49, "short circuit level withstand of 31 MVA at 415 volts", "short circuit withstand", "==", 31, "MVA")
    f = fact("iem", 2, "UL 200kA ratings at 480V through 12,000A", "short circuit rating", 200, "kA")
    out = _decide(r, m(product_value=200, product_unit="kA"), [f], pages("iitk"), pages("iem"))
    assert out.verdict == "complies" and any("43.1 kA" in x for x in out.gate.reasons), out


def test_impedance_within_tolerance_goes_to_review():
    """P09-04 (trap): 6% vs 6.25% is inside the IEC 60076-1 tolerance -> engineer decides, not 'deviates'."""
    r = req("iitk", 34, "% Impedance- 6.25", "percentage impedance", "==", 6.25, "%")
    f = fact("siemens", 7, "± 5% 6", "short circuit impedance", 6, "%")
    out = _decide(r, m(product_value=6, product_unit="%", judgement="deviates"), [f], pages("iitk"), pages("siemens"))
    assert out.verdict == "needs_review" and "tolerance" in out.explanation
    far = _decide(r, m(product_value=4, product_unit="%", judgement="deviates"),
                  [fact("siemens", 7, "± 5% 6", "short circuit impedance", 4, "%")], pages("iitk"), pages("siemens"))
    assert "within standard impedance tolerance (checked by code)" not in far.gate.reasons


def test_frequency_list_50_60():
    """P09-02: '50/60 Hz' meets '== 50 Hz' (was review: code read only the 60)."""
    r = req("iitk", 34, "Frequency 50 Hz (± 5%)", "frequency", "==", 50, "Hz")
    f = fact("siemens", 6, "50/60 Hz or or 0.4 3/- Yyn0", "frequency", text="50/60 Hz")
    out = _decide(r, m(), [f], pages("iitk"), pages("siemens"))
    assert out.verdict == "complies" and out.gate.passed, out


TAPS = "shallhavetwo(2)2.5%tapsaboveandbelowratedvoltageunless"


def test_fraction_taps_read():
    """P08-02: '2-1/2% above and below' meets '2.5%' taps (AI unsure, code reads 2.5)."""
    r = req("snopud", 5, TAPS, "primary tap configuration", "==", 2.5, "%")
    f = fact("eaton", 2, "HV Taps: 2–2-1/2% above and below on the source voltage normal, or 4–2-1/2% below normal",
             "HV taps", text="2–2-1/2% above and below normal")
    out = _decide(r, m(judgement="unclear"), [f], pages("snopud"), pages("eaton"))
    assert out.verdict == "complies" and out.gate.passed, out


def test_text_read_deviation_goes_to_a_person():
    """P07-04: '5 Taps Center @ 100%' has no step size; code reading '100%' must not make a deviation."""
    r = req("snopud", 5, TAPS, "primary tap configuration", "==", 2.5, "%")
    f = fact("cws", 1, "2.6 Taps 5 Taps Center @ 100%", "taps", text="5 Taps Center @ 100%")
    out = _decide(r, m(judgement="deviates"), [f], pages("snopud"), pages("cws"))
    assert out.verdict == "needs_review", out


def test_spec_contradiction_detected():
    """P03-06 (trap): '1 x 2250 KVA DG Set' on p.1 and '2 x 2250 KVA DG Sets' on p.6."""
    a = req("aiims", 1, "x", "number of DG sets", "==", 1, rid="R1")
    b = req("aiims", 6, "y", "number of DG sets", "==", 2, rid="R2")
    c = req("aiims", 6, "z", "rated power", "==", 2250, "kVA", rid="R3")
    out = _spec_contradictions([a, b, c])
    assert set(out) == {"R1", "R2"} and out["R1"].citation.page == 6



def test_different_quantity_deviation_goes_to_review():
    """Person B's R40: 'steady state voltage modulation <= 0.5%' vs 'random voltage variation ±1.0%'."""
    from speccheck.s1_compliance import _same_quantity
    assert not _same_quantity("steady state voltage modulation", "random voltage variation")
    assert _same_quantity("voltage regulation", "voltage regulation, no load to full load")
    assert _same_quantity("temperature rise", "standard temperature rise")
    assert _same_quantity("LV winding voltage", "secondary voltage")
    assert _same_quantity("governor speed control accuracy", "random frequency variation")
    assert _same_quantity("generator rating", "standby power")


# --- Sat Nov 28: acceptable-makes safety net -----------------------------------------
from speccheck.s1_compliance import _LIST_TRIGGER, _decide_model_list, _find_model_list, _model_fact  # noqa: E402
from speccheck.schemas import SpecExtraction  # noqa: E402

VRE = D / "specs/spec_generator_us_vre.pdf"
C60D6R = D / "submittals/ds_generator_cummins_c60d6r_60hz.pdf"
LIST_LINE = "A. Subject to compliance with the Contract Documents, the following manufacturers are"


class ListLLM:
    def __init__(self):
        self.prompts = []

    def extract(self, prompt, schema):
        self.prompts.append(prompt)
        return SpecExtraction(equipment_type="generator", spec_style="US", requirements=[Requirement(
            req_id="X", parameter="acceptable manufacturers", operator="one_of",
            value_text="Bobcat PG70|Generac MDG75DF4|Cummins C60D6C|Atlas Copco QAS-70|Multiquip DCA85US",
            citation={"doc_id": "x", "page": 3, "quote": LIST_LINE})])


def test_model_list_found_when_main_read_missed_it():
    spec_pages, llm = read_pdf(VRE), ListLLM()
    r = _find_model_list(VRE, spec_pages, llm, [])
    assert r is not None and r.parameter == "acceptable manufacturer/model" and r.citation.doc_id == VRE.name
    assert "--- PAGE 3 ---" in llm.prompts[0]                      # only the pages that announce a list
    f = _decide_model_list(r, _model_fact("C60D6R", read_pdf(C60D6R)), spec_pages, read_pdf(C60D6R))
    assert f.verdict == "deviates" and f.gate.passed               # C60D6R is not on the list
    assert _find_model_list(VRE, spec_pages, llm, [r]) is None and len(llm.prompts) == 1  # not asked twice


def test_makes_only_list_checks_the_manufacturer():
    """P09-03: IIT Kanpur 'Make ABB/Schneider /CGL/ Siemens'; the Siemens sheet prints the maker."""
    r = req("iitk", 34, "1 Make ABB/Schneider /CGL", "approved make", "one_of",
            text="ABB|Schneider|CGL (Crompton Greaves Ltd.)|Siemens")
    maker = _model_fact("Siemens", pages("siemens"))
    maker.value_text = "Siemens"
    f = _decide_model_list(r, None, pages("iitk"), pages("siemens"), maker)
    assert f.verdict == "complies" and f.gate.passed, f


def test_list_trigger():
    assert _LIST_TRIGGER.search("the following manufacturers are\nacceptable:")
    assert _LIST_TRIGGER.search("1 Make ABB/Schneider /CGL")
    assert not _LIST_TRIGGER.search("in accordance with manufacturer's recommendations")


# --- Sat Nov 28 evening: held-out v1 weaknesses, fixed as general rules ----------------
from speccheck.s1_compliance import _optional_evidence  # noqa: E402

UPTO = "Voltage - Up to 600VAC, Up to 250VDC maximum"


def test_up_to_capability_covers_required_voltage():
    """H02-04 kind: 'up to 600 V' covers 415 V (single value) and 480Y/277 (voltage pair)."""
    r = req("iitk", 49, "4 wire, 415 volt, 50 Hz, neutral grounded at transformer system", "rated voltage", "==", 415, "V")
    f = fact("iem", 1, UPTO, "voltage", text="Up to 600VAC")
    out = _decide(r, m(), [f], pages("iitk"), pages("iem"))
    assert out.verdict == "complies" and any("confirm the rating on the order" in x for x in out.gate.reasons), out
    pair = req("snopud", 5, TAPS, "secondary voltage", "==", text="480Y/277", unit="V")
    out = _decide(pair, m(), [f], pages("snopud"), pages("iem"))
    assert out.verdict == "complies" and out.gate.passed, out


def test_capability_range_inside_and_outside():
    """H02-03 kind: product offered 2.4-35 kV; 14,400 V is inside (complies), 46 kV is outside (deviates)."""
    q = "50/60 Hz or or 0.4 3/- Yyn0"
    f = ProductFact(parameter="primary voltage", value=2.4, value_max=35, unit="kV",
                    citation={"doc_id": DOCS["siemens"].name, "page": 6, "quote": q})
    r = req("iitk", 34, "Frequency 50 Hz (± 5%)", "primary voltage", "==", 14400, "V")
    out = _decide(r, m(product_value=2.4, product_value_max=35, product_unit="kV"), [f], pages("iitk"), pages("siemens"))
    assert out.verdict == "complies" and out.gate.passed, out
    r2 = req("iitk", 34, "Frequency 50 Hz (± 5%)", "primary voltage", "==", 46000, "V")
    out2 = _decide(r2, m(product_value=2.4, product_value_max=35, product_unit="kV", judgement="deviates"),
                   [f], pages("iitk"), pages("siemens"))
    assert out2.verdict == "deviates"


def test_optional_feature_is_review_not_missing():
    """H01-09 / H02-10 kind: an optional feature that names the requirement -> evidence for review."""
    drain = req("snopud", 5, TAPS, "drain valve", "present", text="drain valve with sampler")
    opt = ProductFact(parameter="optional drain valve", value_text="1 inch drain valve with sampler (optional)",
                      citation={"doc_id": "x", "page": 1, "quote": "Optional: drain valve with sampler"})
    other = ProductFact(parameter="optional battery charger", value_text="battery charger",
                        citation={"doc_id": "x", "page": 1, "quote": "Optional: battery charger"})
    assert _optional_evidence(drain, [other, opt]) is opt
    assert _optional_evidence(drain, [other]) is None
    plate = req("snopud", 5, TAPS, "nameplate material", "present", text="stainless steel")
    ss = ProductFact(parameter="optional stainless steel nameplate", value_text="stainless steel nameplate",
                     citation={"doc_id": "x", "page": 1, "quote": "Optional stainless steel nameplate"})
    assert _optional_evidence(plate, [ss]) is ss
    eff = req("snopud", 5, TAPS, "generator efficiency", ">=", 92, "%")
    hi = ProductFact(parameter="optional high efficiency alternator", value_text="high efficiency alternator",
                     citation={"doc_id": "x", "page": 1, "quote": "Optional high efficiency alternator"})
    assert _optional_evidence(eff, [hi]) is None   # one shared word is not enough (P01-06)


def test_text_read_deviation_counts_when_ai_agrees_on_same_quantity():
    """P10-01 kind: '60 Hz' read from text vs required 50 Hz, AI says deviates, same quantity -> deviates."""
    r = req("iitk", 34, "Frequency 50 Hz (± 5%)", "rated frequency", "==", 50, "Hz")
    f = fact("cws", 1, "2.6 Taps 5 Taps Center @ 100%", "frequency", text="60 Hz")
    out = _decide(r, m(judgement="deviates"), [f], pages("iitk"), pages("cws"))
    assert out.verdict == "deviates" and out.gate.passed, out
    out = _decide(r, m(judgement="unclear"), [f], pages("iitk"), pages("cws"))
    assert out.verdict == "needs_review"                     # AI unsure -> a person confirms


# --- Sat Nov 28 night: H01/H02 (now dev P11/P12) ------------------------------------------
from speccheck.s1_compliance import _second_look, _MatchPlan  # noqa: E402
from speccheck.schemas import SubmittalExtraction  # noqa: E402

COL = D / "specs/spec_transformer_us_columbus.pdf"
ERMCO = D / "submittals/ds_transformer_ermco_padmount.pdf"
need_h = pytest.mark.skipif(not (COL.exists() and ERMCO.exists()), reason="P11/P12 PDFs missing")
RANGE_Q = "Ratings available are 30 through 3000 kVA with primary voltages 2.4 through 35 kV (150 kV BIL) and"


@need_h
def test_offered_range_below_limit_is_not_a_deviation():
    """P12-03: spec '14,400 V Delta and below' (<=), ERMCO 'primary voltages 2.4 through 35 kV' -> complies."""
    sp, ep = read_pdf(COL), read_pdf(ERMCO)
    r = Requirement(req_id="R6", parameter="primary voltage", operator="<=", value=14400, unit="V",
                    citation={"doc_id": COL.name, "page": 1, "quote": "with primary voltages of 14,400 V Delta and below"})
    f = ProductFact(parameter="primary voltage range", value=2.4, value_max=35, unit="kV",
                    citation={"doc_id": ERMCO.name, "page": 3, "quote": RANGE_Q})
    out = _decide(r, m(product_value=35, product_unit="kV", judgement="deviates"), [f], sp, ep)
    assert out.verdict != "deviates", out           # the old false alarm
    out = _decide(r, m(product_value=2.4, product_value_max=35, product_unit="kV"), [f], sp, ep)
    assert out.verdict == "complies" and out.gate.passed, out


@need_h
def test_list_of_ratings_inside_offered_range():
    """P12-05: 'kVA ratings 75 ... 2500' vs '30 through 3000 kVA' -> complies (confirm on order)."""
    sp, ep = read_pdf(COL), read_pdf(ERMCO)
    q = "Standard continuous kVA ratings shall be 75, 150, 300, 500, 750, 1000, 1500, 2000, and 2500."
    r = Requirement(req_id="R15", parameter="standard continuous kVA ratings", operator="one_of",
                    value_text="75|150|300|500|750|1000|1500|2000|2500", unit="kVA",
                    citation={"doc_id": COL.name, "page": 1, "quote": q})
    f = ProductFact(parameter="kVA rating range", value=30, value_max=3000, unit="kVA",
                    citation={"doc_id": ERMCO.name, "page": 3, "quote": "Ratings available are 30 through 3000 kVA"})
    out = _decide(r, m(judgement="unclear"), [f], sp, ep)
    assert out.verdict == "complies" and out.gate.passed, out


def test_optional_evidence_needs_the_requirements_name():
    """P11-12: 'nameplate material: stainless' must not match 'optional stainless steel TANK construction'."""
    plate = req("snopud", 5, TAPS, "nameplate material", "==", text="300-series stainless steel")
    tank = ProductFact(parameter="optional stainless steel tank and cabinet construction", value_text="stainless steel",
                       citation={"doc_id": "x", "page": 1, "quote": "Stainless steel tank and cabinet construction."})
    assert _optional_evidence(plate, [tank]) is None


class SecondLookLLM:
    def __init__(self):
        self.prompts = []

    def extract(self, prompt, schema):
        self.prompts.append(prompt)
        return _MatchPlan(matches=[_Match(req_id="R20", fact_ids=[1], reason="Radial & loop feed arrangements.",
                                          judgement="complies")])


def test_second_look_asks_only_about_missing_with_candidates():
    loop = Requirement(req_id="R20", parameter="loop feed design", operator="present", value_text="loop-feed",
                       citation={"doc_id": "s", "page": 2, "quote": "Transformers shall all be of a loop feed design."})
    eff = Requirement(req_id="R64", parameter="NEMA TP-1 efficiency", operator="present",
                      citation={"doc_id": "s", "page": 8, "quote": "q"})
    facts = [ProductFact(parameter="frequency", value=60, unit="Hz", citation={"doc_id": "d", "page": 1, "quote": "60 Hz operation."}),
             ProductFact(parameter="feed arrangement", value_text="radial & loop feed",
                         citation={"doc_id": "d", "page": 1, "quote": "Radial & loop feed arrangements."})]
    spec = SpecExtraction(equipment_type="transformer", spec_style="US", requirements=[loop, eff])
    sub = SubmittalExtraction(manufacturer="Prolec GE", equipment_type="transformer", facts=facts)
    first = {"R20": _Match(req_id="R20", fact_ids=[], reason="none", judgement="missing"),
             "R64": _Match(req_id="R64", fact_ids=[], reason="none", judgement="missing")}
    llm = SecondLookLLM()
    out = _second_look(llm, spec, sub, first)
    assert out["R20"].judgement == "complies" and out["R20"].fact_ids == [1]
    assert out["R64"].judgement == "missing"                     # no candidate facts -> not asked
    assert "loop feed design" in llm.prompts[0] and "NEMA TP-1" not in llm.prompts[0]



def test_capability_fact_found_among_all_facts():
    """P12-03 kind: the offered-range fact must count even when the AI linked only another fact."""
    from speccheck.s1_compliance import _capability_fact
    rng = ProductFact(parameter="primary voltage range", value=2.4, value_max=35, unit="kV",
                      citation={"doc_id": "d", "page": 3, "quote": RANGE_Q})
    other = ProductFact(parameter="BIL", value=150, unit="kV", citation={"doc_id": "d", "page": 3, "quote": "150 kV BIL"})
    assert _capability_fact([other, rng], "voltage_v") is rng
    assert _capability_fact([other], "voltage_v") is None


# ---- Sat Nov 28 evening: general rules from B's held-out v2 feedback (dev only) ----

def test_capability_range_read_from_printed_text():
    """P12-03 kind: the range is printed only in the quote ('2.4 through 35 kV'), not in value/value_max."""
    from speccheck.s1_compliance import _capability_fact
    txt = ProductFact(parameter="primary voltage", value_text="Ratings available 2.4 through 35 kV",
                      citation={"doc_id": "d", "page": 3, "quote": "Primary voltages available 2.4 through 35 kV"})
    cap = _capability_fact([txt], "voltage_v")
    assert cap is not None and cap.value == 2.4 and cap.value_max == 35 and cap.unit.lower() == "kv"
    up = ProductFact(parameter="voltage", value_text="Up to 600VAC",
                     citation={"doc_id": "d", "page": 1, "quote": "Voltage - Up to 600VAC"})
    cap2 = _capability_fact([up], "voltage_v")
    assert cap2 is not None and cap2.value == 0 and cap2.value_max == 600
    plain = ProductFact(parameter="BIL", value=150, unit="kV", citation={"doc_id": "d", "page": 3, "quote": "150 kV BIL"})
    assert _capability_fact([plain], "voltage_v") is None


def test_up_to_on_medium_voltage_is_only_a_maximum():
    """P11-03 kind (trap): 'high voltages up to 34.5 kV' does not prove 14.4 kV is offered; 'up to 600 V' on LV does."""
    from speccheck.s1_compliance import _maximum_only_mv
    assert _maximum_only_mv(0, 34.5, "kV")
    assert not _maximum_only_mv(0, 600, "V")
    assert not _maximum_only_mv(2.4, 35, "kV")      # a full range is a real statement of offered ratings


def test_codes_match_with_different_spacing():
    """P07-06/P08-01 kind: Munsell '7GY3.29/1.5' == '7GY 3.29/1.5'; 'Dyn 11' == 'Dyn11'; 'IP 42' == 'IP42'."""
    from speccheck.s1_compliance import _codes, _norm_code
    have = _norm_code("Paint: Munsell 7GY 3.29/1.5 green, vector group Dyn11, enclosure IP42")
    for need in ("7GY3.29/1.5", "Dyn 11", "IP 42"):
        c = _codes(need)
        assert c and all(x in have for x in c), need
    assert not all(x in have for x in _codes("7GY 3.29/2.0"))


def test_single_voltage_found_in_voltage_pair():
    """'480 V' required; data sheet prints '480Y/277 V' -> complies, checked by code."""
    q = "2.3a Secondary Voltage 480Y/277 V Wye-N"
    r = req("snopud", 5, TAPS, "secondary voltage", "==", 480, "V")
    f = fact("cws", 1, q, "secondary voltage", text="480Y/277 V")
    out = _decide(r, m(judgement="unclear"), [f], pages("snopud"), pages("cws"))
    assert out.verdict == "complies" and any("voltage rating" in x for x in out.gate.reasons), out
    bad = req("snopud", 5, TAPS, "secondary voltage", "==", 415, "V")
    out2 = _decide(bad, m(judgement="unclear"), [f], pages("snopud"), pages("cws"))
    assert out2.verdict != "complies"


def test_ekw_is_kw():
    from speccheck.units import to_base
    assert to_base(2000, "ekW") == to_base(2000, "kW")


def test_temperature_rise_is_always_a_maximum():
    """VRE R66 (regression found by B): AI read '130 degrees C temperature rise' as '== 130'.
    A rise is always a maximum: product 120 ºC -> complies, not deviates."""
    r = req("vre", 6, "Stator and rotor: 130 degrees C temperature rise with minimum Class H insulated",
            "stator and rotor temperature rise", "==", 130, "°C")
    f = fact("c60c", 2, "120 ºC (248 °F) standby", "temperature rise", 120, "°C")
    out = _decide(r, m(product_value=120, product_unit="°C", judgement="deviates"), [f], pages("vre"), pages("c60c"))
    assert out.verdict != "deviates", out
    assert any("always a maximum" in x for x in out.gate.reasons), out
    hot = fact("c60c", 2, "120 ºC (248 °F) standby", "temperature rise", 150, "°C")
    out2 = _decide(r, m(product_value=150, product_unit="°C", judgement="deviates"), [hot], pages("vre"), pages("c60c"))
    assert out2.verdict == "deviates"          # a real deviation is still caught


def test_always_max_and_min_parameters():
    from speccheck.s1_compliance import _effective_rule
    def op(param, o="=="):
        r = Requirement(req_id="R", parameter=param, operator=o, value=10, unit="%",
                        citation={"doc_id": "d", "page": 1, "quote": "q"})
        return _effective_rule(r, "%")[0]
    for p in ("temperature rise", "sound pressure level", "transient voltage dip", "total harmonic distortion",
              "TIF", "no-load losses"):
        assert op(p) == "<=", p
        assert op(p, ">=") == "<=", p
    for p in ("minimum efficiency", "BIL", "basic impulse level"):
        assert op(p) == ">=", p
    for p in ("rated voltage", "frequency", "loss of excitation protection", "fuel tank capacity"):
        assert op(p) == "==", p


def test_default_setting_is_not_a_deviation():
    """VRE C60D6R: spec 'alarm at 50% of capacity', data sheet 'Threshold (30% by default)'. A default can be set at
    commissioning -> a person confirms; not a deviation."""
    r = req("vre", 6, "Set to alarm at 50% of capacity.", "low level warning alarm setpoint", "==", 50, "%")
    q = "Low Fuel Level Warning - Indicates that engine fuel level reached the Low Fuel Level Warning Threshold (30% by default)."
    f = fact("c60r", 6, q, "low fuel level warning threshold", 30, "%")
    out = _decide(r, m(product_value=30, product_unit="%", judgement="deviates"), [f], pages("vre"), pages("c60r"))
    assert out.verdict == "needs_review" and any("default setting" in x for x in out.gate.reasons), out


def test_range_end_given_in_other_unit():
    """P12-03 (real row): '<= 14400 V'; data sheet '2.4 through 35 kV' only in text; AI gave the end as 35000 V.
    Code must still see the offered range -> not a deviation."""
    r = req("columbus", 1, "with primary voltages of 14,400 V Delta and below", "primary voltage", "<=", 14400, "V")
    f = ProductFact(parameter="primary voltage range", value_text="2.4 through 35 kV (150 kV BIL)",
                    citation={"doc_id": DOCS["ermco"].name, "page": 3, "quote": "primary voltages 2.4 through 35 kV (150 kV BIL)"})
    for pv, pu in ((35000, "V"), (35, "kV")):
        out = _decide(r, m(product_value=pv, product_unit=pu, judgement="deviates"), [f], pages("columbus"), pages("ermco"))
        assert out.verdict != "deviates", (pv, out)
        assert "code used the full offered range" in out.gate.reasons, (pv, out)


def test_two_ranges_in_one_sentence_pick_the_named_one():
    """P12-03 (reproduced): ERMCO prints 'primary voltages 2.4 through 35 kV ... secondary voltages up to 600 volts'.
    For a PRIMARY voltage requirement code must use the primary range, never the secondary 'up to 600 V'."""
    E = DOCS["ermco"].name
    prim = ProductFact(parameter="primary voltage range", value_text="2.4 through 35 kV (150 kV BIL)",
                       citation={"doc_id": E, "page": 3, "quote": "primary voltages 2.4 through 35 kV (150 kV BIL)"})
    sec = ProductFact(parameter="secondary voltage", value_text="up to 600 volts",
                      citation={"doc_id": E, "page": 3, "quote": "secondary voltages up to 600 volts."})
    r = req("columbus", 1, "with primary voltages of 14,400 V Delta and below", "primary voltage", "<=", 14400, "V")
    for pv, pu in ((35, "kV"), (35000, "V"), (None, None)):
        out = _decide(r, m(product_value=pv, product_unit=pu, judgement="deviates", fact_ids=[0, 1]), [sec, prim],
                      pages("columbus"), pages("ermco"))
        assert out.verdict != "deviates", (pv, out)
        assert any("2.4 to 35 kV" in x for x in out.gate.reasons), (pv, out.gate.reasons)
    from speccheck.s1_compliance import _best_capability
    r2 = req("columbus", 1, "with primary voltages of 14,400 V Delta and below", "secondary voltage", "<=", 480, "V")
    assert _best_capability(r2, None, [prim, sec], "voltage_v").value_max == 600   # secondary picks its own range


def test_ai_range_from_x_to_x_is_one_number():
    """P12-03 (real AI answer, from scripts/debug_req.py): product_value=35, product_value_max=35 kV.
    '35 to 35 kV' is one number, so code must still use the offered range 2.4-35 kV -> not a deviation."""
    E = DOCS["ermco"].name
    prim = ProductFact(parameter="primary voltage range", value_text="2.4 through 35 kV (150 kV BIL)",
                       citation={"doc_id": E, "page": 3, "quote": "primary voltages 2.4 through 35 kV (150 kV BIL)"})
    r = req("columbus", 1, "with primary voltages of 14,400 V Delta and below", "primary voltage", "<=", 14400, "V")
    ai = m(req_id="R6", fact_ids=[6], product_value=35.0, product_value_max=35.0, product_unit="kV", judgement="deviates",
           reason="Product primary voltage goes up to 35 kV, which exceeds the 14400 V maximum.")
    out = _decide(r, ai, [prim], pages("columbus"), pages("ermco"))
    assert out.verdict != "deviates", out
    assert "code used the full offered range" in out.gate.reasons, out


def test_explanation_follows_code_when_code_overrules_ai():
    """R17/R70 kind: code says complies (offered range covers it) but the AI wrote 'does not state ...':
    the explanation must say what code checked, and keep the AI's sentence only as an overruled note."""
    E = DOCS["ermco"].name
    prim = ProductFact(parameter="primary voltage range", value_text="2.4 through 35 kV (150 kV BIL)",
                       citation={"doc_id": E, "page": 3, "quote": "primary voltages 2.4 through 35 kV (150 kV BIL)"})
    r = req("columbus", 1, "with primary voltages of 14,400 V Delta and below", "primary voltage", "==",
            text="7200 x 14400", unit="V")
    ai = m(req_id="R70", product_value_text="2.4 through 35 kV", judgement="unclear",
           reason="The product data gives primary voltage 2.4 through 35 kV, which does not state the 7200 x 14400 V value.")
    out = _decide(r, ai, [prim], pages("columbus"), pages("ermco"))
    if out.verdict == "complies":
        assert out.explanation.startswith("Checked by code:") and "overruled" in out.explanation, out.explanation


def test_range_requirement_with_one_end_missing():
    """C60D6R R95 (fresh run): the AI stored '0-15 minute adjustable' as range 0..None. Code reads both ends from the
    quote; the product's adjustable 0-3600 s (0-60 min) covers 0-15 min -> never a deviation."""
    from speccheck.schemas import Requirement, ProductFact
    sp = pages("vre") if "vre" in DOCS else None
    r = Requirement(req_id="R95", parameter="cool down time delay range", operator="range", value=0, unit="minutes",
                    citation={"doc_id": "spec_generator_us_vre.pdf", "page": 7,
                              "quote": "Cool down time delay 0-15 minute adjustable."})
    f = ProductFact(parameter="time delay engine cooldown", value=0, value_max=3600, unit="seconds", value_text="0-3600 sec",
                    citation={"doc_id": DOCS["c60r"].name, "page": 6, "quote": "TIME DELAY START AND STOP (COOLDOWN)"})
    out = _decide(r, m(judgement="unclear", product_value=0, product_value_max=3600, product_unit="seconds"), [f],
                  sp, pages("c60r"))
    assert out.verdict == "complies" and "both ends of the required range read by code from the spec quote" in out.gate.reasons
    out2 = _decide(r, m(judgement="deviates", product_value=0, product_value_max=3600, product_unit="seconds"), [f],
                   sp, pages("c60r"))
    assert out2.verdict != "deviates"


# ---- fresh-run hardening (Mon Nov 30): rows that broke when the AI answered differently ----

def _req(rid, par, op, quote, page, value=None, unit=None, vt=None):
    return Requirement(req_id=rid, parameter=par, operator=op, value=value, unit=unit, value_text=vt,
                       citation={"doc_id": "s", "page": page, "quote": quote})


def _fact(par, vt, quote, page, value=None, unit=None):
    return ProductFact(parameter=par, value=value, unit=unit, value_text=vt,
                       citation={"doc_id": "d", "page": page, "quote": quote})


@pytest.mark.parametrize("ai", ["complies", "unclear", "deviates"])
def test_p07_01_delta_does_not_meet_grounded_wye(ai):
    """Same 12.47 kV number, but the spec needs a grounded-Y system and the product is Delta."""
    r = _req("R1", "primary system voltage", "==", "suitable for use on a 12.47 Grounded Y/7.2kV electrical "
             "distribution system", 1, value=12.47, unit="kV", vt="12.47 Grounded Y/7.2kV")
    f = _fact("primary voltage", "12470 V Delta", "2.2a Primary Voltage V 12470 V Delta", 1, value=12470, unit="V")
    o = _decide(r, _Match(req_id="R1", fact_ids=[0], judgement=ai, reason="r", product_value=12470,
                          product_unit="V"), [f], pages("snopud"), pages("cws"))
    assert o.verdict == "deviates"
    assert any("connection checked by code" in x for x in o.gate.reasons)


@pytest.mark.parametrize("ai", ["unclear", "deviates"])
def test_p11_03_line_to_neutral_leg_is_not_the_rating(ai):
    """14400 V Delta vs '24940GrdY/14400': 14400 is only the leg of a 24.94 kV system -> never complies,
    and the connection check must not fire on a different system voltage."""
    r = _req("R", "primary voltage", "==", "with primary voltages of 14,400 V Delta and below", 1,
             value=14400, unit="V")
    f = _fact("primary voltages", "24940GrdY/14400", "24940GrdY/14400", 2)
    o = _decide(r, _Match(req_id="R", fact_ids=[0], judgement=ai, reason="r", product_value_text="24940GrdY/14400"),
                [f], pages("columbus"), pages("prolec"))
    assert o.verdict == "needs_review"


@pytest.mark.parametrize("op,vt", [("one_of", "208Y/120|480Y/277"), ("==", "480Y/277")])
def test_p12_04_side_by_side_voltage_pairs_are_separate_options(op, vt):
    from speccheck.units import voltage_options
    assert voltage_options("208Y/120 480Y/277") == [frozenset({208.0, 120.0}), frozenset({480.0, 277.0})]
    r = _req("R", "secondary voltage", op, "The secondary voltage ratings shall be 208Y/120 V and 480Y/277 V.", 2,
             unit="V", vt=vt)
    f = _fact("L.V. standard voltages", "208Y/120 480Y/277", "480Y/277", 3)
    for ai in ("complies", "unclear", "deviates"):
        o = _decide(r, _Match(req_id="R", fact_ids=[0], judgement=ai, reason="r", product_value_text=f.value_text),
                    [f], pages("columbus"), pages("ermco"))
        assert o.verdict != "deviates", ai


def test_p03_03_required_class_printed_among_configurations_goes_to_review():
    r = _req("R", "alternator insulation class", "==", "Insulation Class: H", 39, vt="H")
    both = _fact("insulation class", "Class H / Class F", "Insulation Class H Class F Class H Class F", 3)
    o = _decide(r, _Match(req_id="R", fact_ids=[0], judgement="deviates", reason="HV is F"), [both],
                pages("aiims"), pages("d5p"))
    assert o.verdict == "needs_review"
    only_f = _fact("insulation class", "Class F", "Insulation Class F", 3)
    o = _decide(r, _Match(req_id="R", fact_ids=[0], judgement="deviates", reason="F"), [only_f],
                pages("aiims"), pages("d5p"))
    assert o.verdict == "deviates"   # a real class deviation still stands


def test_connection_words():
    from speccheck.units import connection
    assert connection("12.47 Grounded Y/7.2kV") == "wye"
    assert connection("2.2a Primary Voltage V 12470 V Delta") == "delta"
    assert connection("480Y/277 V Wye-N") == "wye"
    assert connection("415 volt") is None


# ---- B's Sun/P16 messages (Mon Nov 30): general rules, tested on real and small made-up pages ----

def test_r96_sheet_prints_a_second_cooldown_range_that_meets_the_spec():
    """C60D6R p.6 prints 'Time delay of 0-600 seconds prior to shutdown' (10 min, below 0-15 min) AND
    'time delay engine cooldown (0-3600 sec)' (covers it). The sheet contradicts itself: review, never complies."""
    from speccheck.s1_docrules import _finding, _rule_conflicting_values
    req = _req("R96", "cool down time delay", "range", "Cool down time delay 0-15 minute adjustable.", 7,
               value=0, unit="minute")
    req.value_max = 15
    f = _fact("time delay prior to shutdown", None, "Time delay of 0-600 seconds prior to shutdown", 6,
              value=0, unit="seconds")
    f.value_max = 600
    fin = _finding(req, f, "deviates", 0.85, "0-600 s is 10 min.", ["range checked by code"], pages("vre"),
                   pages("c60r"))
    out = _rule_conflicting_values(req, fin, pages("c60r"), pages("vre"), "c60r")
    assert out.verdict == "needs_review" and "0-3600 sec" in out.product_fact.citation.quote
    assert out.gate.citations_verified
    assert _rule_conflicting_values(req, fin, pages("c60c"), pages("vre"), "c60c") is None   # nothing to conflict


def _mini(text):
    from speccheck.pdf_reader import Page
    return [Page(page=1, text=text, doc_id="x", raw_text=text)]


def test_insulation_class_is_a_minimum():
    spec = _mini("Insulation: Class F.")
    sub = _mini("Insulation class Class H on low and medium voltage, Class F on high voltage\nInsulation Class B")
    r = _req("R62", "alternator insulation class", "==", "Insulation: Class F.", 1, vt="Class F")
    hf = _fact("insulation class", "Class H LV/MV, Class F HV",
               "Insulation class Class H on low and medium voltage, Class F on high voltage", 1)
    b = _fact("insulation class", "Class B", "Insulation Class B", 1)
    for ai in ("complies", "unclear", "deviates"):
        assert _decide(r, _Match(req_id="R62", fact_ids=[0], judgement=ai, reason="x"), [hf], spec, sub).verdict \
            == "complies", ai                                         # P16-11: H and F both meet 'Class F'
        assert _decide(r, _Match(req_id="R62", fact_ids=[0], judgement=ai, reason="x"), [b], spec, sub).verdict \
            == "deviates", ai                                         # B is below F: a real deviation stands


def test_basis_of_design_with_substitutions_is_not_a_closed_list():
    from speccheck.s1_compliance import _decide_model_list, _open_list
    spec = _mini("A. Basis of Design: Kohler KD900.\nB. Substitutions: Under provisions of Division 01.\n"
                 "Controller shall be Kohler APM603.")
    sub = _mini("PowerCommand 3.3 control\nManufacturer Cummins")
    maker = _req("R53", "manufacturer", "one_of", "A. Basis of Design: Kohler KD900.", 1, vt="Kohler")
    mk = _fact("manufacturer", "Cummins", "Manufacturer Cummins", 1)
    assert _decide_model_list(maker, None, spec, sub, mk).verdict == "needs_review"
    part = _req("R170", "controller", "present", "Controller shall be Kohler APM603.", 1, vt="Kohler APM603")
    pc = _fact("controller", "PowerCommand 3.3", "PowerCommand 3.3 control", 1)
    assert _decide(part, _Match(req_id="R170", fact_ids=[0], judgement="deviates", reason="not Kohler"), [pc],
                   spec, sub).verdict == "needs_review"
    # the VRE acceptable-models list is closed (P02-03 stays a deviation)
    vre = _req("R9", "acceptable manufacturer/model", "one_of",
               "Cummins C60D6C (with mobile capable platform option to include trailer package)", 3, vt="C60D6C")
    assert _open_list(vre, pages("vre")) is None


def test_warranty_hours_are_a_minimum():
    from speccheck.s1_compliance import _effective_rule
    r = _req("R11", "warranty hours", "<=", "or 1,500 hours, whichever occurs first", 1, value=1500, unit="hours")
    assert _effective_rule(r, "hours")[0] == ">="


def test_ai_only_text_deviation_confidence_is_capped():
    """P16: AI-judged text deviations at 0.8-0.85 were right only 4/11 times."""
    spec, sub = _mini("Roof shall be shed type."), _mini("Roof 1 inch peak")
    r = _req("R", "roof type", "present", "Roof shall be shed type.", 1, vt="shed type")
    f = _fact("roof", "peak", "Roof 1 inch peak", 1)
    o = _decide(r, _Match(req_id="R", fact_ids=[0], judgement="deviates", reason="peak, not shed"), [f], spec, sub)
    assert o.verdict == "deviates" and o.gate.confidence < 0.8


def test_core_ratings_safety_net_adds_a_dropped_rating_once():
    """Fresh runs sometimes drop 'Rated frequency : 50 Hz' (P04-02) or 'Rated MVA (ONAN rating) 2.5 MVA' (P10-03).
    Code adds them only when no requirement of that kind exists and the spec prints exactly one value."""
    from speccheck.citations import verify_citation
    from speccheck.s1_compliance import _core_ratings
    aiims = pages("aiims")
    got = {r.parameter: r for r in _core_ratings(aiims, [], "aiims", "generator")}
    assert got["rated frequency"].value == 50 and got["rated frequency"].citation.page == 39
    assert got["rated voltage"].value == 415
    assert all(verify_citation(r.citation, aiims).verified for r in got.values())
    have = [_req("R1", "frequency", "==", "Rated frequency : 50 Hz", 39, value=50, unit="Hz")]   # same page: no copy
    assert "rated frequency" not in {r.parameter for r in _core_ratings(aiims, have, "aiims", "generator")}
    iitk = pages("iitk")
    tr = {r.parameter: r for r in _core_ratings(iitk, [], "iitk", "transformer")}
    assert tr["rated capacity"].value == 2.5 and tr["rated capacity"].unit.lower() == "mva"
    assert "rated voltage" not in tr                     # two windings: the AI must read which one
    assert "rated capacity" not in {r.parameter for r in _core_ratings(iitk, [], "iitk", "switchgear")}


def test_class_letter_before_the_word_class():
    from speccheck.s1_compliance import _classes
    assert _classes("H class with temp. rise to that of class H") == {"class h"}


# ---- fresh run 3 false alarms (Mon Nov 30) ----

def test_p01_07_regulation_band_is_a_maximum():
    r = _req("R81", "voltage regulation", "==", "to maintain 2% voltage regulation from 0 to full load", 7,
             value=2, unit="%")
    f = _fact("voltage regulation, no load to full load", "± 1.0%", "Voltage regulation, no load to full load ± 1.0%", 2,
              unit="%")
    for ai in ("complies", "unclear"):
        assert _decide(r, _Match(req_id="R81", fact_ids=[0], judgement=ai, reason="x"), [f], pages("vre"),
                       pages("c60c")).verdict == "complies"
    assert _decide(r, _Match(req_id="R81", fact_ids=[0], judgement="deviates", reason="x"), [f], pages("vre"),
                   pages("c60c")).verdict == "needs_review"   # never a false deviation


def test_p06_03_other_standard_cited_goes_to_review_not_voltage_options():
    r = _req("R68", "standard compliance - low voltage switchgear assemblies", "present",
             "Low voltage Switchgear and Controlgear assemblies IS 8623 : 1993", 45, vt="IS 8623 : 1993")
    f = _fact("certification", "tested and certified to UL 891", "tested and certified to UL® 891", 1)
    o = _decide(r, _Match(req_id="R68", fact_ids=[0], judgement="deviates", reason="UL 891"), [f], pages("iitk"),
                pages("abb"))
    assert o.verdict == "needs_review" and not any("voltage options" in x for x in o.gate.reasons)


def test_p09_04_impedance_text_row_within_tolerance_goes_to_review():
    r = _req("R37", "impedance", "one_of", "Impedance in % (IS Tol.) 6.25 or as per IS", 35, unit="%",
             vt="6.25|as per IS 2026 applicable")
    f = _fact("rated power 200 kVA short circuit impedance", None, "± 5% 6", 7, value=6.0, unit="%")
    o = _decide(r, _Match(req_id="R37", fact_ids=[0], judgement="deviates", reason="6 not 6.25"), [f],
                pages("iitk"), pages("siemens"))
    assert o.verdict == "needs_review"


def test_test_voltage_is_not_a_rated_voltage():
    from speccheck.s1_compliance import _is_test_voltage, _same_quantity
    assert not _same_quantity("secondary voltage", "dielectric test voltage")
    assert not _is_test_voltage("short-circuit withstand")        # a current rating, not a test voltage


def test_requirements_about_other_equipment_are_not_checked():
    from speccheck.s1_compliance import _other_equipment

    def r(par, q):
        return _req("x", par, "present", q, 1)
    assert _other_equipment(r("approved makes for DG set engine", "95 DG set engine Kirlosker/ Cummins"), "switchgear")
    assert _other_equipment(r("capacitor supply voltage", "Capacitors shall be suitable for 415 volts"), "transformer")
    assert _other_equipment(r("finish color", "The switchgear shall be finished in light gray"), "transformer")
    assert not _other_equipment(r("finish paint color", "The transformer shall be finished with two coats"),
                                "transformer")
    assert not _other_equipment(r("rated frequency", "4 wire, 415 volt, 50 Hz, neutral grounded at transformer system"),
                                "switchgear")                                   # P06-01 stays
    assert not _other_equipment(r("main line circuit breaker", "Main breaker shall be 100% rated"), "generator")
    assert not _other_equipment(r("filling plug", "A one inch filling plug shall be located at the top of the panel."),
                                "transformer")


# ---- fresh run 3b (Mon Nov 30 evening) ----

def test_labelled_rating_line_added_when_the_ai_took_the_rating_elsewhere():
    from speccheck.s1_compliance import _core_ratings
    have = [_req("R1", "frequency", "==", "suitable for 50 Hz, 3 phase system", 88, value=50, unit="Hz"),
            _req("R2", "voltage", "==", "3 phase, 415 volts, 50 Hz power supply", 30, value=415, unit="V")]
    got = {r.parameter: r for r in _core_ratings(pages("aiims"), have, "aiims", "generator")}
    assert got["rated frequency"].citation.quote == "Rated frequency : 50 Hz"          # P04-02
    assert got["rated voltage"].citation.quote == "Rated voltage : 415 volts"          # P03-02
    sw = {r.parameter for r in _core_ratings(pages("iitk"), have, "iitk", "switchgear")}
    assert "rated voltage" not in sw                                                    # breaker-section voltage


def test_p08_02_taps_are_not_voltage_options():
    r = _req("R51", "taps for 480Y/277 V low-voltage rating", "present",
             "Transformer(s)with480Y/277voltlow-voltageratingsshallhavetwo(2)2.5%tapsaboveandbelowratedvoltage", 5,
             vt="two (2) 2.5% taps above and below rated voltage")
    f = _fact("HV taps", "2–2-1/2% above and below normal, or 4–2-1/2% below normal",
              "HV Taps: 2–2-1/2% above and below on the source voltage normal, or 4–2-1/2% below normal", 2)
    o = _decide(r, _Match(req_id="R51", fact_ids=[0], judgement="unclear", reason="x"), [f], pages("snopud"),
                pages("eaton"))
    assert o.verdict != "deviates" and not any("voltage options" in x for x in o.gate.reasons)


def test_p03_03_class_dash_h_goes_to_review():
    r = _req("R317", "alternator insulation class", "==", "with class- H insulation", 88, vt="H")
    f = _fact("alternator insulation class", "Class F", "Insulation Class H Class F Class H Class F", 3)
    o = _decide(r, _Match(req_id="R317", fact_ids=[0], judgement="deviates", reason="F"), [f], pages("aiims"),
                pages("d5p"))
    assert o.verdict == "needs_review"


def test_size_table_row_for_another_size_cannot_prove_a_deviation():
    r = _req("R20", "percentage impedance at MVA base 75 C", "==", "% Impedance- 6.25", 34, value=6.25, unit="%")
    f = _fact("short circuit impedance 100 kVA", None, "100 0.4 1.57 47 0.8", 6, value=4.0, unit="%")
    o = _decide(r, _Match(req_id="R20", fact_ids=[0], judgement="deviates", reason="4 vs 6.25", product_value=4.0,
                          product_unit="%"), [f], pages("iitk"), pages("siemens"))
    assert o.verdict == "needs_review"                                                  # P09-04


def test_p15_08_listing_under_not_available_note_goes_to_review_unless_bom_selects_it():
    from speccheck.s1_docrules import _rule_conditional_listing
    from speccheck.schemas import Finding, GateResult
    r = _req("R17", "listed to UL 2200", "present", "UL 2200 – Stationary Engine Generator Assemblies", 69,
             vt="UL 2200")

    def run(key, page, quote):
        f = _fact("codes", quote, quote, page)
        fin = Finding(requirement=r, product_fact=f, verdict="complies", explanation="x",
                      gate=GateResult(citations_verified=True, confidence=0.8, passed=True, reasons=[]))
        out = _rule_conditional_listing(r, fin, pages(key))
        return out.verdict if out else None
    assert run("d500", 2, "UL142, UL489, UL869, UL2200, NFPA37") == "needs_review"      # Cat: codes may not apply
    assert run("dfek", 9, "listed to UL 2200, Stationary") is None                      # DFEK: BOM selects it


def test_recall_pass_reads_dropped_shall_sentences_once_more():
    """FayPWC: the first read dropped 'The engine-generator set manufacturers shall be Power Secure, ...' and the
    PMG sentence (P13-04, P15-10). Code finds uncaptured 'shall' sentences; one more AI read gets them."""
    from speccheck import s1_compliance as s1
    from speccheck.schemas import SpecExtraction
    seen = []

    class FakeLLM:
        def extract(self, prompt, schema):
            seen.append(prompt)
            if "SECOND LOOK" not in prompt:
                return SpecExtraction(equipment_type="generator", spec_style="other", requirements=[])
            reqs = []
            if "Power Secure" in prompt:
                reqs.append(Requirement(req_id="", parameter="acceptable manufacturers", operator="one_of",
                                        value_text="Power Secure|Cummins|Caterpillar",
                                        citation={"doc_id": "x", "page": 76, "quote":
                                                  "The engine-generator set manufacturers shall be Power Secure, "
                                                  "Cummins, or Caterpillar."}))
            return SpecExtraction(equipment_type="generator", spec_style="other", requirements=reqs)
    spec = s1.extract_spec(D / "specs/spec_generator_us_faypwc.pdf", FakeLLM(), "generator")
    assert any(r.parameter == "acceptable manufacturers" for r in spec.requirements)
    second = [p for p in seen if "SECOND LOOK" in p]
    assert second and "--- PAGE 77 ---" in "".join(second) and "PMG" in "".join(second)
    assert all(len(p) < len(s1.SPEC_INSTRUCTIONS) + len(s1.RECALL_NOTE) + s1.SPEC_CHUNK_CHARS + 2000 for p in second)


def test_covered_sentences_are_not_read_again():
    from speccheck.s1_compliance import uncovered_sentences
    from speccheck.pdf_reader import Page
    t = "The alternator shall be brushless.\nThe enclosure shall be painted green. Training shall be provided."
    pg = [Page(doc_id="s", page=5, text=t, raw_text=t)]
    have = [_req("R1", "alternator type", "present", "The alternator shall be brushless", 5)]
    got = [s for _, s in uncovered_sentences(pg, have)]
    assert got == ["The enclosure shall be painted green."]      # training is a contractor duty: not re-read



# ---- B's real-page pairs P17 (Cummins C150N6 record) and P18 (Cat D200 GC) ----

def _f(r, verdict="complies"):
    from speccheck.schemas import Finding, GateResult
    return Finding(requirement=r, product_fact=None, verdict=verdict, explanation="x",
                   gate=GateResult(citations_verified=True, confidence=0.8, passed=True, reasons=[]))


def test_bom_without_feature_code_header_and_its_next_page_are_read():
    from speccheck.s1_docrules import bom_codes, bom_lines
    lines = bom_lines(pages("c150"))
    assert {p for p, _, _ in lines} == {2, 3} and {"B943-2", "D041-2", "KV45-2"} <= bom_codes(pages("c150"))


def test_p17_06_bom_feature_code_picks_the_table_column():
    from speccheck.s1_docrules import _rule_option_column
    r = _req("R6", "alternator surge capability", ">=", "Alternator surge capability shall be not less than 155 kW.", 1,
             value=155, unit="kW")
    o = _rule_option_column(r, _f(r, "deviates"), pages("c150"), pages("ng150"), "c150")
    assert o.verdict == "complies" and o.product_fact.value == 156 and o.gate.citations_verified   # not 152


def test_p17_05_footnote_condition_not_in_the_bom_is_a_deviation():
    from speccheck.s1_docrules import _rule_footnote_condition
    r = _req("R5", "governor regulation class", "==",
             "Governor regulation shall meet ISO 8528 Part 1, performance class G3.", 1,
             vt="ISO 8528 Part 1, performance class G3")
    o = _rule_footnote_condition(r, _f(r), pages("c150"), pages("ng150"), "c150")
    assert o.verdict == "deviates" and "Normal Duty" in o.product_fact.citation.quote


def test_p17_08_breaker_percent_rating_from_the_bom():
    from speccheck.s1_docrules import _rule_breaker_percent
    r = _req("R8", "generator main circuit breaker", "present",
             "The generator main circuit breaker shall be 100 percent rated.", 1,   # spec text as rewritten Dec 1
             vt="100 percent rated")
    o = _rule_breaker_percent(r, _f(r), pages("c150"), pages("ng150"), "c150")
    assert o.verdict == "deviates" and "80%" in o.product_fact.citation.quote


def test_p17_10_referenced_section_missing_also_blocks_missing():
    from speccheck.s1_docrules import _rule_referenced_section
    r = _req("R10", "warranty", "present", "Provide the warranty specified in Section 01 78 36, Warranties.", 1)
    assert _rule_referenced_section(r, _f(r, "missing"), pages("ng150")).verdict == "needs_review"


def test_p18_01_two_ratings_in_one_submittal_go_to_review():
    from speccheck.s1_docrules import _rule_rating_conflict
    r = _req("R1", "rated standby power", ">=", "The generator set shall be rated 200 kW standby at 60 Hz.", 1,
             value=200, unit="kW")
    o = _rule_rating_conflict(r, _f(r), pages("d200"), pages("dsl200"), "d200")
    assert o.verdict == "needs_review" and "400kw" in o.product_fact.citation.quote and "200kw" in o.explanation
    dfek = _rule_rating_conflict(r, _f(r), pages("dfek"), pages("dsl200"), "dfek")
    assert dfek is None                                    # 'CSDG – 500kw' twice: no conflict


def test_p18_02_doubled_letters_in_two_column_text():
    assert "D200 GC 250 kVA, 200 ekW EPA TIER III" in pages("d200")[5].text


def test_p16_31_bom_line_with_input_and_output_voltages_decides_nothing():
    from speccheck.pdf_reader import Page
    from speccheck.s1_docrules import _rule_bom_number
    t = ("BILL OF MATERIALS\nA331-2 Duty Rating-Standby 1\nA333-2 Battery Charger-20Amp, 120/208/240VAC, 12/24V, "
         "50/60Hz 1\nA334-2 x 1\nA335-2 y 1\nA336-2 z 1")
    sub = [Page(doc_id="d", page=1, text=t, raw_text=t)]
    q = "with voltage ranging from 105- to 264-V rms."
    spec = [Page(doc_id="s", page=1, text=q, raw_text=q)]
    r = _req("R149", "battery charger AC input voltage range", "range", q, 1, value=105, unit="V rms")
    r.value_max = 264
    assert _rule_bom_number(r, _f(r, "needs_review"), sub, spec, "d") is None


def test_p16_16_dc_control_voltage_never_judges_an_ac_heater_voltage():
    from speccheck.pdf_reader import Page
    q = "suitable for operation on 208 volts AC."
    spec = [Page(doc_id="s", page=1, text=q, raw_text=q)]
    t = "Coolant Heater - 208/240/480 Volts AC, Below 40F Ambient Temperature\\nOperating voltage 6.5 - 31 VDC"
    sub = [Page(doc_id="d", page=1, text=t, raw_text=t)]
    r = _req("R30", "engine jacket heater voltage", "==", q, 1, value=208, unit="V")
    f = _fact("control operating voltage", "6.5 - 31 VDC", "Operating voltage 6.5 - 31 VDC", 1, value=6.5, unit="VDC")
    f.value_max = 31
    o = _decide(r, _Match(req_id="R30", fact_ids=[0], judgement="unclear", reason="x", product_value=6.5,
                          product_value_max=31, product_unit="VDC"), [f], spec, sub)
    assert o.verdict != "deviates"
