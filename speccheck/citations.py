"""
The citation checker: the first half of the Evidence Gate.

Question it answers: "Is this quote really printed on this page of this document?"

Real PDFs are messy (line breaks inside phrases, hyphen splits, glued words,
floating ® symbols, list numbers between lines), so we check in steps, from
strictest to loosest, and record HOW each quote was verified:

  exact      quote found on the stated page (spaces/case/symbols ignored)
  nospace    found once all spaces and punctuation are removed (glued words, odd line breaks)
  fragments  quote is several pieces of the page joined together (e.g. two list lines);
             every piece is found on the page, in order
  words      every word of the quote appears on the page in the same order, close together
             (labels or table headers printed in between); numbers must match exactly
  relocated  found (any of the above) on a DIFFERENT page -> page number corrected
  fuzzy      near-match (>= FUZZY_MIN) on the stated page; counts as verified but
             lowers confidence (OCR-like noise, typos)
  blocked    not found anywhere -> NOT verified; goes to human review

Person A owns this file.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from speccheck.pdf_reader import Page
from speccheck.schemas import Citation

FUZZY_MIN = 92          # 0..100
MIN_FRAGMENT_CHARS = 6  # ignore tiny pieces like "3." when checking fragments

try:
    from rapidfuzz import fuzz as _fuzz

    def _partial(a: str, b: str) -> float:
        return _fuzz.partial_ratio(a, b)
except ImportError:  # fallback without rapidfuzz (slower, same idea)
    from difflib import SequenceMatcher

    def _partial(a: str, b: str) -> float:
        if not a or not b:
            return 0.0
        if len(a) > len(b):
            a, b = b, a
        best, n = 0.0, len(a)
        for i in range(0, max(1, len(b) - n + 1), max(1, n // 4)):
            best = max(best, SequenceMatcher(None, a, b[i:i + n]).ratio())
        return best * 100


@dataclass
class CheckResult:
    verified: bool
    method: str            # exact | nospace | fragments | relocated | fuzzy | blocked
    page: int              # page where it was found (corrected if relocated)
    score: float = 100.0   # 100 for exact matches, fuzzy score otherwise


# ---------------------------------------------------------------------------
# Normalising text the same way for the quote and the page
# ---------------------------------------------------------------------------

_SYMBOLS = str.maketrans({"®": " ", "™": " ", "©": " ", "‘": "'", "’": "'",
                          "“": '"', "”": '"', "–": "-", "—": "-", " ": " "})


def norm(text: str) -> str:
    """Lower case, unify symbols, join hyphen line-breaks, collapse whitespace."""
    t = unicodedata.normalize("NFKC", text or "").translate(_SYMBOLS)
    t = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", t)   # "trans-\nformer" -> "transformer"
    return " ".join(t.lower().split())


def alnum(text: str) -> str:
    """Only letters and digits: survives glued words, spacing and punctuation noise."""
    return re.sub(r"[^a-z0-9]", "", norm(text))


def _fragments(quote: str) -> list[str]:
    """Split a quote that may join several lines: on '...', sentence ends, or list numbering."""
    parts = re.split(r"\.{3}|…|(?<=[.;:])\s+(?=[A-Z0-9(])", quote or "")
    return [p for p in (alnum(x) for x in parts) if len(p) >= MIN_FRAGMENT_CHARS]


def _in_order(frags: list[str], page_alnum: str) -> bool:
    pos = 0
    for f in frags:
        i = page_alnum.find(f, pos)
        if i < 0:
            return False
        pos = i + len(f)
    return True


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", norm(text))


def _words_in_order(quote: str, text: str) -> bool:
    """All quote words appear in order within a short window (allows a few inserted words)."""
    q = _tokens(quote)
    if len(q) < 4:
        return False
    t = _tokens(text)
    max_span = int(len(q) * 1.5) + 3
    for start, tok in enumerate(t):
        if tok != q[0]:
            continue
        j, k = 1, start + 1
        while j < len(q) and k < len(t) and k - start < max_span:
            if t[k] == q[j]:
                j += 1
            k += 1
        if j == len(q):
            return True
    return False


def _numbers_present(quote: str, page_text: str) -> bool:
    page_nums = set(re.findall(r"\d+(?:\.\d+)?", norm(page_text)))
    return all(n in page_nums for n in re.findall(r"\d+(?:\.\d+)?", norm(quote)))


def _match_on_page(quote: str, page: Page) -> str | None:
    """Return the strict method that matched on this page, or None."""
    q_norm, q_alnum = norm(quote), alnum(quote)
    if not q_alnum:
        return None
    texts = [t for t in (page.raw_text, page.column_text) if t]  # both reading orders of the page
    if any(q_norm in norm(t) for t in texts):
        return "exact"
    if any(q_alnum in alnum(t) for t in texts):
        return "nospace"
    frags = _fragments(quote)
    if len(frags) >= 2 and any(_in_order(frags, alnum(t)) for t in texts):
        return "fragments"
    if any(_words_in_order(quote, t) for t in texts):
        return "words"
    return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def check_quote(quote: str, page_no: int, pages: list[Page]) -> CheckResult:
    """Check one quote that claims to be on page_no. pages = the whole document."""
    by_no = {p.page: p for p in pages}
    stated = by_no.get(page_no)

    # 1-3: strict checks on the stated page
    if stated and (m := _match_on_page(quote, stated)):
        return CheckResult(True, m, page_no)

    # 4: strict checks on every other page -> correct the page number
    for p in pages:
        if p.page != page_no and _match_on_page(quote, p):
            return CheckResult(True, "relocated", p.page)

    # 5: near-match on the stated page (noise, typos) - but every NUMBER must match exactly,
    #    so a changed value ("75 kW" vs printed "60 kW") can never pass as a near-match
    if stated and _numbers_present(quote, stated.raw_text):
        score = max(_partial(alnum(quote), alnum(t)) for t in (stated.raw_text, stated.column_text) if t)
        if score >= FUZZY_MIN:
            return CheckResult(True, "fuzzy", page_no, score)

    return CheckResult(False, "blocked", page_no, 0.0)


def verify_citation(citation: Citation, pages: list[Page]) -> CheckResult:
    """Check a Citation in place: sets citation.verified and corrects citation.page if relocated."""
    res = check_quote(citation.quote, citation.page, pages)
    citation.verified = res.verified
    if res.verified:
        citation.page = res.page
    return res