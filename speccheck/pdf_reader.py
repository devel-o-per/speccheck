"""
Read a PDF into clean pages, keeping page numbers (citations need them).

What it does:
  - extracts text page by page (pdfplumber), plus simple tables
  - removes repeated headers/footers (e.g. "Virginia Railway Express 05/07/2026",
    "SECTION 26 32 13.13 - 4") that would confuse the LLM
  - removes guide-spec editor NOTE blocks (lines between rows of asterisks)
  - marks unfilled template blanks like [_____] as [BLANK]
  - keeps the ORIGINAL page text too, so the citation checker can verify
    quotes against exactly what is printed

Person A owns this file.
"""
from __future__ import annotations

import os
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber
from pydantic import BaseModel


@dataclass
class Page:
    doc_id: str              # file name, used in citations
    page: int                # 1-based page number
    text: str                # cleaned text sent to the LLM
    raw_text: str            # original extracted text (for quote verification)
    tables: list[list[list[str]]] = field(default_factory=list)
    column_text: str = ""    # text read column by column, if the page has two columns (else "")
    from_image: bool = False  # True: the page is a picture; its text was read by Claude vision
    words: list = field(default_factory=list)   # (text, x0, x1, top) per word, to line table cells up by position
    unread: bool = False     # True: a picture page whose content could not be read (beyond the vision cap,
    #                          vision off, or vision failed); nothing may be concluded "printed nowhere" then
    size: tuple = (0.0, 0.0)  # page width, height in points (0, 0 when unknown)
    garbled: bool = False    # True: the text layer is unreadable (run-together or interleaved letters); the page is
    #                          read by vision, and its own text never proves anything


_NOTE_BLOCK = re.compile(r"\*{10,}.*?\*{10,}", re.S)
_BLANK = re.compile(r"\[_{2,}\]")
_PAGE_NUM_ONLY = re.compile(r"^\s*(page\s*)?\d+(\s*of\s*\d+)?\s*$", re.I)


def _edge_lines(text: str, n: int = 3) -> list[str]:
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    return lines[:n] + lines[-n:]


def _normalize_for_repeat(line: str) -> str:
    # "SECTION 26 32 13.13 - 4" and "- 7" should count as the same footer
    return re.sub(r"\d+", "#", line.strip().lower())


