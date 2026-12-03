"""S1 document rules (s1_docrules.py) on the real P13-P15 PDFs (FayPWC spec; Cummins DFEK package, S-1582, Cat D500 GC).
Quotes are copied from eval/dev_labels.csv. No AI calls: each rule reads the document itself."""
from pathlib import Path

import pytest

from speccheck.pdf_reader import read_pdf
from speccheck import s1_docrules as D
from speccheck.s1_compliance import _decide, _Match, _same_index_units, equipment_of, scope_pages
from speccheck.schemas import Finding, GateResult, ProductFact, Requirement

P = {"spec": Path("data/specs/spec_generator_us_faypwc.pdf"),
     "dfek": Path("data/submittals/ds_generator_cummins_dfek_submittal_60hz.pdf"),
     "s1582": Path("data/submittals/ds_generator_cummins_s1582_60hz.pdf"),
     "cat": Path("data/submittals/ds_generator_cat_d500gc_60hz.pdf")}
pytestmark = pytest.mark.skipif(not all(p.exists() for p in P.values()), reason="P13-P15 PDFs missing")
_pages: dict = {}


def pg(k):
    if k not in _pages:
        _pages[k] = read_pdf(P[k])
    return _pages[k]


def R(param, op, quote, page, value=None, unit=None, text=None):
    return Requirement(req_id="R1", parameter=param, operator=op, value=value, unit=unit, value_text=text,
                       citation={"doc_id": P["spec"].name, "page": page, "quote": quote})


def F(verdict="needs_review", fact=None, reasons=()):
    return Finding(requirement=R("x", "present", "x", 1), product_fact=fact, verdict=verdict, explanation="e",
                   gate=GateResult(citations_verified=True, confidence=0.5, passed=False, reasons=list(reasons)))


def test_section_scoping_reads_only_the_generator_section():
    pages, name = scope_pages(pg("spec"), equipment_of(pg("dfek")))
    assert name.startswith("26 32 13") and [p.page for p in pages] == list(range(68, 93))
    for k in ("s1582", "cat"):
        assert equipment_of(pg(k)) == "generator"


def test_rating_table_row_and_column():
    """P14-01: DFEJ 450 kW standby < 500 kW -> deviates (the DFEK row next to it is 500 kW)."""
    r = R("standby rating per set", ">=", "rated no less than 500kW (standby rating) each", 68, 500, "kW")
    out = D._rule_rating_table(r, "DFEJ", pg("s1582"), pg("spec"), P["s1582"].name)
    assert out.verdict == "deviates" and out.product_fact.value == 450 and out.gate.passed, out
    assert D._rule_rating_table(r, "DFEK", pg("s1582"), pg("spec"), P["s1582"].name).verdict == "complies"


Q_INS = ("Insulation shall be Class F with a temperature rise of no more than 105 degrees C or Class H with a "
         "temperature rise of no more than 125 degrees C")


@pytest.mark.parametrize("doc,expected", [("dfek", "complies"), ("s1582", "complies"), ("cat", "needs_review")])
def test_either_or_requirement(doc, expected):
    """P13-09 (was the false alarm), P14-08: Class H, 125 C -> complies. P15-09: class not stated, 105/130 C -> review."""
    r = R("insulation class and temperature rise", "<=", Q_INS, 77, 105, "°C")
    out = D._rule_either_or(r, F("deviates"), [], pg(doc), pg("spec"), P[doc].name)
    assert out.verdict == expected, (doc, out.explanation)


def test_warranty_from_bill_of_materials():
    """P13-15: 'Genset Warranty-2 Years Base' < 10 years -> deviates. P14-14: only options -> no code verdict."""
    r = R("warranty period", ">=", "shall in no event be for a period of less than ten (10) years or two thousand "
          "(2000) hours of operation", 74, 10, "years")
    assert D._rule_warranty(r, F(), [], pg("dfek"), pg("spec"), P["dfek"].name).verdict == "deviates"
    assert D._rule_warranty(r, F(), [], pg("s1582"), pg("spec"), P["s1582"].name) is None


