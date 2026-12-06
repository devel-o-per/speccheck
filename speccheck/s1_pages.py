"""S1 page judge (switch S1_JUDGE=pages; default: the fact-list judge in s1_compliance._match).

The fact-list judge sees one long list of extracted facts and a short paraphrase of each requirement. The page judge
checks each requirement against the submittal's own page text, the way an engineer does:

  1. page kinds   one small AI pass per submittal (first ~400 characters of each page, 15 pages per call):
                  ORDER, DATASHEET, CATALOG, DRAWING, TEST or OTHER
  2. page text    the judge reads each page as printed, with three repairs: a label | value table that the
                  two-column reader split is read row by row; a word split at a line-break hyphen is joined;
                  words printed without spaces ('OneInchDrainPlug') are split at their capitals
  3. pages shown  a submittal of up to 7 pages: every page. A longer one: code scores every page by the
                  requirement's key words (name, value, spec sentence, 2-3 letter abbreviations such as BIL or kVA,
                  singular and plural alike, kVA = MVA as one unit family) and the required number printed with its
                  unit; the top 4 pages plus up to 3 ORDER pages. When fewer than 2 pages name the item, the model
                  picks up to 4 pages from the page list (page number, kind, first words)
  4. judge        one AI call per requirement: the requirement line, the whole spec sentence and the pages shown
                  (each trimmed to ~3,000 characters around its best lines); precise verdict definitions; the answer
                  names one page and one quote
  5. evidence     a 'complies' must rest on a quote that states the value: a number with a matching unit for a
                  numeric requirement, the item's name (or its value) for a feature; otherwise it is 'unclear'
  6. missing      'missing' stands when every page was shown, or when the page pick and a second look at the other
                  pages holding the requirement's words find nothing either
  7. hand-over    the answer becomes one ProductFact (cited page + quote) and one _Match, so _decide, the document
                  rules, the evidence rules and the Evidence Gate run unchanged
Optional: S1_JUDGE_READS=3 asks the judge three times; unless all three agree the requirement goes to a person.
Picture pages carry their vision transcription as text (read by _load), like every other page."""
import atexit
import os
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from typing import Literal, Optional

from pydantic import BaseModel

from speccheck import s1_compliance as S
from speccheck.citations import verify_citation
from speccheck.pdf_reader import Page, _clean, _find_repeated, is_table_page
from speccheck.schemas import Citation, ProductFact, Requirement
from speccheck.units import to_base

KINDS = ("ORDER", "DATASHEET", "CATALOG", "DRAWING", "TEST", "OTHER")
KIND_BATCH, KIND_HEAD = 15, 400
SHOW_ALL = 7                      # a submittal of up to this many pages is shown whole
TOP_PAGES, ORDER_PAGES, RETRY_PAGES = 4, 3, 4
PICK_PAGES, PICK_TOP, NAMED_MIN, PICK_HEAD = 4, 2, 2, 160
PAGE_CHARS, SPEC_CHARS = 3000, 400


def enabled() -> bool:
    return os.getenv("S1_JUDGE", "").strip().lower() == "pages"


def reads() -> int:
    """S1_JUDGE_READS=3: three independent reads per requirement, unanimous or review (default 1 read)."""
    try:
        return max(1, int(os.getenv("S1_JUDGE_READS", "1")))
    except ValueError:
        return 1


class _PageKind(BaseModel):
    page: int
    kind: Literal["ORDER", "DATASHEET", "CATALOG", "DRAWING", "TEST", "OTHER"]


class _PageKinds(BaseModel):
    pages: list[_PageKind]


class _PagePick(BaseModel):
    pages: list[int]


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

PICK_INSTRUCTIONS = """You help find where ONE requirement of a construction spec is answered in ONE supplier submittal.
Below is the list of the submittal's pages: page number, page kind and the first words of the page.
Name up to 4 pages most likely to state the item the requirement asks about for the submitted unit (its order or
bill of material, its data sheet, a drawing, a test report or a feature list that would show it). Use only page
numbers from the list. Return an empty list if no page is likely to mention the item."""

