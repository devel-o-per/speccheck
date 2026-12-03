"""S2 leveling logic on the real synthetic VRE bids. The AI is replaced by fixed answers
(written from the bid PDFs), so these tests check OUR code: sums, plugs, gaps, S1 join, ranking."""
from pathlib import Path

import pytest

from speccheck.s2_bids import S2Report, _ScopePlan, level_bids_report
from speccheck.schemas import BidExtraction, ComplianceReport, Finding, GateResult, Requirement

SPEC = Path("data/specs/spec_generator_us_vre.pdf")
BID_A = Path("data/bids/bid_vregen_vendora_synthetic.pdf")
BID_B = Path("data/bids/bid_vregen_vendorb_synthetic.pdf")
pytestmark = pytest.mark.skipif(not all(p.exists() for p in (SPEC, BID_A, BID_B)), reason="test PDFs missing")


def c(doc, page, quote):
    return {"doc_id": doc, "page": page, "quote": quote}


A = BidExtraction(
    vendor="Vendor A (synthetic)", currency="USD", total_price=69750,
    total_price_citation=c(BID_A.name, 1, "Total Proposal Price $69,750.00"),
    lead_time_weeks_min=14, lead_time_weeks_max=16, lead_time_basis="after approved submittals",
    lead_time_citation=c(BID_A.name, 1, "Delivery to site 14-16 weeks after approved submittals."),
    claims_full_compliance=False,
    line_items=[
        {"description": "Cummins C60D6C generator set on permanent trailer", "amount": 58400,
         "citation": c(BID_A.name, 1, "1 Cummins C60D6C generator set on permanent trailer, with sub-base 100-gallon $58,400.00")},
        {"description": "Type DLO output cabling", "amount": 3150,
         "citation": c(BID_A.name, 1, "2 Portable Type DLO output cabling with inline cam-lock connectors, sized for full $3,150.00")},
        {"description": "Manufacturer's field service", "amount": 2600,
         "citation": c(BID_A.name, 1, "3 Manufacturer's field service: inspection, pre-startup checks, initial startup and $2,600.00")},
        {"description": "Training", "amount": 1200,
         "citation": c(BID_A.name, 1, "4 Training of facility operation and maintenance personnel (one 4-hour session on $1,200.00")},
        {"description": "Spare parts", "amount": 1850,
         "citation": c(BID_A.name, 1, "5 Spare parts and extra materials for one year of operation, and two sets of $1,850.00")},
        {"description": "Fuel", "amount": 450,
         "citation": c(BID_A.name, 1, "6 Fuel for a full sub-base tank after completion of commissioning $450.00")},
        {"description": "Freight", "amount": 2100, "citation": c(BID_A.name, 1, "7 Freight to site $2,100.00")},
        {"description": "1-year standard warranty", "amount": None, "citation": c(BID_A.name, 1, "8 1-year standard warranty Included")},
        {"description": "OPTION: Extended warranty, 5 years", "amount": 4300,
         "citation": c(BID_A.name, 1, "Extended warranty, 5 years total, through the generator manufacturer: $4,300.00")},
    ],
    exclusions=[
        {"description": "Automatic transfer switch", "citation": c(BID_A.name, 2, "5.1 Automatic transfer switch and its installation (provided by others under a separate contract).")},
        {"description": "Sales and use tax", "citation": c(BID_A.name, 2, "5.2 Sales and use tax.")},
        {"description": "Load bank testing", "citation": c(BID_A.name, 2, "6.6 Load bank testing, including the independent testing agency and the rental of load banks, is not included in this proposal and shall be provided by others.")},
    ])

