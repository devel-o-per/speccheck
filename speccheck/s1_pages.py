"""S1 page judge (switch S1_JUDGE=pages; default: the fact-list judge in s1_compliance._match).

The fact-list judge sees one long list of extracted facts and a short paraphrase of each requirement. The page judge
checks each requirement against the submittal's own page text, the way an engineer does:

  1. page kinds   one small AI pass per submittal (first ~400 characters of each page, 15 pages per call):
                  ORDER, DATASHEET, CATALOG, DRAWING, TEST or OTHER
  2. candidates   code scores every page by the requirement's key words (name, value, spec sentence) and the
                  required number printed with its unit; the top 4 pages plus up to 3 ORDER pages
  3. judge        one AI call per requirement: the requirement line, the spec sentence and the candidate pages
                  (each trimmed to ~3,000 characters around its best lines); the answer names one page and one quote
  4. hand-over    the answer becomes one ProductFact (cited page + quote) and one _Match, so _decide, the document
                  rules, the evidence rules and the Evidence Gate run unchanged
  5. missing      the judge saw only some pages: if it says missing but another page holds 2+ of the requirement's
                  key words, the next 4 such pages are judged once more; the second answer stands (still missing ->
                  missing; the unread-page safety in check_submittal still turns missing into review when a page
                  could not be read)
Picture pages carry their vision transcription as text (read by _load), like every other page."""
import atexit
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Literal, Optional

from pydantic import BaseModel

from speccheck import s1_compliance as S
from speccheck.citations import verify_citation
from speccheck.pdf_reader import Page
from speccheck.schemas import Citation, ProductFact, Requirement

KINDS = ("ORDER", "DATASHEET", "CATALOG", "DRAWING", "TEST", "OTHER")
KIND_BATCH, KIND_HEAD = 15, 400
TOP_PAGES, ORDER_PAGES, RETRY_PAGES = 4, 3, 4
PAGE_CHARS, SPEC_CHARS = 3000, 300


def enabled() -> bool:
    return os.getenv("S1_JUDGE", "").strip().lower() == "pages"


class _PageKind(BaseModel):
    page: int
    kind: Literal["ORDER", "DATASHEET", "CATALOG", "DRAWING", "TEST", "OTHER"]


class _PageKinds(BaseModel):
    pages: list[_PageKind]


class _PageAnswer(BaseModel):
    reason: str   # written FIRST, so the judgement follows from it
    judgement: Literal["complies", "deviates", "missing", "unclear"]
    page: Optional[int] = None
    quote: Optional[str] = None
    product_value: Optional[float] = None
    product_value_max: Optional[float] = None
    product_value_text: Optional[str] = None
    product_unit: Optional[str] = None


KIND_INSTRUCTIONS = """You sort the pages of ONE supplier submittal. Below is the start of each page. Give one label per page:
ORDER = a quotation, proposal, bill of material, order or configuration summary for THIS unit (what is being sold).
DATASHEET = the submitted model's own specification or data sheet.
CATALOG = a family brochure, an options list, or pages about other models.
DRAWING = a drawing, dimension sheet, wiring or schematic.
TEST = a test report, prototype or certification test record.
OTHER = anything else (cover, letter, index, warranty text, manuals).
Return one entry per page, using the page numbers shown."""

JUDGE_INSTRUCTIONS = """You check ONE requirement of a construction spec against pages of ONE supplier submittal.
Judge only from the pages below; never from your own knowledge. Each page is marked with its kind: ORDER (quote,
proposal, bill of material or order summary for this unit), DATASHEET, CATALOG, DRAWING, TEST or OTHER.

Answer:
- reason: one short sentence a procurement manager understands. Write it FIRST.
- judgement: complies | deviates | missing | unclear. It must agree with the reason.
- page and quote: the page number and ONE line copied word for word from that page (under 30 words) that the
  judgement rests on. Leave both empty only for missing.
- product_value / product_value_max / product_value_text / product_unit: the product's value for this requirement,
  copied from the quoted line (numbers as printed).

Rules:
1. The quote must be about the SAME component as the requirement (generator, engine, alternator, transfer switch,
   fuel tank, enclosure, controller, breaker ...). A line about another component never supports complies: then
   answer missing if no page speaks of this component, unclear if it is named but this detail is not.
2. What an ORDER page lists for this unit outranks CATALOG text that calls the same item "optional" or "available".
3. missing = none of these pages mentions the item.
4. unclear (= a person reviews) only for one of these reasons; start the reason with its letter:
   (a) the item is only optional / available / extra cost, and no ORDER page selects it,
   (b) two pages disagree about the same component and neither is an ORDER page,
   (c) the item is there but the detail the requirement asks for is not stated,
   (d) a footnote or condition limits it ("with heavy-duty air cleaner option only"),
   (e) it is only in a generic "codes may apply / may not be available" list,
   (f) the answer needs an engineer's equivalence judgment or a calculation from two values not both stated.
   Not for different wording, and not for a family data sheet that includes the submitted model.
5. Otherwise: the requirement is met -> complies; not met -> deviates. Compare numbers in the same unit and respect
   minimum vs maximum. A "NO <item>" line, an exception list or a "by others" line for the item -> deviates.

Examples (invented):
  Requirement "Transfer switch shall be listed to UL 1008."  PAGE 3 (DATASHEET): "Listed to UL1008"  -> complies, page 3.
  Requirement "Provide a remote annunciator."  PAGE 2 (ORDER): "NO REMOTE ANNUNCIATOR"  -> deviates, page 2.
  Requirement "Battery charger 10 A."  PAGE 9 (CATALOG): "Battery charger 6 A or 10 A (option)", nothing on the ORDER
     page -> unclear "(a) only offered as an option", page 9.
  Requirement "Radiator rated for 50 C ambient."  Only "Engine ambient rating 50 C" -> missing (that is the engine).
"""