JUDGE_INSTRUCTIONS = """You check ONE requirement of a construction spec against pages of ONE supplier submittal.
Judge only from the pages below; never from your own knowledge. Each page is marked with its kind: ORDER (quote,
proposal, bill of material or order summary for this unit), DATASHEET, CATALOG, DRAWING, TEST or OTHER. The header
names the submitted model and says whether you see every page of the submittal.

Answer:
- reason: one short sentence a procurement manager understands. Write it FIRST.
- judgement: complies | deviates | missing | unclear. It must agree with the reason.
- page and quote: the page number and ONE line copied word for word from that page (under 30 words) that the
  judgement rests on. For a table, quote the row: its label and its value. Leave both empty only for missing.
- product_value / product_value_max / product_value_text / product_unit: the submitted unit's value for this
  requirement, copied from the quoted line (numbers as printed).

The ITEM is exactly what the requirement asks about: the component and its property (for example "radiator ambient
rating", "voltage dip on one-step load", "fuse type", "insulating fluid"). A line about a neighbouring property of
the same component, or about another component, does not mention the item.

Verdicts:
COMPLIES  a line about the same component and the submitted model states the value or feature, and it meets the
          requirement. Compare numbers in the same unit; respect minimum vs maximum.
          A catalog choice or range that INCLUDES the required value ("A or B", "up to 35 kV", "5 to 50 C") complies
          only if no page states the value configured for this unit. When an ORDER page, a bill of material or the
          unit's data sheet states the configured value, THAT value decides.
DEVIATES  the line for this component and model states a value or feature that clearly fails (a lower rating, a
          different type, a different material ...), or says the item is not included / by others / without /
          excluded ("NO <item>"), or lists it as an exception.
MISSING   none of the pages shown mentions the item.
UNCLEAR   (a person reviews) the item is mentioned, but one of these holds; start the reason with its letter:
          (a) the detail the requirement asks for is not stated (the item is named, its value or feature is not),
          (b) two pages disagree about the item for this unit,
          (c) the value is shown only for other models, or you cannot tell which row or column is the submitted
              model's,
          (d) a footnote or condition limits it, or it is only optional / available / extra cost and no ORDER page
              selects it,
          (e) it needs a calculation from two values, or an engineer's equivalence judgment (an equivalent product,
              or a standard other than the one the spec names).
          Not unclear for different wording of the same thing.
Family data sheets (several models on one page): quote only the submitted model's row or column; if you cannot
tell which one is the submitted model's, answer unclear (c).

Examples (invented):
  Requirement "Transfer switch shall be listed to UL 1008."  PAGE 3 (DATASHEET): "Listed to UL1008"  -> complies, page 3.
  Requirement "Provide a remote annunciator."  PAGE 2 (ORDER): "NO REMOTE ANNUNCIATOR"  -> deviates, page 2.
  Requirement "Copper windings."  PAGE 4 (ORDER): "Winding material: Aluminum"  -> deviates, page 4.
  Requirement "Battery charger 10 A."  PAGE 9 (CATALOG): "Battery charger 6 A or 10 A (option)", nothing on the ORDER
     page -> unclear "(d) only offered as an option", page 9.
  Requirement "Cooling fan with guards."  PAGE 6 (CATALOG): "Fan guards: standard on all models" -> complies, page 6.
  Requirement "Sound level 72 dB(A) at 7 m."  Only "Sound attenuated enclosure" -> unclear "(a) no sound level stated".
  Requirement "Radiator rated for 50 C ambient."  Only "Engine ambient rating 50 C" -> missing (that is the engine).
"""

_EXTRA_GENERIC = {"provide", "furnish", "include", "equip", "perform", "specified", "accordance", "section",
                  "contractor", "submittal", "submit", "following", "shall", "each", "unit", "units", "supplied",
                  "manufacturer", "product", "products", "item", "items", "system"}
_STOP3 = {"all", "any", "are", "but", "can", "has", "its", "may", "not", "one", "two", "per", "see", "use", "via",
          "yes", "our", "you", "who", "how", "new", "set", "off", "out", "own", "was", "had", "get", "let", "put",
          "say", "too", "etc", "max", "min", "nom", "ref", "typ", "qty", "rev", "no"}
_ABBR_STOP = {"NO", "OF", "TO", "IN", "ON", "OR", "BY", "AT", "IF", "IT", "BE", "AS", "AN", "AND", "THE", "FOR",
              "NOT", "ALL", "ANY", "ARE", "PER", "SEE", "USE", "ONE", "TWO", "QTY", "REV", "DWG"}
