"""Tests for speccheck/xlsx_reader.py.

Part 1: the 5 real City of Austin Excel bids (data/bids/austin_multitap): price and delivery cells
        appear as text in the right row and column (values from eval/s2_real_keys/austin_multitap.json).
Part 2: small workbooks built here with zipfile (shared and inline strings, formulas, numbers,
        dates, rich text, 1904 dates, sheet order).
Part 3: files that cannot be read raise ValueError("could not read <file>: ...").
"""
import json
import zipfile
from pathlib import Path

import pytest

from speccheck.pdf_reader import Page
from speccheck.xlsx_reader import read_xlsx

BIDS = Path("data/bids/austin_multitap")
KEY = Path("eval/s2_real_keys/austin_multitap.json")
COL_F, COL_G = 5, 6   # 0-based column positions of F and G


def _plain(x: float) -> str:
    return str(int(x)) if x == int(x) else f"{x:.15g}"


def _austin_xlsx_bids():
    if not KEY.exists():
        return []
    key = json.loads(KEY.read_text(encoding="utf-8"))
    return [b for b in key["bids"] if b["file"].endswith(".xlsx")]


# --------------------------------------------------------------------------- part 1: real bids
@pytest.mark.skipif(not BIDS.exists() or not KEY.exists(), reason="Austin bids not in data/bids")
@pytest.mark.parametrize("bid", _austin_xlsx_bids(), ids=lambda b: b["file"])
def test_austin_bid_price_and_delivery_in_right_row(bid):
    pages = read_xlsx(BIDS / bid["file"])
    assert all(isinstance(p, Page) for p in pages)
    assert [p.page for p in pages] == list(range(1, len(pages) + 1))
    assert all(p.doc_id == bid["file"] for p in pages)
    assert all(p.text == p.raw_text for p in pages)

    sheet = [p for p in pages if p.text.splitlines()[0] == "COMMODITIES"]
    assert len(sheet) == 1, "one COMMODITIES sheet"
    p = sheet[0]
    rows = p.tables[0]
    price = _plain(bid["price"])

    # price: the subtotal row has it in column G, and the item 1.1 row has it as the extended price
    subtotal = [r for r in rows if r and r[0].startswith("SUBTOTAL FOR CATEGORY 1")]
    assert len(subtotal) == 1 and subtotal[0][COL_G] == price
    item = [r for r in rows if r and r[0] == "1.1"]
    assert len(item) == 1 and item[0][COL_G] == price
    assert f"SUBTOTAL FOR CATEGORY 1 = | {price}" in p.text.splitlines()

    # delivery: written exactly as the bidder wrote it, in column F of the "NUMBER OF DAYS" row
    delivery = [r for r in rows if r and r[0].startswith("NUMBER OF DAYS AFTER RECEIPT OF ORDER")]
    assert len(delivery) == 1 and delivery[0][COL_F] == bid["delivery_as_written"]
    line = [l for l in p.text.splitlines() if l.startswith("NUMBER OF DAYS AFTER RECEIPT OF ORDER")]
    assert line and line[0].endswith(" | " + bid["delivery_as_written"])


@pytest.mark.skipif(not BIDS.exists(), reason="Austin bids not in data/bids")
def test_austin_pdf_bid_is_refused_by_the_excel_reader():
    pdfs = sorted(BIDS.glob("*.pdf"))
    if not pdfs:
        pytest.skip("no PDF bid in the folder")
    with pytest.raises(ValueError, match=r"could not read .*\.pdf: it is a PDF file"):
        read_xlsx(pdfs[0])


# --------------------------------------------------------------------------- part 2: built workbooks
NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
RNS = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"