B = BidExtraction(
    vendor="Vendor B (synthetic)", currency="USD", total_price=62400,
    total_price_citation=c(BID_B.name, 1, "Total Proposal Price $62,400.00"),
    lead_time_weeks_min=18, lead_time_weeks_max=22, lead_time_basis="after receipt of purchase order",
    lead_time_citation=c(BID_B.name, 1, "Delivery to site 18-22 weeks after receipt of purchase order."),
    claims_full_compliance=True,
    line_items=[
        {"description": "Cummins C60D6R generator set, trailer-mounted", "amount": 49900,
         "citation": c(BID_B.name, 1, "1 Cummins C60D6R generator set, trailer-mounted, with 100-gallon fuel tank and $49,900.00")},
        {"description": "Type DLO output cabling", "amount": 2800,
         "citation": c(BID_B.name, 1, "2 Portable Type DLO output cabling with inline cam-lock connectors $2,800.00")},
        {"description": "Field service", "amount": 2300,
         "citation": c(BID_B.name, 1, "3 Manufacturer's field service: inspection, startup and operational checks $2,300.00")},
        {"description": "Load bank test", "amount": 3600,
         "citation": c(BID_B.name, 1, "4 Independent testing agency 4-hour load bank test at full load, including load banks $3,600.00")},
        {"description": "Spare parts", "amount": 1500,
         "citation": c(BID_B.name, 1, "5 Spare parts for one year of operation and two sets of enclosure keys $1,500.00")},
        {"description": "Fuel", "amount": 400, "citation": c(BID_B.name, 1, "6 Fuel for a full sub-base tank after commissioning $400.00")},
        {"description": "Freight", "amount": 1900, "citation": c(BID_B.name, 1, "7 Freight to site $1,900.00")},
        {"description": "1-year standard warranty", "amount": None, "citation": c(BID_B.name, 1, "8 1-year standard warranty Included")},
    ],
    exclusions=[
        {"description": "Automatic transfer switch", "citation": c(BID_B.name, 2, "5.1 Automatic transfer switch (by others).")},
        {"description": "Sales and use tax", "citation": c(BID_B.name, 2, "5.2 Sales and use tax.")},
        {"description": "Training", "citation": c(BID_B.name, 2, "6.6 Training of Owner's personnel can be provided at additional cost and is not part of this proposal.")},
    ])


def row(scope, status, a_refs, b_refs, cite=None):
    return {"scope": scope, "spec_status": status, "spec_citation": cite,
            "per_bid": [{"bid": 0, "refs": a_refs}, {"bid": 1, "refs": b_refs}]}


SPEC_LINE = c(SPEC.name, 1, "a. 40 CFR Part 60, Subpart IIII, Protection of Environment, Standards of Performance for")
PLAN = _ScopePlan(rows=[
    row("generator set", "required", ["L0"], ["L0"], SPEC_LINE),
    row("output cabling", "required", ["L1"], ["L1"], SPEC_LINE),
    row("field service", "required", ["L2"], ["L2"], SPEC_LINE),
    row("operator training", "required", ["L3"], ["X2"], SPEC_LINE),
    row("load bank test", "required", ["X2"], ["L3"], SPEC_LINE),
    row("spare parts", "required", ["L4"], ["L4"], SPEC_LINE),
    row("extended warranty", "option", ["L8"], [], SPEC_LINE),
    row("automatic transfer switch", "by_others", ["X0"], ["X0"], SPEC_LINE),
    row("sales tax", "not_in_spec", ["X1"], ["X1"]),
])


class FakeLLM:
    """Answers like the AI would, without calling one."""
    def extract(self, prompt, schema):
        if schema is BidExtraction:
            return (A if f"Document: {BID_A.name}" in prompt else B).model_copy(deep=True)
        if schema is _ScopePlan:
            return PLAN.model_copy(deep=True)
        raise AssertionError(schema)


def s1_report(model, deviations):
    f = [Finding(requirement=Requirement(req_id=f"R{i}", parameter=f"dev {i}", operator="present",
                                         citation=SPEC_LINE),
                 verdict="deviates", explanation="x",
                 gate=GateResult(citations_verified=True, confidence=0.9, passed=True)) for i in range(deviations)]
    return ComplianceReport(spec_doc=SPEC.name, submittal_doc="x", model_number=model, findings=f,
                            counts={"deviates": deviations})