_EXTRA_GENERIC = {"provide", "furnish", "include", "equip", "perform", "specified", "accordance", "section",
                  "contractor", "submittal", "submit", "following", "shall", "each", "unit", "units", "supplied",
                  "manufacturer", "product", "products", "item", "items", "system"}

_STATS = {"pairs": 0, "judge_calls": 0, "kind_calls": 0, "no_page": 0, "missing_safety": 0, "safety_still_missing": 0}
_STATS_LOCK = threading.Lock()


def _bump(key: str, n: int = 1) -> None:
    with _STATS_LOCK:
        _STATS[key] += n


@atexit.register
def _print_totals() -> None:
    if _STATS["pairs"]:
        print("PAGES JUDGE TOTALS: " + ", ".join(f"{k} {v}" for k, v in _STATS.items()), flush=True)


# --- 1. page kinds ---------------------------------------------------------------------------------------------------
def page_kinds(llm, pages: list[Page], doc_id: str) -> dict[int, str]:
    """{page number: kind} from one small AI pass (cached like every call). Unlabelled pages count as OTHER."""
    batches = [pages[i:i + KIND_BATCH] for i in range(0, len(pages), KIND_BATCH)]
    prompts = [f"{KIND_INSTRUCTIONS}\nDocument: {doc_id}\n\n" + "\n\n".join(
        f"--- PAGE {p.page} ---\n{(p.text or '')[:KIND_HEAD]}" for p in b) for b in batches]
    with ThreadPoolExecutor(max_workers=max(1, S.PARALLEL)) as pool:
        answers = list(pool.map(lambda pr: llm.extract(pr, _PageKinds), prompts))
    _bump("kind_calls", len(prompts))
    kinds = {p.page: "OTHER" for p in pages}
    for b, ans in zip(batches, answers):
        shown = {p.page for p in b}
        for k in ans.pages:
            if k.page in shown:
                kinds[k.page] = k.kind
    return kinds


# --- 2. candidate pages ----------------------------------------------------------------------------------------------
def _words(text: str) -> set[str]:
    return S._key_words(text) - _EXTRA_GENERIC


def req_words(r: Requirement) -> tuple[set[str], set[str]]:
    """(words of the requirement's name, other words of its value and spec sentence)."""
    name = _words(r.parameter)
    return name, _words(f"{r.value_text or ''} {r.citation.quote}") - name


def number_printed(r: Requirement, text: str) -> bool:
    """The required number printed with its unit ('480 V', '1,500 kW', '24 hours')."""
    if r.value is None or not (r.unit or "").strip():
        return False
    v = f"{r.value:g}"
    num = re.escape(v) if "." in v or len(v) < 4 else re.escape(v[:-3]) + r",?" + re.escape(v[-3:])
    unit = re.escape(r.unit.strip())
    return bool(re.search(rf"(?<![\d.,]){num}\s*-?\s*{unit}(?![A-Za-z])", text or "", re.I))


def score_pages(r: Requirement, pages: list[Page], page_words: dict[int, set[str]]) -> dict[int, int]:
    name, other = req_words(r)
    return {p.page: 2 * len(name & page_words[p.page]) + len(other & page_words[p.page])
            + (3 if number_printed(r, p.text) else 0) for p in pages}


def candidates(scores: dict[int, int], kinds: dict[int, str]) -> list[int]:
    """Top TOP_PAGES pages by score (score > 0), plus up to ORDER_PAGES ORDER pages (highest score first)."""
    ranked = sorted(scores, key=lambda n: (-scores[n], n))
    top = [n for n in ranked if scores[n] > 0][:TOP_PAGES]
    orders = [n for n in ranked if kinds.get(n) == "ORDER" and n not in top][:ORDER_PAGES]
    return top + orders


def trim(text: str, words: set[str], limit: int = PAGE_CHARS) -> str:
    """The page text, or ~limit characters centred on its best-matching line."""
    text = text or ""
    if len(text) <= limit:
        return text
    lines = text.split("\n")
    best = max(range(len(lines)), key=lambda i: (len(_words(lines[i]) & words), -i))
    lo = hi = best
    size = len(lines[best])
    while size < limit and (lo > 0 or hi < len(lines) - 1):
        if hi < len(lines) - 1:
            hi += 1
            size += len(lines[hi]) + 1
        if lo > 0 and size < limit:
            lo -= 1
            size += len(lines[lo]) + 1
    out = "\n".join(lines[lo:hi + 1])[:limit]
    return ("[...]\n" if lo > 0 else "") + out + ("\n[...]" if hi < len(lines) - 1 else "")


