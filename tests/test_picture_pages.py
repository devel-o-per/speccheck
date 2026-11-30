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