@pytest.fixture(scope="module")
def report() -> S2Report:
    return level_bids_report(SPEC, [BID_A, BID_B], [s1_report("C60D6C", 1), s1_report("C60D6R", 4)], llm=FakeLLM())


def test_bid_quotes_verified(report):
    for b in report.bids:
        assert b.citations and all(c.verified for c in b.citations)


def test_plugs_match_expected(report):
    a, b = report.bids
    assert [(p["scope"], p["amount"]) for p in a.plugs] == [("load bank test", 3600)]
    assert [(p["scope"], p["amount"]) for p in b.plugs] == [("operator training", 1200)]
    assert a.leveled_price == 73350 and b.leveled_price == 63600


def test_option_gap_and_not_gaps(report):
    a, b = report.bids
    assert any("extended warranty" in g for g in report.clarifications.get(b.vendor, [])) and not a.unpriced_gaps
    assert not b.unpriced_gaps          # a missing OPTION is a question for the bidder, not an unpriced gap
    assert all("transfer switch" not in p["scope"] and "tax" not in p["scope"] for p in a.plugs + b.plugs)


def test_sum_checked_by_code(report):
    assert any("add up to the total" in n and "Vendor A" in n for n in report.notes)
    assert any("add up to the total" in n and "Vendor B" in n for n in report.notes)


def test_s1_joined_and_false_claim_is_a_conflict(report):
    a, b = report.bids
    assert (a.deviations, b.deviations) == (1, 4)
    assert len(report.conflicts) == 1 and report.conflicts[0].vendor == "Vendor B (synthetic)"
    assert any("fully comply" in c.quote for c in report.conflicts[0].citations)


def test_cheapest_is_not_recommended(report):
    assert report.recommendation.startswith("Vendor A (synthetic)")
    assert any("cheapest after leveling" in r for r in report.recommendation_reasons)


def test_lead_time_normalized_with_labeled_assumption(report):
    assert any("18-22 weeks after PO" in n and "Vendor A" in n for n in report.notes)
    assert report.assumptions and all(x.value_min <= x.value_max for x in report.assumptions)


def test_unverified_price_is_never_a_plug():
    bad = A.model_copy(deep=True)
    bad.exclusions = A.exclusions  # unchanged
    b2 = B.model_copy(deep=True)
    b2.line_items[3].citation.quote = "4 Load bank test priced at $9,999.00"  # not printed in the bid

    class L(FakeLLM):
        def extract(self, prompt, schema):
            if schema is BidExtraction:
                return (bad if f"Document: {BID_A.name}" in prompt else b2).model_copy(deep=True)
            return super().extract(prompt, schema)
    rep = level_bids_report(SPEC, [BID_A, BID_B], llm=L())
    assert not rep.bids[0].plugs and any("load bank" in g for g in rep.bids[0].unpriced_gaps)