def _find_repeated(raw_pages: list[str]) -> set[str]:
    """Header/footer lines = edge lines that repeat on at least half the pages."""
    if len(raw_pages) < 3:
        return set()
    counts = Counter()
    for t in raw_pages:
        counts.update({_normalize_for_repeat(l) for l in _edge_lines(t)})
    limit = max(2, len(raw_pages) // 2)
    return {k for k, c in counts.items() if c >= limit}


def _clean(text: str, repeated: set[str]) -> str:
    text = _NOTE_BLOCK.sub("", text)
    text = _BLANK.sub("[BLANK]", text)
    out = []
    for line in text.splitlines():
        s = line.strip()
        if not s or _PAGE_NUM_ONLY.match(s):
            continue
        if _normalize_for_repeat(s) in repeated:
            continue
        out.append(s)
    return "\n".join(out)


def _tables(page) -> list[list[list[str]]]:
    try:
        tables = page.extract_tables() or []
    except Exception:
        return []
    clean = []
    for t in tables:
        rows = [[(c or "").strip() for c in row] for row in t if row and any(c for c in row)]
        if len(rows) >= 2:
            clean.append(rows)
    return clean


def _lines(words: list[dict], tol: float = 3.0) -> list[list[dict]]:
    """Group words into text lines by their vertical position."""
    lines: list[list[dict]] = []
    for w in sorted(words, key=lambda w: (round(w["top"]), w["x0"])):
        if lines and abs(lines[-1][0]["top"] - w["top"]) <= tol:
            lines[-1].append(w)
        else:
            lines.append([w])
    return [sorted(l, key=lambda w: w["x0"]) for l in lines]


def _words(page) -> list[dict]:
    try:
        return page.extract_words()
    except Exception:
        return []


def _column_text(page, words: list[dict]) -> str:
    """If the page is laid out in two columns, read the left column, then the right one,
    block by block, so sentences are not interleaved. Returns "" for one-column pages.
    Lines that cross the gutter (titles, full-width rows) and rows inside tables are kept whole."""
    try:
        if len(words) < 40:
            return ""
        width = float(page.width)
        try:
            boxes = [t.bbox for t in page.find_tables()]
        except Exception:
            boxes = []
        lines = _lines(words)

        def in_table(line):
            top = line[0]["top"]
            return any(b[1] - 2 <= top <= b[3] + 2 for b in boxes)

        # gutter = the vertical line in the middle third crossed by the fewest words
        best_x, best_cross = None, None
        x = width * 0.33
        while x <= width * 0.67:
            cross = sum(1 for w in words if w["x0"] < x < w["x1"])
            if best_cross is None or cross < best_cross:
                best_x, best_cross = x, cross
            x += 2
        g = best_x
        left_n = sum(1 for w in words if w["x1"] <= g)
        right_n = sum(1 for w in words if w["x0"] >= g)
        # two columns = almost no words cross the gap, and both sides hold real text
        if best_cross > 0.03 * len(words) or min(left_n, right_n) < 0.15 * len(words):
            return ""  # not a two-column page

        out, left, right = [], [], []

        def flush():
            out.extend(left)
            out.extend(right)
            left.clear()
            right.clear()

        for l in lines:
            full = in_table(l) or any(w["x0"] < g < w["x1"] for w in l)
            if full:
                flush()
                out.append(" ".join(w["text"] for w in l))
                continue
            lw = [w["text"] for w in l if w["x1"] <= g]
            rw = [w["text"] for w in l if w["x0"] >= g]
            if lw:
                left.append(" ".join(lw))
            if rw:
                right.append(" ".join(rw))
        flush()
        return "\n".join(out)
    except Exception:
        return ""


def _is_doubled(tok: str) -> bool:
    return len(tok) >= 4 and len(tok) % 2 == 0 and tok[::2] == tok[1::2] and any(c.isalpha() for c in tok) \
        and (len(set(tok)) >= 2 or len(tok) <= 8)   # 'IIIIII' = 'III', but a rule line 'hhhhhhhh...' stays


def _undouble(text: str) -> str:
    """Bold or shadowed fonts can come out with every character twice: 'EEPPAA TTIIEERR IIIIII' = 'EPA TIER III'.
    A line is repaired only when most of its longer words are doubled, so 'COOLL' or '1000' elsewhere stay as they are."""
    out = []
    for line in text.split("\n"):
        toks = line.split(" ")
        longw = [t for t in toks if len(t) >= 4 and any(c.isalpha() for c in t)]
        if longw and sum(_is_doubled(t) for t in longw) / len(longw) >= 0.6:
            # in a doubled line every character is doubled, numbers too ('220000' = '200')
            line = " ".join(t[::2] if len(t) >= 2 and len(t) % 2 == 0 and t[::2] == t[1::2] else t for t in toks)
        out.append(line)
    return "\n".join(out)


TIGHT_X = 1.5          # word spacing (points) for a page whose words ran together at pdfplumber's default (3)
RUN_TOGETHER_MIN = 5   # run-together words on a page before it is re-read


def respace_on() -> bool:
    """Re-reading run-together pages is part of the page judge (S1_JUDGE=pages); the default path reads as before."""
    return os.getenv("S1_JUDGE", "").strip().lower() == "pages"


def run_together(text: str | None) -> list[str]:
    """Words a text layer printed without spaces: 'Overalltransformercabinetdimensionsshallnotexceed',
    'QuotedImpedanceVoltage(IZ)'. Web links and unmapped glyph codes '(cid:12)' are not counted."""
    return [w for w in (text or "").split() if len(w) >= 15 and "(cid:" not in w and "/" not in w
            and (len(re.findall(r"[a-z][A-Z]", w)) >= 2 or re.search(r"[A-Za-z]{20,}", w))]


def _respace(pdf_pages, raw: list[str], words: list, cols: list[str]) -> list[int]:
    """Pages whose words ran together are read again with tighter word spacing; kept only when that halves the
    run-together words (a drawing whose labels have no spaces at all stays as it is). Changes the lists in place."""
    done = []
    for i, p in enumerate(pdf_pages):
        before = len(run_together(raw[i]))
        if before < RUN_TOGETHER_MIN:
            continue
        try:
            text = _undouble(p.extract_text(x_tolerance=TIGHT_X) or "")
            w = p.extract_words(x_tolerance=TIGHT_X)
        except Exception:
            continue
        if 2 * len(run_together(text)) <= before:
            raw[i], words[i] = text, w
            cols[i] = _undouble(_column_text(p, w))
            done.append(i)
    return done


def _gutter(words: list[dict], width: float) -> float:
    """The vertical line in the middle third crossed by the fewest words (as in _column_text)."""
    best_x, best_cross, x = width * 0.33, None, width * 0.33
    while x <= width * 0.67:
        cross = sum(1 for w in words if w["x0"] < x < w["x1"])
        if best_cross is None or cross < best_cross:
            best_x, best_cross = x, cross
        x += 2
    return best_x


ROW_GAP, ROW_SHARE, ROW_CELL = 40.0, 0.6, 4   # points; share of two-sided lines; words in the shorter cell
_BULLET = set("�•▪●■–-*o")


def is_table_page(p: Page) -> bool:
    """A page the two-column reader split, although its 'columns' are a label | value table ('Voltage regulation
    ... ± 0.5%'): most lines with words on both sides of the gutter have a wide gap between the two sides, the shorter
    side is a short cell, and the lines are not bullet lists (bulleted columns are real columns). Such a page reads
    right row by row (raw_text keeps each visual row whole)."""
    if not p.column_text or p.from_image or not p.words or not p.size[0]:
        return False
    W = [{"text": t, "x0": a, "x1": b, "top": c} for t, a, b, c in p.words]
    g = _gutter(W, p.size[0])
    two, wide, cells, bullets = 0, 0, [], 0
    for line in _lines(W):
        if any(w["x0"] < g < w["x1"] for w in line):
            continue
        left = [w for w in line if w["x1"] <= g]
        right = [w for w in line if w["x0"] >= g]
        if not (left and right):
            continue
        two += 1
        bullets += any(len(w["text"]) <= 2 and w["text"][:1] in _BULLET for w in line)
        if right[0]["x0"] - left[-1]["x1"] >= ROW_GAP:
            wide += 1
            cells.append(min(len(left), len(right)))
    if not two or wide < ROW_SHARE * two or bullets > 0.2 * two:
        return False
    cells.sort()
    return cells[len(cells) // 2] <= ROW_CELL


def read_pdf(path: str | Path, garbled_to_vision: bool = False) -> list[Page]:
    """garbled_to_vision: a page whose text layer is unreadable (is_garbled) is read by vision and marked garbled.
    Used for submittals, whose lines prove compliance; specs and bids are read as before."""
    path = Path(path)
    with pdfplumber.open(path) as pdf:
        raw = [_undouble(p.extract_text() or "") for p in pdf.pages]
        tables = [_tables(p) for p in pdf.pages]
        words = [_words(p) for p in pdf.pages]
        cols = [_undouble(_column_text(p, w)) for p, w in zip(pdf.pages, words)]
        respaced = _respace(pdf.pages, raw, words, cols) if respace_on() else []
        pictures = [i for i, p in enumerate(pdf.pages) if _is_picture_page(p, raw[i])]
        sizes = [(float(p.width), float(p.height)) for p in pdf.pages]
    if respaced:
        print(f"  [pdf] {path.name}: words run together on pages {page_list([i + 1 for i in respaced])}: "
              f"re-read with tighter word spacing")
    repeated = _find_repeated(raw)
    pages = []
    for i in range(len(raw)):
        best = cols[i] or raw[i]  # two-column pages are sent to the LLM in reading order
        pages.append(Page(doc_id=path.name, page=i + 1, text=_clean(best, repeated), raw_text=raw[i],
                          tables=tables[i], column_text=cols[i],
                          words=[(w["text"], float(w["x0"]), float(w["x1"]), float(w["top"])) for w in words[i]],
                          size=sizes[i]))
    garbled = [i for i in range(len(pages)) if i not in pictures and is_garbled(raw[i])] if garbled_to_vision else []
    for i in garbled:
        pages[i].garbled = True
    if garbled:
        print(f"  [pdf] {path.name}: text layer unreadable on pages {page_list([i + 1 for i in garbled])}: "
              f"read by vision")
        pictures = sorted(pictures + garbled)
    if pictures and os.getenv("PDF_VISION", "1") == "1":
        _read_pictures(path, pages, pictures)
    elif pictures:
        for i in pictures:
            pages[i].unread = True
        print(f"  [pdf] {path.name}: {len(pictures)} picture page(s) not read (vision is off): "
              f"{page_list([pages[i].page for i in pictures])}")
    return pages


_CAMEL = re.compile(r"[a-z][A-Z]")


def garbled_tokens(text: str | None) -> list[str]:
    """Words a text layer ran together: 22+ letters with no space ('THEINFORMATIONONTHISDOCUMENTWAS',
    'CTOHROEPEE-PRHPAOSWEERSERIES'), or 12+ letters with 3+ joins of a small and a capital letter
    ('OneInchDrainPlug'). Web addresses and part numbers (mostly digits) are not counted."""
    out = []
    for t in (text or "").split():
        letters = sum(c.isalpha() for c in t)
        low = t.lower()
        if letters < 12 or letters / len(t) < 0.75 or any(x in low for x in ("http", "www", ".com", "@")):
            continue
        if letters >= 22 or len(_CAMEL.findall(t)) >= 3:
            out.append(t)
    return out


def is_garbled(text: str | None) -> bool:
    """The page's text layer cannot be read as words: several run-together words (at least 4, and 8% of the
    words), or mostly one- and two-letter lines (letters of a word printed one by one)."""
    words = [t for t in (text or "").split() if sum(c.isalpha() for c in t) >= 3]
    run = garbled_tokens(text)
    lines = [l.strip() for l in (text or "").splitlines() if l.strip()]
    tiny = [l for l in lines if len(l) <= 2 and l.isalpha() and l.lower() not in ("i", "ii", "iv", "v", "vi", "x")]
    return (len(run) >= 4 and len(run) >= 0.08 * max(1, len(words))) or \
        (len(lines) >= 30 and len(tiny) >= 0.5 * len(lines))


def page_list(nums: list[int]) -> str:
    """[3, 4, 5, 9] -> '3-5, 9'"""
    out, nums = [], sorted(nums)
    i = 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(str(nums[i]) if i == j else f"{nums[i]}-{nums[j]}")
        i = j + 1
    return ", ".join(out)


def unread_pages(pages: list[Page]) -> list[int]:
    return [p.page for p in pages if p.unread]


# ---------------------------------------------------------------------------
# Picture pages inside a text PDF (a scanned bill of material, a pasted screenshot)
# ---------------------------------------------------------------------------
VISION_LLM = None          # check_submittal sets its own LLM here, so the cost is counted in the run
VISION_MAX_PAGES = int(os.getenv("PDF_VISION_MAX_PAGES", "40"))   # per document: a cap on cost
_VISION_MEMO: dict[tuple, str] = {}
_DRAWING_OBJECTS = 200   # a page drawn with at least this many lines/curves/boxes is a drawing, not a blank page


def _is_picture_page(p, raw: str) -> bool:
    """A page whose content is not in the text layer:
    - under 200 characters of text and images covering at least 30% of the page (a scan, a pasted screenshot), or
    - almost no text (under 40 characters) but drawn content: a vector drawing whose words are drawn as lines
      (an outline drawing or a nameplate in a drawing package)."""
    if len(raw.strip()) >= 200:
        return False
    area = float(p.width * p.height) or 1.0
    covered = sum(abs((im["x1"] - im["x0"]) * (im["bottom"] - im["top"])) for im in p.images)
    if covered / area >= 0.30:
        return True
    return len(raw.strip()) < 40 and len(p.curves) + len(p.lines) + len(p.rects) >= _DRAWING_OBJECTS


class _PictureText(BaseModel):
    lines: list[str]


_PICTURE_PROMPT = (
    "This is one page of a construction submittal or specification, stored as a picture. Copy ALL printed text on "
    "it exactly as printed, one line of the page per item in `lines`, top to bottom. For a table, one row per item, "
    "cells separated by ' | '. Keep codes, numbers, units, capital letters and words like NO / WITHOUT / LESS "
    "exactly. Do not fix, translate, summarise or add anything. Handwritten review marks or stamps: skip them.")


def _render_png(path: Path, index: int) -> bytes:
    import io

    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(str(path))
    try:
        img = doc[index].render(scale=2).to_pil()
    finally:
        doc.close()
    img.thumbnail((1568, 1568))   # Claude's recommended long edge; keeps cost per page low
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _read_pictures(path: Path, pages: list[Page], picture_idx: list[int]) -> None:
    """Read each picture page with Claude vision (up to VISION_MAX_PAGES per document). The text read becomes the
    page's text AND the text quotes are checked against, and the page is marked from_image, so every finding
    that cites it says 'read from image'. Any failure leaves the page as it was (empty), never invents text."""
    global VISION_LLM
    for i in picture_idx[:VISION_MAX_PAGES]:
        key = (str(path.resolve()), path.stat().st_mtime, i)
        text = _VISION_MEMO.get(key)
        if text is None:
            try:
                if VISION_LLM is None:
                    from speccheck.llm import LLM
                    VISION_LLM = LLM()
                out = VISION_LLM.extract_image(_PICTURE_PROMPT, _render_png(path, i), _PictureText)
                text = "\n".join(l.rstrip() for l in out.lines if l.strip())
            except Exception as e:   # no key, no network, other provider: the page stays unread
                print(f"  [pdf] {path.name} p.{i + 1} is a picture and could not be read ({str(e)[:80]})")
                pages[i].unread = True
                continue
            _VISION_MEMO[key] = text
        if text:
            pg = pages[i]
            pg.text, pg.raw_text, pg.from_image = text, text, True
        else:
            pages[i].unread = True
    if len(picture_idx) > VISION_MAX_PAGES:
        rest = [pages[i] for i in picture_idx[VISION_MAX_PAGES:]]
        for pg in rest:
            pg.unread = True
        print(f"  [pdf] {path.name}: {len(picture_idx)} picture pages, read the first {VISION_MAX_PAGES} "
              f"(PDF_VISION_MAX_PAGES); not read: pages {page_list([pg.page for pg in rest])}")


def is_scanned(pages: list[Page]) -> bool:
    """True only if NO page has text, from the text layer or read by vision: nothing at all can be read.
    A document with text on some pages is always read; its picture pages that could not be read are marked
    `unread` and listed in the report, never dropped silently."""
    return not any(len(p.text.strip()) >= 40 for p in pages)


# ---------------------------------------------------------------------------
# A document that holds several products (a drawing package): keep the submitted model's pages
# ---------------------------------------------------------------------------
_CODE = re.compile(r"(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{6,}")
_SAME_SPOT = 12.0   # points: two words this close on two pages sit in the same title-block position


def _codes(text: str) -> set[str]:
    """Product / drawing codes on a page: upper-case words of 6+ characters with both letters and digits."""
    return set(_CODE.findall((text or "").upper()))


def _norm_code(t: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (t or "").upper())


def _prints(page: Page, code: str) -> bool:
    return any(code in _norm_code(w) for w in re.split(r"\s+", page.raw_text or ""))


def _code_word(word: str) -> str | None:
    """A whole printed word that is a product / drawing code (not '(cid:..)' font junk, not '1000kW' prose)."""
    if "cid" in word.lower() or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9\-_/.]*[A-Za-z0-9]", word):
        return None
    c = _norm_code(word)
    return c if _CODE.fullmatch(c) else None


def _in_title_band(p: Page, w) -> bool:
    """A title block, header or footer: the top 12% or the bottom 15% of the page."""
    h = p.size[1]
    return h > 0 and (w[3] <= 0.12 * h or w[3] >= 0.85 * h)


def _same_spot(p: Page, w, q: Page, v) -> bool:
    """Two words in the same place on two pages, measured from the top-left corner, or from the bottom-right corner
    (title blocks sit in the bottom-right corner, also when the pages are of different sizes)."""
    if abs(w[1] - v[1]) <= _SAME_SPOT and abs(w[3] - v[3]) <= _SAME_SPOT:
        return True
    (pw, ph), (qw, qh) = p.size, q.size
    return abs((pw - w[1]) - (qw - v[1])) <= _SAME_SPOT and abs((ph - w[3]) - (qh - v[3])) <= _SAME_SPOT


def _shape(code: str) -> str:
    return re.sub(r"[A-Z]", "L", re.sub(r"\d", "D", code))


def scope_to_model(pages: list[Page], model: str | None) -> tuple[list[Page], list[int]]:
    """Returns (the pages to read for `model`, the page numbers left out as other products).
    Only for a document that clearly holds several products, each with its own title-block pages: at a position
    in the title band (top 12% / bottom 15% of the page) where the model is printed, at least two OTHER pages
    print two DIFFERENT codes (within 12 points, from the top-left or the bottom-right corner; whole code words
    only). Then:
      - a text page that prints a different code where the model's pages print the model, or prints one of those
        other products' title-block codes anywhere, is another product's page;
      - a page read by vision (no word positions) is another product's page if it prints a code shaped like the
        model or like one of those title-block codes (same letters/digits pattern), and not the model;
      - every page that prints the model, and every other page, is kept.
    Anything else (an ordinary data sheet, a series sheet with a table of models) is returned unchanged."""
    m = _norm_code(model)
    if len(m) < 4:
        return pages, []
    # title-block spots: where the model itself is printed in the top 12% or bottom 15% of its page
    spots = [(p, w) for p in pages if _prints(p, m) for w in p.words if _norm_code(w[0]) == m and _in_title_band(p, w)]
    if not spots:
        return pages, []

    def at_spot(p: Page) -> dict:
        """spot index -> the different codes this page prints there"""
        out = {}
        for w in p.words:
            c = _code_word(w[0])
            if c and c != m and _in_title_band(p, w):
                for k, (sp, sw) in enumerate(spots):
                    if _same_spot(p, w, sp, sw):
                        out.setdefault(k, set()).add(c)
        return out

    other = {p.page: at_spot(p) for p in pages if p.words and not _prints(p, m)}
    several = any(len([n for n, s in other.items() if k in s]) >= 2
                  and len(set().union(*(s[k] for s in other.values() if k in s))) >= 2
                  for k in range(len(spots)))
    if not several:
        return pages, []
    title_codes = {c for s in other.values() for cs in s.values() for c in cs}
    shapes = {_shape(m)} | {_shape(c) for c in title_codes}

    def other_product(p: Page) -> bool:
        if _prints(p, m):
            return False
        if any(_prints(p, c) for c in title_codes):   # another product's own title-block code, anywhere on the page
            return True
        if p.words:
            return bool(other.get(p.page))
        return any(_shape(c) in shapes for c in _codes(p.raw_text))

    keep = [p for p in pages if not other_product(p)]
    if not keep:
        return pages, []
    kept_ids = {id(p) for p in keep}
    dropped = [p.page for p in pages if id(p) not in kept_ids]
    print(f"  [pdf] {pages[0].doc_id}: holds several products; model {model}: pages {page_list(dropped)} "
          f"are other products and are not read for it")
    return keep, dropped


def pages_to_prompt(pages: list[Page]) -> str:
    """Format pages for the LLM with clear page markers (the LLM must cite these numbers)."""
    parts = []
    for p in pages:
        block = f"--- PAGE {p.page} ---\n{p.text}"
        for ti, t in enumerate(p.tables, 1):
            rows = "\n".join(" | ".join(r) for r in t)
            block += f"\n[TABLE {ti} on page {p.page}]\n{rows}"
        parts.append(block + f"\n--- END PAGE {p.page} ---")
    return "\n\n".join(parts)


def chunk_pages(pages: list[Page], max_chars: int = 9000) -> list[list[Page]]:
    """Group pages into chunks small enough for one LLM call."""
    chunks, cur, size = [], [], 0
    for p in pages:
        n = len(p.text) + sum(len(str(t)) for t in p.tables)
        if cur and size + n > max_chars:
            chunks.append(cur)
            cur, size = [], 0
        cur.append(p)
        size += n
    if cur:
        chunks.append(cur)
    return chunks
