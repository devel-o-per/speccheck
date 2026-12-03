"""Evidence rules: code settles what the AI left open, from the submittal's own printed lines. No AI here.
Lines are copied from real submittals and specs (drawing packages, catalog sheets)."""
import pytest

from speccheck import s1_evidence as E
from speccheck.pdf_reader import Page
from speccheck.s1_compliance import _listed_brand
from speccheck.schemas import Citation, Finding, GateResult, ProductFact, Requirement
from speccheck.units import compare, connection, to_base


def _pages(*texts, doc="sub.pdf"):
    return [Page(doc_id=doc, page=i, text=t, raw_text=t) for i, t in enumerate(texts, 1)]


def _req(param, op="present", value=None, unit=None, text=None, quote="x", page=1):
    return Requirement(req_id="R1", parameter=param, operator=op, value=value, unit=unit, value_text=text,
                       citation=Citation(doc_id="spec.pdf", page=page, quote=quote))


def _fact(param, quote, page=1, value=None, unit=None, doc="sub.pdf"):
    return ProductFact(parameter=param, value=value, unit=unit, value_text=quote,
                       citation=Citation(doc_id=doc, page=page, quote=quote))


def _finding(req, verdict="needs_review", reasons=("text requirement judged by AI",), fact=None, conf=0.4):
    return Finding(requirement=req, product_fact=fact, verdict=verdict, explanation="AI note",
                   gate=GateResult(citations_verified=True, confidence=conf, passed=verdict != "needs_review",
                                   reasons=list(reasons)))


# --- C2: a system voltage marked D is a delta winding --------------------------------------------------------

def test_a_voltage_marked_d_is_delta():
    assert connection("HV 12470D 95 kV BIL") == "delta"
    assert connection("HV12470D95kVBIL") == "delta"            # drawing text printed without spaces
    assert connection("High Voltage: 12,470 Grd Y-7200 volts") == "wye"
    assert connection("THIS DRAWING HAS BEEN GENERATED FROM A 3D MODEL") is None
    assert connection("Vector group Dyn11") is None


def test_same_voltage_with_another_connection_deviates():
    pages = _pages("HV 12470D 95 kV BIL\nLV 480Y/277 30 kV BIL")
    req = _req("high voltage rating", "==", 12470, "V", "12470 GRD Y/7200 VOLTS", quote="12470 GRD Y/7200 VOLTS")
    facts = [_fact("high voltage rating", "HV 12470D 95 kV BIL", value=12470, unit="V")]
    f = E.voltage_rules(req, _finding(req, reasons=[]), facts, pages)
    assert f.verdict == "deviates" and "delta" in f.explanation and f.gate.confidence == 0.85


def test_a_printed_voltage_list_that_includes_the_required_voltage_complies():
    pages = _pages("Secondary voltages: 208Y/120, 480Y/277, 240/120")
    req = _req("low voltage rating", "==", 480, "V", "480Y/277 V", quote="480Y/277 volts")
    facts = [_fact("secondary voltages", "Secondary voltages: 208Y/120, 480Y/277, 240/120")]
    assert E.voltage_rules(req, _finding(req), facts, pages).verdict == "complies"
    offered = [_fact("optional secondary voltages", "Optional: 208Y/120, 480Y/277")]
    assert E.voltage_rules(req, _finding(req), offered, pages).verdict == "needs_review"


# --- C1: the submittal states two values -------------------------------------------------------------------

def test_two_printed_values_for_the_same_quantity_are_never_complies():
    pages = _pages("2,330 USEABLE US GALLON UL 142 FUEL TANK",
                   'Sub-base Tank: 2,230 US usable gallon UL142, 20" deep double wall fuel tank')
    req = _req("sub-base tank useable capacity", ">=", 2330, "gallons", quote="2,330 useable gallons capacity")
    good = _fact("fuel tank useable volume", "2,330 USEABLE US GALLON UL 142 FUEL TANK", 1, 2330, "US gallon")
    other = _fact("sub-base tank usable capacity", 'Sub-base Tank: 2,230 US usable gallon UL142, 20" deep double wall '
                  "fuel tank", 2, 2230, "US gallon")
    f = _finding(req, "complies", ["numeric check by code"], good, 0.95)
    out = E.conflict_check(req, f, [good, other], pages)
    assert out.verdict == "needs_review" and "2,230" in out.explanation
    f2 = _finding(req, "complies", ["numeric check by code"], good, 0.95)
    assert E.conflict_check(req, f2, [good], pages).verdict == "complies"   # one value only: unchanged


# --- C3: an AI 'complies' the printed words do not back ----------------------------------------------------