def test_exclusive_excitation_types():
    """P15-10: 'Excitation S.E AREP', no PMG anywhere -> deviates. DFEK / S-1582 mention PMG -> not code's call."""
    r = R("PMG excitation", "present", "permanent magnet generator (PMG) excitation support system", 77)
    assert D._rule_exclusive_excitation(r, F(), pg("cat"), pg("spec"), P["cat"].name).verdict == "deviates"
    assert D._rule_exclusive_excitation(r, F(), pg("dfek"), pg("spec"), P["dfek"].name) is None


def test_bom_listing_overrides_available_text():
    """P13-08: 'L090-2 Listing-UL 2200' -> complies; S-1582 / Cat have no BOM -> no change (labels: review)."""
    r = R("alternator UL 2200 listing", "present", "The alternator shall have a UL 2200 Listing.", 77)
    assert D._rule_bom_listing(r, F(), pg("dfek"), pg("spec"), P["dfek"].name).verdict == "complies"
    assert D._rule_bom_listing(r, F(), pg("s1582"), pg("spec"), P["s1582"].name) is None


def test_dual_unit_row():
    """P13-06: 'BMEP at set rated load, kPa (psi) 2433.9 (353.0)' -> 353 psi <= 375 psi."""
    r = R("BMEP at rated load", "<=", "Brake mean effective pressure (BMEP) shall not exceed 375 psi at rated load.",
          76, 375, "psi")
    out = D._rule_dual_unit(r, F("missing"), pg("dfek"), pg("spec"), P["dfek"].name)
    assert out.verdict == "complies" and out.product_fact.value == 353
    assert D._rule_dual_unit(r, F("missing"), pg("cat"), pg("spec"), P["cat"].name) is None   # P15-06: missing


def test_alternate_bid_requirement():
    """Tier 4 applies to the alternate bid only; Tier 2 is the base bid (P13-03)."""
    assert D.is_alternate_only(R("emissions", "present", "being EPA Tier 4 Certified", 68), pg("spec"))
    assert not D.is_alternate_only(R("emissions", "present", "being EPA Tier 2 Emissions Compliant", 68), pg("spec"))


def test_standard_here_optional_there():
    """P13-07 kind: 'Frequency regulation Isochronous' (p.6) but 'isochronous governing (optional)' (p.7), no BOM line
    -> review. A Default|Available table on ONE page is not a conflict."""
    r = R("electronic isochronous governor", "present", "governed by an electronic isochronous governor", 77)
    std = ProductFact(parameter="frequency regulation", value_text="Isochronous",
                      citation={"doc_id": P["dfek"].name, "page": 6, "quote": "Isochronous"})
    opt = ProductFact(parameter="optional isochronous governing", value_text="isochronous governing (optional)",
                      citation={"doc_id": P["dfek"].name, "page": 7, "quote": "and isochronous governing (optional)."})
    out = D._rule_standard_vs_option(r, F("complies", std), [std], [std, opt], pg("dfek"), pg("spec"))
    assert out.verdict == "needs_review" and "option" in out.explanation
    same_page = opt.model_copy(update={"citation": std.citation})
    assert D._rule_standard_vs_option(r, F("complies", std), [std], [std, same_page], pg("dfek"), pg("spec")) is None


@pytest.mark.parametrize("req_text,prod,doc", [("480VAC|600VAC", "255/440 • 277/480", "s1582"),
                                               ("480VAC|600VAC", "480V & 600V", "cat")])
