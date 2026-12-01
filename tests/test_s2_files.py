"""S2 helpers that read bid files by code (speccheck/bid_files.py): file type, zip, delivery time in weeks, cost-risk
lines, the printed bidder name and malformed amounts. No AI calls."""
import zipfile
from pathlib import Path

import pytest

from speccheck.bid_files import (BidReadError, cost_risks, delivery_weeks, expand_bids, malformed_amount,
                                 read_bid_pages, vendor_name)
from speccheck.pdf_reader import Page
from speccheck.schemas import Citation

XLSX = Path("data/bids/austin_multitap/bid_akl_engineering.xlsx")
PDF = Path("data/bids/bid_riverside_vendorc_synthetic.pdf")
FORM = "NUMBER OF DAYS AFTER RECEIPT OF ORDER THE OFFEROR SHALL DELIVERY THE ITEMS TO THE CITY: | "


def pages(*lines, doc="bid.pdf"):
    return [Page(doc_id=doc, page=1, text="\n".join(lines), raw_text="\n".join(lines))]


# --- delivery time -> weeks after order -------------------------------------------------------------------------

@pytest.mark.parametrize("line,lo,hi", [
    (FORM + "90 days", 12.86, 12.86),
    (FORM + "190 Calendar days after receipt of order", 27.14, 27.14),
    (FORM + "13-15 Weeks", 13, 15),                  # the unit in the value beats the label's 'DAYS'
    (FORM + "224-238 DAYS", 32, 34),                 # a range keeps both ends
    (FORM + "43 weeks", 43, 43),
    (FORM + "90", 12.86, 12.86),                     # a bare number takes the label's unit
    ("Delivery: 30 weeks ARO.", 30, 30),
    ("Delivery: 22-24 weeks after receipt of purchase order.", 22, 24),
    ("Lead time: 6 months after order", 26, 26),
    ("Delivery: 10 working days", 2, 2),
])
def test_delivery_text_to_weeks(line, lo, hi):
    d, _ = delivery_weeks(pages("Price sheet", line), None, None)
    assert d is not None and (d.weeks_min, d.weeks_max) == (lo, hi), d
    assert d.citation.quote == line and d.citation.page == 1
    if "order" in line.lower() or "ARO" in line:
        assert d.basis == "after receipt of order"


def test_no_delivery_time_is_never_invented():
    d, why = delivery_weeks(pages("Total price $100,000.00", "Prices are valid for 30 days.",
                                  "Storage beyond 14 days after the scheduled delivery date is charged."), None, None)
    assert d is None and why == "no delivery time printed"
    # the AI's cited line is used first; the conversion is still code's
    p = pages("Delivery to site 14-16 weeks after approved submittals.", "Storage beyond 14 days after delivery.")
    cite = Citation(doc_id="bid.pdf", page=1, quote="Delivery to site 14-16 weeks after approved submittals.",
                    verified=True)
    d, _ = delivery_weeks(p, cite, "after approved submittals")
    assert (d.weeks_min, d.weeks_max, d.basis) == (14, 16, "after approved submittals")


def test_delivery_lines_that_disagree_give_no_lead_time():
    d, why = delivery_weeks(pages("Delivery: 12 weeks ARO.", "Delivery of the enclosure: 20 weeks ARO."), None, None)
    assert d is None and "disagree" in why


# --- escalation / price adjustment ------------------------------------------------------------------------------

def test_escalation_clause_is_a_cost_risk_and_boilerplate_is_not():
    p = pages("Escalation: prices increase 1% per month if shipment is delayed beyond the quoted date.",
              "The Offeror shall not charge separately for administrative, overhead, per diem, and shipping or "
              "transportation costs (travel time, fuel surcharges, mileage, stop-fee, etc.)",
              "Prices are valid for 30 days.", "Prices are firm, no escalation.")
    got = cost_risks(p)
    assert [c.quote[:30] for c in got] == ["Escalation: prices increase 1%"] and got[0].page == 1


# --- the bidder's name ------------------------------------------------------------------------------------------

def test_vendor_name_from_the_labelled_line_never_unknown():
    p = pages("MULTI-TAP TRANSFORMER PRICE SHEET", "City of Austin", "COMPANY NAME: | AKL Engineering Inc.",
              "E-MAIL ADDRESS: | someone@example.com")
    assert vendor_name("UNKNOWN", p, "bid.xlsx")[0] == "AKL Engineering Inc."
    assert vendor_name("City of Austin", p, "bid.xlsx")[0] == "AKL Engineering Inc."   # printed, but not the bidder
    assert vendor_name("AKL Engineering", p, "bid.xlsx") == ("AKL Engineering", "")    # agrees with the label
    blank = pages("COMPANY NAME:", "E-MAIL ADDRESS:")
    assert vendor_name("UNKNOWN", blank, "scan.pdf")[0] == "Unnamed bidder (scan.pdf)"
    assert vendor_name("Vendor A (synthetic)", pages("Proposal"), "a.pdf")[0] == "Vendor A (synthetic)"


# --- malformed amounts ------------------------------------------------------------------------------------------

def test_malformed_amount_grouping():
    row = "1 | 1 | 2500/2800 KVA Multi-Tap Transformer, Three Phase | $1544,000.00 | $1544,000.00"
    assert malformed_amount(1544000.0, row) == "$1544,000.00"
    assert malformed_amount(1544000.0, "Total $1,544,000.00") is None
    assert malformed_amount(1544000.0, "Total Rs 15,44,000", "INR") is None       # Indian grouping is fine in INR
    assert malformed_amount(1544000.0, "Total $15,44,000", "USD") == "$15,44,000"
    assert malformed_amount(96500.0, "SUBTOTAL FOR CATEGORY 1 = | 96500") is None  # no grouping at all is fine


# --- reading files by type, zip ---------------------------------------------------------------------------------

@pytest.mark.skipif(not (XLSX.exists() and PDF.exists()), reason="bid files missing")
def test_reader_by_file_type_and_broken_files(tmp_path):
    xl = read_bid_pages(XLSX)
    assert xl and any("COMPANY NAME" in p.text for p in xl)
    assert read_bid_pages(PDF)[0].doc_id == PDF.name
    bad = tmp_path / "renamed.xlsx"
    bad.write_bytes(b"this is not a workbook")
    with pytest.raises(BidReadError, match=r"^could not read renamed.xlsx"):
        read_bid_pages(bad)
    bad_pdf = tmp_path / "broken.pdf"
    bad_pdf.write_bytes(b"not a pdf at all")
    with pytest.raises(BidReadError, match=r"^could not read broken.pdf"):
        read_bid_pages(bad_pdf)


@pytest.mark.skipif(not (XLSX.exists() and PDF.exists()), reason="bid files missing")
def test_zip_of_bids_is_unpacked_safely(tmp_path):
    z = tmp_path / "bids.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(PDF, "vendor_c.pdf")
        zf.write(XLSX, "sheets/akl.xlsx")
        zf.writestr("../escape.pdf", b"%PDF-1.4 nothing")
        zf.writestr("readme.txt", b"hello")
    out = tmp_path / "unpacked"
    files, skipped = expand_bids([z, PDF], out)
    assert [f.name for f in files] == ["vendor_c.pdf", "akl.xlsx", PDF.name]
    assert all(out in f.parents for f in files[:2])
    assert any("unsafe path" in s for s in skipped) and any("readme.txt" in s for s in skipped)
    assert not (tmp_path / "escape.pdf").exists()
    files2, skipped2 = expand_bids([tmp_path / "missing.zip"], out)
    assert files2 == [] and skipped2[0].startswith("could not read missing.zip")