def test_ai_complies_without_the_required_words_goes_to_review():
    req = _req("core and coil type", "==", text="wound core type with copper or aluminum windings")
    facts = [_fact("winding material", "Aluminum or Copper Windings")]
    f = E.ai_complies_guard(req, _finding(req, "complies", fact=facts[0], conf=0.8), facts)
    assert f.verdict == "needs_review" and "core coil" in f.explanation



def test_ai_complies_on_a_synonym_or_an_abbreviation_stays():
    cases = [(_req("excitation", "==", text="permanent magnet"), "PMG (Permanent Magnet Generator)"),
             (_req("liquid level gauge"), "Magnetic Liquid Level Gauge"),
             (_req("remote emergency stop button"), "REMOTE E-STOP BUTTON"),
             (_req("main circuit breaker trip unit (LSI)", text="LSI"), "400A LSI 100% RATED BREAKER"),
             (_req("enclosure (Level 2 sound attenuated)"), "SA LEVEL 2 ENCLOSURE WHITE B3"),
             (_req("insulating fluid (FR3)", text="FR3 Fluid"), "225.0kVAKNAN65AWRFR3")]
    for req, quote in cases:
        facts = [_fact("x", quote)]
        assert E.ai_complies_guard(req, _finding(req, "complies", conf=0.8), facts).verdict == "complies", quote


# --- C4: a listed make printed as the product's series --------------------------------------------------------

def test_a_listed_make_printed_as_the_series_is_the_brand():
    opts = ["Square D", "Howard Industries", "A.B.B.", "Cooper (RTE)", "CG Power"]
    title = _pages("CREATED BY EATON. IT WAS DISCLOSED IN\nDESC: COOPER POWER SERIES THREE-PHASE PAD-MOUNTED")
    assert _listed_brand(opts, title).citation.quote.startswith("DESC: COOPER POWER SERIES")
    spaced = _pages("DESC:C O O P E R P O W E R S E R I E S THREE-PHASE")
    assert _listed_brand(opts, spaced) is not None
    component = _pages("2 Cooper Bayonet Fusing w/ Plastic Dripshield",
                       "Bay-O-Net fuse (Cooper) in series with a current limiting fuse")
    assert _listed_brand(opts, component) is None


# --- C5: search before 'missing' -------------------------------------------------------------------------------

def test_ai_missing_but_value_and_item_printed_on_one_line_complies():
    lines = E.Lines(_pages("3PH Padmount Transformer 60Hz\n225.0 kVA KNAN 65 AWR FR3\nHV 12470D 95 kV BIL"))
    req = _req("temperature rise", "==", 65, "degrees C", quote="65 Degrees C rise")
    f = E.search_before_missing(req, _finding(req, "missing", [], conf=0.8), lines)
    assert f.verdict == "complies" and "65 AWR" in f.product_fact.citation.quote


def test_ai_missing_but_value_given_later_is_review_never_complies():
    lines = E.Lines(_pages("NOTES:\n1) ACTUAL PLATE IS A NEGATIVE OF THE ABOVE DRAWING.\n"
                           "2) ACTUAL %IZ TO BE STAMPED IN AFTER TESTING."))
    req = _req("impedance", text="stated in bidder's quotation per latest ANSI standard")
    f = E.search_before_missing(req, _finding(req, "missing", [], conf=0.8), lines)
    assert f.verdict == "needs_review" and "later" in f.explanation

    lines2 = E.Lines(_pages("Design Options:\nDesigned to maximize efficiency (extreme low loss)"))
    req2 = _req("losses", text="no-load (core) and load (copper) losses independent of each other")
    assert E.search_before_missing(req2, _finding(req2, "missing", [], conf=0.8), lines2).verdict == "needs_review"


def test_ai_missing_stays_when_the_item_is_not_printed():
    lines = E.Lines(_pages("225.0 kVA KNAN 65 AWR FR3"))
    req = _req("core type", text="wound core")
    assert E.search_before_missing(req, _finding(req, "missing", [], conf=0.8), lines).verdict == "missing"


# --- b1: value or term on one line with its item ------------------------------------------------------------

def test_term_with_an_option_word_is_not_decided():
    lines = E.Lines(_pages("Fluid: Mineral Oil or FR3 biodegradable oil\nTemperature Rise: 55º, 65º or 75º"))
    req = _req("insulating fluid", "==", text="FR3 Fluid")
    assert E.stated_term(req, _finding(req), [], lines).verdict == "needs_review"
    req2 = _req("temperature rise", "==", 65, "degrees C")
    assert E.stated_term(req2, _finding(req2), [], lines).verdict == "needs_review"