def test_one_of_voltage_alternatives(req_text, prod, doc):
    """P14-02 / P15-02: '480VAC or 600VAC' vs offered voltage list -> complies (was review; one way was deviates)."""
    r = R("output voltage", "one_of", "The engine-generator sets shall have a 480VAC or 600VAC output", 68,
          text=req_text, unit="V")
    f = ProductFact(parameter="available voltages", value_text=prod,
                    citation={"doc_id": P[doc].name, "page": 1, "quote": prod})
    out = _decide(r, _Match(req_id="R1", fact_ids=[0], judgement="unclear", reason="r", product_value_text=prod),
                  [f], pg("spec"), pg(doc))
    assert out.verdict != "deviates" and "offered configuration" in " ".join(out.gate.reasons), out


def test_dimensionless_index_ignores_stray_percent():
    """P13-13 / P14-12: 'TIF shall be less than 50' vs 'TIF < 50% per NEMA MG1-22.43' -> same number."""
    r = R("telephone influence factor", "<=", "The Telephone Influence Factor (TIF) shall be less than 50.", 77, 50)
    f = ProductFact(parameter="telephone influence factor (TIF)", value=50, unit="%", value_text="< 50%",
                    citation={"doc_id": P["dfek"].name, "page": 6, "quote": "Telephone influence factor (TIF)"})
    m = _Match(req_id="R1", fact_ids=[0], judgement="complies", reason="r", product_value=50, product_unit="%")
    r2, m2, f2 = _same_index_units(r, m, [f])
    out = _decide(r2, m2, f2, pg("spec"), pg("dfek"))
    assert out.verdict == "complies", out


# ---- real AI answers from scripts/debug_req.py (Sun Nov 29 14:27) ----

def test_tif_unit_written_as_index_name():
    """P13-13 / P14-12: the AI wrote the requirement unit as 'TIF' and the product as '< 50%' -> same number, complies."""
    r = R("telephone influence factor", "<=", "The Telephone Influence Factor (TIF) shall be less than 50.", 77, 50, "TIF")
    f = ProductFact(parameter="telephone influence factor (TIF)", value_text="< 50% per NEMA MG1-22.43",
                    citation={"doc_id": P["dfek"].name, "page": 6, "quote": "< 50% per NEMA MG1-22.43"})
    m = _Match(req_id="R58", fact_ids=[56], judgement="complies", reason="r", product_value=50.0,
               product_value_text="< 50% per NEMA MG1-22.43", product_unit="%")
    r2, m2, f2 = _same_index_units(r, m, [f])
    out = _decide(r2, m2, f2, pg("spec"), pg("dfek"))
    assert out.verdict == "complies", out


def test_code_does_not_overrule_unsure_ai_with_another_quantity():
    """P15-18 (trap): radiator ambient 105 F; the AI linked 'combustion air inlet temperature 49 C' and said unclear.
    Code must NOT turn that into complies (the sheet says 'consult your Cat dealer')."""
    r = R("ambient temperature for radiator cooling capability", "==",
          "at 105°F outside ambient air with 50% ethylene glycol coolant", 81, 105, "degrees F")
    f = ProductFact(parameter="maximum allowable combustion air inlet temperature", value=49.0, unit="°C",
                    value_text="49°C 120° F", citation={"doc_id": P["cat"].name, "page": 1,
                                                         "quote": "Maximum allowable combustion air inlet temperature 49°C 120° F"})
    m = _Match(req_id="R91", fact_ids=[24], judgement="unclear", reason="different parameter")
    out = _decide(r, m, [f], pg("spec"), pg("cat"))
    # stopped by the site-condition guard (the line does not name the radiator) or by the same-quantity check
    assert out.verdict == "needs_review" and any("not the same quantity" in x or "does not name the radiator" in x
                                                 for x in out.gate.reasons), out
    # the same quantity (DFEK bill of materials radiator line) may still be overruled to complies
    f2 = ProductFact(parameter="engine cooling radiator ambient", value=50, unit="C",
                     value_text="Radiator, 50C Ambient",
                     citation={"doc_id": P["dfek"].name, "page": 4, "quote": "E074-2 Engine Cooling-Radiator, 50C Ambient 1"})
    out2 = _decide(r, m.model_copy(update={"fact_ids": [0]}), [f2], pg("spec"), pg("dfek"))
    assert out2.verdict == "complies", out2