def test_s2_rules_from_b_key_vregen_4bids():
    """Rules from B's frozen key eval/s2s3_keys/vregen_4bids.json, on a small made-up 3-bid case (code only):
    - a required item a bid EXCLUDES and nobody prices = unpriced gap (counts in ranking);
    - a required item a bid does NOT MENTION and nobody prices = a question for the bidder, not a gap;
    - an item not in the spec that one bid excludes but every other bid prices (freight) = plug (common scope);
    - printed total != line items: flagged, leveled from the larger amount, recommendation made conditional."""
    from speccheck.s2_bids import _level, _recommend, _ScopePlan, _ScopeRow, _ScopeRef
    from speccheck.schemas import BidExclusion, BidExtraction, BidLineItem, Citation

    def c(q):
        return Citation(doc_id="x", page=1, quote=q, verified=True)

    def bid(v, total, items, excl=()):
        return BidExtraction(vendor=v, currency="USD", total_price=total,
                             line_items=[BidLineItem(description=d, amount=a, citation=c(d)) for d, a in items],
                             exclusions=[BidExclusion(description=d, citation=c(d)) for d in excl])
    p = bid("P", 1000, [("genset", 900), ("freight", 100)])
    q = bid("Q", 1150, [("genset", 1000), ("freight", 150)])
    r = bid("R", 950, [("genset", 950)], excl=["freight", "air permit"])
    spec = c("air permit by the contractor")
    plan = _ScopePlan(rows=[
        _ScopeRow(scope="genset", spec_status="required", spec_citation=spec,
                  per_bid=[_ScopeRef(bid=0, refs=["L0"]), _ScopeRef(bid=1, refs=["L0"]), _ScopeRef(bid=2, refs=["L0"])]),
        _ScopeRow(scope="freight", spec_status="not_in_spec",
                  per_bid=[_ScopeRef(bid=0, refs=["L1"]), _ScopeRef(bid=1, refs=["L1"]), _ScopeRef(bid=2, refs=["X0"])]),
        _ScopeRow(scope="air permit", spec_status="required", spec_citation=spec,
                  per_bid=[_ScopeRef(bid=0, refs=[]), _ScopeRef(bid=1, refs=[]), _ScopeRef(bid=2, refs=["X1"])]),
    ])
    bids, _, clar = _level(plan, [p, q, r])
    bp, bq, br = bids
    assert [(x["scope"], x["amount"]) for x in br.plugs] == [("freight", 150)]       # highest other price
    assert br.leveled_price == 1100 and len(br.unpriced_gaps) == 1 and "excludes" in br.unpriced_gaps[0]
    assert not bp.unpriced_gaps and any("confirm it is included" in a for a in clar["P"])   # silent -> ask
    # total mismatch: P prints 990 but its line items add up to 1,000
    p2 = bid("P", 990, [("genset", 900), ("freight", 100)])
    bids2, _, _ = _level(plan, [p2, q, r])
    assert bids2[0].leveled_price == 1000                                           # the larger amount
    rec, *_ = _recommend(bids2, [p2, q, r], [[], [], []], [])
    assert rec.startswith("P") and "confirm P's total" in rec, rec


def test_common_scope_plug_is_a_labeled_assumption():
    """B's request: the freight plug (not named in the spec, every other bidder prices it) is a labeled assumption;
    a plug for a required spec item is not an assumption."""
    from speccheck.s2_bids import _plug_assumptions
    from speccheck.schemas import LeveledBid
    d = LeveledBid(vendor="D", currency="USD", total_price=59330, leveled_price=61430, plugs=[
        {"scope": "Freight to site", "amount": 2100, "source_vendor": "Vendor A",
         "why": "D excludes it; every other bidder prices it (common scope)"},
        {"scope": "Training", "amount": 1200, "source_vendor": "Vendor A", "why": "D excludes it; the spec requires it"}])
    a = _plug_assumptions([d])
    assert len(a) == 1 and a[0].value_min == 2100 and "not named in the spec" in a[0].name and "Vendor A" in a[0].note