_FAMILY = {"apparent_kva", "power_kw", "voltage_v", "current_a", "frequency_hz"}
_UNIT_RE = re.compile(r"(\d\s*-?\s*)?(?<![A-Za-z])(kva|mva|kw|mw|kv|hz|va|v|a|amps?|volts?|vac|vdc)(?![A-Za-z])", re.I)
_BARE_NOT_UNIT = {"a", "v", "va", "amp", "amps", "volt", "volts", "vac", "vdc"}   # a unit only after a number

_STATS = {"pairs": 0, "judge_calls": 0, "kind_calls": 0, "pick_calls": 0, "all_pages": 0, "no_page": 0,
          "missing_safety": 0, "safety_still_missing": 0, "evidence_to_unclear": 0, "reads_disagree": 0}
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


# --- 2. the page text the judge reads ----------------------------------------------------------------------------------
_HYPHEN_BREAK = re.compile(r"([A-Za-z]{2,})-[ \t]*\n[ \t]*([a-z])")
_CAMEL_RUN = re.compile(r"\b[A-Za-z]*[a-z][A-Z][A-Za-z]*[a-z][A-Z][A-Za-z]*\b")


def join_hyphens(text: str) -> str:
    """'pad-\\nmounted' -> 'pad-mounted', 'trans-\\nformer' -> 'trans-former' (the hyphen is kept: it may be real)."""
    return _HYPHEN_BREAK.sub(r"\1-\2", text or "")


def split_camel(text: str) -> str:
    """Words printed without spaces ('OneInchUpperFillValve', 2+ joins) -> 'One Inch Upper Fill Valve'."""
    return _CAMEL_RUN.sub(lambda m: re.sub(r"(?<=[a-z])(?=[A-Z])", " ", m.group()), text or "")


def view_text(p: Page, repeated: set[str]) -> str:
    """The text the judge reads for one page. A label | value table split by the two-column reader is read row by row;
    hyphen line-breaks are joined; run-together words are split. Quotes are still checked against raw_text."""
    t = _clean(p.raw_text, repeated) if is_table_page(p) else (p.text or "")
    return split_camel(join_hyphens(t))


def judge_view(pages: list[Page]) -> list[Page]:
    """Copies of the pages with the judge's text (raw_text and column_text unchanged, for the quote check)."""
    repeated = _find_repeated([p.raw_text for p in pages])
    return [replace(p, text=view_text(p, repeated)) for p in pages]


def spec_view(spec_pages: Optional[list[Page]]) -> Optional[list[Page]]:
    return [replace(p, text=join_hyphens(p.text)) for p in spec_pages] if spec_pages else None


def spec_text(r: Requirement, spec_pages: Optional[list[Page]]) -> str:
    """The whole spec sentence that holds the requirement's quote (the first read often quotes only part of it, or
    stops at a line-break hyphen); the quote itself when the sentence is not found."""
    quote = " ".join((r.citation.quote or "").split())
    if spec_pages:
        from speccheck.s1_docrules import spec_sentence
        hit = spec_sentence(r, spec_pages)
        if hit and len(hit[1]) > len(quote):
            quote = " ".join(hit[1].split())
    return quote[:SPEC_CHARS]


# --- 3. pages shown ----------------------------------------------------------------------------------------------------
def _stem(w: str) -> str:
    if len(w) >= 5 and w.endswith("ies"):
        return w[:-3] + "y"
    return w.rstrip("s") if len(w) >= 4 else w


def _words(text: str) -> set[str]:
    """Key words of a text: content words (3+ letters, singular), 2-3 letter abbreviations written in capitals (BIL,
    IP, kVA), and a unit-family token for kVA / kW / V / A / Hz values ('#apparent_kva' for 750 kVA and 10 MVA)."""
    t = text or ""
    out = {_stem(w) for w in S._content_words(t)
           if (len(w) >= 4 if w.isdigit() else len(w) >= 3)} - S._SL_GENERIC - _EXTRA_GENERIC - _STOP3
    out |= {w.lower() for w in re.findall(r"\b[A-Za-z]{2,3}\b", t)
            if sum(c.isupper() for c in w) >= 2 and w.upper() not in _ABBR_STOP}
    for m in _UNIT_RE.finditer(t):
        u = m.group(2).lower()
        if u in _BARE_NOT_UNIT and not m.group(1):
            continue
        b = to_base(1, u)
        if b and b[0] in _FAMILY:
            out.add("#" + b[0])
    return out


