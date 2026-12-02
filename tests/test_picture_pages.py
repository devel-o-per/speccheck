"""Picture pages inside a text PDF (B's S1-5: the Cat D200 GC BOM page has 0 characters).
No AI call here: a stand-in plays Claude vision. The test PDF is written by hand (no reportlab needed)."""
import io

import pytest
from PIL import Image, ImageDraw

from speccheck import pdf_reader


def _jpeg() -> tuple[bytes, int, int]:
    img = Image.new("RGB", (1200, 900), "white")
    d = ImageDraw.Draw(img)
    for k, line in enumerate(["BILL OF MATERIAL", "D200 GC 200 EKW", "NO 2ND CIRCUIT BREAKER"]):
        d.text((60, 80 + 70 * k), line, fill="black")
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return buf.getvalue(), img.width, img.height


def _pdf(tmp_path):
    """Page 1: real text. Page 2: one big picture and no text."""
    jpg, w, h = _jpeg()
    text = ("Generator set data sheet. Standby rating 200 kW at 60 Hz, 480 V, 3 phase. " * 4).strip()
    lines = [text[i:i + 90] for i in range(0, len(text), 90)]
    c1 = "BT /F1 10 Tf 72 720 Td 14 TL " + " ".join(f"({ln}) Tj T*" for ln in lines) + " ET"
    c2 = "q 540 0 0 600 36 100 cm /Im1 Do Q"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 6 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(c1) + c1.encode() + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 7 0 R "
        b"/Resources << /XObject << /Im1 8 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(c2) + c2.encode() + b"\nendstream",
        b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 "
        b"/Filter /DCTDecode /Length %d >>\nstream\n" % (w, h, len(jpg)) + jpg + b"\nendstream",
    ]
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path = tmp_path / "sub.pdf"
    path.write_bytes(bytes(out))
    return path


class _FakeVision:
    def __init__(self):
        self.calls = 0

    def extract_image(self, prompt, png, schema):
        self.calls += 1
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and "exactly as printed" in prompt
        return schema(lines=["BILL OF MATERIAL", "D200 GC 200 EKW", "NO 2ND CIRCUIT BREAKER"])


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(pdf_reader, "_VISION_MEMO", {})
    yield


def test_picture_page_is_read_and_marked(tmp_path, monkeypatch):
    fake = _FakeVision()
    monkeypatch.setattr(pdf_reader, "VISION_LLM", fake)
    monkeypatch.setenv("PDF_VISION", "1")
    path = _pdf(tmp_path)
    pages = pdf_reader.read_pdf(path)
    assert not pages[0].from_image and pages[1].from_image
    assert "NO 2ND CIRCUIT BREAKER" in pages[1].text and pages[1].raw_text == pages[1].text   # quotes verify
    pdf_reader.read_pdf(path)
    assert fake.calls == 1                       # read once per run, not once per read_pdf