def test_silent_required_item_is_never_plugged_only_asked():
    """B's rule (Sun Nov 29): plug only what a bid EXPLICITLY excludes. Vendor D bundles training into its priced
    field-service line; when the AI marks training 'not_mentioned', code must not charge D for it again."""
    from speccheck.s2_bids import _level, _ScopePlan, _ScopeRow, _ScopeRef
    from speccheck.schemas import BidExclusion, BidExtraction, BidLineItem, Citation

    def c(q):
        return Citation(doc_id="x", page=1, quote=q, verified=True)

    def bid(v, total, items, excl=()):
        return BidExtraction(vendor=v, currency="USD", total_price=total,
                             line_items=[BidLineItem(description=d, amount=a, citation=c(d)) for d, a in items],
                             exclusions=[BidExclusion(description=d, citation=c(d)) for d in excl])
    spec = c("training of Owner's personnel")
    a = bid("A", 1000, [("genset", 800), ("Training", 200)])
    d = bid("D", 950, [("genset", 700), ("Manufacturer's field service: startup and one training session for "
                                         "Owner's operation and maintenance personnel", 250)])
    plan = _ScopePlan(rows=[
        _ScopeRow(scope="genset", spec_status="required", spec_citation=spec,
                  per_bid=[_ScopeRef(bid=0, refs=["L0"]), _ScopeRef(bid=1, refs=["L0"])]),
        _ScopeRow(scope="Training", spec_status="required", spec_citation=spec,
                  per_bid=[_ScopeRef(bid=0, refs=["L1"]), _ScopeRef(bid=1, refs=[])]),   # AI: D 'not_mentioned'
    ])
    bids, _, clar = _level(plan, [a, d])
    bd = bids[1]
    assert bd.plugs == [] and bd.leveled_price == 950 and bd.unpriced_gaps == []
    assert any("may be included in D's line 2" in x and "not plugged" in x for x in clar["D"]), clar
    # an explicit exclusion is still plugged with the other bidder's price
    d_x = bid("D", 950, [("genset", 700)], excl=["Training"])
    plan.rows[1].per_bid[1].refs = ["X0"]
    bids2, _, _ = _level(plan, [a, d_x])
    assert [(p["scope"], p["amount"]) for p in bids2[1].plugs] == [("Training", 200)]
    assert bids2[1].leveled_price == 1150


# --- one unreadable bid never stops the set; a malformed amount never wins on price -----------------------------

def test_unreadable_bid_is_reported_and_the_others_are_still_leveled(tmp_path):
    broken = tmp_path / "broken.pdf"
    broken.write_bytes(b"not a pdf at all")
    rep = level_bids_report(SPEC, [BID_A, broken, BID_B], llm=FakeLLM())
    assert [b.vendor for b in rep.bids] == ["Vendor A (synthetic)", "Vendor B (synthetic)"]
    assert len(rep.unreadable) == 1 and rep.unreadable[0].startswith("could not read broken.pdf: ")
    assert rep.recommendation and rep.bid_files == [BID_A.name, BID_B.name]
    assert any(n.startswith("could not read broken.pdf") for n in rep.notes)


def test_a_scan_without_text_is_never_sent_to_the_ai(tmp_path):
    from reportlab.pdfgen import canvas
    blank = tmp_path / "scan.pdf"
    cv = canvas.Canvas(str(blank))
    cv.showPage()
    cv.save()

    class L(FakeLLM):
        def extract(self, prompt, schema):
            assert "scan.pdf" not in prompt, "a page-less scan must not reach the AI"
            return super().extract(prompt, schema)
    rep = level_bids_report(SPEC, [BID_A, BID_B, blank], llm=L())
    assert len(rep.bids) == 2 and "no text on any page" in rep.unreadable[0]


