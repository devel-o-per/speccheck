"""S1 rules that read a document line themselves: warranty start, breaker percent rating, silencer grades, usable
capacity, roof slope, counts written as words, items named with the spec's own words, negative lines in table rows,
the submittal's exception list, finish-coat material, labelled test durations, table columns the bill of material
selects, values that differ by configuration and codes printed only in an option.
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
        "dfek": Path("data/submittals/ds_generator_cummins_dfek_submittal_60hz.pdf"),
        "riv_spec": Path("data/specs/spec_synthetic_generator_riverside_263213.pdf"),
        "riv_a": Path("data/submittals/ds_generator_synthetic_riverside_vendora.pdf"),
        "riv_b": Path("data/submittals/ds_generator_synthetic_riverside_vendorb.pdf"),
        "riv_c": Path("data/submittals/ds_generator_synthetic_riverside_vendorc.pdf"),
        "d200_spec": Path("data/specs/spec_synthetic_generator_diesel200.pdf")}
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
    """Riverside spec item M: 'The main line circuit breaker shall be 400 A, 100% rated.'"""
    spec = pg("riv_spec")
    q = "The main line circuit breaker shall be 400 A, 100% rated."
    amps = R("riv_spec", 1, q, "main line circuit breaker current", "==", 400, "A", rid="R20")
    rating = R("riv_spec", 1, q, "main line circuit breaker rating percent", "==", 100, "%", rid="R21")
    new = D.breaker_percent_requirements([amps], spec, DOCS["riv_spec"].name)
    assert len(new) == 1 and new[0].value == 100 and new[0].unit == "%"
    assert D.breaker_percent_requirements([amps, rating], spec, DOCS["riv_spec"].name) == []
    # a requirement for the breaker's amps stays about amps
    assert D._rule_breaker_percent(amps, F(amps, "complies", 0.95), pg("riv_a"), spec, DOCS["riv_a"].name) is None


def test_breaker_percent_read_from_any_order_or_summary_line():
    # Cummins bill of material p.2: 'KV45-2 CB,Loc A,225A,3P,600VAC,80%,UL' (no amps in the spec sentence)
    r = R("ng150", 1, "The generator main circuit breaker shall be 100 percent rated.",
          "generator main circuit breaker rating percentage", "==", 100, "percent")
    out = D._rule_breaker_percent(r, F(r, "complies", 0.8), pg("c150"), pg("ng150"), DOCS["c150"].name)
    assert out.verdict == "deviates" and "80%" in out.product_fact.citation.quote, out
    # a bill of material that is not in feature-code format: 'X-CB400-80 Main line circuit breaker 400 A, 80% rated'
    m_ = R("riv_spec", 1, "The main line circuit breaker shall be 400 A, 100% rated.",
           "main line circuit breaker rating percent", "==", 100, "%")
    out = D._rule_breaker_percent(m_, F(m_, "complies", 0.95), pg("riv_a"), pg("riv_spec"), DOCS["riv_a"].name)
    assert out.verdict == "deviates" and "80% rated" in out.product_fact.citation.quote, out
    assert D._rule_breaker_percent(m_, F(m_), pg("riv_b"), pg("riv_spec"), DOCS["riv_b"].name).verdict == "complies"
    # Kohler p.7 lists three breakers, all '100% Rated', without amps on the same lines
    k = R("dsl600", 1, "The main circuit breaker shall be 100 percent rated.", "main circuit breaker rating", "==", 100,
          "percent")
    assert D._rule_breaker_percent(k, F(k), pg("kohler"), pg("dsl600"), DOCS["kohler"].name).verdict == "complies"
    # a vision-read order row: '1 | 400A LSI 100% RATED BREAKER'
    cat = [page("ds_generator_cat_d200gc_csdg_submittal.pdf", 4, "1 | 400A LSI 100% RATED BREAKER\n1 | NO 2ND CIRCUIT BREAKER")]
    assert D._rule_breaker_percent(k, F(k), cat, pg("dsl600"), cat[0].doc_id).verdict == "complies"
    # catalog lines that disagree ('80% rated circuit breakers' standard, '100% rated LSI ...' option), no order line
    cat5 = [p for p in pg("c150") if p.page == 5]
    out = D._rule_breaker_percent(r, F(r, "complies", 0.8), cat5, pg("ng150"), DOCS["c150"].name)
    assert out.verdict == "needs_review", out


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
    spec = pg("d200_spec")
    second = Requirement(req_id="R11", parameter="generator circuit breaker for load bank connection", operator="present",
                         value_text="second generator circuit breaker for a load bank connection",
                         citation={"doc_id": spec[0].doc_id, "page": 1,
                                   "quote": "Provide a second generator circuit breaker for a load bank connection."})
    out = D._rule_negative_line(second, F(second), sub, spec, sub[0].doc_id)
    assert out.verdict == "deviates" and "NO 2ND CIRCUIT BREAKER" in out.product_fact.citation.quote, out
    main = Requirement(req_id="R9", parameter="main circuit breaker rating", operator="==", value=400, unit="A",
                       citation={"doc_id": spec[0].doc_id, "page": 1,
                                 "quote": "The main circuit breaker shall be rated 400 A."})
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


# --- EPA tier as an ordered level ------------------------------------------------------------------------------

def _tier_req(text):
    return Requirement(req_id="R9", parameter="emissions certification", operator="present", value_text=text,
                       citation={"doc_id": DOCS["riv_spec"].name, "page": 1,
                                 "quote": "The engine shall be EPA Tier 3 certified for stationary emergency use."})


def _tier_fact(line):
    return ProductFact(parameter="emission certification", value_text=line,
                       citation={"doc_id": DOCS["riv_c"].name, "page": 2, "quote": line})


@pytest.mark.parametrize("need,printed,expected", [
    ("EPA Tier 3", "Z-T2 EPA Tier 2 certified, stationary emergency", "deviates"),
    ("EPA Tier 3", "X-EPA3 EPA Tier 3 certified, stationary emergency", "complies"),
    ("EPA Tier 3", "D200 GC 250 kVA, 200 ekW EPA TIER III", "complies"),
    ("EPA Tier 3", "EPA Tier 4 Final", "complies"),
    ("EPA Tier 4 Final", "EPA Tier 4i", "deviates"),
    ("EPA Tier 4 Final", "EPA Tier 4 interim", "deviates"),
    ("EPA Tier 4", "EPA Tier 4i", "needs_review"),
    ("EPA Tier 4", "EPA Tier 4 Final", "complies"),
    ("EPA Tier 4 Final", "EPA Tier 4", "needs_review"),
])
def test_epa_tier_is_an_ordered_level(need, printed, expected):
    from speccheck.s1_compliance import _tier_check
    req = _tier_req(need).model_copy(update={"citation": _tier_req(need).citation.model_copy(update={"quote": need})})
    out = _tier_check(req, [_tier_fact(printed)])
    assert out is not None and out[0] == expected, (need, printed, out)


def test_tier_2_against_tier_3_deviates_in_decide():
    r = R("riv_spec", 1, "The engine shall be EPA Tier 3 certified for stationary emergency use.",
          "emissions certification", "present", text="EPA Tier 3")
    f = fact("riv_c", 2, "Z-T2 EPA Tier 2 certified, stationary emergency", "emission certification",
             text="EPA Tier 2 certified, stationary emergency")
    out = _decide(r, m(judgement="unclear"), [f], pg("riv_spec"), pg("riv_c"))
    assert out.verdict == "deviates" and out.gate.passed, out


# --- warranty start: start-up vs Owner acceptance ----------------------------------------------------------------

def test_warranty_starting_at_acceptance():
    spec = pg("riv_spec")
    w = R("riv_spec", 1, "Warranty shall be 5 years or 2,500 hours, parts, labor and travel, starting at Owner acceptance.",
          "warranty", "present", text="5 years or 2,500 hours, parts, labor and travel, starting at Owner acceptance")
    new = D.warranty_start_requirements([w], spec, DOCS["riv_spec"].name)
    assert len(new) == 1 and "acceptance" in new[0].value_text.lower()
    # vendor A: 'from date of startup' is earlier than acceptance, but not shipment -> a person decides
    assert D._rule_warranty_start(new[0], F(new[0]), pg("riv_a"), spec, DOCS["riv_a"].name).verdict == "needs_review"
    # vendor B: 'from Owner acceptance' -> complies
    assert D._rule_warranty_start(new[0], F(new[0]), pg("riv_b"), spec, DOCS["riv_b"].name).verdict == "complies"
    # the whole warranty requirement the AI called a deviation only because of the start -> needs_review
    ai_dev = F(w, "deviates", 0.75, ["text requirement judged by AI"])
    assert D._rule_warranty_start(w, ai_dev, pg("riv_a"), spec, DOCS["riv_a"].name).verdict == "needs_review"
    # a shorter term is never softened here (vendor C: 2 years, no start stated)
    assert D._rule_warranty_start(w, ai_dev, pg("riv_c"), spec, DOCS["riv_c"].name) is None


def test_warranty_lines_without_a_term_are_not_start_statements():
    stated = D.warranty_start_statements(pg("dqfac"))
    assert [s[0] for s in stated] == [108], stated


# --- exception and clarification lists ---------------------------------------------------------------------------

def test_exceptions_and_clarifications_heading():
    items_c = D.exception_items(pg("riv_c"))
    assert items_c and "remote annunciator by others" in items_c[0][2], items_c
    items_a = D.exception_items(pg("riv_a"))
    assert items_a and "non-service entrance rated" in items_a[0][2], items_a
    assert D.exception_items(pg("riv_b")) == []   # 'No exceptions are taken to Section 26 32 13.'
    ann = R("riv_spec", 1, "A remote annunciator meeting NFPA 110 Level 1 shall be provided.", "remote annunciator",
            "present", text="remote annunciator meeting NFPA 110 Level 1")
    found = [F(ann)]
    D.exception_findings([ann], found, pg("riv_spec"), pg("riv_c"), DOCS["riv_c"].name, 99)
    assert found[0].verdict == "deviates" and "by others" in found[0].product_fact.citation.quote, found[0]


# --- finish coat: the coating line must be about the same item ---------------------------------------------------

def test_coating_line_must_name_the_item():
    tank = R("scf", 6, "Finish coat two-part aliphatic urethane to 3.0 to 5.0 mils dft.",
             "sub-base tank finish coat dry film thickness", "range", 3.0, "mils dft", text="two-part aliphatic urethane")
    out = D._rule_coating_material(tank, F(tank, "missing", 0.8), pg("dqfac"), pg("scf"), DOCS["dqfac"].name)
    assert out.verdict == "needs_review" and "polysiloxane" in out.product_fact.citation.quote, out


# --- derived fuel runtime ----------------------------------------------------------------------------------------

def test_fuel_runtime_from_tank_and_full_load_use():
    r = R("riv_spec", 1, "The UL 142 double-wall sub-base fuel tank shall hold at least 24 hours of operation at full "
          "load.", "sub-base fuel tank runtime at full load", ">=", 24, "hours")
    # A: 360 gal / 14.2 gal/h = 25.4 h; capacity not stated as usable and margin under 10% -> a person confirms
    out = D._rule_fuel_runtime(r, F(r), pg("riv_a"), pg("riv_spec"), DOCS["riv_a"].name)
    assert out.verdict == "needs_review" and "25.4 h" in out.explanation, out
    # B: 420 gal / 15.1 gal/h = 27.8 h, more than 10% above 24 h -> complies
    out = D._rule_fuel_runtime(r, F(r), pg("riv_b"), pg("riv_spec"), DOCS["riv_b"].name)
    assert out.verdict == "complies" and "27.8 h" in out.explanation, out
    # C prints the runtime itself ('48-hour capacity'), no gallons: nothing to work out here
    assert D._rule_fuel_runtime(r, F(r), pg("riv_c"), pg("riv_spec"), DOCS["riv_c"].name) is None
    # too small even with the whole stated capacity -> deviates
    small = [page("x.pdf", 2, "Sub-base tank, 300 gal"), page("x.pdf", 3, "Fuel consumption at 100% load: 14.2 gal/h")]
    assert D._rule_fuel_runtime(r, F(r), small, pg("riv_spec"), "x.pdf").verdict == "deviates"


# --- recall: deliverables with a number pass the duty filters ----------------------------------------------------

def test_recall_keeps_deliverables_with_a_number():
    from speccheck.s1_compliance import _REQ_VERB, _is_contractor_item, uncovered_sentences
    sents = [s for _, s in uncovered_sentences(pg("riv_spec"), [])]
    assert any("A certified factory test report at full load" in s for s in sents), sents
    assert any("Startup by a factory-authorized technician with a 4-hour" in s for s in sents), sents
    assert _REQ_VERB.search("A. Perform a field load bank test of at least 4 hours at the site.")
    keep = R("riv_spec", 1, "Startup by a factory-authorized technician with a 4-hour load bank test shall be included.",
             "startup and load bank test", "present")
    duty = R("riv_spec", 1, "Start-up shall be coordinated with the Owner.", "start-up coordination", "present")
    assert not _is_contractor_item(keep) and _is_contractor_item(duty)


# --- values that depend on the configuration: only the one the order selects decides --------------------------

def _sound_req(limit):
    return R("faypwc", 86, "source noise to 85 dB(A) as measured at seven (7) meters from the enclosure.",
             "sound level at 7 m from enclosure", "<=", limit, "dB(A)")


def _sound_facts():
    # the column names are the AI's own and are wrong on purpose (89 is really the weather protective column):
    # code must line the headers up with the numbers itself
    return [fact("dfek", 38, "500 DFEK 89 87 73", "sound pressure level, QuietSite level 1 (F201, F204)", 89, "dB(A)"),
            fact("dfek", 38, "500 DFEK 89 87 73", "sound pressure level, QuietSite level 2 (F202, F205)", 73, "dB(A)")]


def test_table_column_headers_with_feature_codes_are_read_by_position():
    got = D.code_column_row(_sound_facts()[0], pg("dfek"))
    page, row, cols, sel, bom = got
    assert page == 38 and row == "500 DFEK 89 87 73"
    assert cols == [({"F200", "F203"}, 89.0), ({"F201", "F204"}, 87.0), ({"F202", "F205"}, 73.0)]
    assert sel == 0 and bom[0] == 4 and bom[1].startswith("F200-2 Steel Weather Protective Enclosure")
    odd = fact("dfek", 38, "600 DQCA 90.6/86* 79.3/78* 74.1/73*", "sound", 74.1, "dB(A)")
    assert D.code_column_row(odd, pg("dfek")) is None     # footnoted pairs: not understood, so no decision


def test_bom_selected_enclosure_column_decides_sound_level():
    req = _sound_req(85)
    out = _decide(req, m(judgement="unclear", product_value=73, product_unit="dB(A)", fact_ids=[0, 1]),
                  _sound_facts(), pg("faypwc"), pg("dfek"))
    assert out.verdict == "deviates" and out.gate.confidence == 0.9, out
    assert "F200-2" in out.explanation and "89" in out.explanation
    ok = _decide(_sound_req(90), m(judgement="unclear", product_value=73, product_unit="dB(A)", fact_ids=[0, 1]),
                 _sound_facts(), pg("faypwc"), pg("dfek"))
    assert ok.verdict == "complies", ok                   # 89 <= 90 in the selected column


def test_configuration_values_without_an_order_selection_are_reviewed():
    no_bom = [p for p in pg("dfek") if p.page != 4]
    out = _decide(_sound_req(85), m(judgement="unclear", product_value=73, product_unit="dB(A)", fact_ids=[0, 1]),
                  _sound_facts(), pg("faypwc"), no_bom)
    assert out.verdict == "needs_review" and "does not select" in out.explanation, out


def test_linked_values_that_pass_and_fail_do_not_prove_complies():
    sub = [page("sub.pdf", 1, "Sound level, standard enclosure: 82 dBA at 7 m\nSound level, critical silencer: 74 dBA at 7 m")]
    spec = [page("spec.pdf", 1, "Sound level shall not exceed 78 dBA at 7 m.")]
    req = Requirement(req_id="R1", parameter="sound level at 7 m", operator="<=", value=78, unit="dBA",
                      citation={"doc_id": "spec.pdf", "page": 1, "quote": "Sound level shall not exceed 78 dBA at 7 m."})
    facts = [ProductFact(parameter="sound level, standard enclosure", value=82, unit="dBA",
                         citation={"doc_id": "sub.pdf", "page": 1, "quote": "Sound level, standard enclosure: 82 dBA at 7 m"}),
             ProductFact(parameter="sound level, critical silencer", value=74, unit="dBA",
                         citation={"doc_id": "sub.pdf", "page": 1, "quote": "Sound level, critical silencer: 74 dBA at 7 m"})]
    out = _decide(req, m(judgement="unclear", product_value=74, product_unit="dBA", fact_ids=[0, 1]), facts, spec, sub)
    assert out.verdict == "needs_review" and "82" in out.explanation, out
    one = _decide(req, m(judgement="complies", product_value=74, product_unit="dBA", fact_ids=[1]), facts[1:], spec, sub)
    assert one.verdict == "complies", one                 # one printed value: nothing to choose between


# --- a number printed next to the requirement's own words is that item's quantity ------------------------------

def test_two_hour_load_bank_test_in_a_startup_line_deviates_from_four_hours():
    req = R("riv_spec", 1, "Startup by a factory-authorized technician with a 4-hour load bank test shall be included.",
            "load bank test duration", ">=", 4, "hours")
    f = fact("riv_a", 2, "X-SU Startup by factory-authorized technician with 2-hour load bank test", "startup",
             text="Startup by factory-authorized technician with 2-hour load bank test")
    out = _decide(req, m(judgement="deviates", product_value=2, product_unit="hour"), [f], pg("riv_spec"), pg("riv_a"))
    assert out.verdict == "deviates", out
    sub = [page("sub.pdf", 2, "X-SU Startup by factory-authorized technician, 2-hour response time")]
    away = ProductFact(parameter="startup", value_text="Startup by factory-authorized technician, 2-hour response time",
                       citation={"doc_id": "sub.pdf", "page": 2,
                                 "quote": "X-SU Startup by factory-authorized technician, 2-hour response time"})
    out2 = _decide(req, m(judgement="deviates", product_value=2, product_unit="hour"), [away], pg("riv_spec"), sub)
    assert out2.verdict == "needs_review"   # '2-hour response time' is not the load bank test


# --- audit: an option is not what is supplied; labelled lines must agree -----------------------------------------

def test_code_printed_only_in_an_optional_fact_is_not_complies():
    text = "Enclosure: IP23, steel\nOptional: IP54 enclosure upgrade kit"
    sub, spec = [page("sub.pdf", 1, text)], [page("spec.pdf", 1, "The enclosure shall be IP54.")]
    req = Requirement(req_id="R1", parameter="enclosure protection", operator="==", value_text="IP54",
                      citation={"doc_id": "spec.pdf", "page": 1, "quote": "The enclosure shall be IP54."})
    facts = [ProductFact(parameter="enclosure protection", value_text="IP23",
                         citation={"doc_id": "sub.pdf", "page": 1, "quote": "Enclosure: IP23, steel"}),
             ProductFact(parameter="optional enclosure upgrade", value_text="IP54",
                         citation={"doc_id": "sub.pdf", "page": 1, "quote": "Optional: IP54 enclosure upgrade kit"})]
    out = _decide(req, m(judgement="unclear", fact_ids=[0, 1]), facts, spec, sub)
    assert out.verdict != "complies", out
    std_sub = [page("sub.pdf", 1, "Enclosure: IP54, steel")]
    std = ProductFact(parameter="enclosure protection", value_text="IP54",
                      citation={"doc_id": "sub.pdf", "page": 1, "quote": "Enclosure: IP54, steel"})
    assert _decide(req, m(judgement="unclear"), [std], spec, std_sub).verdict == "complies"   # standard line counts


def test_labelled_test_hours_lines_that_disagree_go_to_review():
    sub = [page("sub.pdf", 1, "Loadbank Testing Hours - 2"), page("sub.pdf", 2, "Loadbank Testing Hours - 4")]
    r = R("dsl600", 1, "Perform a field load bank test of at least 4 hours at the site.",
          "field load bank test duration", ">=", 4, "hours")
    out = D._rule_labelled_duration(r, F(r), sub, pg("dsl600"), "sub.pdf")
    assert out.verdict == "needs_review" and "different durations" in out.explanation, out
    same = [page("sub.pdf", 1, "Loadbank Testing Hours - 4"), page("sub.pdf", 2, "Loadbank Testing Hours - 4")]
    assert D._rule_labelled_duration(r, F(r), same, pg("dsl600"), "sub.pdf").verdict == "complies"


# --- text requirements: the AI decides them, code still guards them --------------------------------------------

def _text_case(fact_param, quote):
    sub, spec = [page("sub.pdf", 1, quote)], [page("spec.pdf", 1, "The engine shall be water-cooled.")]
    req = Requirement(req_id="R1", parameter="engine cooling", operator="present", value_text="water-cooled",
                      citation={"doc_id": "spec.pdf", "page": 1, "quote": "The engine shall be water-cooled."})
    f = ProductFact(parameter=fact_param, value_text=quote, citation={"doc_id": "sub.pdf", "page": 1, "quote": quote})
    return req, [f], spec, sub


def test_ai_text_verdicts_stay_below_the_high_confidence_group():
    req, facts, spec, sub = _text_case("cooling system", "Radiator cooling, set-mounted")
    yes = _decide(req, m(judgement="complies"), facts, spec, sub)
    assert yes.verdict == "complies" and yes.gate.confidence <= 0.8, yes
    no = _decide(req, m(judgement="deviates"), facts, spec, sub)
    assert no.verdict == "deviates" and no.gate.confidence <= 0.8, no


def test_ai_text_complies_on_an_option_only_fact_goes_to_review():
    req, facts, spec, sub = _text_case("optional cooling system", "Optional radiator cooling package")
    out = _decide(req, m(judgement="complies"), facts, spec, sub)
    assert out.verdict == "needs_review" and "option" in out.explanation.lower(), out
