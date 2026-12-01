"""S1 rules that read a document line themselves: warranty start, breaker percent rating, silencer grades, usable
capacity, roof slope, counts written as words, items named with the spec's own words, negative lines in table rows,
the submittal's exception list, finish-coat material and labelled test durations.
Every quote is copied from a real dev document (SCF spec + Cummins DQFAC package, synthetic test specs + Cummins
C150N6, Cat D200 GC and Kohler 600REOZVB pages, FayPWC spec + Cummins DFEK package). No AI calls."""
from pathlib import Path

import pytest

from speccheck import s1_docrules as D
from speccheck.pdf_reader import Page, read_pdf
from speccheck.s1_compliance import _decide, _Match
from speccheck.schemas import Finding, GateResult, ProductFact, Requirement

DOCS = {"scf": Path("data/specs/spec_generator_us_scf_vnpcc.pdf"),
        "dqfac": Path("data/submittals/ds_generator_cummins_dqfac_scf_submittal.pdf"),
        "ng150": Path("data/specs/spec_synthetic_generator_ng150.pdf"),
        "c150": Path("data/submittals/ds_generator_cummins_c150n6_csdg_record.pdf"),
        "dsl600": Path("data/specs/spec_synthetic_generator_diesel600.pdf"),
        "kohler": Path("data/submittals/ds_generator_kohler_600reozvb_ellington_submittal.pdf"),
        "faypwc": Path("data/specs/spec_generator_us_faypwc.pdf"),
        "dfek": Path("data/submittals/ds_generator_cummins_dfek_submittal_60hz.pdf")}
pytestmark = pytest.mark.skipif(not all(p.exists() for p in DOCS.values()), reason="dev PDFs missing")
_pages: dict = {}


def pg(k):
    if k not in _pages:
        _pages[k] = read_pdf(DOCS[k])
    return _pages[k]


def R(doc, page, quote, param, op, value=None, unit=None, text=None, rid="R1"):
    return Requirement(req_id=rid, parameter=param, operator=op, value=value, unit=unit, value_text=text,
                       citation={"doc_id": DOCS[doc].name, "page": page, "quote": quote})


def fact(doc, page, quote, param, value=None, unit=None, text=None):
    return ProductFact(parameter=param, value=value, unit=unit, value_text=text,
                       citation={"doc_id": DOCS[doc].name, "page": page, "quote": quote})


def F(req, verdict="needs_review", conf=0.4, reasons=()):
    return Finding(requirement=req, verdict=verdict, explanation="e",
                   gate=GateResult(citations_verified=True, confidence=conf, passed=verdict != "needs_review",
                                   reasons=list(reasons)))


def m(**kw):
    base = dict(req_id="R1", fact_ids=[0], judgement="deviates", reason="r")
    base.update(kw)
    return _Match(**base)


def page(doc_id, no, text):
    return Page(doc_id=doc_id, page=no, text=text, raw_text=text)


# --- warranty start -------------------------------------------------------------------------------------------

def test_warranty_start_tied_to_ship_date_deviates_from_commissioning():
    spec, sub = pg("scf"), pg("dqfac")
    period = R("scf", 3, "for a period of five years or 1,500 hours from the date of generator commissioning, "
               "whichever occurs first.", "warranty period", ">=", 5, "years")
    new = D.warranty_start_requirements([period], spec, DOCS["scf"].name)
    assert len(new) == 1 and new[0].parameter == "warranty start date" and "commissioning" in new[0].value_text
    out = D._rule_warranty_start(new[0], F(new[0]), sub, spec, DOCS["dqfac"].name)
    assert out.verdict == "deviates" and out.product_fact.citation.page == 108, out
    assert "ship date" in out.product_fact.citation.quote and out.gate.citations_verified


def test_warranty_start_from_delivery_is_a_question_and_dispatch_clause_adds_nothing():
    spec = pg("faypwc")
    period = R("faypwc", 74, "shall in no event be for a period of less than ten (10) years or two thousand (2000) "
               "hours of operation", "warranty period", ">=", 10, "years")
    new = D.warranty_start_requirements([period], spec, DOCS["faypwc"].name)
    assert len(new) == 1 and "delivery" in new[0].value_text
    assert D._rule_warranty_start(new[0], F(new[0]), pg("dfek"), spec, DOCS["dfek"].name).verdict == "needs_review"
    # the spec itself lets the warranty run from dispatch: no start-date requirement (AIIMS p.77 wording)
    aiims = [page("spec_generator_in_aiims.pdf", 77, "2. The warrantee for the DG set shall be for two year from the "
                  "date of successful commissioning or 24 months from the date of dispatch whichever is earlier.")]
    w = Requirement(req_id="R1", parameter="warranty period", operator=">=", value=2, unit="years",
                    citation={"doc_id": "spec_generator_in_aiims.pdf", "page": 77,
                              "quote": "The warrantee for the DG set shall be for two year"})
    assert D.warranty_start_requirements([w], aiims, "spec_generator_in_aiims.pdf") == []