def test_the_value_alone_is_not_enough():
    lines = E.Lines(_pages("Sound level 65 dB(A) at 7 m"))
    req = _req("temperature rise", "==", 65, "degrees C")
    assert E.stated_term(req, _finding(req), [], lines).verdict == "needs_review"


def test_a_self_naming_term_answers_its_item():
    lines = E.Lines(_pages("1000.0 kVA KNAN 65 AWR FR3"))
    req = _req("insulating fluid type", quote="Mineral oil or natural ester fluids")
    f = E.stated_term(req, _finding(req), [], lines)
    assert f.verdict == "complies" and f.gate.confidence == 0.85


def test_a_standard_the_requirement_names_must_be_printed_too():
    lines = E.Lines(_pages("1000.0 kVA KNAN 65 AWR FR3"))
    req = _req("insulating fluid type", text="natural ester per IEEE C57.147")
    assert E.stated_term(req, _finding(req), [], lines).verdict == "needs_review"


# --- b2: standards, order page, units --------------------------------------------------------------------------

def test_standard_printed_word_for_word():
    lines = E.Lines(_pages("Enclosure finish meets IEEE C57.12.28-2014 coating requirements"))
    req = _req("enclosure coating standard", text="IEEE Std. C57.12.28-2014")
    assert E.standard_ids(req, _finding(req), lines).verdict == "complies"
    req2 = _req("standard ANSI C57.12.26", text="ANSI C57.12.26")
    assert E.standard_ids(req2, _finding(req2), lines).verdict == "needs_review"


def test_order_page_decides_only_requirements_without_a_number():
    lines = E.Lines(_pages("BILL OF MATERIAL (selected options)\nX-SH Shunt trip, main breaker\n"
                           "X-BC10 Battery charger 10 A, 12 V"))
    req = _req("main breaker shunt trip")
    assert E.order_page(req, _finding(req), lines).verdict == "complies"
    req2 = _req("battery charger rating", ">=", 20, "A")
    assert E.order_page(req2, _finding(req2), lines).verdict == "needs_review"


def test_units_kaic_gauge_and_counted_events():
    assert to_base(65, "kAIC") == ("current_a", 65000.0)
    assert compare("==", 14, None, "gauge", 14, None, "ga") is True
    assert compare(">=", 14, None, "gauge", 12, None, "gauge") is None     # a gauge number is not an order
    assert compare("==", 14, None, "gauge", 12, None, "gauge") is False
    assert to_base(3, "starts") == ("count", 3.0)


def test_derived_kva_only_from_inputs_printed_on_one_line():
    lines = E.Lines(_pages("Standby rating 200 kW at 0.8 power factor"))
    req = _req("rated output", ">=", 250, "kVA")
    f = E.derived_kva(req, _finding(req, reasons=[]), lines)
    assert f.verdict == "complies" and "200 kW / 0.8 pf = 250 kVA" in f.explanation
    lines2 = E.Lines(_pages("Standby rating 200 kW", "Power factor 0.8"))
    assert E.derived_kva(req, _finding(req, reasons=[]), lines2).verdict == "needs_review"


# --- rule 7: printed nowhere -> missing (B's four limits) -------------------------------------------------------

def test_an_item_printed_nowhere_is_missing_at_075():
    lines = E.Lines(_pages("3PH Padmount Transformer 60Hz\n225.0 kVA KNAN 65 AWR FR3\nMagnetic Oil Level Gauge"))
    req = _req("stainless steel hinges and pins", text="stainless steel hinges and pins")
    f = E.printed_nowhere(req, _finding(req), [], lines, unread=[])
    assert f.verdict == "missing" and f.gate.confidence == 0.75


def test_item_printed_but_detail_not_stays_review():
    lines = E.Lines(_pages("12 Nameplate\n13 One Inch Drain Plug"))
    req = _req("nameplate shows maximum short-circuit current", text="Max. L.V. 3 phase ISC shown on nameplates")
    assert E.printed_nowhere(req, _finding(req), [], lines, unread=[]).verdict == "needs_review"


def test_a_page_not_read_blocks_printed_nowhere():
    lines = E.Lines(_pages("3PH Padmount Transformer 60Hz"))
    req = _req("stainless steel hinges and pins")
    assert E.printed_nowhere(req, _finding(req), [], lines, unread=[4]).verdict == "needs_review"


def test_spelling_variants_and_table_names_count_as_printed():
    lines = E.Lines(_pages("Loop-Feed, Deadfront construction", "X-BC10 Charger 10 A, NFPA 110"))
    for param in ("loop feed", "dead front construction", "battery charger"):
        req = _req(param)
        assert E.printed_nowhere(req, _finding(req), [], lines, unread=[]).verdict == "needs_review", param


