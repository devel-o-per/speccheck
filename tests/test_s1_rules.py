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