def req_words(r: Requirement) -> tuple[set[str], set[str]]:
    """(words of the requirement's name, other words of its value, unit and spec sentence)."""
    name = _words(r.parameter)
    other = _words(f"{r.value_text or ''} {r.citation.quote}")
    b = to_base(1, r.unit) if (r.unit or "").strip() else None
    if b and b[0] in _FAMILY:
        other.add("#" + b[0])
    return name, other - name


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


def names_item(r: Requirement, words: set[str]) -> bool:
    """The page names the requirement's item: 2 of its name words (1 for a one-word name). Unit tokens don't count."""
    name = {w for w in req_words(r)[0] if not w.startswith("#")}
    return bool(name) and len(name & words) >= min(NAMED_MIN, len(name))


def candidates(scores: dict[int, int], kinds: dict[int, str], top: int = TOP_PAGES) -> list[int]:
    """Top pages by score (score > 0), plus up to ORDER_PAGES ORDER pages (highest score first)."""
    ranked = sorted(scores, key=lambda n: (-scores[n], n))
    best = [n for n in ranked if scores[n] > 0][:top]
    orders = [n for n in ranked if kinds.get(n) == "ORDER" and n not in best][:ORDER_PAGES]
    return best + orders


def page_list(pages: list[Page], kinds: dict[int, str]) -> str:
    return "\n".join(f"{p.page} ({kinds.get(p.page, 'OTHER')}): {' '.join((p.text or '').split())[:PICK_HEAD]}"
                     for p in pages)


def pick_pages(llm, r: Requirement, plist: str, valid: set[int], header: str, spec: str) -> list[int]:
    """Up to PICK_PAGES pages the model expects to state the item, from the page list (only real page numbers)."""
    _bump("pick_calls")
    ans = llm.extract(f"{PICK_INSTRUCTIONS}\n{header}\n\nREQUIREMENT: {S._req_line(r)}\nSPEC SENTENCE: \"{spec}\"\n\n"
                      f"PAGES:\n{plist}", _PagePick)
    return [n for n in dict.fromkeys(ans.pages) if n in valid][:PICK_PAGES]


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


# --- 4. judge ----------------------------------------------------------------------------------------------------------
def judge_prompt(r: Requirement, shown: list[Page], kinds: dict[int, str], header: str, spec: Optional[str] = None,
                 total: Optional[int] = None) -> str:
    name, other = req_words(r)
    spec = spec if spec is not None else " ".join((r.citation.quote or "").split())[:SPEC_CHARS]
    blocks = "\n\n".join(f"--- PAGE {p.page} ({kinds.get(p.page, 'OTHER')}) ---\n{trim(p.text, name | other)}"
                         for p in shown)
    cover = "" if total is None else ("\nPAGES SHOWN: all pages of the submittal." if len(shown) >= total else
                                      f"\nPAGES SHOWN: {len(shown)} of the submittal's {total} pages (found by search).")
    return (f"{JUDGE_INSTRUCTIONS}\n{header}{cover}\n\nREQUIREMENT: {S._req_line(r)}\n"
            f"SPEC SENTENCE (spec page {r.citation.page}): \"{spec}\"\n\nSUBMITTAL PAGES:\n{blocks}")


def _ask(llm, r: Requirement, nums: list[int], by_num: dict[int, Page], kinds, header, spec=None, total=None
         ) -> _PageAnswer:
    prompt = judge_prompt(r, [by_num[n] for n in nums], kinds, header, spec, total)
    n = reads()
    _bump("judge_calls", n)
    first = llm.extract(prompt, _PageAnswer)
    if n < 3:
        return first
    answers = [first] + [llm.extract(f"{prompt}\n\n(Independent read {k} of {n}.)", _PageAnswer)
                         for k in range(2, n + 1)]
    if len({a.judgement for a in answers}) == 1:
        return first
    _bump("reads_disagree")
    cited = next((a for a in answers if a.quote and a.page is not None), first)
    return _PageAnswer(reason=f"(f) {n} independent reads disagree ({', '.join(a.judgement for a in answers)}): "
                              f"{cited.reason}", judgement="unclear", page=cited.page, quote=cited.quote)