def test_contractor_work_and_dimensions_are_never_printed_nowhere():
    lines = E.Lines(_pages("3PH Padmount Transformer 60Hz"))
    for req in (_req("factory test report"), _req("warranty"), _req("maximum overall width", "<=", 66, "in")):
        assert E.printed_nowhere(req, _finding(req), [], lines, unread=[]).verdict == "needs_review"


def test_a_review_a_rule_set_on_purpose_is_never_reopened():
    lines = E.Lines(_pages("3PH Padmount Transformer 60Hz"))
    req = _req("stainless steel hinges and pins")
    f = _finding(req, reasons=["alternate-bid requirement (checked by code)"])
    assert E.printed_nowhere(req, f, [], lines, unread=[]).verdict == "needs_review"


# --- C6 / C7: requirements added from spec text no requirement holds ---------------------------------------------

def test_a_standard_in_a_sentence_is_added_with_its_clause():
    spec = _pages("The transformer shall be three-phase, 60 hz, HV loop-feed, dead-front type conforming with "
                  "ANSI C57.12.26-1987.", doc="spec.pdf")
    held = [_req("frequency", "==", 60, "hz", quote="60 hz, HV loop-feed, dead-front type")]
    out = E.standard_requirements(held, spec, "spec.pdf")
    assert [r.parameter for r in out] == ["standard ANSI C57.12.26"]
    assert out[0].citation.quote == "dead-front type conforming with ANSI C57.12.26-1987"
    held2 = held + [_req("standard", text="ANSI C57.12.26", quote="dead-front type conforming with ANSI C57.12.26")]
    assert E.standard_requirements(held2, spec, "spec.pdf") == []


def test_a_voltage_line_no_requirement_holds_is_added():
    spec = _pages("PRIMARY VOLTAGE\n12470 GRD Y/7200 VOLTS\nSECONDARY VOLTAGE\n480Y/277 VOLTS", doc="spec.pdf")
    out = E.voltage_line_requirements([], spec, "spec.pdf")
    assert len(out) == 1 and out[0].parameter == "high voltage rating" and out[0].value == 12470
    held = [_req("primary voltage", "==", 12470, "V", "12,470 GrdY/7200", quote="12,470 GrdY/7200 V")]
    assert E.voltage_line_requirements(held, spec, "spec.pdf") == []


def test_bil_without_a_unit_is_read_in_kv():
    from speccheck.s1_compliance import _decide, _Match
    spec = _pages("HV BIL 95", doc="spec.pdf")
    sub = _pages("HV 12470D 95 kV BIL")
    req = Requirement(req_id="R1", parameter="BIL", operator="==", value=95,
                      citation=Citation(doc_id="spec.pdf", page=1, quote="HV BIL 95"))
    fact = _fact("high voltage BIL", "HV 12470D 95 kV BIL", value=95, unit="kV")
    m = _Match(req_id="R1", fact_ids=[0], product_value=95, product_unit="kV", reason="x", judgement="complies")
    f = _decide(req, m, [fact], spec, sub)
    assert f.verdict == "complies" and f.requirement.unit == "kV"


def test_conflict_needs_the_same_quantity_by_name_and_reads_us_gal():
    pages = _pages("2,330 USEABLE US GALLON UL 142 FUEL TANK",
                   'Sub-base Tank: 2,230 US usable gallon UL142, 20" deep double wall fuel tank',
                   "Regenerative power, kW 82", "DQFAC 900 (1125) 818 (1023) D-3331")
    req = _req("sub-base tank useable capacity", ">=", 2330, "gallons", quote="2,330 useable gallons capacity")
    good = _fact("fuel tank useable volume", "2,330 USEABLE US GALLON UL 142 FUEL TANK", 1, 2330, "US gallon")
    other = _fact("sub-base tank", 'Sub-base Tank: 2,230 US usable gallon UL142, 20" deep double wall fuel tank',
                  2, 2230, "US gal")
    f = _finding(req, "complies", ["numeric check by code"], good, 0.95)
    assert E.conflict_check(req, f, [good, other], pages).verdict == "needs_review"
    power = _req("rated power", ">=", 900, "kW", quote="Rating: 900kW, 1,125 kVA")
    rated = _fact("standby rating", "DQFAC 900 (1125) 818 (1023) D-3331", 4, 900, "kW")
    regen = _fact("regenerative power", "Regenerative power, kW 82", 3, 82, "kW")
    f2 = _finding(power, "complies", ["numeric check by code"], rated, 0.95)
    assert E.conflict_check(power, f2, [rated, regen], pages).verdict == "complies"


