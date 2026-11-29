"""S3 delivery risk and the coordinator (Ripple Check), with fixed AI answers for S2 and a schedule CSV
in Person B's format (dates as in data/schedules/schedule_vregen_synthetic.csv)."""
from datetime import date

import pytest

from speccheck.coordinator import review_package
from speccheck.s2_bids import LeadTime, S2Report
from speccheck.s3_delivery import assess_delivery_risk, read_schedule
from speccheck.schemas import LeveledBid
from tests.test_s2_bids import BID_A, BID_B, SPEC, FakeLLM, s1_report

SCHEDULE = """activity_id,activity_name,equipment_tag,equipment_type,required_on_site,predecessor,notes
A100,PO / award - standby generator package,,generator,2026-12-14,,SYNTHETIC
A200,Generator GEN-1 delivered to site,GEN-1,generator,2027-06-07,A100,SYNTHETIC need-by
"""
LOG = """submittal_no,spec_section,title,vendor,status,submitted_date,returned_date,revision
263213-01,26 32 13,Engine generator product data,Award pending,Not yet submitted,,,0
"""


@pytest.fixture()
def files(tmp_path):
    s, lg = tmp_path / "schedule_vregen_synthetic.csv", tmp_path / "submittal_log_vregen_synthetic.csv"
    s.write_text(SCHEDULE, encoding="utf-8")
    lg.write_text(LOG, encoding="utf-8")
    return s, lg


def test_schedule_read(files):
    po, po_c, need, need_c, tag = read_schedule(files[0])
    assert (po, need, tag) == (date(2026, 12, 14), date(2027, 6, 7), "GEN-1")
    assert po_c.page == 2 and "PO / award" in po_c.quote and need_c.page == 3


def s2(dev_a, dev_b):
    lt = dict(weeks_after_po_min=18, weeks_after_po_max=22, quoted="x", how="y")
    return S2Report(
        bids=[LeveledBid(vendor="A", currency="USD", leveled_price=73350, deviations=dev_a),
              LeveledBid(vendor="B", currency="USD", leveled_price=63600, deviations=dev_b)],
        lead_times=[LeadTime(vendor="A", **lt), LeadTime(vendor="B", **lt)])


def test_no_deviations_on_time(files):
    a, b = assess_delivery_risk(s2(0, 0), files[0])
    # 18-22 weeks after Dec 14, 2026 = Apr 19 - May 17, 2027; need-by Jun 7 -> 21 to 49 days of slack
    assert (a.expected_delivery_earliest, a.expected_delivery_latest) == (date(2027, 4, 19), date(2027, 5, 17))
    assert (a.slack_days_min, a.slack_days_max, a.risk_level) == (21, 49, "low") and not a.assumptions


def test_deviations_ripple_into_delivery(files):
    a, b = assess_delivery_risk(s2(1, 5), files[0], submittal_log_path=files[1])
    # A: 1 deviation -> 1 cycle (3-6 weeks): 21-28 weeks -> May 10 - Jun 28, 2027
    assert (a.expected_delivery_latest, a.slack_days_min) == (date(2027, 6, 28), -21)
    # B: 5 deviations -> 2 cycles (6-12 weeks): 24-34 weeks -> May 31 - Aug 9, 2027
    assert (b.expected_delivery_latest, b.slack_days_min, b.risk_level) == (date(2027, 8, 9), -63, "high")
    assert b.assumptions[0].value_min == 6 and b.assumptions[0].value_max == 12
    assert any("before the PO" in x for x in a.actions) and any("Not yet submitted" in d for d in a.drivers)
    assert all(c.doc_id.endswith(".csv") for c in a.citations[:2])


def test_review_package_ripple_check(files):
    reports = [s1_report("C60D6C", 1), s1_report("C60D6R", 5)]
    rep = review_package(SPEC, [], [BID_A, BID_B], files[0], files[1], llm=FakeLLM(), compliance=reports,
                         package_name="VRE standby generator")
    assert rep.recommendation.startswith("Award to Vendor A (synthetic)")
    ripple = [r for r in rep.recommendation_reasons if r.startswith("Ripple Check: Vendor B")]
    assert ripple and "5 deviation(s) on C60D6R" in ripple[0] and "high risk" in ripple[0]
    assert any(c.kind == "bid_claims_compliance_but_deviations_found" for c in rep.conflicts)
    assert rep.review_queue_count >= 1 and len(rep.risks) == 2 and rep.meta.seconds >= 0


def test_off_list_model_is_not_sent_to_rfi(files):
    """An off-list model cannot be fixed by an RFI: one action line says so; only the other deviations go to RFI."""
    b = s1_report("C60D6R", 4)
    b.findings[0].explanation = "C60D6R is not on the acceptable list of the spec (Cummins C60D6C)."
    rep = review_package(SPEC, [], [BID_A, BID_B], files[0], files[1], llm=FakeLLM(),
                         compliance=[s1_report("C60D6C", 0), b])
    lines = [r for r in rep.recommendation_reasons if r.startswith("Vendor B (synthetic): ") and "RFI" in r]
    assert len(lines) == 1, lines
    assert "an RFI cannot fix this" in lines[0] and "the other 3 deviation(s) need an RFI" in lines[0]
    assert "(RFI or clarification):" not in lines[0]


@pytest.mark.parametrize("devs_a,devs_b,weeks_b,winner", [
    (0, 0, None, "Vendor B"),         # no deviations, no real gaps (a missing option is only a question): price wins
    (0, 2, "3-6 weeks", "Vendor A"),  # 1-2 deviations = 1 resubmittal cycle
    (0, 3, "6-12 weeks", "Vendor A"), # 3+ deviations = 2 cycles
    (2, 0, None, "Vendor B"),         # deviations on the dearer bid: the cheaper, clean bid wins
])
def test_what_if_s1_finds(files, devs_a, devs_b, weeks_b, winner):
    """Whatever S1 ends up finding, S2/S3/coordinator react only to the deviation counts, the same way every time."""
    rep = review_package(SPEC, [], [BID_A, BID_B], files[0], files[1], llm=FakeLLM(),
                         compliance=[s1_report("C60D6C", devs_a), s1_report("C60D6R", devs_b)])
    assert rep.recommendation.startswith(f"Award to {winner}"), rep.recommendation
    rb = next(r for r in rep.recommendation_reasons if r.startswith("Ripple Check: Vendor B"))
    if weeks_b:
        assert f"resubmittal adds {weeks_b}" in rb, rb
    else:
        assert "resubmittal adds" not in rb, rb



def test_slack_words():
    from speccheck.coordinator import _slack_words
    assert _slack_words(21, 49) == "21 to 49 days of slack"
    assert _slack_words(-63, 7) == "between 63 days late and 7 days early"
    assert _slack_words(-126, -42) == "42 to 126 days late"      # both late: no "-42 days early"
    assert _slack_words(-42, 0) == "up to 42 days late"