# --- breaker percent rating ------------------------------------------------------------------------------------

def test_breaker_percent_rating_added_only_when_no_requirement_holds_it():
    spec, sub = pg("ng150"), pg("c150")
    q = "Provide a 225 A, 3-pole generator main circuit breaker, 100 percent rated."
    amps = R("ng150", 1, q, "generator main circuit breaker current", "==", 225, "A", rid="R13")
    poles = R("ng150", 1, "Provide a 225 A, 3-pole generator main circuit breaker", "generator main circuit breaker poles",
              "==", 3, rid="R14")
    rating = R("ng150", 1, "3-pole generator main circuit breaker, 100 percent rated.",
               "generator main circuit breaker rating", "==", 100, "percent", rid="R15")
    new = D.breaker_percent_requirements([amps, poles], spec, DOCS["ng150"].name)
    assert len(new) == 1 and new[0].value == 100 and new[0].unit == "%"
    out = D._rule_breaker_percent(new[0], F(new[0]), sub, spec, DOCS["c150"].name)
    assert out.verdict == "deviates" and "80%" in out.product_fact.citation.quote, out
    assert D.breaker_percent_requirements([amps, poles, rating], spec, DOCS["ng150"].name) == []
    # requirements for the breaker's poles or amps stay about poles and amps
    assert D._rule_breaker_percent(poles, F(poles, "complies", 0.95), sub, spec, DOCS["c150"].name) is None
    assert D._rule_breaker_percent(amps, F(amps, "complies", 0.95), sub, spec, DOCS["c150"].name) is None


def test_deviation_read_from_the_order_is_marked():
    assert "breaker percent rating read from the BOM (checked by code)" in D.ORDER_REASONS
    assert "configuration line says NOT provided (checked by code)" in D.ORDER_REASONS
    assert "listed in the submittal's exceptions (checked by code)" in D.ORDER_REASONS


# --- _decide: silencer grades, usable capacity, slope, counts, item names --------------------------------------

def test_different_silencer_grade_names_go_to_review():
    r = R("scf", 9, "One (1) Interior, Hospital Plus Grade, mild steel, rectangular silencer with 90",
          "exhaust silencer type", "present", text="One (1) Interior, Hospital Plus Grade, mild steel, rectangular "
          "silencer with 90 degree elbow")
    f = fact("dqfac", 86, "Supply and install a super critical muffler inside the enclosure c/w mounting bands, "
             "discharge pipe with a rain-cap.", "muffler", text="Super critical muffler inside the enclosure")
    out = _decide(r, m(), [f], pg("scf"), pg("dqfac"))
    assert out.verdict == "needs_review" and any("silencer grades" in x for x in out.gate.reasons), out


def test_usable_gallons_compared_and_usable_vs_total_not():
    r = R("scf", 8, "2,330 useable gallons capacity providing 36 hours of generator run time at 100% nameplate",
          "sub-base tank useable capacity", ">=", 2330, "gallons")
    f = fact("dqfac", 85, "Sub-base Tank: 2,230 US usable gallon UL142, 20\" deep double wall fuel tank with a 2” "
             "containment lip", "sub-base tank capacity", text="2,230 US usable gallon UL142")
    out = _decide(r, m(product_value=2230, product_unit="US usable gallon"), [f], pg("scf"), pg("dqfac"))
    assert out.verdict == "deviates" and out.gate.passed, out
    total = f.model_copy(update={"value_text": "2,230 gallon UL142", "parameter": "sub-base tank"})
    total = total.model_copy(update={"citation": total.citation.model_copy(update={"quote": "2,230 US"})})
    out = _decide(r, m(product_value=2230, product_unit="gallon"), [total], pg("scf"), pg("dqfac"))
    assert out.verdict == "needs_review", out


def test_roof_peak_is_the_same_kind_as_roof_slope():
    r = R("scf", 6, "The roof shallbe shed type and sloped 2” in one direction as shown on the Drawings.",
          "roof slope", "==", 2, "in", text="shed type, sloped 2 in one direction")
    f = fact("dqfac", 85, "Roof has a 1\" peak to minimize ponding of water.", "roof peak",
             text="1\" peak to minimize ponding of water")
    out = _decide(r, m(product_value=1, product_unit="in"), [f], pg("scf"), pg("dqfac"))
    assert out.verdict == "deviates" and out.gate.passed, out


def test_count_written_as_a_word_is_compared():
    r = R("scf", 7, "A minimum of three interior duplex receptacles", "interior duplex receptacles", ">=", 3,
          text="minimum of three interior duplex receptacles")
    f = fact("dqfac", 86, "Two interior duplex receptacles.", "interior receptacles",
             text="Two interior duplex receptacles")
    out = _decide(r, m(product_value=2, product_unit="receptacles"), [f], pg("scf"), pg("dqfac"))
    assert out.verdict == "deviates" and out.gate.passed, out