def make_xlsx(path: Path, sheets: list[tuple[str, str]], shared: list[str] | None = None,
              styles: str | None = None, date1904: bool = False, sheet_order: list[int] | None = None) -> Path:
    """sheets = [(name, sheetData inner XML)]. sheet_order maps workbook position -> sheet file number."""
    order = sheet_order or list(range(1, len(sheets) + 1))
    wb_sheets = "".join(f'<sheet name="{sheets[i - 1][0]}" sheetId="{k}" r:id="rId{i}"/>'
                        for k, i in enumerate(order, start=1))
    pr = '<workbookPr date1904="1"/>' if date1904 else "<workbookPr/>"
    rels = "".join(f'<Relationship Id="rId{i}" Type="{REL}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                   for i in range(1, len(sheets) + 1))
    n = len(sheets)
    rels += f'<Relationship Id="rId{n + 1}" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
    rels += f'<Relationship Id="rId{n + 2}" Type="{REL}/styles" Target="styles.xml"/>'
    sst = "".join(s if s.startswith("<si>") else f"<si><t>{s}</t></si>" for s in (shared or []))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("xl/workbook.xml", f"<workbook {NS} {RNS}>{pr}<sheets>{wb_sheets}</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rels}</Relationships>')
        z.writestr("xl/sharedStrings.xml", f"<sst {NS}>{sst}</sst>")
        z.writestr("xl/styles.xml", styles or f'<styleSheet {NS}><cellXfs><xf numFmtId="0"/></cellXfs></styleSheet>')
        for i, (_, data) in enumerate(sheets, start=1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", f"<worksheet {NS}><sheetData>{data}</sheetData></worksheet>")
    return path


def test_shared_inline_formula_and_numbers(tmp_path):
    data = ('<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="inlineStr"><is><t>Lead time</t></is></c></row>'
            '<row r="3"><c r="A3"><v>96500</v></c><c r="B3"><v>12.0</v></c><c r="C3"><v>20.100000000000001</v></c>'
            '<c r="D3"><f>A3*2</f><v>193000</v></c><c r="E3" t="str"><f>"x"&amp;"y"</f><v>xy</v></c>'
            '<c r="F3" t="b"><v>1</v></c><c r="G3" t="e"><v>#N/A</v></c></row>'
            '<row r="5"><c r="B5"><f>A3+1</f></c></row>')   # formula never calculated: no saved value
    path = make_xlsx(tmp_path / "bid.xlsx", [("Prices", data)], shared=["Unit price"])
    pages = read_xlsx(path)
    assert len(pages) == 1
    p = pages[0]
    assert p.page == 1 and p.doc_id == "bid.xlsx" and p.text == p.raw_text
    assert p.text.splitlines() == ["Prices", "Unit price | Lead time",
                                   "96500 | 12 | 20.1 | 193000 | xy | TRUE | #N/A"]
    assert p.tables == [[["Unit price", "", "Lead time"],
                         ["96500", "12", "20.1", "193000", "xy", "TRUE", "#N/A"]]]


def test_rich_text_runs_and_phonetic_text(tmp_path):
    rich = "<si><r><t>Delivery: </t></r><r><rPr><b/></rPr><t>16-18 weeks</t></r><rPh><t>X</t></rPh></si>"
    path = make_xlsx(tmp_path / "r.xlsx", [("S", '<row r="1"><c r="A1" t="s"><v>0</v></c></row>')], shared=[rich])
    assert read_xlsx(path)[0].text.splitlines()[1] == "Delivery: 16-18 weeks"


def test_line_breaks_inside_a_cell_stay_on_one_line(tmp_path):
    path = make_xlsx(tmp_path / "n.xlsx",
                     [("S", '<row r="1"><c r="A1" t="inlineStr"><is><t xml:space="preserve">Price\nincludes freight </t></is></c>'
                            '<c r="B1"><v>5</v></c></row>')])
    assert read_xlsx(path)[0].text.splitlines()[1] == "Price includes freight | 5"


STYLES = (f'<styleSheet {NS}><numFmts><numFmt numFmtId="164" formatCode="d-mmm-yyyy"/>'
          '<numFmt numFmtId="165" formatCode="&quot;$&quot;#,##0.00"/><numFmt numFmtId="166" formatCode="[h]:mm"/></numFmts>'
          '<cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="164"/><xf numFmtId="165"/>'
          '<xf numFmtId="22"/><xf numFmtId="20"/><xf numFmtId="166"/></cellXfs></styleSheet>')


def test_dates_times_and_currency(tmp_path):
    data = ('<row r="1"><c r="A1" s="1"><v>45700</v></c><c r="B1" s="2"><v>45700</v></c>'
            '<c r="C1" s="3"><v>96500</v></c><c r="D1" s="4"><v>45700.5</v></c>'
            '<c r="E1" s="5"><v>0.75</v></c><c r="F1" s="6"><v>0.25</v></c></row>')
    path = make_xlsx(tmp_path / "d.xlsx", [("Dates", data)], styles=STYLES)
    assert read_xlsx(path)[0].text.splitlines()[1] == "2025-02-12 | 2025-02-12 | 96500 | 2025-02-12 12:00 | 18:00 | 06:00"


def test_1904_date_system(tmp_path):
    path = make_xlsx(tmp_path / "m.xlsx", [("D", '<row r="1"><c r="A1" s="1"><v>0</v></c></row>')],
                     styles=STYLES, date1904=True)
    assert read_xlsx(path)[0].text.splitlines()[1] == "1904-01-01"


def test_one_page_per_sheet_in_workbook_order(tmp_path):
    sheets = [("Second file", '<row r="1"><c r="A1"><v>2</v></c></row>'),
              ("First file", '<row r="1"><c r="A1"><v>1</v></c></row>'),
              ("Empty", "")]
    path = make_xlsx(tmp_path / "o.xlsx", sheets, sheet_order=[2, 1, 3])
    pages = read_xlsx(path)
    assert [(p.page, p.text) for p in pages] == [(1, "First file\n1"), (2, "Second file\n2"), (3, "Empty")]
    assert pages[2].tables == [[]]


def test_empty_rows_are_skipped_and_columns_kept(tmp_path):
    data = ('<row r="2"><c r="A2" t="inlineStr"><is><t> </t></is></c></row>'
            '<row r="7"><c r="C7"><v>3</v></c></row>')
    p = read_xlsx(make_xlsx(tmp_path / "e.xlsx", [("S", data)]))[0]
    assert p.text == "S\n3"
    assert p.tables == [[["", "", "3"]]]


# --------------------------------------------------------------------------- part 3: unreadable files
def test_pdf_renamed_xlsx(tmp_path):
    f = tmp_path / "bid.xlsx"
    f.write_bytes(b"%PDF-1.7\n1 0 obj\n<<>>\nendobj\n")
    with pytest.raises(ValueError, match=r"^could not read bid\.xlsx: it is a PDF file"):
        read_xlsx(f)


def test_old_xls(tmp_path):
    f = tmp_path / "bid.xls"
    f.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 504)
    with pytest.raises(ValueError, match=r"^could not read bid\.xls: old binary Excel \(\.xls\)"):
        read_xlsx(f)


def test_broken_zip(tmp_path):
    good = make_xlsx(tmp_path / "good.xlsx", [("S", '<row r="1"><c r="A1"><v>1</v></c></row>')])
    f = tmp_path / "broken.xlsx"
    f.write_bytes(good.read_bytes()[:300])
    with pytest.raises(ValueError, match=r"^could not read broken\.xlsx: "):
        read_xlsx(f)


def test_zip_that_is_not_a_workbook(tmp_path):
    f = tmp_path / "bids.xlsx"
    with zipfile.ZipFile(f, "w") as z:
        z.writestr("bid_a.pdf", b"%PDF-1.7")
    with pytest.raises(ValueError, match=r"^could not read bids\.xlsx: no xl/workbook\.xml"):
        read_xlsx(f)


def test_workbook_with_no_values(tmp_path):
    f = make_xlsx(tmp_path / "blank.xlsx", [("Sheet1", ""), ("Sheet2", '<row r="1"><c r="A1"/></row>')])
    with pytest.raises(ValueError, match=r"^could not read blank\.xlsx: no cell values in any sheet"):
        read_xlsx(f)


def test_missing_file(tmp_path):
    with pytest.raises(ValueError, match=r"^could not read nope\.xlsx: file not found"):
        read_xlsx(tmp_path / "nope.xlsx")


def test_invalid_xml_part(tmp_path):
    f = make_xlsx(tmp_path / "x.xlsx", [("S", "<row>")])   # unclosed <row>: the sheet part is broken XML
    with pytest.raises(ValueError, match=r"^could not read x\.xlsx: part xl/worksheets/sheet1\.xml is not valid XML"):
        read_xlsx(f)
