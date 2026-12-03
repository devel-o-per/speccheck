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


# --- lead-time units, per-line lead times, NO BID rows, freight (real rows from the Austin bid sheets) -------------
SG = Path("data/bids/austin_switchgear")


def _row_page(*rows, doc="bid.xlsx"):
    """A sheet as the workbook reader returns it: one text line per row (cells joined by ' | ') and the table."""
    table = [list(r) for r in rows]
    text = "\n".join(" | ".join(c for c in r if c) for r in table)
    return [Page(doc_id=doc, page=1, text=text, raw_text=text, tables=[table])]


@pytest.mark.parametrize("line,lo,hi", [
    # a bare amount in the last cell never takes 'Days' from a neighbouring cell: the unit cell is the time
    ("1.1 | 1302 | SWITCHGEAR, DISTRIBUTION, URD, 3PH, 600A, 15KV | 5 | EA | 280 Calendar Days | 46716 | 233580", 40, 40),
    ("1.4 | 16000 | SWITCHGEAR, PAD MOUNTED, 3 PHASE, DEADFRONT | 2 | EA | 38-42 WKS | 27205 | 54410", 38, 42),
    (FORM + "13-15 Weeks", 13, 15),     # a labelled line still works as before
])
def test_duration_is_the_cell_with_its_own_unit(line, lo, hi):
    d, _ = delivery_weeks(pages(line), Citation(doc_id="bid.pdf", page=1, quote=line, verified=True), None)
    assert d is not None and (d.weeks_min, d.weeks_max) == (lo, hi), (d, line)


def test_a_lead_time_over_five_years_is_unclear_never_used():
    d, why = delivery_weeks(pages(FORM + "1700 weeks"), None, None)
    assert d is None and why.startswith("lead time unclear")
    d, why = delivery_weeks(pages("1.1 | 1302 | SWITCHGEAR | 5 | EA | 46716 | 233580"), None, None)
    assert d is None   # a row of amounts with no unit gives no lead time at all


def test_per_line_lead_times_the_longest_line_governs():
    """Real columns: lines in weeks with a longer line (Priester-Mell), and days under a 'LEAD TIME (days)' heading
    (KBS). The order is late as its longest line; the note gives the range and the lines."""
    head = ("ITEM NO.", "AE STOCK NO.", "ITEM DESCRIPTION", "EST. QTY.", "U/M", "LEAD TIME (days)", "UNIT PRICE",
            "EXTENDED PRICE")
    pm = _row_page(head, ("1.4", "16000", "SWITCHGEAR, PAD MOUNTED", "2", "EA", "38-42 WKS", "27205", "54410"),
                   ("1.5", "19954", "SWITCHGEAR, 15 KV, ATO", "1", "EA", "52-56 WKS PLUS DRAWING TIME, IF NEEDED",
                    "119720", "119720"),
                   ("1.7", "6920", "BLADE & HINGE, ASSEMBLY", "22", "EA", "14-16 WKS", "1330", "29260"))
    d, _ = delivery_weeks(pm, None, None)
    assert (d.weeks_min, d.weeks_max) == (52, 56) and "14-56 weeks" in d.note and "1.5" in d.citation.quote
    kbs = _row_page(head, ("1.1", "1302", "SWITCHGEAR, DISTRIBUTION", "5", "EA", "238", "24625", "123125"),
                    ("1.5", "19954", "SWITCHGEAR, 15 KV, ATO", "1", "EA", "NO BID", "NOBID", "NO BID"))
    d, _ = delivery_weeks(kbs, None, None)
    assert (d.weeks_min, d.weeks_max) == (34, 34)   # one line: 238 days under a (days) heading, NO BID gives nothing


@pytest.mark.parametrize("name,items", [("bid_techline.xlsx", ["1.5", "1.6", "1.7", "1.8"]),
                                        ("bid_kbs.xlsx", ["1.5", "1.6", "1.7", "1.8"]),
                                        ("bid_power_equip.xlsx", ["1.5", "1.6", "1.7", "1.8"]),
                                        ("bid_priester_mell.xlsx", [])])
def test_no_bid_rows_read_from_the_sheet(name, items):
    from speccheck.bid_files import not_bid_rows
    rows = not_bid_rows(read_bid_pages(SG / name))
    assert [r[0] for r in rows] == items and all(r[1].verified for r in rows)


def test_text_explaining_no_bid_is_not_a_no_bid_row():
    from speccheck.bid_files import not_bid_rows
    assert not_bid_rows(read_bid_pages(Path("data/bids/austin_multitap/bid_twenty_percent_plus.pdf"))) == []
    assert not_bid_rows(read_bid_pages(XLSX)) == []


def test_freight_on_top_of_the_price_is_a_cost_risk_and_fob_destination_is_not():
    from speccheck.bid_files import freight_charges
    pe = freight_charges(read_bid_pages(SG / "bid_power_equip.xlsx"))
    assert len(pe) == 1 and "FOB Chino, CA: Prepaid / Add to Invoice" in pe[0].quote
    vd = freight_charges(read_bid_pages(Path("data/bids/bid_vregen_vendord_synthetic.pdf")))
    assert len(vd) == 1 and "freight to site is not included" in vd[0].quote
    for clean in (SG / "bid_priester_mell.xlsx", SG / "bid_techline.xlsx", XLSX,
                  Path("data/bids/austin_multitap/bid_twenty_percent_plus.pdf"), PDF):
        assert freight_charges(read_bid_pages(clean)) == [], clean   # 'FOB DESTINATION, PREPAID AND ALLOWED'


# --- lead times in words, and the bidder named on the bid form (made-up wording) ----------------------------------
@pytest.mark.parametrize("line,lo,hi", [
    ("Delivery: twelve (12) weeks after receipt of order", 12, 12),
    ("Lead time: twenty-six weeks after approval of drawings", 26, 26),
    ("Delivery: six and a half months ARO", 28.17, 28.17),        # months x 52/12, as before
    ("Delivery: three to four months after receipt of order", 13, 17.33),
    ("Shipment within 7 and a half weeks", 7.5, 7.5),
])
def test_lead_time_written_in_words(line, lo, hi):
    d, _ = delivery_weeks(pages(line), None, None)
    assert d is not None and (round(d.weeks_min, 2), round(d.weeks_max, 2)) == (lo, hi), (line, d)


def test_number_words_never_touch_other_text():
    from speccheck.bid_files import numbers_from_words
    assert numbers_from_words("one (1) year warranty") == "1 year warranty"
    assert numbers_from_words("Phase one complete; someone signed") == "Phase 1 complete; someone signed"
    assert numbers_from_words("14-16 weeks") == "14-16 weeks"


@pytest.mark.parametrize("label", ["Name of Bidder: Example Power LLC", "Bidder's Legal Name: | Example Power LLC",
                                   "Submitted by: Example Power LLC", "Company Name: Example Power LLC"])
def test_the_bidder_is_the_name_on_the_bid_form_not_the_maker_on_an_attached_quote(label):
    """Page 1 is the bid form; page 2 is a maker's quotation attached to it. The bidder is the form's name."""
    form = Page(doc_id="bid.pdf", page=1, text=f"BID FORM\n{label}\nTotal bid: $100,000", raw_text="")
    quote = Page(doc_id="bid.pdf", page=2, text="QUOTATION\nMakerCo Generators Inc.\nModel MX-100", raw_text="")
    name, how = vendor_name("MakerCo Generators Inc.", [form, quote], "bid.pdf")
    assert name == "Example Power LLC" and "p.1" in how