def judge_one(llm, r: Requirement, pages: list[Page], page_words, kinds, header, plist: Optional[str] = None,
              spec: Optional[str] = None) -> tuple[_PageAnswer, list[int]]:
    """The judge's answer for one requirement and the pages it was shown (first look, plus the missing re-look)."""
    by_num = {p.page: p for p in pages}
    total = len(pages)
    if total <= SHOW_ALL:
        _bump("all_pages")
        nums = [p.page for p in pages]
        return _ask(llm, r, nums, by_num, kinds, header, spec, total), nums
    scores = score_pages(r, pages, page_words)
    picked = False
    if sum(names_item(r, page_words[p.page]) for p in pages) < NAMED_MIN and plist is not None:
        picks = pick_pages(llm, r, plist, set(by_num), header, spec or r.citation.quote)
        picked = True
        nums = list(dict.fromkeys(candidates(scores, kinds, PICK_TOP)[:PICK_TOP] + picks +
                                  [n for n in candidates(scores, kinds, 0)]))
    else:
        nums = candidates(scores, kinds)
    if not nums:
        _bump("no_page")
        return _PageAnswer(reason="No submittal page shares the requirement's words.", judgement="missing"), []
    ans = _ask(llm, r, nums, by_num, kinds, header, spec, total)
    if ans.judgement != "missing":
        return ans, nums
    # missing on part of the submittal: the model's page pick (if not yet asked) and the pages that hold 2+ of the
    # requirement's key words are judged once more; the second answer stands
    again = [n for n in pick_pages(llm, r, plist, set(by_num) - set(nums), header, spec or r.citation.quote)
             ] if (not picked and plist is not None) else []
    name, other = req_words(r)
    again += [n for n in sorted(scores, key=lambda n: (-scores[n], n))
              if n not in nums and n not in again and len((name | other) & page_words[n]) >= 2]
    again = again[:RETRY_PAGES]
    if not again:
        return ans, nums
    _bump("missing_safety")
    ans2 = _ask(llm, r, again, by_num, kinds, header, spec, total)
    if ans2.judgement == "missing":
        _bump("safety_still_missing")   # the second look found nothing either: missing stands
    return ans2, nums + again


# --- 5. evidence check -------------------------------------------------------------------------------------------------
_NUM_UNIT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*-?\s*(°\s*[CFcf]\b|%|[A-Za-z][A-Za-z()/]*)")
_NUM_WORDS = {"one": 1, "single": 1, "two": 2, "dual": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
              "eight": 8, "nine": 9, "ten": 10, "twelve": 12}
_VALUE_GENERIC = {"class", "type", "grade", "level", "rated", "rating", "with", "required", "present", "provided",
                  "yes", "the", "and", "for", "per", "nema", "standard"}


_ABBR_COMMON = {"the", "and", "for", "with", "from", "this", "that", "are", "pre", "con", "com", "pro", "per"}


def _tokens(text: str) -> set[str]:
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", (text or "").lower())}


def _shares(want: set[str], have: set[str]) -> bool:
    """A word in common, a printed abbreviation of a wanted word ('exh' for 'exhaust', 3+ letters), or the same word
    spelled differently ('aluminium' / 'aluminum': 5+ letters in common at the start)."""
    have = have - _STOP3 - _ABBR_COMMON
    if want & have:
        return True
    for w in want:
        for h in have:
            if not (h.isalpha() and w.isalpha()):
                continue
            if len(h) >= 3 and len(w) > len(h) and w.startswith(h):
                return True
            if min(len(w), len(h)) >= 6 and w[:5] == h[:5]:
                return True
    return False


def _quote_context(quote: str, page: Optional[Page]) -> str:
    """The quote, its line on the page the judge read and the line above it (a table row's label or heading)."""
    if page is None:
        return quote
    lines = (page.text or "").split("\n")
    qw = _tokens(quote)
    if not lines or not qw:
        return quote
    best = max(range(len(lines)), key=lambda i: (len(qw & _tokens(lines[i])), -i))
    return " ".join([quote] + lines[max(0, best - 1): best + 1])