# --- 3. judge ----------------------------------------------------------------------------------------------------------
def judge_prompt(r: Requirement, shown: list[Page], kinds: dict[int, str], header: str) -> str:
    name, other = req_words(r)
    spec = " ".join((r.citation.quote or "").split())[:SPEC_CHARS]
    blocks = "\n\n".join(f"--- PAGE {p.page} ({kinds.get(p.page, 'OTHER')}) ---\n{trim(p.text, name | other)}"
                         for p in shown)
    return (f"{JUDGE_INSTRUCTIONS}\n{header}\n\nREQUIREMENT: {S._req_line(r)}\n"
            f"SPEC SENTENCE (spec page {r.citation.page}): \"{spec}\"\n\nSUBMITTAL PAGES:\n{blocks}")


def _ask(llm, r: Requirement, nums: list[int], by_num: dict[int, Page], kinds, header) -> _PageAnswer:
    _bump("judge_calls")
    return llm.extract(judge_prompt(r, [by_num[n] for n in nums], kinds, header), _PageAnswer)


def judge_one(llm, r: Requirement, pages: list[Page], page_words, kinds, header) -> tuple[_PageAnswer, list[int]]:
    """The judge's answer for one requirement and the pages it was shown (first look, plus the missing re-look)."""
    by_num = {p.page: p for p in pages}
    scores = score_pages(r, pages, page_words)
    nums = candidates(scores, kinds)
    if not nums:
        _bump("no_page")
        return _PageAnswer(reason="No submittal page shares the requirement's words.", judgement="missing"), []
    ans = _ask(llm, r, nums, by_num, kinds, header)
    if ans.judgement != "missing":
        return ans, nums
    name, other = req_words(r)
    near = [n for n in sorted(scores, key=lambda n: (-scores[n], n))
            if n not in nums and len((name | other) & page_words[n]) >= 2]
    if not near:
        return ans, nums
    _bump("missing_safety")
    again = near[:RETRY_PAGES]
    ans2 = _ask(llm, r, again, by_num, kinds, header)
    if ans2.judgement == "missing":
        _bump("safety_still_missing")   # the second look found nothing either: missing stands
    return ans2, nums + again


# --- 4. hand-over ------------------------------------------------------------------------------------------------------
def hand_over(r: Requirement, ans: _PageAnswer, doc_id: str, sub_pages: list[Page], shown: list[int], index: int):
    """(ProductFact or None, _Match) in the shapes _decide reads. The quote is checked on the pages the judge saw."""
    if ans.judgement == "missing" or not (ans.quote or "").strip() or ans.page is None:
        return None, S._Match(req_id=r.req_id, fact_ids=[], reason=ans.reason, judgement=ans.judgement)
    fact = ProductFact(parameter=r.parameter, value=ans.product_value, value_max=ans.product_value_max,
                       value_text=ans.product_value_text, unit=ans.product_unit,
                       citation=Citation(doc_id=doc_id, page=ans.page, quote=ans.quote.strip()))
    seen = [p for p in sub_pages if p.page in set(shown)] or sub_pages
    if not verify_citation(fact.citation.model_copy(), [p for p in seen if p.page == ans.page]).verified:
        for p in seen:   # the judge named the wrong page of the ones it saw: the quote's real page is used
            if verify_citation(c := fact.citation.model_copy(), [p]).verified:
                fact.citation.page = c.page
                break
    return fact, S._Match(req_id=r.req_id, fact_ids=[index], product_value=ans.product_value,
                          product_value_max=ans.product_value_max, product_value_text=ans.product_value_text,
                          product_unit=ans.product_unit, reason=ans.reason, judgement=ans.judgement)


def judge(llm, spec, sub, sub_pages: list[Page], doc_id: str, kind: Optional[str], first_index: int):
    """Matches for every requirement the loop checks, and the facts they point to (fact ids start at first_index)."""
    kinds = page_kinds(llm, sub_pages, doc_id)
    page_words = {p.page: _words(p.text) for p in sub_pages}
    header = (f"Submitted product: manufacturer={sub.manufacturer or 'not stated'}, "
              f"model={sub.model_number or 'not stated'}, equipment={sub.equipment_type}")
    todo = [r for r in spec.requirements if not S._is_model_list(r) and not S._other_equipment(r, kind)]
    parallel = int(os.getenv("S1_JUDGE_PARALLEL", str(S.PARALLEL)))
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        answers = list(pool.map(lambda r: judge_one(llm, r, sub_pages, page_words, kinds, header), todo))
    facts, matches = [], {}
    for r, (ans, shown) in zip(todo, answers):
        fact, m = hand_over(r, ans, doc_id, sub_pages, shown, first_index + len(facts))
        if fact is not None:
            facts.append(fact)
        matches[r.req_id] = m
    _bump("pairs")
    return matches, facts