def test_malformed_amount_on_the_cheapest_bid_is_unconfirmed_and_never_recommended():
    from speccheck.s2_bids import _level, _recommend, _ScopePlan, _ScopeRow, _ScopeRef
    from speccheck.schemas import BidExtraction, BidLineItem, Citation

    def c(q):
        return Citation(doc_id="x", page=2, quote=q, verified=True)
    cheap = BidExtraction(vendor="P", currency="USD", total_price=900.0, total_price_citation=c("Total | $9,00"),
                          line_items=[BidLineItem(description="genset", amount=900.0, citation=c("1 genset | $9,00"))])
    fair = BidExtraction(vendor="Q", currency="USD", total_price=1000.0, total_price_citation=c("Total | $1,000.00"),
                         line_items=[BidLineItem(description="genset", amount=1000.0, citation=c("1 genset | $1,000.00"))])
    plan = _ScopePlan(rows=[_ScopeRow(scope="genset", spec_status="required", spec_citation=c("genset"),
                                      per_bid=[_ScopeRef(bid=0, refs=["L0"]), _ScopeRef(bid=1, refs=["L0"])])])
    bids, _, clar = _level(plan, [cheap, fair])
    assert bids[0].leveled_price is None and bids[0].quoted_price == 900.0      # shown as read, not leveled
    assert any("$9,00" in q and "unconfirmed" in q for q in clar["P"])
    rec, reasons, *_ = _recommend(bids, [cheap, fair], [[], []], [])
    assert rec.startswith("Q"), rec
    assert any(r.startswith("P: leveled price unconfirmed: amount printed as '$9,00'") and "not eligible for award"
               in r for r in reasons), reasons
    alone, why, *_ = _recommend(bids[:1], [cheap], [[]], [])
    assert alone is None and any("unconfirmed" in r for r in why)              # never recommended on its own either


@pytest.mark.parametrize("name", ["bid_kbs.xlsx", "bid_power_equip.xlsx"])
def test_a_line_item_printed_no_bid_is_never_included(name):
    """The AI listed the NO BID rows as line items with no price; a line item with no price counts as 'included'
    unless code reads 'NO BID' on its printed row. Real rows from two bid sheets."""
    from pathlib import Path
    from speccheck.bid_files import not_bid_rows, read_bid_pages
    from speccheck.s2_bids import _not_bid_items, _status
    from speccheck.schemas import BidExtraction, BidLineItem, Citation
    pages = read_bid_pages(Path("data/bids/austin_switchgear") / name)
    rows = not_bid_rows(pages)
    row_15 = next(c for item, c in rows if item == "1.5")
    priced = next(ln for ln in pages[0].text.split("\n") if ln.startswith("1.4 |"))
    bid = BidExtraction(vendor="V", currency="USD", line_items=[
        BidLineItem(description="1.4 switchgear", amount=1.0, citation=Citation(doc_id=name, page=1, quote=priced[:90])),
        BidLineItem(description="1.5 switchgear", amount=None, citation=Citation(doc_id=name, page=1,
                                                                                quote=row_15.quote[:60]))])
    nb = _not_bid_items(bid, rows)
    assert nb == {1}
    assert _status(bid, [1], [], nb) == "excluded" and _status(bid, [1], []) == "included"
    assert _status(bid, [0], [], nb) == "priced"


def test_a_bid_with_lines_not_bid_ranks_after_every_complete_bid():
    """General rule: a bid that leaves line items 'NO BID' cannot take the whole scope; it ranks after the complete
    bids even when its plugged total is lower, and a note gives the difference from the data."""
    from speccheck.s2_bids import _recommend
    from speccheck.schemas import BidExtraction, LeveledBid
    plug = {"scope": "line 1.5", "amount": 538110.0, "source_vendor": "Complete Co", "citation": {}, "why": "", "rule": ""}
    bids = [LeveledBid(vendor="Complete Co", currency="USD", quoted_price=1030444, leveled_price=1030444),
            LeveledBid(vendor="Partial Co", currency="USD", quoted_price=465775, leveled_price=1003885, plugs=[plug])]
    ext = [BidExtraction(vendor=b.vendor, currency="USD") for b in bids]
    rec, reasons, *_ = _recommend(bids, ext, [[], []], [], {"Partial Co": 4})
    assert rec.startswith("Complete Co: best of the complete bids")
    note = next(r for r in reasons if r.startswith("Partial Co would be"))
    assert "USD 26,559 lower" in note and "4 line item(s) were not bid" in note and "Complete Co's prices" in note
    rec, *_ = _recommend(bids, ext, [[], []], [], {})
    assert rec.startswith("Partial Co: lowest leveled price")   # without NO BID lines: price decides as before
