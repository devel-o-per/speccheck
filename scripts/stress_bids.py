"""
S2 stress test: harder copies of dev bids, made the way real public bids arrive, and the code-only reading checks.

  python scripts/stress_bids.py            make the variants in out/stress/ and run the free checks (no AI)

Variants are made from dev bids only (never data/ or eval/ is written). For each variant, the CODE readers must give
the same result as on the original bid (file read, printed total visible to the reader, lead time in weeks, bidder
name, NO BID lines), or an honest "unclear" (None) where the variant is genuinely ambiguous - never a wrong number.
Reading prices and line items is the AI's job; a full S2 run on the variants costs money and is run separately.

Person A owns this file.
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "out" / "stress"

from speccheck.bid_files import (BidReadError, delivery_weeks, expand_bids, not_bid_rows,  # noqa: E402
                                 read_bid_pages, vendor_name)
from speccheck.xlsx_reader import read_xlsx  # noqa: E402

PDF_BID = ROOT / "data/bids/bid_vregen_vendord_synthetic.pdf"
XLS_BID = ROOT / "data/bids/austin_switchgear/bid_priester_mell.xlsx"
XLS_NOBID = ROOT / "data/bids/austin_switchgear/bid_kbs.xlsx"


# ---------------------------------------------------------------------------
# helpers to write variants
# ---------------------------------------------------------------------------
def pdf_from_lines(path: Path, pages: list[list[str]]) -> Path:
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(path), pagesize=letter)
    for lines in pages:
        y = 750
        for ln in lines:
            c.setFont("Helvetica", 9)
            c.drawString(40, y, ln[:120])
            y -= 13
            if y < 40:
                c.showPage()
                y = 750
        c.showPage()
    c.save()
    return path


def text_lines(path: Path) -> list[list[str]]:
    return [[ln for ln in (p.text or "").splitlines()] for p in read_bid_pages(path)]


def write_xlsx(path: Path, sheets: list[tuple[str, list[list]]], merges: dict | None = None,
               hidden_rows: dict | None = None, hidden_cols: dict | None = None, as_text: bool = False,
               formulas: bool = False) -> Path:
    """A minimal workbook (stdlib only): cells as inline strings or numbers; optional merged ranges, hidden
    rows / columns, numbers stored as text, and extended prices as formulas with their cached values."""
    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        + "".join(f'<Override PartName="/xl/worksheets/sheet{i+1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(len(sheets)))
        + "</Types>",
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        + "".join(f'<sheet name="{escape(n)}" sheetId="{i+1}" r:id="rId{i+1}"/>' for i, (n, _) in enumerate(sheets))
        + "</sheets></workbook>",
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + "".join(f'<Relationship Id="rId{i+1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i+1}.xml"/>' for i in range(len(sheets)))
        + "</Relationships>",
    }
    for si, (name, rows) in enumerate(sheets):
        hr = (hidden_rows or {}).get(si, set())
        hc = (hidden_cols or {}).get(si, set())
        cols = "".join(f'<col min="{c+1}" max="{c+1}" hidden="1"/>' for c in sorted(hc))
        body = []
        for r, row in enumerate(rows):
            cells = []
            for c, v in enumerate(row):
                if v in (None, ""):
                    continue
                ref = f"{col(c)}{r+1}"
                if isinstance(v, (int, float)) and not as_text:
                    f = ""
                    if formulas and c >= 2 and isinstance(row[c - 1], (int, float)) and isinstance(row[c - 2], (int, float)):
                        f = f"<f>{col(c-2)}{r+1}*{col(c-1)}{r+1}</f>"
                    cells.append(f'<c r="{ref}">{f}<v>{v}</v></c>')
                else:
                    cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(v))}</t></is></c>')
            body.append(f'<row r="{r+1}"{" hidden=\"1\"" if r in hr else ""}>{"".join(cells)}</row>')
        mg = (merges or {}).get(si, [])
        merge_xml = (f'<mergeCells count="{len(mg)}">' + "".join(f'<mergeCell ref="{m}"/>' for m in mg)
                     + "</mergeCells>") if mg else ""
        files[f"xl/worksheets/sheet{si+1}.xml"] = (
            '<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            + (f"<cols>{cols}</cols>" if cols else "") + f'<sheetData>{"".join(body)}</sheetData>{merge_xml}</worksheet>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for n, data in files.items():
            z.writestr(n, data)
    return path


def grid(path: Path) -> list[list]:
    """The first sheet's cells, numbers as numbers."""
    rows = read_xlsx(path)[0].tables[0]
    out = []
    for row in rows:
        out.append([float(c) if re.fullmatch(r"-?\d+(?:\.\d+)?", c or "") else c for c in row])
    return out