def evidence_gap(r: Requirement, ans: _PageAnswer, page: Optional[Page]) -> Optional[str]:
    """Why a 'complies' quote does not state the value (None when it does).
    Numeric requirement: the quote prints a number, and that number is the required or the stated one, or it carries
    a unit of the same kind, or the quote (with its row label) names the item.
    Feature: the quote (with its row label) names the item, or prints the required value ('UL2200', 'FR3')."""
    from speccheck.units import numbers_in
    quote = ans.quote or ""
    ctx = _quote_context(quote, page)
    have = _words(ctx) | _tokens(ctx)
    name = {w for w in req_words(r)[0] if not w.startswith("#")} |         {w for g in S._SAME_KIND if g & _tokens(r.parameter) for w in g}
    named = not name or _shares(name, have)
    if r.value is not None:
        nums = numbers_in(quote) + [_NUM_WORDS[w] for w in re.findall(r"[a-z]+", quote.lower()) if w in _NUM_WORDS]
        if not nums:
            return "the quote prints no number"
        known = {x for x in (r.value, r.value_max, ans.product_value, ans.product_value_max) if x is not None}
        if named or any(abs(n - k) < 1e-6 for n in nums for k in known):
            return None
        rd = to_base(1, r.unit) if (r.unit or "").strip() else None
        if rd is None or rd[0] == "count":
            return None
        for m in _NUM_UNIT.finditer(quote):
            b = to_base(1, m.group(2).replace(" ", "").rstrip(".)/"))
            if b and b[0] == rd[0]:
                return None
        return f"the quote prints no value in {r.unit} and does not name the {r.parameter}"
    value = _tokens(r.value_text) - _VALUE_GENERIC
    packed = re.sub(r"[^a-z0-9]", "", ctx.lower())   # 'UL 2200' printed as 'UL2200'
    whole = [re.sub(r"[^a-z0-9]", "", v.lower()) for v in (r.value_text or "").split("|")]
    if named or (value and _shares(value, have)) or any(len(v) >= 4 and v in packed for v in whole):
        return None
    return f"the quote names neither the {r.parameter} nor the required {(r.value_text or '')[:40]}"


def check_evidence(r: Requirement, ans: _PageAnswer, view: dict[int, Page]) -> _PageAnswer:
    """A 'complies' whose quote does not state the value becomes 'unclear' (its numbers are not used by code)."""
    if ans.judgement != "complies":
        return ans
    gap = evidence_gap(r, ans, view.get(ans.page) if ans.page is not None else None)
    if gap is None:
        return ans
    _bump("evidence_to_unclear")
    return ans.model_copy(update={"judgement": "unclear", "reason": f"(a) quote does not state the value: {gap}. "
                                                                    f"Judge: {ans.reason}",
                                  "product_value": None, "product_value_max": None, "product_unit": None})


# --- 6. hand-over ------------------------------------------------------------------------------------------------------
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


def judge(llm, spec, sub, sub_pages: list[Page], doc_id: str, kind: Optional[str], first_index: int,
          spec_pages: Optional[list[Page]] = None, model: Optional[str] = None):
    """Matches for every requirement the loop checks, and the facts they point to (fact ids start at first_index)."""
    view = judge_view(sub_pages)
    kinds = page_kinds(llm, sub_pages, doc_id)   # kinds from the page starts as printed
    page_words = {p.page: _words(p.text) | _words(p.text.replace("-", "")) for p in view}
    header = (f"Submitted product: manufacturer={sub.manufacturer or 'not stated'}, "
              f"model={model or sub.model_number or 'not stated'}, equipment={sub.equipment_type}")
    plist = page_list(view, kinds)
    sview = spec_view(spec_pages)
    by_num = {p.page: p for p in view}
    todo = [r for r in spec.requirements if not S._is_model_list(r) and not S._other_equipment(r, kind)]
    parallel = int(os.getenv("S1_JUDGE_PARALLEL", str(S.PARALLEL)))

    def one(r):
        ans, shown = judge_one(llm, r, view, page_words, kinds, header, plist, spec_text(r, sview))
        return check_evidence(r, ans, by_num), shown
    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        answers = list(pool.map(one, todo))
    facts, matches = [], {}
    for r, (ans, shown) in zip(todo, answers):
        fact, m = hand_over(r, ans, doc_id, sub_pages, shown, first_index + len(facts))
        if fact is not None:
            facts.append(fact)
        matches[r.req_id] = m
    _bump("pairs")
    return matches, facts