def test_a_value_that_names_the_item_backs_the_ai():
    req = _req("terminal size for 750 kVA to 2500 kVA", "==", text="8-hole spade")
    facts = [_fact("lv bushing", "1.2kVLVBushingw8HoleSpade")]
    assert E.ai_complies_guard(req, _finding(req, "complies", conf=0.8), facts).verdict == "complies"


def test_rule_7_whole_words_on_clean_or_vision_read_text():
    lines = E.Lines(_pages("2 Current Limiting Backup Fuses (Internal)\n21 Vacuum Fault Interrupter"))
    req = _req("HV fusing", text="Bay-O-Net current-sensing fuse in series with internal ELSP")
    assert E.printed_nowhere(req, _finding(req), [], lines, unread=[]).verdict == "needs_review"   # 'Fuses'
    lines2 = E.Lines(_pages("7 35kV 200 Amp HV Bushing Well w/ 15kV Insert\n10 1.2kV LV Bushing w/8 Hole Spade"))
    req2 = _req("stainless steel hinges and pins", text="stainless steel hinges and pins")
    assert E.printed_nowhere(req2, _finding(req2), [], lines2, unread=[]).verdict == "missing"    # not busHINGs


def test_rule_7_never_concludes_missing_on_a_garbled_page_vision_did_not_read(tmp_path, monkeypatch):
    from speccheck import pdf_reader
    from tests.test_picture_pages import _pdf
    monkeypatch.setenv("PDF_VISION", "0")
    monkeypatch.setattr(pdf_reader, "is_garbled", lambda t: "Generator set" in (t or ""))
    pages = pdf_reader.read_pdf(_pdf(tmp_path), garbled_to_vision=True)
    assert pages[0].garbled and pages[0].unread            # garbled, not read by vision: treated as unread
    unread = pdf_reader.unread_pages(pages)
    req = _req("stainless steel hinges and pins", text="stainless steel hinges and pins")
    f = E.printed_nowhere(req, _finding(req), [], E.Lines(pages), unread=unread)
    assert f.verdict == "needs_review" and "pages 1-2 were not read" in f.explanation   # garbled p1 + picture p2


def test_guard_on_a_one_of_requirement_and_a_value_named_by_its_abbreviation():
    req = _req("core and coil type", "one_of", text="wound core type with copper or aluminum windings")
    facts = [_fact("winding material", "Aluminum or Copper Windings")]
    assert E.ai_complies_guard(req, _finding(req, "complies", conf=0.8), facts).verdict == "needs_review"
    req2 = _req("excitation type", "==", text="brushless PMG excitation")
    facts2 = [_fact("excitation", "PMG (Permanent Magnet Generator)")]
    assert E.ai_complies_guard(req2, _finding(req2, "complies", conf=0.8), facts2).verdict == "complies"


def test_a_different_type_word_before_the_same_noun_goes_to_review():
    req = _req("core and coil type", "one_of", text="wound core type with copper or aluminum windings")
    facts = [_fact("core design", "Design Construction: 3-Legged stacked core"),
             _fact("winding material", "Aluminum or Copper Windings")]
    f = E.ai_complies_guard(req, _finding(req, "complies", conf=0.8), facts)
    assert f.verdict == "needs_review" and "stacked core" in f.explanation
    same = [_fact("core design", "Wound core, 5-legged, aluminum windings")]
    assert E.ai_complies_guard(req, _finding(req, "complies", conf=0.8), same).verdict == "complies"


def test_type_words_clash_only_when_they_exclude_each_other():
    for value, quote in (("automatic Digital voltage regulator", "FET based full wave rectified voltage regulation"),
                         ("remote emergency stop push button", "REMOTE E-STOP BUTTON"),
                         ("Level 2 sound attenuated enclosure", "Enclosure Type Level 2 Sound")):
        req = _req("x", text=value)
        assert E._type_clash(req, E.norm(quote)) is None, quote
    assert E._type_clash(_req("x", text="dead front construction"), E.norm("Live front construction")) == \
        ("dead", "front", "live")


def test_c9_a_maker_read_from_run_together_text_is_never_a_deviation():
    from speccheck.s1_compliance import _garbled_evidence
    pages = _pages("THEINFORMATIONONTHISDOCUMENTWAS\nCREATEDBYEATON.ITWASDISCLOSEDIN\nCTOHROEPEE-PRHPAOSWEERSERIES")
    maker = _fact("manufacturer", "CREATEDBYEATON.ITWASDISCLOSEDIN", 1)
    assert _garbled_evidence(maker, pages, "deviates") == 1
    clean = _pages("Manufacturer: Eaton Corporation")
    assert _garbled_evidence(_fact("manufacturer", "Manufacturer: Eaton Corporation"), clean, "deviates") is None
    pages[0].garbled = True                     # vision could not read the page: nothing on it proves anything
    assert _garbled_evidence(_fact("rating", "225.0kVAKNAN65AWRFR3"), pages, "complies") == 1
    pages[0].from_image = True                  # read by vision: its (vision) text may prove things
    assert _garbled_evidence(_fact("rating", "225.0 kVA KNAN 65 AWR FR3"), pages, "complies") is None