# ---------------------------------------------------------------------------
# the variants
# ---------------------------------------------------------------------------
def make_variants() -> list[tuple[str, str, Path, dict]]:
    """(id, group, path, how the free check treats it). The original bids are variants 'orig-*'."""
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    v = []
    v.append(("orig-pdf", "baseline", PDF_BID, {}))
    v.append(("orig-xlsx", "baseline", XLS_BID, {}))
    v.append(("orig-xlsx-nobid", "baseline", XLS_NOBID, {}))
    pdf_lines = text_lines(PDF_BID)

    # 1. packaging
    z = OUT / "p1_zip.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(PDF_BID, PDF_BID.name)
    v.append(("1a zip", "packaging", z, {}))
    z = OUT / "p1_zip_subfolder.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(PDF_BID, "bids/vendor d/" + PDF_BID.name)
    v.append(("1b zip with subfolder", "packaging", z, {}))
    quote = pdf_from_lines(OUT / "maker_quote.pdf", [[
        "MakerCo Power Systems Inc. (fictional)", "QUOTATION Q-1001 to: dealer", "Generator set model MX-60, qty 1",
        "Dealer net price $41,000.00", "Lead time: 30 weeks after order", "Signed for MakerCo Power Systems Inc."]])
    z = OUT / "p1_zip_two_files.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.write(PDF_BID, PDF_BID.name)
        zf.write(quote, "attached_maker_quote.pdf")
    v.append(("1c zip: bid form + attached maker quote", "packaging", z, {"weeks": None}))   # 20-24 vs 30: unclear is honest

    # 2. pages: rotated, and scans (no text layer)
    import fitz
    for deg in (90, 180, 270):
        doc = fitz.open(str(PDF_BID))
        doc[0].set_rotation(deg)
        p = OUT / f"p2_rotated_{deg}.pdf"
        doc.save(str(p))
        v.append((f"2 page 1 rotated {deg}", "pages", p, {}))
    for dpi in (150, 72):
        src = fitz.open(str(PDF_BID))
        out = fitz.open()
        for page in src:
            pix = page.get_pixmap(dpi=dpi)
            np_ = out.new_page(width=page.rect.width, height=page.rect.height)
            np_.insert_image(np_.rect, pixmap=pix)
        p = OUT / f"p2_scan_{dpi}dpi.pdf"
        out.save(str(p))
        v.append((f"2 scan, {dpi} dpi (no text layer)", "pages", p, {"vision": True}))

    # 3. Excel layouts (from the switchgear bid's cells)
    g = grid(XLS_BID)
    cover = [["BID SUBMITTAL - COVER SHEET"], ["See the pricing sheet"]]
    v.append(("3a price on a second sheet", "excel", write_xlsx(OUT / "x_second_sheet.xlsx", [("Cover", cover), ("TABBIND", g)]), {}))
    v.append(("3b header rows shifted down", "excel", write_xlsx(OUT / "x_shifted.xlsx", [("TABBIND", [[""]] * 6 + g)]), {}))
    head = next(i for i, r in enumerate(g) if any("ITEM NO" in str(c) for c in r))
    v.append(("3c merged cells", "excel", write_xlsx(OUT / "x_merged.xlsx", [("TABBIND", g)],
                                                    merges={0: [f"A{head}:H{head}", f"C{head+2}:D{head+2}"]}), {}))
    v.append(("3d numbers stored as text", "excel", write_xlsx(OUT / "x_text_numbers.xlsx", [("TABBIND", g)], as_text=True), {}))
    v.append(("3e formulas (cached values)", "excel", write_xlsx(OUT / "x_formulas.xlsx", [("TABBIND", g)], formulas=True), {}))
    hid = [r[:] + [""] * (12 - len(r)) + ["OLD NOTE IN A HIDDEN COLUMN"] for r in g[:3]] + [r[:] for r in g[3:]] + [["9.9", "", "OLD TEMPLATE ROW - DO NOT USE", "", "", "1 week", "1", "1"]]
    v.append(("3f hidden row and column", "excel", write_xlsx(OUT / "x_hidden.xlsx", [("TABBIND", hid)],
                                                             hidden_rows={0: {len(hid) - 1}}, hidden_cols={0: {12}}), {"hidden": True}))

    # 4-8. text variants of the PDF bid (re-printed with the same layout, one change each)
    def variant(vid, group, subs, extra=None, how=None):
        pages = [[ln for ln in pg] for pg in pdf_lines]
        flat = "\n".join("\n".join(pg) for pg in pages)
        for a, b in subs:
            flat = flat.replace(a, b)
        pg_lines = [flat.split("\n")]
        if extra:
            pg_lines[0] += extra
        v.append((vid, group, pdf_from_lines(OUT / f"{re.sub(r'[^a-z0-9]+', '_', vid.lower())}.pdf", pg_lines), how or {}))
    variant("4a total as 'USD 59,330.00'", "numbers", [("$59,330.00", "USD 59,330.00")])
    variant("4b total as '59330'", "numbers", [("$59,330.00", "59330")])
    variant("4c total in words next to figures", "numbers",
            [("$59,330.00", "$59,330.00 (Fifty-nine thousand three hundred thirty dollars)")])
    variant("4d credit line '(1,200)' deduct", "numbers", [("Total Proposal Price $59,330.00", "8 Deduct: owner-furnished fuel ($1,200.00)\nTotal Proposal Price $58,130.00")], how={"total": "58130"})
    variant("4e 'N/C', 'included', 'TBD' items", "numbers", [("$380.00", "N/C"), ("$1,400.00", "TBD")], how={"total": "59330"})
    variant("5a line items, no printed total", "totals", [("Total Proposal Price $59,330.00", "")], how={"total": None})
    variant("5b total only, no line items", "totals", [("$48,700.00", ""), ("$2,650.00", ""), ("$2,900.00", ""), ("$3,300.00", ""), ("$1,400.00", ""), ("$380.00", "")])
    variant("5c tax and freight on separate lines", "totals", [("Total Proposal Price $59,330.00", "Sales tax (6%) $3,559.80\nFreight to site $2,100.00\nTotal Proposal Price $64,989.80")], how={"total": "64989.80"})
    variant("6 base bid plus add/deduct alternates", "alternates", [("Total Proposal Price $59,330.00", "BASE BID Total Proposal Price $59,330.00\nAdd Alternate 1: 5-year warranty ADD $4,500.00\nDeduct Alternate 2: no load bank test DEDUCT $3,300.00")])
    variant("7a lead time '8-10 wks ARO'", "lead time", [("Delivery to site 20-24 weeks after approval of submittals.", "Delivery to site 8-10 wks ARO.")], how={"weeks": (8, 10)})
    variant("7b business days", "lead time", [("20-24 weeks after approval of submittals.", "100-120 business days after approval of submittals.")], how={"weeks": (20, 24)})
    variant("7c calendar days", "lead time", [("20-24 weeks after approval of submittals.", "140-168 calendar days after approval of submittals.")], how={"weeks": (20, 24)})
    variant("7d a date instead of a duration", "lead time", [("20-24 weeks after approval of submittals.", "on or before March 15, 2027.")], how={"weeks": None})
    variant("8a letterhead differs from the bid form name", "vendor", [("Vendor D (synthetic)\nFictional address", "MakerCo Power Systems Inc. (fictional dealer letterhead)\nFictional address")],
            extra=["BIDDER'S NAME: Vendor D (synthetic)"], how={"vendor": "Vendor D (synthetic)"})
    variant("8b name only in the signature block", "vendor", [("Vendor D (synthetic)\nFictional address", "Fictional address")],
            extra=["Submitted by: Vendor D (synthetic)", "Authorized signature ________"], how={"vendor": "Vendor D (synthetic)"})
    return v