def test_one_verified_quote_is_enough():
    """P13-03: Tier 2 is on a verified BOM line; a second linked quote (p.9) was not found on its page.
    With the unverifiable extra quote set aside, the row is decided on the verified one."""
    from speccheck.citations import verify_citation
    r = R("emissions compliance (base bid)", "present", "being EPA Tier 2 Emissions Compliant", 68,
          text="EPA Tier 2 Emissions Compliant")
    good = ProductFact(parameter="emission certification",
                       value_text="Emission Certification, EPA, Tier 2, NSPS CI Stationary Emergency",
                       citation={"doc_id": P["dfek"].name, "page": 4,
                                 "quote": "L170-2 Emission Certification, EPA, Tier 2, NSPS CI Stationary Emergency 1"})
    assert verify_citation(good.citation, pg("dfek")).verified
    m = _Match(req_id="R6", fact_ids=[3], judgement="complies", reason="Tier 2", product_value_text="Tier 2")
    out = _decide(r, m, [good], pg("spec"), pg("dfek"))
    assert out.verdict == "complies", out


def test_tier4_alternate_section_heading():
    """R184 'achieve EPA Tier IV Certified emissions' sits under '2.17 ... (ALTERNATE BID ONLY)': never a deviation."""
    r = R("emissions standard", "present", "Provide all equipment required to achieve EPA Tier IV Certified emissions.", 87)
    assert D.is_alternate_only(r, pg("spec"))


# ---- cautious dev rows (from scripts/debug_rows.py, Sun Nov 29 21:55) ----
D2 = Path("data")


def _pp(rel):
    k = "x_" + rel
    if k not in _pages:
        _pages[k] = read_pdf(D2 / rel)
    return _pages[k]


def test_short_circuit_mva_vs_printed_ka():
    """P05-04: 31 MVA at 415 V = 43.1 kA; sheet '200kA up to 480V, 100kA up to 600V' -> lowest kA (100) >= 43.1.
    Never the continuous amps ('2000A to 12,000A')."""
    r = Requirement(req_id="R146", parameter="short circuit withstand level", operator=">=", value=31, unit="MVA",
                    citation={"doc_id": "spec_switchgear_in_iitk.pdf", "page": 49,
                              "quote": "short circuit level withstand of 31 MVA at 415 volts"})
    doc = "ds_switchboard_iem_ul891.pdf"
    f2 = ProductFact(parameter="switchboard rating", value_text="Through 12,000A, 200kA up to 480V, 100kA up to 600V",
                     citation={"doc_id": doc, "page": 1, "quote": "Switchboard ratings through 12,000A, 200kA up to 480V, 100kA up to 600V"})
    f30 = ProductFact(parameter="UL 100kA rating at 600V", value_text="100kA at 600V from 2000A to 12,000A ratings",
                      citation={"doc_id": doc, "page": 2, "quote": "UL 100kA at 600V from 2000A to 12,000A"})
    m = _Match(req_id="R146", fact_ids=[2, 30], judgement="unclear", reason="r", product_unit="kA")
    out = _decide(r, m, [f2, f30], _pp("specs/spec_switchgear_in_iitk.pdf"), _pp("submittals/" + doc))
    assert out.verdict == "complies", out