def test_an_ai_deviation_citing_the_products_alternative_stays():
    """The product's alternative is named in its own words: that IS the deviation (never reopened by C3)."""
    for req, quote in ((_req("paint colour", text="Auburn Bronze"), "Munsell Green Topcoat"),
                       (_req("HV fusing", text="Bay-O-Net fuse with ELSP backup"), "Vacuum Fault Interrupter")):
        facts = [_fact("x", quote)]
        assert E.ai_complies_guard(req, _finding(req, "deviates", conf=0.75), facts).verdict == "deviates", quote


def test_a_kv_bil_on_the_line_does_not_make_the_system_voltage_kv():
    from speccheck.s1_compliance import _system_volts
    assert _system_volts(None, None, "HV 12470D  95 kV BIL") == 12470
    assert _system_volts(None, None, "12.47 kV GrdY/7.2 kV") == 12470
    assert _system_volts(None, None, "138 kV") == 138000
    pages = _pages("HV 12470D  95 kV BIL")
    req = _req("high voltage rating", "==", 12470, "V", "12,470 Grd Y-7200 volts",
               quote="High Voltage: 12,470 Grd Y-7200 volts (95kv BIL)")
    f = E.voltage_rules(req, _finding(req, reasons=[]), [_fact("high voltage rating", "HV 12470D  95 kV BIL")], pages)
    assert f.verdict == "deviates"


def test_an_ai_deviation_citing_only_a_material_line_goes_to_review_then_missing():
    lines = E.Lines(_pages("Mild Steel Construction\nOne Inch Drain Plug\nMagnetic Oil Level Gauge"))
    req = _req("stainless steel hinges and pins", text="stainless steel hinges and pins")
    facts = [_fact("mild steel construction", "Mild Steel Construction")]
    f = E.material_only_deviation(req, _finding(req, "deviates", fact=facts[0], conf=0.75), facts, lines)
    assert f.verdict == "needs_review" and f.product_fact is None and E.is_open(f)
    assert E.printed_nowhere(req, f, [], lines, unread=[]).verdict == "missing"
    # the item IS printed elsewhere (e.g. 'Hinges: zinc plated'): the AI's deviation stands
    lines2 = E.Lines(_pages("Mild Steel Construction\nDoor hinges: zinc plated steel"))
    f2 = E.material_only_deviation(req, _finding(req, "deviates", fact=facts[0], conf=0.75), facts, lines2)
    assert f2.verdict == "deviates"
    # no shared material word (a paint colour, an interrupter for fusing): untouched
    paint = _req("paint colour", text="Auburn Bronze")
    f3 = E.material_only_deviation(paint, _finding(paint, "deviates", conf=0.75), [_fact("x", "Munsell Green Topcoat")],
                                   lines)
    assert f3.verdict == "deviates"


# --- weight / dimension rows never state an item; C5 needs every word of the name ----------------------------

def test_a_weight_row_does_not_state_the_item():
    lines = E.Lines(_pages("APPROX. WEIGHT IN LBS.\nCORE & COIL UNTANKING 1231\nTANK & FIT 1701\nFLUID: FR3 GALLONS: 311 2388\n"
                           "TOTAL 5707"))
    req = _req("core and coil type", "==", text="wound core type with copper or aluminum windings")
    assert E.search_before_missing(req, _finding(req, "missing", [], conf=0.8), lines).verdict == "missing"
    req2 = _req("core material", "==", text="grain-oriented silicon steel")
    assert E.printed_nowhere(req2, _finding(req2), [], lines, unread=[]).verdict == "missing"
    req3 = _req("insulating fluid type", quote="Mineral oil or natural ester fluids")   # the FR3 row is not a weight
    assert E.stated_term(req3, _finding(req3), [], lines).verdict == "complies"


def test_c5_needs_every_word_of_the_name():
    lines = E.Lines(_pages("Core: cruciform, mitred joints"))
    req = _req("core construction", "one_of", text="four-legged core|five-legged core")
    assert E.search_before_missing(req, _finding(req, "missing", [], conf=0.8), lines).verdict == "missing"