# ---------------------------------------------------------------------------
# the free checks (code readers only)
# ---------------------------------------------------------------------------
def reading(path: Path) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        files, skipped = expand_bids([path], Path(tmp))
        out = {"files": len(files), "error": None, "text": "", "weeks": None, "vendor": None, "nobid": []}
        pages = []
        for f in files:
            try:
                pages += read_bid_pages(f)
            except BidReadError as e:
                out["error"] = str(e).split(": ", 1)[-1][:60]
        if skipped:
            out["error"] = (out["error"] or "") + " " + "; ".join(skipped)[:60]
        if not pages:
            return out
        main = [p for p in pages if p.doc_id == Path(files[0]).name] or pages
        out["text"] = re.sub(r"[\s,$]", "", " ".join(p.text or "" for p in pages))
        d, why = delivery_weeks(pages, None, None)
        out["weeks"] = (d.weeks_min, d.weeks_max) if d else None
        out["why"] = why
        out["vendor"] = vendor_name(None, main, Path(files[0]).name)[0]
        out["nobid"] = [r[0] for r in not_bid_rows(pages)]
    return out


def main() -> None:
    rows = []
    base = {"pdf": reading(PDF_BID), "xlsx": reading(XLS_BID), "nobid": reading(XLS_NOBID)}
    totals = {"pdf": "59330.00", "xlsx": "1030444", "nobid": "465775"}
    for vid, group, path, how in make_variants():
        kind = "nobid" if "nobid" in vid else "xlsx" if path.suffix == ".xlsx" or group == "excel" else "pdf"
        b, r = base[kind], reading(path)
        checks = {}
        if how.get("vision"):
            checks["read"] = "needs vision (paid run)" if r["error"] else "read"
        else:
            checks["read"] = "ok" if not r["error"] else f"FAIL: {r['error']}"
            want_total = how.get("total", totals[kind])
            if want_total:
                checks["total visible"] = "ok" if re.sub(r"\.0+$", "", want_total.replace(",", "")) in r["text"] else "FAIL"
            want_weeks = how.get("weeks", b["weeks"])
            if "weeks" in how and how["weeks"] is None:
                checks["lead time"] = "ok (unclear)" if r["weeks"] is None else f"FAIL: read {r['weeks']}"
            else:
                checks["lead time"] = "ok" if r["weeks"] == (tuple(want_weeks) if want_weeks else None) else \
                    f"FAIL: {r['weeks']} vs {want_weeks} ({r.get('why', '')[:50]})"
            want_vendor = how.get("vendor", b["vendor"])
            checks["vendor"] = "ok" if r["vendor"] == want_vendor else f"FAIL: '{r['vendor']}' vs '{want_vendor}'"
            if kind == "nobid" or b["nobid"]:
                checks["NO BID lines"] = "ok" if r["nobid"] == b["nobid"] else f"FAIL: {r['nobid']}"
            if how.get("hidden"):
                checks["hidden row ignored"] = "ok" if "OLDTEMPLATEROW" not in r["text"] and "OLDNOTEINAHIDDENCOLUMN" not in r["text"] else "FAIL: hidden row or column read"
        ok = all(not str(x).startswith("FAIL") for x in checks.values())
        rows.append((vid, group, ok, checks))
    print(f"{'variant':<46} {'group':<11} result  details")
    for vid, group, ok, checks in rows:
        bad = {k: x for k, x in checks.items() if str(x).startswith(("FAIL", "needs"))}
        print(f"{vid:<46} {group:<11} {'PASS' if ok else 'FAIL'}    {bad if bad else ''}")
    print(f"PASS {sum(r[2] for r in rows)}/{len(rows)}")


if __name__ == "__main__":
    main()