def test_fact_named_with_the_spec_words_is_the_same_item():
    r = R("scf", 8, "Two (2) 4.8kW Electric Fan Forced unit heaters shall be provided with built-in thermostats",
          "electric unit heater capacity", "==", 4.8, "kW",
          text="Two (2) 4.8kW Electric Fan Forced unit heaters with built-in thermostats")
    f = fact("dqfac", 86, "Two 4.5 KW fan forced heater with thermostats.", "fan forced heaters",
             text="Two 4.5 KW fan forced heater with thermostats")
    out = _decide(r, m(product_value=4.5, product_unit="KW"), [f], pg("scf"), pg("dqfac"))
    assert out.verdict == "deviates" and out.gate.passed, out


# --- negative lines in table rows ------------------------------------------------------------------------------

def test_negative_line_in_a_table_row():
    """Cat D200 GC p.4 is a picture; vision reads it as 'qty | description' rows."""
    sub = [page("ds_generator_cat_d200gc_csdg_submittal.pdf", 4,
                "1 | 400A LSI 100% RATED BREAKER\n1 | NO 2ND CIRCUIT BREAKER\n1 | NEUTRAL BAR 400A")]
    spec = [page("spec_synthetic_generator_diesel200.pdf", 1,
                 "F. Provide a 400 A, 100 percent rated main circuit breaker with LSI trip unit.\n"
                 "H. Provide a second generator circuit breaker for a load bank connection.")]
    second = Requirement(req_id="R11", parameter="generator circuit breaker for load bank connection", operator="present",
                         value_text="second generator circuit breaker for a load bank connection",
                         citation={"doc_id": spec[0].doc_id, "page": 1,
                                   "quote": "Provide a second generator circuit breaker for a load bank connection."})
    out = D._rule_negative_line(second, F(second), sub, spec, sub[0].doc_id)
    assert out.verdict == "deviates" and "NO 2ND CIRCUIT BREAKER" in out.product_fact.citation.quote, out
    main = Requirement(req_id="R9", parameter="main circuit breaker rating", operator="==", value=400, unit="A",
                       citation={"doc_id": spec[0].doc_id, "page": 1,
                                 "quote": "Provide a 400 A, 100 percent rated main circuit breaker with LSI trip unit."})
    assert D._rule_negative_line(main, F(main, "complies", 0.95), sub, spec, sub[0].doc_id) is None


# --- the submittal's exception list ------------------------------------------------------------------------------

def test_exception_list_items_are_read():
    items = D.exception_items(pg("dqfac"))
    refs = [i[1] for i in items]
    assert refs == ["2.04.I.6", "2.04.K.1", "2.05.A"], items
    assert "PLC ventilation panel not included" in items[0][2]


def test_not_included_exception_adds_the_spec_line_and_deviates():
    new = D.exception_findings([], [], pg("scf"), pg("dqfac"), DOCS["dqfac"].name, 300)
    assert len(new) == 1, new
    f = new[0]
    assert f.verdict == "deviates" and f.gate.passed and f.requirement.req_id == "R300"
    assert "PLC Based Ventilation Control Panel" in f.requirement.citation.quote and f.requirement.citation.page == 8
    assert "2.04.I.6" in f.product_fact.citation.quote


def test_declared_change_exception_only_sends_complies_to_review():
    r = R("scf", 8, "Temperature controls shall be provided to operate electric unit heaters and generator dampers.",
          "temperature control system", "present")
    done = F(r, "complies", 0.8)
    D.exception_findings([r], [done], pg("scf"), pg("dqfac"), DOCS["dqfac"].name, 300)
    assert done.verdict == "needs_review" and any("exceptions" in x for x in done.gate.reasons), done


# --- finish coat material ----------------------------------------------------------------------------------------

def test_finish_coat_of_another_material_deviates():
    fin = R("scf", 6, "Finish coat two-part aliphatic urethane to 2.0 to 4.0 mils dft.",
            "enclosure finish coat dry film thickness", "range", 2.0, "mils dft", text="two-part aliphatic urethane")
    out = D._rule_coating_material(fin, F(fin, "missing", 0.8), pg("dqfac"), pg("scf"), DOCS["dqfac"].name)
    assert out.verdict == "deviates" and "polysiloxane" in out.product_fact.citation.quote, out
    primer = R("scf", 6, "Prime with two-part epoxy primer to 2.0 to 4.0 mils dft.", "enclosure primer dry film "
               "thickness", "range", 2.0, "mils dft", text="two-part epoxy primer")
    assert D._rule_coating_material(primer, F(primer, "missing", 0.8), pg("dqfac"), pg("scf"),
                                    DOCS["dqfac"].name) is None


# --- labelled test duration and the recall verbs -----------------------------------------------------------------

def test_labelled_test_hours_line_is_compared():
    r = R("dsl600", 1, "Perform a field load bank test of at least 4 hours at the site.",
          "field load bank test duration", ">=", 4, "hours")
    out = D._rule_labelled_duration(r, F(r), pg("kohler"), pg("dsl600"), DOCS["kohler"].name)
    assert out.verdict == "deviates" and out.product_fact.value == 2 and out.product_fact.citation.page == 5, out