# --- D1: one of the listed configurations -----------------------------------------------------------------------

def test_d1_a_listed_alternative_complies_at_08():
    lines = E.Lines(_pages("Standard Features:\nTemperature Rise: 55º, 65º or 75º\nFluid: Mineral Oil or FR3 biodegradable oil\n"
                           "Loop or Radial feed applications\nDead-Front or Live Front configuration"))
    cases = [_req("temperature rise", "==", 65, "degrees C"), _req("insulating fluid", "==", text="FR3 Fluid"),
             _req("HV connections", "==", text="loop feed (loop-in loop-out)"), _req("dead-front construction",
                                                                                     text="dead-front")]
    for req in cases:
        f = E.choice_list(req, _finding(req), [], lines)
        assert f.verdict == "complies" and f.gate.confidence == 0.8 and "confirm" in f.explanation, req.parameter
        assert E.stated_term(req, _finding(req), [], lines).verdict == "needs_review", req.parameter   # b1: no 'or'


def test_d1_never_on_optional_or_conditional_lines_and_never_on_a_deviation():
    lines = E.Lines(_pages("Optional: Mineral Oil or FR3 fluid\nFR3 or silicone fluid available at extra cost\n"
                           "Temperature rise 55 or 65 C only when derated"))
    for req in (_req("insulating fluid", "==", text="FR3 Fluid"), _req("temperature rise", "==", 65, "degrees C")):
        assert E.choice_list(req, _finding(req), [], lines).verdict == "needs_review", req.parameter
    good = E.Lines(_pages("Fluid: Mineral Oil or FR3"))
    req = _req("insulating fluid", "==", text="FR3 Fluid")
    dev = _finding(req, "deviates", ["text requirement judged by AI"], conf=0.75)
    assert E.choice_list(req, dev, [], good).verdict == "deviates"


# --- S1-A: standards read in one canonical form; a standard on the order page is tied to the product ------------
# Real order-page lines from two submittals (a prefixed feature-code BOM, and a 'Bill of Materials' sheet).
DQ_BOM = ("Bill of Material\nFeature Code Description Qty\nDQFAC_A331-2 Duty Rating - Standby Power (ESP)\n"
          "DQFAC_L090-2 Listing - UL 2200\nDQFAC_L228-2 Cert - Seismic, IBC2000, IBC2003, IBC2006, IBC2009, IBC2011\n"
          "DQFAC_R002-2 Voltage - 277/480, 3 Phase, Wye, 4 Wire")
KO_BOM = ("Bill of Materials\nIncludes the following:\nLiterature Languages English\n"
          "Approvals and Listings UL2200 Listing\nEngine 600REOZVB, TWD1644\nNameplate Rating Standby")
UL2200 = dict(text="UL 2200", quote="The engine generator assembly shall be listed in accordance with UL 2200.")


@pytest.mark.parametrize("text,want", [
    ("UL2200", [("UL", "2200", None)]), ("ANSI/UL 2200", [("UL", "2200", None)]),
    ("NEMA ICS 10-1993, AC Automatic Transfer Switches", [("NEMA", "ICS 10", 1993)]),
    ("ISO 8528-4: 1993 compliance, controls and switchgear", [("ISO", "8528-4", 1993)]),
    ("CSA C22.2 No. 282", [("CSA", "C22.2 NO. 282", None)]), ("IBC2006", [("IBC", "", 2006)]),
    ("UL 1008, 2014 edition", [("UL", "1008", 2014)])])
def test_standard_ids_in_one_canonical_form(text, want):
    assert E.std_refs(text) == want


def test_a_standard_number_is_matched_in_any_written_form_but_not_a_different_number():
    n = E.norm
    assert E._ref_pattern("UL", "2200").search(n("Approvals and Listings UL2200 Listing"))
    assert E._ref_pattern("UL", "2200").search(n("DQFAC_L090-2 Listing - UL 2200"))
    assert E._ref_pattern("ISO", "8528 PART 4").search(n("ISO 8528-4: 1993 compliance"))
    assert not E._ref_pattern("CSA", "C22.2 NO. 282").search(n("CSA C22.2 No. 107.2"))
    assert not E._ref_pattern("UL", "142").search(n("UL 1420 listed"))


@pytest.mark.parametrize("page", [DQ_BOM, KO_BOM])
def test_standard_on_the_order_page_is_tied_to_the_product(page):
    """Two real BOM formats the old feature-code reader does not read ('DQFAC_L090-2', 'Approvals and Listings')."""
    req = _req("listing standard", **UL2200)
    got = E.order_page_listing(req, _pages("Codes or standards compliance may not be available with all models", page))
    assert got is not None and got[0] == "ok" and "2200" in got[2] and got[1].page == 2
    f = E.standard_listing("bom", req, _finding(req), sub_pages=_pages(page), spec_pages=_pages(UL2200["quote"]),
                           doc_id="sub.pdf")
    assert f.verdict == "complies" and "order page" in f.gate.reasons[-1]