def test_munsell_written_with_decimal():
    """P07-06: '7.0 GY 3.29/1.5' is the same Munsell colour as '7GY3.29/1.5'."""
    r = Requirement(req_id="R39", parameter="top coat color", operator="==",
                    value_text="semi-gloss Munsell 7GY3.29/1.5, pad-mount green",
                    citation={"doc_id": "spec_transformer_us_snopud.pdf", "page": 3,
                              "quote": "The top coat color of paint shall be semi-gloss Munsell Number 7GY3.29/1.5, pad-mount green."})
    doc = "ds_transformer_cws_750kva_60hz.pdf"
    f = ProductFact(parameter="finish", value_text="Munsell 7.0 GY 3.29/1.5 Bell Green",
                    citation={"doc_id": doc, "page": 1, "quote": "3.4 Finish Munsell 7.0 GY 3.29/1.5 Bell Green"})
    m = _Match(req_id="R39", fact_ids=[20], judgement="unclear", reason="gloss level not stated")
    out = _decide(r, m, [f], _pp("specs/spec_transformer_us_snopud.pdf"), _pp("submittals/" + doc))
    assert out.verdict == "complies", out


def test_option_about_another_property_is_not_a_conflict():
    """P12-12: 'Sill: Removable (five bolts)' (p.4) vs an Available-column sill option about COLOUR (p.5): no conflict."""
    r = Requirement(req_id="R41", parameter="sill", operator="present",
                    value_text="removable to permit sliding of the transformer unit on or off the pad",
                    citation={"doc_id": "spec_transformer_us_columbus.pdf", "page": 4,
                              "quote": "The sill shall be removable to permit sliding of the transformer unit on or off the pad"})
    std = ProductFact(parameter="sill", value_text="Removable (five bolts).",
                      citation={"doc_id": "e", "page": 4, "quote": "Removable (five bolts)."})
    opt = ProductFact(parameter="optional sill", value_text="Gray or Tan color, hybrid (stainless",
                      citation={"doc_id": "e", "page": 5, "quote": "Gray or Tan color, hybrid (stainless"})
    assert D._rule_standard_vs_option(r, F("complies", std), [std], [std, opt], [], []) is None


def test_ai_reads_end_of_offered_range_code_wins():
    """P12-03: '<= 14400 V'; ERMCO offers 2.4 through 35 kV; the AI said deviates because '35 kV exceeds'.
    Code compares the whole offered range: complies (confirm the rating on the order)."""
    E = "ds_transformer_ermco_padmount.pdf"
    prim = ProductFact(parameter="primary voltage range", value_text="2.4 through 35 kV (150 kV BIL)",
                       citation={"doc_id": E, "page": 3, "quote": "primary voltages 2.4 through 35 kV (150 kV BIL)"})
    r = Requirement(req_id="R6", parameter="primary voltage", operator="<=", value=14400, unit="V",
                    citation={"doc_id": "spec_transformer_us_columbus.pdf", "page": 1,
                              "quote": "with primary voltages of 14,400 V Delta and below"})
    m = _Match(req_id="R6", fact_ids=[6], judgement="deviates", reason="35 kV exceeds", product_value=35.0,
               product_value_max=35.0, product_unit="kV")
    out = _decide(r, m, [prim], _pp("specs/spec_transformer_us_columbus.pdf"), _pp("submittals/" + E))
    assert out.verdict == "complies" and out.gate.passed, out


def test_bom_number_selects_the_radiator():
    """P13-18: BOM 'E074-2 Engine Cooling-Radiator, 50C Ambient' (122 F) covers the 105 F site ambient; the catalog's
    standard 40 C radiator is not the offer. S-1582 / Cat have no BOM: no change."""
    r = R("ambient temperature for radiator cooling capability", "==",
          "at 105°F outside ambient air with 50% ethylene glycol coolant", 81, 105, "degrees F")
    assert D._rule_bom_number(r, F("needs_review"), pg("dfek"), pg("spec"), P["dfek"].name).verdict == "complies"
    assert D._rule_bom_number(r, F("needs_review"), pg("cat"), pg("spec"), P["cat"].name) is None


