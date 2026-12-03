"""Odd inputs a judge may send: a file that is not a PDF, an empty file, a scanned page with no text layer. S1 and S2
must give a clean result that names the file and sends it to a person - never a crash. No AI calls."""
import fitz
import pytest

from speccheck import llm as L
from speccheck.s1_compliance import check_submittal
from speccheck.s2_bids import level_bids_report

SPEC = "data/specs/spec_generator_us_vre.pdf"
BID = "data/bids/bid_vregen_vendord_synthetic.pdf"


@pytest.fixture()
def odd(tmp_path):
    (tmp_path / "not_a_pdf.pdf").write_text("this is not a pdf")
    (tmp_path / "empty.pdf").write_bytes(b"")
    src, out = fitz.open(BID), fitz.open()
    for page in src:   # a scan: each page becomes a picture, no text layer
        np_ = out.new_page(width=page.rect.width, height=page.rect.height)
        np_.insert_image(np_.rect, pixmap=page.get_pixmap(dpi=72))
    out.save(str(tmp_path / "scan.pdf"))
    return tmp_path


@pytest.fixture(autouse=True)
def no_ai(monkeypatch):
    def _no(*a, **k):
        raise AssertionError("an AI call happened")
    monkeypatch.setattr(L.LLM, "_call", _no)
    monkeypatch.setattr(L.LLM, "extract", _no)


@pytest.mark.parametrize("name", ["not_a_pdf.pdf", "empty.pdf", "scan.pdf"])
def test_s1_odd_submittal_gives_a_clean_review_result(odd, name):
    rep = check_submittal(SPEC, odd / name, None)
    assert rep.counts == {"needs_review": 1, "unreadable_documents": 1}
    f = rep.findings[0]
    assert f.verdict == "needs_review" and name in f.explanation and "a person reviews" in f.explanation


def test_s1_odd_spec_is_named(odd):
    rep = check_submittal(odd / "empty.pdf", BID, None)
    assert "empty.pdf" in rep.findings[0].explanation and rep.counts["unreadable_documents"] == 1


@pytest.mark.parametrize("name", ["not_a_pdf.pdf", "empty.pdf", "scan.pdf"])
def test_s2_odd_bid_is_reported_unreadable(odd, name):
    rep = level_bids_report(SPEC, [odd / name])
    assert rep.bids == [] and any(name in u and u.startswith("could not read") for u in rep.unreadable)