@pytest.mark.parametrize("page", [DQ_BOM, KO_BOM])
def test_the_codes_caveat_steps_aside_when_the_order_page_lists_the_standard(page):
    req = _req("listing standard", **UL2200)
    codes = "Codes and Standards: UL 2200\nCodes or standards compliance may not be available with all models"
    f = _finding(req, verdict="complies", fact=_fact("listing", "UL 2200", page=1), conf=0.8)
    assert E.standard_listing("caveat", req, f, sub_pages=_pages(codes)) is not None      # the caveat alone: review
    f = _finding(req, verdict="complies", fact=_fact("listing", "UL 2200", page=1), conf=0.8)
    assert E.standard_listing("caveat", req, f, sub_pages=_pages(codes, page)) is None    # order page: it stays


@pytest.mark.parametrize("page", [DQ_BOM, KO_BOM])
@pytest.mark.parametrize("neg", ["{} - NOT INCLUDED", "{} (by others)", "{}\nDeleted: previous line", "{} N/A"])
def test_a_negated_order_page_line_never_fires(page, neg):
    """Guard 1: a negation on the line or the line right after it -> the rule does not fire (stays needs_review)."""
    line = next(ln for ln in page.split("\n") if "2200" in ln)
    neg_page = page.replace(line, neg.format(line))
    req = _req("listing standard", **UL2200)
    assert E.order_page_listing(req, _pages(neg_page))[0] == "negated"
    assert E.standard_listing("bom", req, _finding(req), sub_pages=_pages(neg_page),
                              spec_pages=_pages(UL2200["quote"]), doc_id="sub.pdf") is None


def test_an_older_edition_than_the_spec_year_is_never_complies():
    """Guard 3: the submittal's year same or newer -> complies; older than the spec's year -> not decided here."""
    assert E.edition_too_old(2006, "DQFAC_L228-2 Cert - Seismic, IBC2000, IBC2003, IBC2006, IBC2009, IBC2011") is None
    assert E.edition_too_old(2014, "Listed to UL 1008-2011") == 2011
    assert E.edition_too_old(None, "UL 2200 listed 2010") is None
    req = _req("transfer switch listing", text="UL 1008", quote="Transfer switches shall be listed to UL 1008-2014.")
    page = "Bill of Material\nS043-7 Listing - UL 1008-2011"
    assert E.order_page_listing(req, _pages(page))[0] == "older"


@pytest.mark.parametrize("param,text,quote", [
    ("sub-base tank listing", "UL 142 listed for both primary and secondary containment",
     "The tank shall be UL 142 listed for both primary and secondary containment"),
    ("rain test compliance for enclosure", "rain test and accumulation of water under abnormal conditions for NEMA 3R "
     "enclosures", "comply with the requirements for the rain test and accumulation of water under abnormal conditions "
     "for NEMA 3R enclosures"),
    ("battery charger listing", "UL1236 for Category BBHH", "Battery charger shall comply with UL1236 for Category BBHH."),
    ("transfer switch withstand rating", "UL 1008", "Transfer switch withstand rating shall be tested to UL 1008."),
])
def test_a_requirement_with_an_extra_detail_is_not_proved_by_the_id_alone(param, text, quote):
    """Extra-detail guard: the order page may only prove the standard / listing itself. Real requirement texts."""
    req = _req(param, text=text, quote=quote)
    page = "Bill of Material\n18-0393-4 (2,330 USEABLE US GALLON UL 142 FUEL TANK)\nUL1236 charger\nNema 3R\nUL 1008 ATS"
    assert E.order_page_listing(req, _pages(page)) is None
    assert E.standard_listing("bom", req, _finding(req), sub_pages=_pages(page), spec_pages=_pages(quote),
                              doc_id="sub.pdf") is None


def test_iec_numbers_before_and_after_the_1997_renumbering_are_the_same_standard():
    assert E.std_refs("IEC 34-1") == E.std_refs("IEC 60034-1") == [("IEC", "60034-1", None)]
    pat = E._ref_pattern("IEC", "60034-1")
    assert pat.search(E.norm("IEC 60034-1, BS 5000, IS 1460")) and pat.search(E.norm("to IEC 34-1"))
    assert not E._ref_pattern("IEC", "60439-1").search(E.norm("IEC 60034-1"))
