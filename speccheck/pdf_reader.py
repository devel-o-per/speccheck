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

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber


@dataclass
class Page:
    doc_id: str              # file name, used in citations
    page: int                # 1-based page number
    text: str                # cleaned text sent to the LLM
    raw_text: str            # original extracted text (for quote verification)
    tables: list[list[list[str]]] = field(default_factory=list)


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


def read_pdf(path: str | Path) -> list[Page]:
    path = Path(path)
    with pdfplumber.open(path) as pdf:
        raw = [(p.extract_text() or "") for p in pdf.pages]
        tables = [_tables(p) for p in pdf.pages]
    repeated = _find_repeated(raw)
    return [
        Page(doc_id=path.name, page=i + 1, text=_clean(raw[i], repeated), raw_text=raw[i], tables=tables[i])
        for i in range(len(raw))
    ]


def is_scanned(pages: list[Page]) -> bool:
    """True if most pages have almost no text (image-only PDF): out of scope."""
    if not pages:
        return True
    empty = sum(1 for p in pages if len(p.text) < 40)
    return empty / len(pages) > 0.5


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