def test_vision_off_or_failing_leaves_the_page_empty(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_VISION", "0")
    assert not pdf_reader.read_pdf(_pdf(tmp_path))[1].from_image

    class Broken:
        def extract_image(self, *a):
            raise RuntimeError("no key")
    monkeypatch.setenv("PDF_VISION", "1")
    monkeypatch.setattr(pdf_reader, "VISION_LLM", Broken())
    pg = pdf_reader.read_pdf(_pdf(tmp_path))[1]
    assert not pg.from_image and len(pg.text) < 40     # never invents text


def test_page_cap(tmp_path, monkeypatch):
    fake = _FakeVision()
    monkeypatch.setattr(pdf_reader, "VISION_LLM", fake)
    monkeypatch.setattr(pdf_reader, "VISION_MAX_PAGES", 0)
    monkeypatch.setenv("PDF_VISION", "1")
    assert not pdf_reader.read_pdf(_pdf(tmp_path))[1].from_image and fake.calls == 0


def test_image_input_changes_the_cache_key(monkeypatch):
    import importlib
    import speccheck.llm as L
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    L = importlib.reload(L)
    llm = L.LLM()
    seen = []
    monkeypatch.setattr(llm, "extract", lambda prompt, schema: seen.append((prompt, L._user_content(prompt))))
    llm.extract_image("read", b"\x89PNG-one", pdf_reader._PictureText)
    llm.extract_image("read", b"\x89PNG-two", pdf_reader._PictureText)
    assert seen[0][0] != seen[1][0]                                  # different picture = different cache key
    assert seen[0][1][0]["type"] == "image"                          # the picture is sent to Claude
    assert L._user_content("plain") == "plain"                       # and only during that call


def test_doubled_letters_are_repaired_only_on_doubled_lines():
    from speccheck.pdf_reader import _undouble
    assert _undouble("EEPPAA TTIIEERR IIIIII 220000 eekkWW") == "EPA TIER III 200 ekW"
    assert _undouble("Speed 1800 rpm, 22 kV, COOLL") == "Speed 1800 rpm, 22 kV, COOLL"
    assert _undouble("-" * 40) == "-" * 40


def test_negative_configuration_lines():
    from speccheck.pdf_reader import Page
    from speccheck.s1_docrules import _rule_negative_line, negative_lines
    from speccheck.schemas import Finding, GateResult, Requirement
    t = "BILL OF MATERIAL\nNO 2ND CIRCUIT BREAKER\nSPACE HEATER: NONE\nNo fuel shall be spilled during tests."
    sub = [Page(doc_id="d", page=4, text=t, raw_text=t)]
    q = "Provide a second main circuit breaker. Provide one main circuit breaker. Provide an alternator space heater."
    spec = [Page(doc_id="s", page=1, text=q, raw_text=q)]
    assert [x[1] for x in negative_lines(sub)] == ["2ND CIRCUIT BREAKER", "SPACE HEATER"]   # prose 'No fuel' ignored

    def check(par, quote, value=None):
        r = Requirement(req_id="R", parameter=par, operator="==" if value else "present", value=value,
                        citation={"doc_id": "s", "page": 1, "quote": quote})
        f = Finding(requirement=r, product_fact=None, verdict="missing", explanation="x",
                    gate=GateResult(citations_verified=True, confidence=0.8, passed=True, reasons=[]))
        out = _rule_negative_line(r, f, sub, spec, "d")
        return out.verdict if out else None
    assert check("second main circuit breaker", "Provide a second main circuit breaker.") == "deviates"
    assert check("main circuit breaker", "Provide one main circuit breaker.") is None   # one breaker is fine
    assert check("alternator space heater", "Provide an alternator space heater.") == "deviates"


def test_referenced_section_not_supplied_is_never_complies():
    from speccheck.pdf_reader import Page
    from speccheck.s1_docrules import _rule_referenced_section
    from speccheck.schemas import Finding, GateResult, Requirement
    spec = [Page(doc_id="s", page=1, text="SECTION 26 32 13\nWarranty per Section 01 78 30.",
                 raw_text="SECTION 26 32 13\nWarranty per Section 01 78 30.")]

    def run(quote, verdict="complies"):
        r = Requirement(req_id="R", parameter="warranty", operator="present",
                        citation={"doc_id": "s", "page": 1, "quote": quote})
        f = Finding(requirement=r, product_fact=None, verdict=verdict, explanation="x",
                    gate=GateResult(citations_verified=True, confidence=0.9, passed=True, reasons=[]))
        out = _rule_referenced_section(r, f, spec)
        return out.verdict if out else None
    assert run("Warranty per Section 01 78 30.") == "needs_review"
    assert run("as specified in Section 26 32 13") is None          # that section IS supplied
    assert run("Warranty per Section 01 78 30.", "deviates") is None


# --- drawing packages: pages drawn as lines, a vision cap that lists what it skipped, several products ----------

def _drawing_pdf(tmp_path, drawings=2):
    """Page 1: real text. Pages 2..: a vector drawing (hundreds of lines, no text layer, no image)."""
    text = ("Pad-mounted transformer outline drawing. Rating 225 kVA, 65 C rise, FR3 fluid. " * 3).strip()
    lines = [text[i:i + 90] for i in range(0, len(text), 90)]
    c1 = ("BT /F1 10 Tf 72 720 Td 14 TL " + " ".join(f"({ln}) Tj T*" for ln in lines) + " ET").encode()
    c2 = b" ".join(b"%d %d m %d %d l S" % (20 + k, 100, 20 + k, 700) for k in range(260))
    n = 1 + drawings
    kids = " ".join(f"{3 + 2 * k} 0 R" for k in range(n)).encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % n]
    font = 3 + 2 * n
    for k in range(n):
        body = c1 if k == 0 else c2
        objs.append(b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents %d 0 R "
                    b"/Resources << /Font << /F1 %d 0 R >> >> >>" % (4 + 2 * k, font))
        objs.append(b"<< /Length %d >>\nstream\n" % len(body) + body + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out, offs = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    path = tmp_path / "drawings.pdf"
    path.write_bytes(bytes(out))
    return path


def test_a_vector_drawing_without_text_goes_to_vision(tmp_path, monkeypatch):
    fake = _FakeVision()
    monkeypatch.setattr(pdf_reader, "VISION_LLM", fake)
    monkeypatch.setenv("PDF_VISION", "1")
    pages = pdf_reader.read_pdf(_drawing_pdf(tmp_path, drawings=1))
    assert not pages[0].from_image and pages[1].from_image and fake.calls == 1
    assert not any(p.unread for p in pages)


def test_pages_beyond_the_vision_cap_are_listed_as_not_read(tmp_path, monkeypatch, capsys):
    fake = _FakeVision()
    monkeypatch.setattr(pdf_reader, "VISION_LLM", fake)
    monkeypatch.setattr(pdf_reader, "VISION_MAX_PAGES", 1)
    monkeypatch.setenv("PDF_VISION", "1")
    pages = pdf_reader.read_pdf(_drawing_pdf(tmp_path, drawings=3))
    assert fake.calls == 1 and pages[1].from_image
    assert pdf_reader.unread_pages(pages) == [3, 4]
    assert "not read: pages 3-4" in capsys.readouterr().out


def test_vision_off_or_failing_marks_the_page_not_read(tmp_path, monkeypatch):
    monkeypatch.setenv("PDF_VISION", "0")
    assert pdf_reader.unread_pages(pdf_reader.read_pdf(_drawing_pdf(tmp_path))) == [2, 3]

    class Broken:
        def extract_image(self, *a):
            raise RuntimeError("no key")
    monkeypatch.setenv("PDF_VISION", "1")
    monkeypatch.setattr(pdf_reader, "VISION_LLM", Broken())
    assert pdf_reader.unread_pages(pdf_reader.read_pdf(_drawing_pdf(tmp_path))) == [2, 3]


def test_a_document_with_text_on_some_pages_is_never_refused():
    P = pdf_reader.Page
    text = "Rating 225 kVA, 65 C average winding rise, 60 Hz, FR3 fluid, loop feed, dead front."
    blank = [P(doc_id="d", page=k, text="", raw_text="", unread=True) for k in range(2, 30)]
    assert not pdf_reader.is_scanned([P(doc_id="d", page=1, text=text, raw_text=text)] + blank)
    assert pdf_reader.is_scanned(blank)                     # no page has any text: nothing can be read
    assert pdf_reader.is_scanned([])


def _titled(page, code, other="", size=(792.0, 612.0)):
    """A drawing page: its code in the title block (top right and bottom right), plus other text.
    Positions are kept at the same distance from the bottom-right corner, whatever the sheet size."""
    w, h = size
    text = f"ITE DESCRIPTION {code}\n{other}\nDistribution Transformer Outline Drawing\n{code}"
    words = [(f"{code}", w - 118.0, w - 60.0, 48.0), ("Outline", 400.0, 440.0, h - 80.0),
             (f"{code}", w - 177.0, w - 60.0, h - 43.0)]
    return pdf_reader.Page(doc_id="pkg.pdf", page=page, text=text, raw_text=text, words=words, size=size)


def test_a_drawing_package_keeps_only_the_submitted_models_pages():
    P = pdf_reader.Page
    notes = "GENERAL NOTES: ALL DIMENSIONS ARE IN INCHES."
    plate = "LASER NAMEPLATE (cid:37)(cid:49)00026P13X1MA 1000 kVA"     # the code inside font junk: no position
    pages = [_titled(1, "FLWNBP1X", "112.5 kVA KNAN 65 AWR FR3", size=(842.0, 595.0)),   # another sheet size
             _titled(2, "00026P09X2CA", "225.0 kVA KNAN 65 AWR FR3"),
             P(doc_id="pkg.pdf", page=3, text="LASER NAMEPLATE 00026P09X2CA 225", raw_text="LASER NAMEPLATE 00026P09X2CA 225"),
             P(doc_id="pkg.pdf", page=4, text="CAT 00026P10X8YA 300 kVA", raw_text="CAT 00026P10X8YA 300 kVA",
               from_image=True),   # read by vision: no word positions; a code shaped like the model's
             P(doc_id="pkg.pdf", page=5, text=notes, raw_text=notes),
             _titled(6, "00026P13X1MA", "1000.0 kVA KNAN 65 AWR FR3"),
             P(doc_id="pkg.pdf", page=7, text=plate, raw_text=plate, words=[("1189610A4265", 500.0, 560.0, 700.0)],
               size=(612.0, 792.0))]
    keep, dropped = pdf_reader.scope_to_model(pages, "00026P09X2CA")
    assert [p.page for p in keep] == [2, 3, 5] and dropped == [1, 4, 6, 7]
    keep, dropped = pdf_reader.scope_to_model(pages, "00026P13X1MA")
    assert [p.page for p in keep] == [5, 6, 7] and dropped == [1, 2, 3, 4]


def test_one_code_by_chance_in_the_models_spot_is_not_a_package():
    """A long submittal: the model sits in a list on one page; two other pages have part numbers near the same spot.
    That is the page body, not a title block: nothing is left out."""
    P = pdf_reader.Page
    size = (612.0, 792.0)
    cover = P(doc_id="s.pdf", page=1, text="Generator set DQFAC 1000 kW", raw_text="Generator set DQFAC 1000 kW",
              words=[("DQFAC", 40.0, 80.0, 217.0)], size=size)
    mounts = P(doc_id="s.pdf", page=2, text="SRM-1-306-311 spring mount", raw_text="SRM-1-306-311 spring mount",
               words=[("SRM-1-306-311", 35.0, 90.0, 206.0)], size=size)
    mounts2 = P(doc_id="s.pdf", page=4, text="SRM-1-305-312 spring mount", raw_text="SRM-1-305-312 spring mount",
                words=[("SRM-1-305-312", 35.0, 90.0, 220.0)], size=size)   # two pages, two codes: but in the body
    warranty = P(doc_id="s.pdf", page=3, text="Warranty statement A058F886 1000KW", raw_text="Warranty statement A058F886 1000KW",
                 words=[("A058F886", 300.0, 340.0, 500.0)], size=size)
    docs = [cover, mounts, warranty, mounts2]
    assert pdf_reader.scope_to_model(docs, "DQFAC") == (docs, [])


def test_an_ordinary_data_sheet_is_never_scoped():
    P = pdf_reader.Page
    # a series sheet: the model sits in a ratings table with other models, not in a title block of its own
    t1 = "Model C60D6C C80D6C\nStandby 60 kW 80 kW"
    p1 = P(doc_id="ds.pdf", page=1, text=t1, raw_text=t1,
           words=[("C60D6C", 100.0, 140.0, 200.0), ("C80D6C", 160.0, 200.0, 200.0)])
    t2 = "Alternator data, insulation class H, codes 5714A0169811"
    p2 = P(doc_id="ds.pdf", page=2, text=t2, raw_text=t2, words=[("5714A0169811", 300.0, 380.0, 400.0)])
    assert pdf_reader.scope_to_model([p1, p2], "C60D6C") == ([p1, p2], [])
    assert pdf_reader.scope_to_model([p1, p2], None) == ([p1, p2], [])
    assert pdf_reader.scope_to_model([p1, p2], "NOT-PRINTED") == ([p1, p2], [])


# --- a text layer that cannot be read as words goes to vision -------------------------------------------------

def test_run_together_and_interleaved_text_is_garbled():
    from speccheck.pdf_reader import garbled_tokens, is_garbled
    drawing = ("13 OneInchDrainPlug\n14 OneInchUpperFillValve\n1 BoltedCoverwHandholewNutguard\n"
               "CTOHROEPEE-PRHPAOSWEERSERIES\nTHEINFORMATIONONTHISDOCUMENTWAS\nCREATEDBYEATON.ITWASDISCLOSEDIN\n"
               "225.0kVAKNAN65AWRFR3\nHV12470D95kVBIL")
    assert is_garbled(drawing)
    assert "CTOHROEPEE-PRHPAOSWEERSERIES" in garbled_tokens(drawing)
    letters = "\n".join(["Title block"] + list("MuildnsSetleGrCeons") * 2 + ["Approved for outdoor use"] * 5)
    assert is_garbled(letters)
    normal = ("PowerCommand control with AmpSentry protective relay. Interchangeability of parts. Visit "
              "www.cummins.com/powergeneration. Breaker catalog PJL36120U33EACUKMOYB. Electromechanical governor.")
    assert not is_garbled(normal) and garbled_tokens(normal) == []


def test_a_garbled_page_is_read_by_vision_and_its_own_text_is_dropped(tmp_path, monkeypatch):
    fake = _FakeVision()
    monkeypatch.setattr(pdf_reader, "VISION_LLM", fake)
    monkeypatch.setenv("PDF_VISION", "1")
    monkeypatch.setattr(pdf_reader, "is_garbled", lambda t: "Generator set" in (t or ""))
    assert not pdf_reader.read_pdf(_pdf(tmp_path))[0].garbled           # specs and bids: read as before
    pdf_reader._VISION_MEMO.clear()
    fake.calls = 0
    pages = pdf_reader.read_pdf(_pdf(tmp_path), garbled_to_vision=True)  # a submittal
    assert pages[0].garbled and pages[0].from_image and "NO 2ND CIRCUIT BREAKER" in pages[0].raw_text
    assert fake.calls == 2   # the garbled page and the picture page