def test_warranty_only_as_options_is_review():
    """P14-14: S-1582 lists '2 year standby ... warranty', '10 year major components warranty' as options -> review.
    P15-15: Cat prints no warranty term -> stays missing."""
    w = R("warranty period", ">=", "shall in no event be for a period of less than ten (10) years or two thousand "
          "(2000) hours of operation", 74, 10, "years")
    assert D._rule_warranty(w, F("missing"), [], pg("s1582"), pg("spec"), P["s1582"].name).verdict == "needs_review"
    assert D._rule_warranty(w, F("missing"), [], pg("cat"), pg("spec"), P["cat"].name) is None


def test_agency_compliance_stated():
    """P07-03: '2016 DOE Compliant' meets 'the efficiency requirements of the U.S. Department of Energy'.
    Guard: 'EPA Tier 4 compliant' never meets 'EPA Tier 2'."""
    r = Requirement(req_id="R9", parameter="efficiency", operator="present",
                    value_text="meets DOE efficiency requirements (10 CFR Part 431)",
                    citation={"doc_id": "spec_transformer_us_snopud.pdf", "page": 2,
                              "quote": "Transformers shall meet the efficiency requirements of the U.S. Department of Energy"})
    doc = "ds_transformer_cws_750kva_60hz.pdf"
    f = ProductFact(parameter="efficiency", value_text="2016 DOE Compliant",
                    citation={"doc_id": doc, "page": 1, "quote": "2.7 Efficiency 2016 DOE Compliant"})
    out = D._rule_agency_compliant(r, F("needs_review", f, ["text requirement judged by AI"]), [f],
                                   _pp("specs/spec_transformer_us_snopud.pdf"), _pp("submittals/" + doc))
    assert out.verdict == "complies"
    e = R("emissions", "present", "being EPA Tier 2 Emissions Compliant", 68, text="EPA Tier 2 Emissions Compliant")
    f4 = ProductFact(parameter="emissions", value_text="EPA Tier 4 Final compliant",
                     citation={"doc_id": "d", "page": 1, "quote": "EPA Tier 4 Final compliant"})
    assert D._rule_agency_compliant(e, F("needs_review", f4, ["text requirement judged by AI"]), [f4], [], []) is None


def test_plant_level_requirement_never_deviates():
    """FayPWC R4/R5 (seen in the uncached run): 'total generation capacity >= 3000 kW' and 'with any single set out of
    service >= 2500 kW' were marked deviates against one set's 500 kW. A plant-level requirement goes to a person."""
    rows = [("total generation capacity (standby)", "total standby generation capacity of not less than 3000kW", 3000),
            ("generation capacity with any single set out of service (standby)", "shall not be less than 2500kW", 2500)]
    for param, quote, v in rows:
        r = R(param, ">=", quote, 68, v, "kW")
        f = F("deviates")
        out = D.apply_doc_rules(r, f, [], [], pg("s1582"), pg("spec"), "DFEJ", P["s1582"].name)
        assert out.verdict == "needs_review" and any("plant-level" in x for x in out.gate.reasons), out
        assert D._rule_rating_table(r, "DFEJ", pg("s1582"), pg("spec"), P["s1582"].name) is None
    per_set = R("generator set rating per unit", ">=", "rated no less than 500kW (standby rating) each", 68, 500, "kW")
    assert not D.is_plant_level(per_set)
    assert not D.is_plant_level(R("total harmonic distortion", "<=", "THD shall not exceed 5%", 77, 5, "%"))


def test_llm_fresh_switch_beats_env_file(monkeypatch):
    """.env is loaded with override=True, so 'set LLM_CACHE=0' in the terminal is ignored. LLM_FRESH=1 is never in .env:
    it turns saved answers off for cost measurements and held-out runs."""
    import importlib
    import speccheck.llm as L
    monkeypatch.setenv("LLM_FRESH", "1")
    monkeypatch.delenv("LLM_RUN_CACHE", raising=False)   # a resumable fresh run in this terminal must not leak in
    importlib.reload(L)
    assert L.USE_CACHE is False
    monkeypatch.setenv("LLM_FRESH", "0")
    importlib.reload(L)
