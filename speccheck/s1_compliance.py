"""
S1 — Spec & Submittal Compliance.

Day 2 part (this file so far): EXTRACTION
  extract_spec(path)      -> SpecExtraction       (every checkable requirement, cited)
  extract_submittal(path) -> SubmittalExtraction  (every product fact, cited)

Day 3 adds MATCHING + VERDICTS + EVIDENCE GATE (check_submittal).

Person A owns this file.
"""
from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

from speccheck.llm import LLM
from speccheck.pdf_reader import (Page, chunk_pages, garbled_tokens, is_scanned, page_list, pages_to_prompt,
                                  read_pdf, scope_to_model, unread_pages)
from speccheck.s1_evidence import TIER_RX, regulation_ids, tier_level
from speccheck.schemas import SpecExtraction, SubmittalExtraction

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

SPEC_INSTRUCTIONS = """You are reading part of a construction specification for electrical equipment.

Extract every CHECKABLE PRODUCT REQUIREMENT: a property of the equipment that a supplier's
product data sheet could confirm or contradict. Include, for example:
- ratings: power (kW/kVA), voltage, current (A), frequency (Hz), phases/wires, short-circuit/interrupting rating (kA)
- performance: efficiency (%), voltage regulation (%), voltage dip (%), temperature rise, sound level (dBA), runtime,
  load capability (e.g. % non-linear load, step load), speed/frequency regulation
- construction: insulation class, enclosure type (NEMA/IP), materials, cooling, mounting, number of poles, engine cycle
- compliance: standards and listings (UL, NEMA, IEEE, ANSI, IEC, IS, NFPA articles), emissions standards
- included components the product must have (e.g. day tank with leak detection, battery charger, circuit breaker type)
- fuel type, rating category (standby / prime)

Also extract, each as its own requirement:
- the rating basis: prime / standby / continuous (operator "==", value_text e.g. "prime"), separate from the size.
- the quantity of units if stated (e.g. "1 x 2250 kVA DG set": parameter "number of DG sets", value 1).
- capacity required at site conditions / after derating (operator "present", value_text = what must be met).
- limits given in a table by size (e.g. sound level per kVA): one requirement per row, with the size in the
  parameter (e.g. "sound level for 750 kVA"), unit as printed.
- "±X" or "+/- X" limits (regulation, variation, tolerance): operator "<=", value X (the allowed deviation).
- EVERY accessory or feature the equipment "shall be provided / furnished / equipped with" or "shall have"
  (e.g. drain valve, liquid level gauge, pressure relief device, loop feed bushings, tamper-resistant
  construction, removable sill, nameplate material, lifting lugs): one requirement each, operator "present".
  Short one-line requirements count. Read to the last line of every page; do not skip them.

Do NOT extract items that only appear in a list of referenced standards (e.g. under "REFERENCES" or
"Reference Standards", where a standard is only named). Extract a standard where the text says the
product shall comply with it, be listed to it, or be built to it. A list introduced by words like "shall
conform to the following standards" counts: one requirement per standard in that list.
Ambient/site conditions (temperature range, elevation) are one "range" requirement, not two "==" items.

Do NOT extract: contractor duties, installation work, scheduling, submittal paperwork, site visits,
field testing procedures, warranty administration, or permits handled by the contractor.

How to fill each requirement:
- parameter: short plain words, lower case (e.g. "rated voltage", "insulation class", "enclosure type").
- operator: ">=" for at least/minimum, "<=" for at most/maximum/not exceeding, "==" for an exact value,
  "range" for between two values (value and value_max), "one_of" when several options are allowed
  (put them in value_text separated by "|"), "present" when something must be provided/complied with.
- value/unit: numbers in value, unit exactly as written (e.g. "kW", "V", "Hz", "%", "degrees C").
  For multi-part values like "208/120V" or "480Y/277 V", put the text in value_text and the unit in unit.
- mandatory: false only if the text says preferred/optional/where applicable.
- One requirement per checkable fact. Split "60kW, 208/120V, 3-phase, 4-wire, 60Hz" into separate items.
- Lists of acceptable manufacturers/models: one requirement, operator "one_of", models in value_text separated by "|".
- Ignore anything marked [BLANK] (an unfilled template value).
- citation.page MUST be the number in the "--- PAGE n ---" marker the text appears under.
- citation.quote MUST be copied word for word from that page (one line or less, under 30 words).
"""

SUBMITTAL_INSTRUCTIONS = """You are reading part of a manufacturer's product data sheet (a submittal).

Extract every PRODUCT FACT stated: ratings (kW/kVA, V, A, Hz, phases, kA), performance
(efficiency, regulation, voltage dip, temperature rise, sound level), construction (insulation class,
enclosure, cooling, materials), standards/listings/certifications, fuel, included components and options.

Always extract the power ratings from ratings tables: one fact per rating, with the rating type and
frequency in the parameter (e.g. "standby rating 60 Hz", "prime rating 60 Hz"), in kW and kVA as printed.
Skip headings with no content. But EVERY bullet in a feature list ("Standard Features", "Product Features",
"Bonus Features", "Fittings", "Accessories") IS a fact: parameter = the feature (e.g. "loop feed arrangement",
"drain valve", "sill", "tamper resistance"), value_text = the bullet text as printed. Do not skip short bullets.
If a feature or listing is described as optional, "available", "option" or "consult factory", put "optional"
at the start of the parameter (e.g. "optional UL 2200 listing"), so it is not mistaken for standard equipment.
In a table with a "Default"/"Standard" column and an "Available"/"Optional" column: one fact for the default
(e.g. parameter "nameplate", value_text "laser etched aluminum") and one "optional ..." fact for what is
available (e.g. parameter "optional nameplate", value_text "stainless steel ...").

How to fill each fact:
- parameter: short plain words, lower case, the same style a spec would use (e.g. "rated voltage").
- value/unit as printed; multi-part values like "480/277" go in value_text with the unit in unit.
- If the sheet lists several selectable options (e.g. several voltages), use value_text with "|" between options.
- manufacturer and model_number: ONLY if printed in the document. Never guess.
- citation.page MUST be the number in the "--- PAGE n ---" marker the text appears under.
- citation.quote MUST be copied word for word from that page (one line or less, under 30 words).
  For a table value, quote the row as printed (row label and the value).
"""


# ---------------------------------------------------------------------------
# Extraction
# ---------------------------------------------------------------------------

def _page_judge_on() -> bool:
    """S1_JUDGE=pages. Two evidence rules that only repeat what the page judge's verdict definitions and evidence check
    already decide are off in that mode (measured on dev answers: they turned more right verdicts wrong than the
    reverse): ai_complies_guard and order_page (s1_evidence)."""
    return os.getenv("S1_JUDGE", "").strip().lower() == "pages"


def _load(path: str | Path, model: str | None = None, submittal: bool = False) -> list[Page]:
    """The pages to read. Refused only when no page has text (nothing could be read, vision included).
    With a model: in a document that holds several products, only that model's pages (scope_to_model).
    A submittal page whose text layer is unreadable is read by vision (its lines prove compliance)."""
    pages = read_pdf(path, garbled_to_vision=submittal)
    if is_scanned(pages):
        raise ValueError(f"{Path(path).name}: no page has text and no picture page could be read "
                         f"(a scan without vision); nothing to check.")
    return scope_to_model(pages, model)[0] if model else pages


PARALLEL = int(os.getenv("LLM_PARALLEL", "4"))  # chunks sent to the model at the same time


def _norm_text(t) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


_RATING_WORDS = {"rating", "rated", "power", "output", "capacity", "kw", "kva"}
_FILLER = {"type", "the", "a", "an", "and", "or", "of", "for", "with", "to", "in", "on", "shall", "be"}


def _content_words(t) -> set[str]:
    return {w for w in _norm_text(t).split() if w not in _FILLER and len(w) > 1}


def _same_item(a, b) -> bool:
    """True if two extracted items state the same requirement/fact in different words.
    Conservative: different values are never merged; similar values merge only when
    the parameters are near-identical, both name the same standards, or both are the
    main power rating ('generator rating' 60 kW = 'rated power' 60 kW)."""
    pa, pb = _norm_text(a.parameter), _norm_text(b.parameter)
    param_sim = SequenceMatcher(None, pa, pb).ratio()
    op_a, op_b = getattr(a, "operator", None), getattr(b, "operator", None)
    ids_a = _standard_ids(f"{a.parameter} {a.value_text or ''}")
    if ids_a and ids_a == _standard_ids(f"{b.parameter} {b.value_text or ''}") \
            and a.value is None and b.value is None:
        return True  # e.g. 'listing: UL 2200' (present) = 'standard compliance: UL 2200' (one_of)
    if op_a != op_b:
        return False
    if a.value is not None or b.value is not None:
        same_val = (a.value == b.value and a.value_max == b.value_max
                    and _norm_text(a.unit) == _norm_text(b.unit))
        if same_val and set(pa.split()) & _RATING_WORDS and set(pb.split()) & _RATING_WORDS:
            return True
        return same_val and param_sim >= 0.85
    ta, tb = _norm_text(a.value_text), _norm_text(b.value_text)
    if not ta or not tb:
        return param_sim >= 0.95 and ta == tb
    contained = ta in tb or tb in ta
    if ta == tb and (param_sim >= 0.85 or op_a == "present"):
        return True
    if op_a == "present" and param_sim >= 0.95 and len(_content_words(ta) & _content_words(tb)) >= 2:
        return True  # 'day tank leak detection': 'leak detection alarm ...' = 'day tank leak alarm'

    if op_a == "present" and (contained or SequenceMatcher(None, ta, tb).ratio() >= 0.85):
        return True  # e.g. "EPA 40 CFR Part 60 Subpart IIII" vs "USEPA NSPS 40 CFR Part 60 Subpart IIII"
    return contained and param_sim >= 0.85  # e.g. fuel type "diesel" vs "No. 2 Diesel"


def _merge(items: list) -> list:
    """De-duplicate across chunks. Keeps the first occurrence, but takes the more
    specific wording (longer value_text) if a later duplicate is more precise."""
    kept: list = []
    for it in items:
        for i, k in enumerate(kept):
            if _same_item(it, k):
                if len(_norm_text(it.value_text)) > len(_norm_text(k.value_text)):
                    kept[i] = it
                break
        else:
            kept.append(it)
    return kept


def _run_chunks(llm: LLM, instructions: str, doc_id: str, chunks: list[list[Page]], schema):
    prompts = [
        f"{instructions}\nDocument: {doc_id} (use doc_id='{doc_id}' in every citation)\n\n{pages_to_prompt(c)}"
        for c in chunks
    ]
    with ThreadPoolExecutor(max_workers=max(1, PARALLEL)) as pool:
        return list(pool.map(lambda p: llm.extract(p, schema), prompts))  # results keep page order


SPEC_CHUNK_CHARS = 6000  # smaller parts -> the AI misses fewer short "shall be provided" lines

# Long tenders hold several CSI sections ("SECTION 26 32 13 / ENGINE GENERATORS", "SECTION 26 23 00 / LOW VOLTAGE
# SWITCHGEAR" ...). S1 reads only the section(s) for the submitted equipment.
_SECTION_HEAD = re.compile(r"^\s*SECTION\s+(\d{2}\s\d{2}\s\d{2}(?:\.\d+)?)\s*\n\s*([A-Z][A-Z ,&/\-–]{3,80})", re.M)
_EQUIPMENT_WORDS = {"generator": r"generators?|gen-?sets?",
                    "transformer": r"transformers?",
                    "switchgear": r"switchgear|switchboards?|panelboards?"}


def equipment_of(pages: list[Page]) -> Optional[str]:
    """The equipment a data sheet is about: the kind named clearly more often than any other."""
    text = " ".join(p.text for p in pages).lower()
    n = {k: len(re.findall(rf"\b(?:{w})\b", text)) for k, w in _EQUIPMENT_WORDS.items()}
    best = max(n, key=n.get)
    others = max(v for k, v in n.items() if k != best)
    return best if n[best] >= 3 and n[best] >= 2 * others else None


def scope_pages(pages: list[Page], equipment: Optional[str]) -> tuple[list[Page], Optional[str]]:
    """Only the CSI section(s) whose title names the equipment, when the spec holds several sections.
    Specs without section headings, with one section, or with no matching title are read in full."""
    if not equipment:
        return pages, None
    heads = [(i, m.group(1), m.group(2).strip()) for i, pg in enumerate(pages) for m in _SECTION_HEAD.finditer(pg.text)]
    if len(heads) < 2:
        return pages, None
    word = re.compile(rf"\b(?:{_EQUIPMENT_WORDS[equipment]})\b", re.I)
    keep, names = set(), []
    for k, (i, num, title) in enumerate(heads):
        if word.search(title):
            end = heads[k + 1][0] if k + 1 < len(heads) else len(pages)
            keep.update(range(i, max(end, i + 1)))
            names.append(f"{num} {title}")
    if not keep:
        return pages, None
    return [pg for i, pg in enumerate(pages) if i in keep], "; ".join(names)


def extract_spec(path: str | Path, llm: LLM | None = None, equipment: Optional[str] = None) -> SpecExtraction:
    """Read a spec PDF and return one de-duplicated, numbered list of requirements.
    equipment ('generator', 'transformer', 'switchgear'): on long tenders with several CSI sections,
    read only the section(s) for that equipment."""
    llm = llm or LLM()
    pages, scoped = scope_pages(_load(path), equipment)
    if scoped:
        print(f"  [S1] {Path(path).name}: reading only section {scoped} ({len(pages)} pages)")
    doc_id = Path(path).name
    parts = _run_chunks(llm, SPEC_INSTRUCTIONS, doc_id, chunk_pages(pages, max_chars=SPEC_CHUNK_CHARS), SpecExtraction)

    hint = equipment
    equipment, style, items = "other", "other", []
    for part in parts:
        if equipment == "other" and part.equipment_type != "other":
            equipment = part.equipment_type
        if style == "other" and part.spec_style != "other":
            style = part.spec_style
        for r in part.requirements:
            r.citation.doc_id = doc_id
            items.append(r)

    merged = [r for r in _merge(items) if not _is_contractor_item(r)]
    first_read = list(merged)
    missed = uncovered_sentences(pages, merged) if RECALL else []
    if missed:   # recall pass: 'shall' sentences no requirement cites get one more, smaller look
        print(f"  [S1] {doc_id}: {len(missed)} 'shall' sentence(s) not captured on the first read: second look")
        extra = []
        for part in _run_chunks(llm, SPEC_INSTRUCTIONS + RECALL_NOTE, doc_id, recall_windows(missed), SpecExtraction):
            for r in part.requirements:
                r.citation.doc_id = doc_id
                extra.append(r)
        merged = [r for r in _merge(merged + extra) if not _is_contractor_item(r)]
        if RECALL_LOG:
            Path(RECALL_LOG).mkdir(parents=True, exist_ok=True)
            with open(Path(RECALL_LOG) / f"{Path(doc_id).stem}__{hint or 'any'}.txt", "w", encoding="utf-8") as fh:
                fh.write(f"{len(missed)} sentences sent\n" + "\n".join(f"p.{a}: {b}" for a, b in missed))
                fh.write(f"\n\n{len(extra)} requirements found\n" + "\n".join(
                    f"p.{r.citation.page} {r.parameter!r} {r.operator} {r.value} {r.unit} {r.value_text!r} | "
                    f"{r.citation.quote[:120]}" for r in extra))
    rc = recall_counts(pages, first_read, merged) if RECALL else None
    if rc:
        print(f"  [S1] {doc_id}: recall: {rc['sentences']} requirement sentences; captured {rc['first_read']} on the "
              f"first read, {rc['after_second_look']} after the second look")
        if RECALL_LOG:
            Path(RECALL_LOG).mkdir(parents=True, exist_ok=True)
            with open(Path(RECALL_LOG) / "recall_counts.tsv", "a", encoding="utf-8") as fh:
                fh.write(f"{doc_id}\t{hint or 'any'}\t{rc['sentences']}\t{rc['first_read']}\t"
                         f"{rc['after_second_look']}\n")
    merged += _core_ratings(pages, merged, doc_id, hint)
    for i, r in enumerate(merged, 1):
        r.req_id = f"R{i}"
    return SpecExtraction(equipment_type=equipment, spec_style=style, requirements=merged)


# ---------------------------------------------------------------------------
# Recall pass: the AI reading a long chunk sometimes drops a short "shall" sentence (a list of acceptable
# manufacturers in one line; "...permanent magnet generator (PMG) excitation").
# Code finds the requirement sentences no extracted requirement cites, and the AI reads only those, once more.
# ---------------------------------------------------------------------------
RECALL = os.getenv("S1_RECALL", "1") == "1"
RECALL_MAX_SENTENCES = int(os.getenv("S1_RECALL_MAX", "160"))
RECALL_LOG = os.getenv("S1_RECALL_LOG", "")   # a folder: write what the second look read and found (debugging)
RECALL_NOTE = """
SECOND LOOK: the text below is only the requirement sentences that the first reading did not capture, each under
its real page number. Extract the checkable requirements they state, with the same rules. Quote the sentence words
exactly. Also extract: acceptable makers or models; warranty terms (a warranty 'specified in Section XX XX XX' is kept
with the section number in value_text); test durations a submittal can state (e.g. 'load bank test of at least 4
hours'); items to provide ('Provide a second circuit breaker'). A sentence only about submittals, drawings, training
or the contractor's own work gives no requirement. Keep every requirement about a standard, a listing or certification
(e.g. 'listed to UL 1008', 'certified to ISO 9001') and every required feature ('mechanically held contacts',
'voltage sensing on all phases'), even when the sentence is short."""
RECALL_WINDOW_CHARS = int(os.getenv("S1_RECALL_WINDOW", "2500"))   # one second-look prompt: a few pages of sentences
_REQ_VERB = re.compile(r"\b(?:shall|must|is required|are required|to be provided)\b"
                       r"|^\s*(?:[A-Z0-9]{1,2}[.)]\s*)?(?:provide|furnish|include|equip|perform|conduct)\b",
                       re.I)   # 'Provide a second ...', 'Perform a field load bank test of at least 4 hours'
# deliverables a submittal can state (a warranty term, a test report, a start-up service, a load bank test). A sentence
# about one of them is kept by the duty filters when it carries a number ('4-hour load bank test', 'at 0.8 power factor')
_DELIVERABLE = re.compile(r"warrant|test\s+report|load\s*-?\s*bank|start-?up\s+(?:service|by|test)|factory\s+test|"
                          r"acceptance\s+test", re.I)   # start-up as a SERVICE, not 'start-up initiation' logic



def _sentences(text: str) -> list[str]:
    flat = re.sub(r"\s*\n\s*", " ", text or "")
    return [x.strip() for x in re.split(r"(?<=[.;])\s+(?=[A-Z0-9(])|\s+(?=[A-Z]\.\s)|\s+(?=\d{1,2}\.\s+[A-Z])", flat)
            if x.strip()]


def _covered(sentence: str, quotes: list[str]) -> bool:
    """True when the requirement quotes taken from this sentence cover most of its words. A long sentence with
    several requirements ('...PMG excitation support system ... to support 300% of rated current for 10 seconds')
    is NOT covered by one quote about its last part."""
    ns = _norm_text(sentence)
    sw = _content_words(sentence)
    if not sw:
        return True
    seen: set[str] = set()
    for q in quotes:
        nq, qw = _norm_text(q), _content_words(q)
        if len(nq) >= 15 and ns in nq:
            return True                      # one quote holds the whole sentence
        if (len(nq) >= 15 and nq in ns) or len(sw & qw) >= 3:
            seen |= sw & qw
    return len(seen) >= 0.7 * len(sw)


_DUTY = re.compile(r"\b(?:contractor|submit|submittals?|shop drawings?|install(?:ed|ation)?\b|coordinate|deliver|"
                   r"store|storage|handle|training|instruct|o\s*&\s*m|manuals?|field test|start-?up|commission|"
                   r"clean|protect|payment|bid|owner shall|engineer shall|architect)", re.I)
_PRODUCTISH = re.compile(r"\d|\b(?:rated|rating|manufactur|model|class|type|listed|standard|material|steel|"
                         r"aluminum|copper|enclosure|alternator|engine|breaker|voltage|insulation|excitation|"
                         r"capacity|minimum|maximum|not less|not exceed)\b", re.I)


def uncovered_sentences(pages, reqs) -> list[tuple[int, str]]:
    """(page, sentence) for requirement sentences ('shall', 'must', 'is required') that no requirement quotes.
    Contractor duties (submit, install, train, deliver...) are left out; sentences that name a product property
    (a number, a maker, a class, a material) come first, then the rest, up to RECALL_MAX_SENTENCES."""
    by_page: dict[int, list[str]] = {}
    for r in reqs:
        by_page.setdefault(r.citation.page, []).append(r.citation.quote)
    out = []
    for pg in pages:
        near = by_page.get(pg.page, []) + by_page.get(pg.page - 1, []) + by_page.get(pg.page + 1, [])
        for sent in _sentences(pg.text):
            duty = _DUTY.search(sent) and not (_DELIVERABLE.search(sent) and re.search(r"\d", sent))
            if 25 <= len(sent) <= 400 and _REQ_VERB.search(sent) and not duty and not _covered(sent, near):
                out.append((pg.page, sent))
    first = [x for x in out if _PRODUCTISH.search(x[1])]
    rest = [x for x in out if not _PRODUCTISH.search(x[1])]
    keep = set((first + rest)[:RECALL_MAX_SENTENCES])
    return [x for x in out if x in keep]          # page order, for the prompt


def recall_windows(missed: list[tuple[int, str]], max_chars: int | None = None) -> list[list[Page]]:
    """S1-C: the sentences the first read missed, in small windows (a few pages, about RECALL_WINDOW_CHARS each), so
    one second-look prompt holds few sentences and the AI drops fewer. A page's sentences stay in page order; a page
    longer than one window is split."""
    max_chars = max_chars or RECALL_WINDOW_CHARS
    windows, cur, size = [], [], 0
    for page, sent in missed:
        if cur and size + len(sent) > max_chars:
            windows.append(cur)
            cur, size = [], 0
        cur.append((page, sent))
        size += len(sent) + 1
    if cur:
        windows.append(cur)
    return [_sentence_pages(w) for w in windows]


def recall_counts(pages, first_read, final) -> dict:
    """Per document: requirement sentences ('shall', 'must', 'provide', no contractor duty) and how many a requirement
    quotes after the first read and after the second look (no cap, unlike the sentences sent to the second look)."""
    def uncovered(reqs):
        by_page: dict[int, list[str]] = {}
        for r in reqs:
            by_page.setdefault(r.citation.page, []).append(r.citation.quote)
        n_all, n_open = 0, 0
        for pg in pages:
            near = by_page.get(pg.page, []) + by_page.get(pg.page - 1, []) + by_page.get(pg.page + 1, [])
            for sent in _sentences(pg.text):
                duty = _DUTY.search(sent) and not (_DELIVERABLE.search(sent) and re.search(r"\d", sent))
                if 25 <= len(sent) <= 400 and _REQ_VERB.search(sent) and not duty:
                    n_all += 1
                    n_open += not _covered(sent, near)
        return n_all, n_open
    total, open1 = uncovered(first_read)
    _, open2 = uncovered(final)
    return {"sentences": total, "first_read": total - open1, "after_second_look": total - open2}


def _sentence_pages(missed: list[tuple[int, str]]) -> list[Page]:
    pages: dict[int, list[str]] = {}
    for page, sent in missed:
        pages.setdefault(page, []).append(sent)
    return [Page(doc_id="", page=n, text="\n".join(v), raw_text="\n".join(v)) for n, v in sorted(pages.items())]


_CORE = [  # (parameter, dimension, labelled pattern) - the ratings every buyer checks first
    ("rated frequency", "frequency_hz",
     re.compile(r"\b(?:rated\s+)?frequency\b\s*(?:of\s*)?[:\-–]?\s*(\d{2})\s*(hz|c/s|cycles)\b"
                r"|\b(50|60)\s*(hz|c/s|cycles)\b", re.I)),
    ("rated voltage", "voltage_v",
     re.compile(r"\brated\s+voltage\b\s*[:\-–]?\s*(\d[\d,]*(?:\.\d+)?)\s*(kv|v|volts?)\b", re.I)),
    ("rated capacity", "apparent_kva",
     re.compile(r"\brated\s+(?:capacity|mva|kva|output)\b[^\n\d]{0,25}(\d[\d,]*(?:\.\d+)?)\s*(mva|kva)\b", re.I)),
]


_CORE_FOR = {"rated frequency": None,                          # every kind of equipment
             "rated voltage": {"generator", "switchgear"},       # a transformer has two windings: the AI reads it
             "rated capacity": {"generator", "transformer"}}     # switchgear is rated in amps, not kVA


def _core_ratings(pages, reqs, doc_id, equipment: Optional[str] = None) -> list[Requirement]:
    """Safety net (code): the AI reading the spec sometimes drops a core rating ('Rated frequency : 50 Hz',
    'Rated MVA (ONAN rating) 2.5 MVA'). If NO extracted requirement has that kind of unit, code adds it from the
    printed line, but only when the scoped spec prints exactly ONE value for it (several values = a table of
    sizes or two windings, which the AI must read). The quote is the printed line, so the Evidence Gate checks it."""
    have = {(to_base(1, r.unit) or ("",))[0] for r in reqs if r.unit}
    have_on = {((to_base(1, r.unit) or ("",))[0], r.citation.page) for r in reqs if r.unit}
    out = []
    for name, dim, rx in _CORE:
        kinds = _CORE_FOR[name]
        if kinds is not None and equipment not in kinds:
            continue
        if dim in have:
            if name == "rated capacity" or (name == "rated voltage" and equipment != "generator"):
                continue   # a switchboard's breaker section or a transformer winding: the AI must read it
            # the AI found this kind of rating somewhere, but a printed 'Rated frequency : 50 Hz' line on a page
            # where it took none is still added (it may take '50 Hz' from one page and drop the rating line of another)
            lab = [(pg.page, ln.strip()) for pg in pages for ln in pg.text.split("\n")
                   if re.match(r"\s*rated\s", ln, re.I) and rx.search(ln) and (dim, pg.page) not in have_on]
            vals = {next(x for x in rx.search(l).groups() if x) for _, l in lab}
            if len(vals) == 1 and len({l for _, l in lab}) == 1:
                page, line = lab[0]
                g = [x for x in rx.search(line).groups() if x is not None]
                unit = "V" if g[1].lower().startswith("volt") else g[1]
                out.append(Requirement(req_id="", parameter=name, operator="==", value=float(g[0].replace(",", "")),
                                       unit=unit, citation=Citation(doc_id=doc_id, page=page, quote=line[:200])))
            continue
        hits = []
        for pg in pages:
            for line in pg.text.split("\n"):
                for mt in rx.finditer(line):
                    g = [x for x in mt.groups() if x is not None]
                    v = float(g[0].replace(",", ""))
                    b = to_base(v, g[1].lower().rstrip("s") if g[1].lower().startswith("volt") else g[1])
                    if b and b[0] == dim:
                        labelled = bool(re.search(r"frequency|rated", mt.group(0), re.I))
                        hits.append((not labelled, pg.page, line.strip(), v, g[1], b[1]))
        if len({round(h[5], 3) for h in hits}) != 1:
            continue   # nothing printed, or several different values
        _, page, line, v, unit, _b = sorted(hits)[0]   # prefer a labelled line ('Rated frequency : 50 Hz')
        unit = "V" if unit.lower().startswith("volt") else unit
        out.append(Requirement(req_id="", parameter=name, operator="==", value=v, unit=unit,
                               citation=Citation(doc_id=doc_id, page=page, quote=line[:200])))
    return out


_CONTRACTOR = re.compile(   # tests and load banks are NOT here: real submittals state them ('Loadbank Testing Hours - 2')
    r"\b(spare parts?|training|instruct\w*|submittals?|installation|installed|start-?up|commissioning|"
    r"measuring instrument|drawings?|manuals?|delivery|shipping|warranty administration)\b")
_PRODUCT_RATING = re.compile(r"\b(voltage|kv|withstand|impulse|bil|dielectric)\b")


def _is_contractor_item(r) -> bool:
    """Contractor duties (tests, training, spare parts, submittals) are not product properties a data
    sheet can confirm. Kept out of S1. Ratings like 'impulse test voltage' are kept."""
    p = r.parameter.lower()
    if _DELIVERABLE.search(p) and "administ" not in p and \
            (r.value is not None or re.search(r"\d", f"{r.value_text or ''} {r.citation.quote}")):
        return False   # '4-hour load bank test', 'test report at 0.8 power factor': submittals state these
    return bool(_CONTRACTOR.search(p)) and not _PRODUCT_RATING.search(p)


def _model_instructions(model: str | None) -> str:
    if model:
        return (SUBMITTAL_INSTRUCTIONS +
                f"\nThe SUBMITTED MODEL is \"{model}\". This document may describe several models. "
                f"Filter ONLY the values that differ by model (ratings, weights, dimensions, fuel consumption): "
                f"keep them for {model} alone, quoting the row or sentence that names it. "
                f"Everything else in the document applies to {model} too and MUST still be extracted in full: "
                f"engine (cycle, design, governor), alternator (poles, pitch, insulation, excitation, temperature rise), "
                f"regulation, voltages, controls, cooling, fuel tanks, enclosures, options, standards and certifications. "
                f"Set model_number to \"{model}\" only if that exact text is printed in the document.\n")
    return (SUBMITTAL_INSTRUCTIONS +
            "\nIf this document lists several models with different values, put the model name at the start "
            "of the parameter (e.g. \"MODEL-A standby rating 60 hz\").\n")


_PLACEHOLDERS = {"", "unknown", "not stated", "not printed", "none", "null", "n/a", "na", "not specified", "various"}


def _real(text: str | None) -> str | None:
    """The AI sometimes fills '<UNKNOWN>' or 'not stated' instead of leaving a field empty."""
    t = (text or "").strip()
    return None if t.strip("<>[]() .").lower() in _PLACEHOLDERS else t


def extract_submittal(path: str | Path, llm: LLM | None = None, model: str | None = None) -> SubmittalExtraction:
    """Read a whole product data sheet PDF and return one de-duplicated list of product facts.
    model = the model the vendor actually submitted (data sheets often cover a whole series)."""
    llm = llm or LLM()
    pages = _load(path, model, submittal=True)
    doc_id = Path(path).name
    parts = _run_chunks(llm, _model_instructions(model), doc_id, chunk_pages(pages), SubmittalExtraction)

    manufacturer = model = None
    equipment, items = "other", []
    for part in parts:
        manufacturer = manufacturer or _real(part.manufacturer)
        model = model or _real(part.model_number)
        if equipment == "other" and part.equipment_type != "other":
            equipment = part.equipment_type
        for f in part.facts:
            f.citation.doc_id = doc_id
            items.append(f)

    return SubmittalExtraction(manufacturer=manufacturer, model_number=model,
                               equipment_type=equipment, facts=_merge(items))


# ===========================================================================
# Day 3: MATCHING + VERDICTS + EVIDENCE GATE
#
#   1. AI pairs each requirement with the product facts that answer it and reads the
#      product value from those facts (the AI is good at "which fact is about poles?").
#   2. CODE decides numeric verdicts (units.py), never the AI.
#   3. The Evidence Gate checks both citations and computes a confidence from evidence;
#      anything unsure becomes "needs_review" (human review queue).
# ===========================================================================

from typing import Literal, Optional  # noqa: E402

from pydantic import BaseModel  # noqa: E402

from speccheck.citations import verify_citation  # noqa: E402
from speccheck.schemas import Citation, ComplianceReport, Finding, GateResult, ProductFact, Requirement  # noqa: E402
from speccheck.units import (compare, connection, fractions_to_decimals, mva_to_ka, numbers_in,  # noqa: E402
                             split_unit_lists, to_base, upper_limit_covers, voltage_options, within)

CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.7"))
MATCH_BATCH = 25  # requirements per AI call


class _Match(BaseModel):
    req_id: str
    fact_ids: list[int] = []
    product_value: Optional[float] = None
    product_value_max: Optional[float] = None
    product_value_text: Optional[str] = None
    product_unit: Optional[str] = None
    reason: str  # written BEFORE the judgement, so the judgement follows from the reason
    judgement: Literal["complies", "deviates", "missing", "unclear"]


class _MatchPlan(BaseModel):
    matches: list[_Match]


MATCH_INSTRUCTIONS = """You compare a construction spec with ONE submitted product.
For EACH requirement below, find the product facts (by F-number) that answer it.

Rules:
- fact_ids: 0 to 3 facts that directly answer the requirement. Empty if the product data does not address it.
- product_value / product_value_max / product_value_text / product_unit: the product's value for this
  requirement, copied ONLY from the matched facts (never from your own knowledge). Numbers as printed.
- Rating types matter: a "standby" requirement is answered by the standby rating, not prime.
- Facts whose parameter starts with "optional" are options, not standard equipment: still match them,
  and say "only offered as an option" in the reason.
- "one_of" requirements (e.g. acceptable models): complies only if the submitted manufacturer/model is in the list.
- Use the "printed" text of each fact too: it often holds details missing from the short value
  (e.g. "3-phase" printed next to a list of voltages).
- Short-circuit ratings in MVA and in kA are the same quantity: match them (code converts).
- If facts only partly answer the requirement (e.g. "Delta primary, Wye-N secondary" for vector group
  "Dyn11"; NEMA enclosure types for an IP rating), give their ids and judgement "unclear".
  Use "missing" only when NO fact is about the requirement.
- A feature the sheet offers only as an option / "available" / not standard IS about the requirement:
  give its id and judgement "unclear" (code then sends it to review as "only offered as an option").
- reason: one short sentence a procurement manager understands. Write it FIRST.
- judgement: must agree with your reason. complies | deviates | missing (no fact addresses it, and then
  fact_ids is empty) | unclear (facts are ambiguous or partial).
Return one entry per requirement, using the exact req_id.

HOW TO JUDGE ONE REQUIREMENT AGAINST THE SUBMITTAL (follow these steps in order)
In your answer: COMPLIES = complies, DEVIATES = deviates, MISSING = missing, NEEDS_REVIEW = unclear.

Step 1 - Is the requirement's item mentioned anywhere in the submittal?
  Look in all text, tables, bill-of-material (BOM) lines, standards/compliance lists and any picture page that was read.
  Match meaning, not exact words: abbreviations, hyphens, plural/singular, unit spelling and synonyms count as the same item
  ("ATS" = "automatic transfer switch", "dead-front" = "dead front", "UL1008" = "UL 1008").
  - Not mentioned anywhere, and every page was read -> MISSING.
  - Not mentioned, but some page was not read -> NEEDS_REVIEW (say which page).

Step 2 - Is there ONE clear statement for THIS product as offered?
  Clear means: a standard feature of the submitted model, or selected in its BOM/order, or a plain statement on its own data sheet.
  A standard-feature line that lists alternatives including the required one ("55, 65 or 75 C rise", "Mineral oil or FR3")
  counts as clear -> continue to step 3.
  NOT clear (-> NEEDS_REVIEW, and name the reason) only when:
    (a) the item is listed only as optional / available / extra cost / in an "available" column,
    (b) two pages of the submittal disagree,
    (c) the item is there but the detail the requirement asks for is not stated (e.g. fuse listed, fuse type not stated),
    (d) a footnote or condition limits it ("with heavy-duty air cleaner option only"),
    (e) it is in a generic "codes may apply / may not be available" list only,
    (f) the answer needs an engineer's equivalence judgment or a calculation from two values that are not both stated.
  Do NOT choose NEEDS_REVIEW for any other reason: not for different wording, not for a family sheet that includes the
  submitted model, not because a certificate document is not attached when the listing itself is stated.

Step 3 - Does the clear statement meet the requirement?
  Yes -> COMPLIES.  No -> DEVIATES.  Compare numbers in the same unit; respect the direction (minimum vs maximum).
  A "NO <item>" line, an exception list or a "by others" line for the required item -> DEVIATES.

Examples (invented):
  Spec: "Transfer switch shall be listed to UL 1008."  Sheet: "Listed to UL1008 (UL file E12345)."  -> COMPLIES (step 1-3).
  Spec: "Contacts shall be mechanically held."  Sheet: "Mechanically held main contacts, double throw." -> COMPLIES.
  Spec: "Provide a remote annunciator."  BOM: "NO REMOTE ANNUNCIATOR." -> DEVIATES.
  Spec: "Battery charger 10 A."  Sheet: "Battery charger available: 6 A or 10 A (option)." -> NEEDS_REVIEW (reason a).
  Spec: "Unit shall be seismically certified to IBC 2018."  Submittal: nothing about seismic, all pages read -> MISSING.
Always give the reason letter when you answer NEEDS_REVIEW (start the reason with it, e.g. "(c) fuse type not stated").
"""


def _fact_line(i: int, f: ProductFact) -> str:
    val = f.value_text if f.value is None else f"{f.value:g}" + (f"-{f.value_max:g}" if f.value_max is not None else "")
    quote = " ".join(f.citation.quote.split())[:160]
    return f"F{i} | {f.parameter} | {val or ''} {f.unit or ''} | printed: \"{quote}\""


def _req_line(r: Requirement) -> str:
    val = r.value_text if r.value is None else f"{r.value:g}" + (f"-{r.value_max:g}" if r.value_max is not None else "")
    return f"{r.req_id} | {r.parameter} | {r.operator} | {val or ''} {r.unit or ''}".rstrip()


def _match(llm: LLM, spec: SpecExtraction, sub: SubmittalExtraction) -> dict[str, _Match]:
    facts_block = "\n".join(_fact_line(i, f) for i, f in enumerate(sub.facts))
    header = (f"{MATCH_INSTRUCTIONS}\nSubmitted product: manufacturer={sub.manufacturer or 'not stated'}, "
              f"model={sub.model_number or 'not stated'}, equipment={sub.equipment_type}\n\n"
              f"PRODUCT FACTS:\n{facts_block}\n\nREQUIREMENTS:\n")
    batches = [spec.requirements[i:i + MATCH_BATCH] for i in range(0, len(spec.requirements), MATCH_BATCH)]
    prompts = [header + "\n".join(_req_line(r) for r in b) for b in batches]
    with ThreadPoolExecutor(max_workers=max(1, PARALLEL)) as pool:
        plans = list(pool.map(lambda p: llm.extract(p, _MatchPlan), prompts))
    return {m.req_id: m for plan in plans for m in plan.matches}


SECOND_LOOK = """SECOND LOOK. A first pass found NO product fact for each requirement below. For each one, only the
candidate facts listed under it may apply (they share words with it). Read them carefully: a standard
feature list ("Radial & loop feed arrangements", "Sill. Removable") or a default/available table often
answers the requirement. Same rules as before; use "missing" only if none of the candidates is about it.
"""
_SL_GENERIC = {"shall", "provided", "provide", "required", "equipment", "transformer", "transformers", "generator",
               "switchgear", "product", "unit", "units", "rated", "rating", "type", "standard", "system", "with",
               "from", "than", "into", "each", "both", "than", "high", "voltage", "compartment"}


def _key_words(text: str) -> set[str]:
    return {w.rstrip("s") for w in _content_words(text) if len(w) >= 4} - _SL_GENERIC


def _second_look(llm: LLM, spec: SpecExtraction, sub: SubmittalExtraction, matches: dict) -> dict:
    """Code finds the few facts that share key words with each 'missing' requirement and asks the AI
    again about just those. A focused question misses far less than one long list of 80 x 60 items."""
    fact_words = [_key_words(f"{f.parameter} {f.value_text or ''} {f.citation.quote}") for f in sub.facts]
    blocks = []
    for r in spec.requirements:
        m = matches.get(r.req_id)
        if _is_model_list(r) or (m is not None and m.fact_ids and m.judgement != "missing"):
            continue
        name = _key_words(r.parameter)
        kind = set().union(*[g for g in _SAME_KIND if g & name]) - {"rating", "power", "output"}   # 'overshoot' ~ 'rise'
        allw = name | _key_words(r.value_text or "")
        rd = to_base(1, r.unit) if r.unit else None
        same_dim = {i for i, f in enumerate(sub.facts)
                    if rd and rd[0] != "count" and (to_base(1, f.unit) or ("",))[0] == rd[0]}

        def closeness(i, fw):   # facts naming the same thing first, so the 8 shown are the likely ones
            return (-len(name & fw) - len(kind & fw), -(i in same_dim), i)
        cands = sorted((i for i, fw in enumerate(fact_words)
                        if (name & fw) or (kind & fw) or len(allw & fw) >= 2 or i in same_dim),
                       key=lambda i: closeness(i, fact_words[i]))[:8]
        if cands:
            blocks.append(_req_line(r) + "\n" + "\n".join("    " + _fact_line(i, sub.facts[i]) for i in cands))
    if not blocks:
        return matches
    head = (f"{MATCH_INSTRUCTIONS}\n{SECOND_LOOK}\nSubmitted product: manufacturer={sub.manufacturer or 'not stated'}, "
            f"model={sub.model_number or 'not stated'}\n\nREQUIREMENTS WITH CANDIDATE FACTS:\n")
    prompts = [head + "\n".join(blocks[i:i + 15]) for i in range(0, len(blocks), 15)]
    with ThreadPoolExecutor(max_workers=max(1, PARALLEL)) as pool:
        plans = list(pool.map(lambda pr: llm.extract(pr, _MatchPlan), prompts))
    out = dict(matches)
    for plan in plans:
        for m in plan.matches:
            if m.fact_ids and m.judgement != "missing":
                out[m.req_id] = m
    return out


def _is_optional(f: ProductFact) -> bool:
    return f.parameter.strip().lower().startswith("optional")


_NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
    "seventeen eighteen nineteen twenty".split())}


def _number_words(text: str) -> list[float]:
    """'Two interior duplex receptacles' -> [2.0]: a count written as a word is a printed number."""
    return [float(_NUMBER_WORDS[w]) for w in re.findall(r"[a-z]+", (text or "").lower()) if w in _NUMBER_WORDS]


def _value_is_printed(m: _Match, facts: list[ProductFact]) -> bool:
    """The AI's product number must be printed in the matched facts (value, text or quote), as digits or,
    for a count, as a word ('Two interior duplex receptacles')."""
    if m.product_value is None:
        return True
    printed = set()
    for f in facts:
        for x in (f.value, f.value_max):
            if x is not None:
                printed.add(round(x, 6))
        text = f"{f.value_text or ''} {f.citation.quote}"
        printed.update(round(n, 6) for n in numbers_in(fractions_to_decimals(text)))
        if (to_base(1, m.product_unit) or ("count",))[0] == "count":
            printed.update(_number_words(text))   # words count only for counts, never for a voltage or a power
    need = [m.product_value] + ([m.product_value_max] if m.product_value_max is not None else [])
    if m.product_value_max is not None and m.product_value == 0:
        need = [m.product_value_max]  # "up to 600 V" is read as 0..600: only the 600 is printed
    return all(round(abs(x), 6) in {abs(p) for p in printed} for x in need)


# --- Day 4 fixes (found by Person B's scoring run) ----------------------------

_NUM_UNIT = re.compile(r"(-?\d+(?:\.\d+)?)\s*([°º]\s*[cf]\b|%|[a-z]+)", re.I)


def _printed_units(x: float, facts: list[ProductFact]) -> dict[str, str]:
    """Which units is the number x printed with in the matched facts? {dimension: unit as printed}.
    A fact's own value+unit wins; the quote text is only used if no fact holds x as its value.
    E.g. fact 'standby rating 60 hz' = 60 kW -> {'power_kw': 'kW'} (so 60 is NOT a frequency)."""
    found: dict[str, str] = {}
    for f in facts:
        for v in (f.value, f.value_max):
            if v is not None and abs(abs(v) - abs(x)) < 1e-6 and f.unit:
                b = to_base(1, f.unit)
                if b and b[0] != "count":
                    found[b[0]] = f.unit
    if found:
        return found
    for f in facts:
        text = f"{f.value_text or ''} {f.citation.quote}".replace(",", "")
        for num, unit in _NUM_UNIT.findall(text):
            if abs(abs(float(num)) - abs(x)) < 1e-6:
                unit = re.sub(r"\s+", "", unit) if unit[0] in "°º" else unit
                b = to_base(1, unit)
                if b and b[0] != "count":
                    found[b[0]] = unit
    return found


_CAPABILITY = re.compile(r"\b(through|thru|available|offered|up\s+to|ratings?|range)\b", re.I)


def _capability_facts(facts: list[ProductFact], dim: str) -> list[ProductFact]:
    """Every fact that states a range a catalog product is OFFERED in ('Ratings available are 30 through 3000 kVA',
    'secondary voltages up to 600 volts'). Structured value/value_max first, then ranges read from the printed text.
    Each is returned as a copy with value/value_max/unit set; value 0 means 'up to' (only a maximum is printed)."""
    out = []
    for f in facts:
        b = to_base(1, f.unit)
        if f.value is not None and f.value_max is not None and b and b[0] == dim and \
                _CAPABILITY.search(f"{f.parameter} {f.value_text or ''} {f.citation.quote}"):
            out.append(f)
    for f in facts:
        raw = f"{f.parameter} {f.value_text or ''} {f.citation.quote}".replace(",", "")
        for rx, both in ((_RANGE_FULL, True), (_UP_TO, False)):
            for mt in rx.finditer(raw):
                unit = re.sub(r"(?i)(?<=v)(ac|dc)$", "", _norm_unit(mt.groups()[-1]))
                b = to_base(1, unit)
                if b and b[0] == dim and (not both or _CAPABILITY.search(raw)):
                    lo, hi = (float(mt.group(1)), float(mt.group(2))) if both else (0.0, float(mt.group(1)))
                    # the words just before the range say what it is ('primary voltages 2.4 through 35 kV')
                    lead = raw[max(0, mt.start() - 40):mt.start()]
                    out.append(f.model_copy(update={"value": lo, "value_max": hi, "unit": unit,
                                                    "parameter": f"{lead.strip()} | {f.parameter}"}))
    return out


def _capability_fact(facts: list[ProductFact], dim: str) -> Optional[ProductFact]:
    caps = _capability_facts(facts, dim)
    return caps[0] if caps else None


def _best_capability(req: Requirement, m, facts: list[ProductFact], dim: str) -> Optional[ProductFact]:
    """When a data sheet prints several ranges ('primary voltages 2.4 through 35 kV ... secondary voltages up to
    600 volts'), use the one the AI's number belongs to; else the one that names the requirement's quantity."""
    caps = _capability_facts(facts, dim)
    if not caps:
        return None
    want = set(_norm_text(req.parameter).split()) - _GENERIC

    def score(c):  # how many of the requirement's words are printed just before the range ('primary voltages')
        lead = c.parameter.split(" | ")[0] if " | " in c.parameter else c.parameter
        return len(want & set(_norm_text(lead).split()))

    def end(c):
        return m is not None and m.product_value is not None and _is_range_end(m.product_value, m.product_unit, c)

    best = max(score(c) for c in caps)
    top = [c for c in caps if score(c) == best] if best else caps
    return next((c for c in top if end(c)), None) or next((c for c in caps if end(c)), None) or top[0]


_CODE_RX = [re.compile(r"\b\d+(?:\.\d+)?\s?[A-Z]{1,2}\s?\d+(?:\.\d+)?\s?/\s?\d+(?:\.\d+)?"),   # Munsell 7GY 3.29/1.5
            re.compile(r"\b[DY][yzd]n?\s?\d{1,2}\b"),                                          # vector group Dyn11
            re.compile(r"\bIP\s?\d{2}\b")]                                                     # IP42


def _norm_code(t: str) -> str:
    t = re.sub(r"(?<![\d.])(\d+)\.0(?![\d])", r"\1", (t or "").lower())   # Munsell '7.0 GY' = '7GY'
    return re.sub(r"[\s,]+", "", t)


def _codes(text: str) -> set[str]:
    """Codes that must match exactly but may be printed with different spacing."""
    return {_norm_code(m.group(0)) for rx in _CODE_RX for m in rx.finditer(text or "")}


def _is_range_end(value, unit, cap: ProductFact) -> bool:
    """Is the AI's single number one end of the offered range? Compared in base units, so 35000 V == 35 kV."""
    if value is None:
        return False
    if value in (cap.value, cap.value_max):
        return True
    v = to_base(value, unit) if unit else None
    if not v:
        return False
    for end in (cap.value, cap.value_max):
        e = to_base(end, cap.unit) if end is not None and cap.unit else None
        if e and e[0] == v[0] and abs(e[1] - v[1]) <= 1e-6 * max(1.0, abs(e[1])):
            return True
    return False


# A product value that is only a SETTING ("30% by default", "adjustable 0-15 min") is not a product limit:
# it can be set at commissioning, so a mismatch goes to a person instead of becoming a deviation.
# An adjustable RANGE ("adjustable 0-15 min") is a capability and is still compared; only a single default value is a setting.
_SETTING = re.compile(r"\bby default\b|\bdefault\b|factory[- ]?set|preset|configurable|programmable|"
                      r"field[- ]?settable|user[- ]?settable|user[- ]?selectable", re.I)


def _maximum_only_mv(lo, hi, unit) -> bool:
    """'High voltages up to 34.5 kV': a catalog MAXIMUM on medium voltage does not prove that a specific
    winding (e.g. 14,400 V Delta) is offered -> a person asks. 'Up to 600 V' on low voltage does cover it."""
    b = to_base(hi, unit) if hi is not None else None
    return lo == 0 and b is not None and b[0] == "voltage_v" and b[1] > 1000


_RANGE_TAIL = re.compile(r"\s*(?:to|through|thru|-|–|—)\s*\+?(-?\d+(?:\.\d+)?)\s*([°º]\s*[cf]\b|%|[a-z]+)?", re.I)
# "2.4 through 35 kV", "15 to 2500 kVA": the unit is printed only after the second number
_RANGE_FULL = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:to|through|thru|–|—)\s*\+?(-?\d+(?:\.\d+)?)\s*([°º]\s*[cf]\b|%|[a-z]+)", re.I)
# "up to 600 V", "maximum 2500 kVA": a capability limit, read as the range 0..X
_UP_TO = re.compile(r"\b(?:up\s+to|max(?:imum)?(?:\s+of)?|not\s+exceeding)\s+(\d+(?:\.\d+)?)\s*([°º]\s*[cf]\b|%|[a-z]+)", re.I)


def _norm_unit(unit: str) -> str:
    return re.sub(r"\s+", "", unit) if unit and unit[0] in "°º" else unit


_SHORT_CIRCUIT = re.compile(r"short[- ]?circuit|fault level|withstand|interrupting|breaking|rupturing", re.I)


# Quantities that are ALWAYS an upper limit (the product may be lower) or a lower limit (the product may be higher),
# whatever operator the AI picked. Matched on the requirement's parameter name only, never on the quote.
_ALWAYS_MAX = re.compile(r"temperature\s+rise|\brise\b|sound|noise|voltage\s+dip|\bdip\b|harmonic|distortion|\bthd\b|"
                         r"\btif\b|telephone\s+influence|\blosses\b|(?:no[- ]?load|load|core|copper|total)\s+loss\b|"
                         r"partial\s+discharge", re.I)
# a regulation / variation / unbalance band is a size: '2% voltage regulation' means 'within 2%' (±1.0% meets 2%)
_ALWAYS_MAX_BAND = re.compile(r"regulation|variation|modulation|unbalance|imbalance|overshoot|deviation|tolerance|"
                              r"accuracy|droop|drift", re.I)
_ALWAYS_MIN = re.compile(r"efficiency|warrant|\bbil\b|basic\s+(?:lightning\s+)?impulse|insulation\s+resistance", re.I)


def _effective_rule(req: Requirement, prod_unit):
    """Domain rules that change HOW a spec number is compared (all by code):
    - '±1%' / '+/- 1%' stated as '== 1' means 'at most 1' (compare the size of the product's deviation);
    - temperature rise, sound level, voltage dip, harmonic distortion, losses are always 'at most';
      efficiency, BIL, insulation resistance are always 'at least' (whatever operator the AI picked);
    - a short-circuit / withstand / interrupting rating means 'at least';
    - a fault level in MVA 'at 415 V' becomes kA, so it can be compared with a kA rating.
    Returns (operator, value, value_max, unit, use_abs, note)."""
    op, v, vmax, unit, use_abs, note = req.operator, req.value, req.value_max, req.unit, False, None
    text = f"{req.citation.quote} {req.value_text or ''}"
    if op == "==" and v is not None and re.search(rf"(±|\+\s*/\s*-|plus or minus)\s*{v:g}", text.replace(" .", ".")):
        op, use_abs, note = "<=", True, f"'±{v:g}' read as 'at most {v:g}'"
    if v is not None and vmax is None and op in ("==", "<=", ">="):
        if _ALWAYS_MAX_BAND.search(req.parameter) and not _ALWAYS_MIN.search(req.parameter) and v >= 0 \
                and (op != "<=" or not use_abs):
            op, use_abs = "<=", True
            note = note or f"a {req.parameter.lower()} is a band: read as 'within {v:g}' (size of the product's band)"
        elif _ALWAYS_MAX.search(req.parameter) and op != "<=":
            op, note = "<=", f"a {req.parameter.lower()} is always a maximum: read as 'at most {v:g}'"
        elif _ALWAYS_MIN.search(req.parameter) and op != ">=":
            op, note = ">=", f"a {req.parameter.lower()} is always a minimum: read as 'at least {v:g}'"
    if _SHORT_CIRCUIT.search(req.parameter) or _SHORT_CIRCUIT.search(req.citation.quote):
        if op == "==":
            op, note = ">=", "a short-circuit rating means 'at least'"
        rd, pd = to_base(1, unit), to_base(1, prod_unit)
        if rd and pd and rd[0] == "apparent_kva" and pd[0] == "current_a" and v is not None:
            mt = re.search(r"at\s+(\d+(?:\.\d+)?)\s*(kv|v\b|volts?)", text, re.I)
            if mt:
                kv = float(mt.group(1)) / (1 if mt.group(2).lower() == "kv" else 1000)
                v = round(mva_to_ka(to_base(v, unit)[1] / 1000, kv), 1)
                unit, note = "kA", f"{req.value:g} {req.unit} at {mt.group(1)} {mt.group(2)} = {v:g} kA (I = S / (√3·V))"
    return op, v, vmax, unit, use_abs, note


_SAME_KIND = [{"regulation", "variation", "accuracy", "tolerance", "deviation", "band"},
              {"rating", "power", "output", "capacity", "kw", "kva"},
              {"voltage", "volts"}, {"frequency", "hz"}, {"temperature", "rise"},
              {"overshoot", "rise", "surge"}, {"dip", "drop", "sag"},   # "voltage overshoot" = "voltage rise" on test sheets
              {"slope", "peak"}]   # a roof 'sloped 2 in' vs a roof with a '1 in peak'
_GENERIC = {"rated", "maximum", "minimum", "max", "min", "standard", "nominal", "value", "level", "total", "at",
            "full", "load", "steady", "state", "random", "percent", "type"} | _FILLER


def _head(param: str) -> str:
    """The quantity a parameter names: its last meaningful word ('steady state voltage modulation' -> 'modulation')."""
    words = [w for w in _norm_text(re.sub(r"\(.*?\)", " ", param)).split()
             if w not in _GENERIC and not w.isdigit() and to_base(1, w) is None]  # skip units ('60 hz')
    return words[-1] if words else ""


def _same_quantity(req_param: str, fact_param: str) -> bool:
    """False when the requirement and the fact clearly name different quantities
    ('voltage modulation' vs 'voltage variation'). Unsure -> True."""
    if _is_test_voltage(req_param) != _is_test_voltage(fact_param) and \
            re.search(r"volt|\bkv\b", f"{req_param} {fact_param}", re.I):
        return False   # a dielectric / impulse TEST voltage says nothing about a rated or operating voltage
    hr, hf = _head(req_param), _head(fact_param)
    if not hr or not hf or hr == hf:
        return True
    words_r, words_f = set(_norm_text(req_param).split()), set(_norm_text(fact_param).split())
    if hr in words_f or hf in words_r:
        return True
    return any(hr in g and hf in g for g in _SAME_KIND)


def _named_in_requirement(req: Requirement, fact: ProductFact) -> bool:
    """The fact's name (2+ content words) uses only words of the requirement's own text: 'fan forced heaters' for
    'Two (2) 4.8kW Electric Fan Forced unit heaters'. Then the fact describes the item the spec names."""
    def words(t):
        return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
                for w in re.findall(r"[a-z]+", (t or "").lower()) if w not in _GENERIC and len(w) > 1}
    fw = words(fact.parameter)
    return len(fw) >= 2 and fw <= words(f"{req.parameter} {req.value_text or ''} {req.citation.quote}")


_TIME_WORDS = {"duration", "time", "period", "length", "hour", "hours", "minute", "minutes", "min", "mins", "hr", "hrs"}


def _number_names_item(req: Requirement, value: float | None, fact: ProductFact) -> bool:
    """The fact prints the compared number with its unit and, within the next five words, 2+ of the requirement's
    own words: 'with 2-hour load bank test' for 'load bank test duration'. Then the number IS that item's quantity,
    whatever the fact is called ('startup')."""
    rd = to_base(1, req.unit) if req.unit else None
    if value is None or rd is None:
        return False
    want = {w for w in re.findall(r"[a-z]+", re.sub(r"(?i)loadbank", "load bank", f"{req.parameter} {req.citation.quote}").lower())
            if len(w) > 2 and w not in _TIME_WORDS and w not in _FILLER}
    text = re.sub(r"(?i)loadbank", "load bank", f"{fact.value_text or ''} {fact.citation.quote}")
    for mt in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)\s*-?\s*([A-Za-z]+)", text):
        fu = to_base(1, mt.group(2))
        if fu is None or fu[0] != rd[0] or abs(float(mt.group(1)) - value) > 1e-9:
            continue
        after = re.findall(r"[a-z]+", text[mt.end():].lower())[:5]
        if len(want & set(after)) >= 2:
            return True
    return False


def _configuration_check(req: Requirement, facts: list[ProductFact], sub_pages: list[Page], verdict: str | None):
    """A limit (<=, >=, range) that the data sheet answers with DIFFERENT values for different configurations
    (enclosure options, kits). Only the configuration the order selects can decide it:
    - a linked fact quotes a row of a table whose column headers carry feature codes, and the bill of material
      lists one of those codes: that column's value decides, either way;
    - otherwise, when some of the printed values meet the limit and others do not, 'complies' is not proven: a
      person confirms which configuration is supplied. (A 'deviates' is left as it is.)
    Returns (verdict, confidence, explanation, reason) or None."""
    from speccheck.s1_docrules import code_column_row
    if req.value is None or req.operator not in ("<=", ">=", "range"):
        return None
    site = _is_site_condition(req)

    def ok_of(v, vmax, unit):
        if site:
            return upper_limit_covers(req.value_max if req.value_max is not None else req.value, req.unit,
                                      vmax if vmax is not None else v, unit)
        return compare(req.operator, req.value, req.value_max, req.unit, v, vmax, unit)

    need = f"{req.operator} {req.value:g}" + (f"-{req.value_max:g}" if req.value_max is not None else "") + \
        f" {req.unit or ''}".rstrip()
    for f in facts:
        tab = code_column_row(f, sub_pages)
        if tab is None:
            continue
        page, row, cols, sel, bom = tab
        unit = f.unit or req.unit
        oks = [ok_of(v, None, unit) for _, v in cols]
        if any(o is None for o in oks):
            continue
        heads = [f"({', '.join(sorted(c))})" for c, _ in cols]
        listing = "; ".join(f"{h}: {v:g} {unit or ''}".rstrip() for h, (_, v) in zip(heads, cols))
        if sel is not None:
            ok, v = oks[sel], cols[sel][1]
            return ("complies" if ok else "deviates", 0.9,
                    f"The bill of material selects '{bom[1][:70]}' (p.{bom[0]}). In the table on p.{page} "
                    f"('{row[:60]}'), the column headed {heads[sel]} gives {v:g} {unit or ''}, which "
                    f"{'meets' if ok else 'does not meet'} the spec ({need}). Other columns: {listing}.",
                    "configuration column picked by the bill of material (checked by code)")
        if len(set(oks)) > 1 and verdict == "complies":
            return ("needs_review", 0.5,
                    f"The data sheet prints a different value for each configuration (p.{page} '{row[:60]}': "
                    f"{listing}); some meet the spec ({need}) and some do not, and the order does not select one. "
                    f"A person confirms which configuration is supplied.",
                    "values differ by configuration and the order selects none (checked by code)")
        return None
    if verdict != "complies":
        return None
    vals = [(f, ok_of(f.value, f.value_max, f.unit)) for f in facts if f.value is not None and not _is_optional(f)]
    vals = [(f, o) for f, o in vals if o is not None]
    if len({o for _, o in vals}) > 1:
        shown = "; ".join(f"{f.value:g} {f.unit or ''} ('{f.parameter[:50]}', p.{f.citation.page})" for f, _ in vals[:4])
        return ("needs_review", 0.5,
                f"The linked data sheet values differ ({shown}); some meet the spec ({need}) and some do not. "
                f"A person confirms which configuration is supplied.",
                "linked values differ, some meet the limit and some do not (checked by code)")
    return None


def _voltage_capability(facts: list[ProductFact]):
    """'Voltage - Up to 600VAC', 'primary voltages 2.4 through 35 kV' -> (low, high) in volts, else None."""
    for f in facts:
        raw = f"{f.parameter} {f.value_text or ''} {f.citation.quote}".replace(",", "")
        for rx, both in ((_RANGE_FULL, True), (_UP_TO, False)):
            mt = rx.search(raw)
            if not mt:
                continue
            unit = re.sub(r"(?i)ac$|dc$", "", _norm_unit(mt.groups()[-1])) or "v"
            b = to_base(1, unit)
            if b and b[0] == "voltage_v":
                lo, hi = (float(mt.group(1)), float(mt.group(2))) if both else (0.0, float(mt.group(1)))
                return lo * b[1], hi * b[1]
    return None


_OPT_GENERIC = {"rated", "rating", "type", "class", "standard", "system", "voltage", "current", "power", "unit",
                "equipment", "product", "transformer", "generator", "switchgear", "provided", "required"}


def _optional_evidence(req: Requirement, facts: list[ProductFact]) -> Optional[ProductFact]:
    """An optional / 'available' feature that names the same thing as the requirement (code safety net
    when the AI said 'missing'): at least two shared words (one word like 'efficiency' is not enough)."""
    words = {w.rstrip("s") for w in _content_words(f"{req.parameter} {req.value_text or ''}")} - _OPT_GENERIC
    for f in facts:
        if not _is_optional(f):
            continue
        fw = {w.rstrip("s") for w in _content_words(f"{f.parameter} {f.value_text or ''} {f.citation.quote}")}
        common = words & fw
        name = {w.rstrip("s") for w in _content_words(req.parameter)} - _OPT_GENERIC
        if len(common) >= 2 and name & fw:   # 'nameplate material' needs 'nameplate', not just 'stainless steel'
            return f
    return None


def _count_word(unit) -> str:
    return (unit or "").lower().strip().rstrip("s")


def _same_count(req: Requirement, prod_unit) -> bool:
    """'4 pole' answers '4 poles' or 'number of poles == 4'; '1-7 cycles' (start attempts) does NOT answer
    'cranking termination means >= 2': different things are being counted."""
    wr, wp = _count_word(req.unit), _count_word(prod_unit)
    if wr == wp or not wp:
        return True
    return not wr and wp in req.parameter.lower()


def _counted_unit(req: Requirement, prod_unit):
    """A count with no unit ('minimum of three interior duplex receptacles') answered by a number of the same
    things ('2 receptacles'): compare it as a plain count. Any other product unit is kept as it is."""
    if prod_unit and to_base(1, prod_unit) is None and (to_base(1, req.unit) or ("",))[0] == "count" \
            and _same_count(req, prod_unit):
        return None
    return prod_unit


_USABLE = re.compile(r"\b(?:usable|useable)\b", re.I)


def _usable_mismatch(req: Requirement, facts: list[ProductFact]) -> bool:
    """A usable capacity and a total (gross) capacity are different numbers: compare only like with like."""
    if (to_base(1, req.unit) or ("",))[0] != "volume_l":
        return False
    want = bool(_USABLE.search(f"{req.parameter} {req.value_text or ''} {req.citation.quote} {req.unit or ''}"))
    have = any(_USABLE.search(f"{f.parameter} {f.value_text or ''} {f.citation.quote} {f.unit or ''}") for f in facts)
    return want != have


def _number_from_facts(req: Requirement, facts: list[ProductFact]):
    """When the AI matched facts but gave no number: code reads a printed number whose unit is the same
    kind as the requirement's (163 ºC for a temperature rise, never the 60 Hz next to it).
    Returns (value, value_max, unit, source) or None. source 'fact' = a fact's own value field,
    'text' = read from printed text (weaker: the caller needs the AI to agree)."""
    rd = to_base(1, req.unit)
    if rd is None:
        return None
    short_circuit = rd[0] == "apparent_kva" and bool(_SHORT_CIRCUIT.search(f"{req.parameter} {req.citation.quote}"))
    if short_circuit:   # '31 MVA at 415 V' is compared in kA (converted later): read the sheet's kA ratings
        rd = to_base(1, "kA")
    for f in facts:
        if f.value is not None:
            fd = to_base(1, f.unit)
            if fd and fd[0] == rd[0] and (fd[0] != "count" or _same_count(req, f.unit)):
                return f.value, f.value_max, f.unit, "fact"
    cands, named = [], []
    want = set(_norm_text(req.parameter).split()) - _GENERIC
    for f in facts:
        raw = f"{f.parameter} {f.value_text or ''} {f.citation.quote}".replace(",", "")
        for rx, both in ((_RANGE_FULL, True), (_UP_TO, False)):
            for mt in rx.finditer(raw):
                unit = _norm_unit(mt.groups()[-1])
                b = to_base(1, unit)
                if b and b[0] == rd[0] and b[0] != "count":
                    lo, hi = (float(mt.group(1)), float(mt.group(2))) if both else (0.0, float(mt.group(1)))
                    cands.append((lo, hi, unit, "text"))
                    # 'primary voltages 2.4 through 35 kV' vs 'secondary voltages up to 600 volts' for 'primary voltage'
                    score = len(want & set(_norm_text(raw[max(0, mt.start() - 40):mt.start()]).split()))
                    if score:
                        named.append((score, len(named), cands[-1]))
        text = split_unit_lists(fractions_to_decimals(
            f"{f.parameter} {f.value_text or ''} {f.citation.quote}".replace(",", "")))
        for mt in _NUM_UNIT.finditer(text):
            unit = _norm_unit(mt.group(2))
            b = to_base(1, unit)
            if not b or b[0] != rd[0]:
                continue
            if b[0] == "count" and unit.lower().rstrip("s") != (req.unit or "").lower().strip().rstrip("s"):
                continue  # counts only when the same word is printed: "4 pole" for "4 poles"
            v, vmax = float(mt.group(1)), None
            tail = _RANGE_TAIL.match(text, mt.end())  # "-40°C to +70°C" is one range
            if tail and (tail.group(2) is None or (to_base(1, _norm_unit(tail.group(2))) or ("",))[0] == b[0]):
                vmax = float(tail.group(1))
            cands.append((v, vmax, unit, "text"))
        # "4-cycle", "4 pole": the number sits before the word with a hyphen; "four poles": a number word
        if rd[0] == "count" and req.unit:
            word = re.escape(req.unit.lower().strip().rstrip("s"))
            for mt in re.finditer(rf"(\d+)\s*-\s*{word}s?\b", text.lower()):
                cands.append((float(mt.group(1)), None, req.unit, "text"))
            for mt in re.finditer(rf"\b({'|'.join(_NUMBER_WORDS)})\s+(?:[a-z]+\s+)?{word}s?\b", text.lower()):
                cands.append((float(_NUMBER_WORDS[mt.group(1)]), None, req.unit, "text"))
    if not cands:
        return None
    if short_circuit:   # only kA ratings (never continuous amps like '2000A to 12,000A'); the lowest, to be safe
        ka = [c for c in cands if c[2].lower().startswith("ka")]
        return min(ka, key=lambda c: to_base(c[0], c[2])[1]) if ka else None
    if req.operator == "==" and req.value is not None:  # "50 Hz or 60 Hz": take the option that matches
        for c in cands:
            if compare("==", req.value, None, req.unit, c[0], c[1], c[2]):
                return c
    return max(named, key=lambda t: (t[0], -t[1]))[2] if named else cands[0]


def _evidence_fact(m: _Match, facts: list[ProductFact]) -> ProductFact | None:
    """The fact shown as the citation must be the one that actually holds the product value
    (e.g. 'Random frequency variation ± 0.50%', not 'Frequency regulation Isochronous')."""
    if not facts:
        return None
    if m is not None and m.product_value is not None:
        for f in facts:
            nums = [v for v in (f.value, f.value_max) if v is not None]
            nums += numbers_in(f"{f.value_text or ''} {f.citation.quote}")
            if any(abs(abs(n) - abs(m.product_value)) < 1e-6 for n in nums):
                return f
    if m is not None and m.product_value_text:
        want = _norm_text(m.product_value_text)
        for f in facts:
            if want and want in _norm_text(f"{f.value_text or ''} {f.citation.quote}"):
                return f
    non_optional = [f for f in facts if not _is_optional(f)]
    return (non_optional or facts)[0]


_SITE_WORDS = ("ambient", "site", "altitude", "elevation", "environment", "humidity", "operating temperature")


# words of a site-condition requirement that name the condition, not the item it is about
_SITE_GENERIC = {"ambient", "site", "altitude", "elevation", "environment", "environmental", "humidity", "operating",
                 "operation", "temperature", "temperatures", "temp", "sizing", "sized", "outside", "outdoor", "air",
                 "condition", "conditions", "capability", "capable", "limit", "limits", "range", "high", "low",
                 "above", "below", "sea", "level", "full", "load", "continuous", "deg", "degrees", "design",
                 "service", "installation", "location"}


def _site_item_not_named(req: Requirement, facts: list[ProductFact]) -> Optional[str]:
    """A site-condition check may only use a value from a printed line that names the requirement's item (or one
    of its other names): 'radiator sizing ambient temperature' needs a line about the radiator. Returns the item
    words when no linked line names them, else None. A requirement about the whole unit ('ambient temperature',
    'generator altitude') names no item: None."""
    from speccheck.s1_evidence import item_words, joined, names_for, norm, printed, stem_printed
    words = [w for w in item_words(req) if w not in _SITE_GENERIC]
    if not words:
        return None
    text = " | ".join(f.citation.quote for f in facts)
    n, j = norm(text), joined(text)
    if any(stem_printed(w, n) or any(printed(s, n, j) for s in names_for(w) if len(norm(s)) >= 3) for w in words):
        return None
    return " ".join(words)


def _is_site_condition(req: Requirement) -> bool:
    """Ambient temperature, altitude/elevation...: the spec states the SITE, the product states its LIMIT."""
    return req.operator in ("range", "==", "<=", ">=") and any(w in req.parameter.lower() for w in _SITE_WORDS)


# Identifiers of standards/regulations (one reader, in s1_evidence). If the spec names one, the data sheet must
# print it.
_tier_level, _TIER_RX = tier_level, TIER_RX


def _tier_check(req: Requirement, facts: list[ProductFact]) -> Optional[tuple[str, str]]:
    """EPA tiers are ordered: 1 < 2 < 3 < 4 interim < 4 Final. ('verdict', note) when the spec names one tier and the
    linked facts print tiers: every printed tier at or above it -> complies; every one below -> deviates; a plain
    'Tier 4' against 4 interim (or several tiers that disagree) -> needs_review. None when there is nothing to compare."""
    rt = f"{req.parameter} {req.value_text or ''} {req.citation.quote}"
    if not re.search(r"\bepa\b|emission|tier", rt, re.I):
        return None
    need = {_tier_level(*m) for m in _TIER_RX.findall(rt)}
    if len(need) != 1:
        return None
    r_lo, r_hi, r_lab = next(iter(need))
    have = {_tier_level(*m) for f in facts if not _is_optional(f)
            for m in _TIER_RX.findall(f"{f.parameter} {f.value_text or ''} {f.citation.quote}")}
    if not have:
        return None
    ok = [lab == r_lab or lo >= r_hi for lo, hi, lab in have]
    bad = [hi < r_lo for lo, hi, lab in have]
    shown = ", ".join(sorted(f"Tier {lab}" for _, _, lab in have))
    if all(ok):
        return "complies", f"EPA {shown} printed; the spec requires Tier {r_lab} (tiers compared in order, checked by code)"
    if all(bad):
        return "deviates", f"EPA {shown} printed, below the required Tier {r_lab} (checked by code)"
    return "needs_review", (f"EPA {shown} printed; the spec requires Tier {r_lab}: not provably the same or higher "
                            f"(checked by code)")
_COMPLIANCE_WORDS = ("standard", "listing", "listed", "emission", "certif", "complian", "code", "regulation")


_standard_ids = regulation_ids


def _missing_ids(req: Requirement, facts: list[ProductFact]) -> set[str]:
    """Standard/regulation identifiers the spec requires but the matched facts never print."""
    is_compliance = req.operator == "present" or any(w in req.parameter.lower() for w in _COMPLIANCE_WORDS)
    if not is_compliance:
        return set()
    need = _standard_ids(f"{req.parameter} {req.value_text or ''}")
    have = set()
    for f in facts:
        have |= _standard_ids(f"{f.parameter} {f.value_text or ''} {f.citation.quote}")
    return need - have


def _model_fact(model: str | None, sub_pages: list[Page]) -> ProductFact | None:
    """Find the line where the submitted model is printed in the data sheet (evidence for 'acceptable models')."""
    if not model:
        return None
    key = re.sub(r"[^a-z0-9]", "", model.lower())
    for p in sub_pages:
        for line in p.raw_text.splitlines():
            if key and key in re.sub(r"[^a-z0-9]", "", line.lower()):
                return ProductFact(parameter="submitted model", value_text=model,
                                   citation={"doc_id": p.doc_id, "page": p.page, "quote": line.strip()})
    return None


_LIST_TRIGGER = re.compile(r"(manufacturers?|makes?|models?|vendors?)\s+(are|is)\s+acceptable|following manufacturers"
                           r"|approved\s+makes?|acceptable\s+(manufacturers?|makes?|models?)|^\s*\d*\s*make\b", re.I | re.M)

MODEL_LIST_INSTRUCTIONS = """From these specification pages, extract ONLY the list of acceptable / approved manufacturers,
makes or models for the MAIN equipment of this specification (the generator set, transformer or switchgear).
Return one requirement: parameter "acceptable manufacturer/model", operator "one_of", value_text = the names exactly
as printed, separated by "|" (e.g. "Maker One AB-70|Maker Two CD-75|Maker Three EF-60"), citation = the line that introduces
or holds the list. Ignore lists for other items (cables, fittings, lamps...). If there is no such list, return no requirements.
"""


def _find_model_list(spec_path, spec_pages: list[Page], llm: LLM, reqs: list[Requirement]) -> Optional[Requirement]:
    """Safety net: the acceptable-makes list decides an award, so if the main extraction missed it,
    code finds the pages that announce such a list and asks the AI for that one item only."""
    if any(_is_model_list(r) for r in reqs):
        return None
    hits = [p for p in spec_pages if _LIST_TRIGGER.search(p.raw_text)][:4]
    if not hits:
        return None
    doc_id = Path(spec_path).name
    out = llm.extract(f"{MODEL_LIST_INSTRUCTIONS}\nDocument: {doc_id} (use doc_id='{doc_id}' in every citation)\n\n"
                      f"{pages_to_prompt(hits)}", SpecExtraction)
    for r in out.requirements:
        if r.operator == "one_of" and r.value_text and "|" in r.value_text:
            r.citation.doc_id = doc_id
            r.parameter = "acceptable manufacturer/model"
            r.req_id = f"R{len(reqs) + 1}"
            return r
    return None


def _maker_word(manufacturer: str | None) -> str | None:
    """'<Maker> Power Generation' -> '<Maker>' (the word printed on the sheet's lines)."""
    words = [w for w in re.findall(r"[A-Za-z]{3,}", manufacturer or "")
             if w.lower() not in {"power", "generation", "inc", "ltd", "limited", "company", "corp", "the", "and"}]
    return words[0] if words else None


_MAKER_SKIP = {"inc", "ltd", "limited", "company", "corp", "corporation", "co", "industries", "the", "and", "power",
               "electric", "electrical", "systems", "group", "rte"}


def _listed_brand(options: list[str], sub_pages: list[Page]) -> ProductFact | None:
    """A make from the list printed on the submittal's own lines as a brand or series ('<MAKER> POWER SERIES'):
    the product's brand. A make named only in a component line ('<Maker> Bayonet fusing') does not count."""
    for o in options:
        words = [w for w in re.findall(r"[A-Za-z]{3,}", o) if w.lower() not in _MAKER_SKIP]
        if not words:
            continue
        w = words[0].lower()
        for p in sub_pages:
            for line in (p.raw_text or "").splitlines():
                flat = re.sub(r"[^a-z]", "", line.lower())
                if (re.search(rf"\b{re.escape(w)}\b", line, re.I) or (len(w) >= 5 and w in flat)) and \
                        re.search(r"(?<!in)series|brand|manufacturedby", flat) and \
                        not re.search(r"\b(?:no|not|without|by others)\b", line, re.I):
                    fact = ProductFact(parameter="manufacturer", value_text=o,
                                       citation={"doc_id": p.doc_id, "page": p.page, "quote": line.strip()[:200]})
                    if verify_citation(fact.citation, sub_pages).verified:
                        return fact
    return None


def _is_model_list(req: Requirement) -> bool:
    p = req.parameter.lower()
    return req.operator == "one_of" and any(w in p for w in ("manufacturer", "model", "make"))


_BOD = re.compile(r"basis[\s-]+of[\s-]+design", re.I)
_SUBST_OK = re.compile(r"substitut\w*\s*[:.\-]?\s*(?:are\s+)?(?:under\s+(?:the\s+)?provisions?\s+of\s+division\s*0?1|"
                       r"(?:will\s+be\s+|are\s+|shall\s+be\s+)?(?:permitted|allowed|considered|acceptable))", re.I)
_SUBST_NO = re.compile(r"substitut\w*\s*[:.\-]?\s*(?:are\s+|will\s+)?(?:not\s+(?:be\s+)?(?:permitted|allowed|"
                       r"accepted|considered)|none|prohibited)", re.I)
_PART_NO = re.compile(r"\b(?=[A-Z0-9-]*\d)(?=[A-Z0-9-]*[A-Z])[A-Z0-9][A-Z0-9-]{4,}\b")


def _open_list(req: Requirement, spec_pages) -> Optional[str]:
    """A named maker / model / part is a BASIS OF DESIGN, not a closed list, when the spec allows substitutions
    ('Substitutions: Under provisions of Division 01') or names it 'basis of design' / 'or equal' right next to it.
    Then another maker is a substitution an engineer approves: needs_review, never a code-made deviation."""
    own = f"{req.parameter} {req.value_text or ''} {req.citation.quote}"
    if _BOD.search(own) or re.search(r"\bor\s+(?:approved\s+)?equal\b", own, re.I):
        return "the spec names it as basis of design / 'or equal'"
    text = " ".join(p.text for p in spec_pages)
    if _SUBST_NO.search(text):
        return None
    pg = next((p for p in spec_pages if p.page == req.citation.page), None)
    if pg is not None:   # 'or equal' printed right after the list the requirement quotes
        i = re.sub(r"\s+", " ", pg.text).find(re.sub(r"\s+", " ", req.citation.quote)[:40])
        near = re.sub(r"\s+", " ", pg.text)[i:i + len(req.citation.quote) + 200] if i >= 0 else ""
        if re.search(r"\bor\s+(?:approved\s+)?equal\b", near, re.I):
            return "the spec allows 'or equal' for this item"
    if _SUBST_OK.search(text) and (_BOD.search(text) or _PART_NO.search(req.citation.quote)):
        return "the spec allows substitutions (basis of design)"
    return None


def _decide_model_list(req: Requirement, model_fact: ProductFact | None, spec_pages, sub_pages,
                       maker_fact: ProductFact | None = None) -> Finding:
    """'Acceptable manufacturers/models' is checked by code: is the submitted model in the list?
    If the list names makes only (no model numbers), the manufacturer printed on the data sheet is checked."""
    cite_ok = verify_citation(req.citation, spec_pages).verified
    reasons = ["acceptable-models list checked by code"]
    options = [o.strip() for o in (req.value_text or "").split("|") if o.strip()]
    makes_only = options and not any(re.search(r"\d", o) for o in options)
    if makes_only and maker_fact is not None:
        cite_ok = cite_ok and verify_citation(maker_fact.citation, sub_pages).verified
        key = re.sub(r"[^a-z0-9]", "", (maker_fact.value_text or "").lower())
        norm = [re.sub(r"[^a-z0-9]", "", o.lower()) for o in options]
        listed = any(key and o and (o in key or key in o) for o in norm)
        verdict, conf = ("complies", 0.9) if listed else ("deviates", 0.85)
        expl = (f"Manufacturer {maker_fact.value_text} is on the approved makes list." if listed else
                f"Manufacturer {maker_fact.value_text} is not on the approved makes list: approval needed.")
        model_fact = maker_fact
        brand = None if listed else _listed_brand(options, sub_pages)
        if brand is not None:   # a listed make printed as the product's brand / series ('<MAKER> POWER SERIES')
            verdict, conf, model_fact = "complies", 0.85, brand
            expl = (f"A listed make is printed as the product's brand or series: '{brand.citation.quote[:80]}' "
                    f"(p.{brand.citation.page}). The name read elsewhere ({maker_fact.value_text}) is not a different "
                    f"maker of this product.")
            reasons.append("listed make printed as the product brand / series (checked by code)")
    elif model_fact is None:
        verdict, conf, expl = "needs_review", 0.4, "Submitted model not stated or not printed in the data sheet."
        cite_ok = cite_ok and True
    else:
        cite_ok = cite_ok and verify_citation(model_fact.citation, sub_pages).verified
        key = re.sub(r"[^a-z0-9]", "", (model_fact.value_text or "").lower())
        options = [re.sub(r"[^a-z0-9]", "", o.lower()) for o in options]
        listed = any(key and (key in o or o.endswith(key)) for o in options if o)
        verdict, conf = ("complies", 0.95) if listed else ("deviates", 0.9)
        expl = (f"Submitted model {model_fact.value_text} is on the acceptable list." if listed else
                f"Submitted model {model_fact.value_text} is not on the acceptable list: substitution needs approval.")
    why_open = _open_list(req, spec_pages) if verdict == "deviates" else None
    if why_open:
        verdict, conf = "needs_review", 0.5
        expl = f"{expl.replace(': approval needed.', '.').replace(': substitution needs approval.', '.')} " \
               f"This is a substitution: {why_open}, so an engineer approves it; not a deviation by itself."
        reasons.append(f"substitution, not a closed list: {why_open} (checked by code)")
    if not cite_ok:
        conf = min(conf, 0.3)
        reasons.append("citation not verified")
    passed = cite_ok and conf >= CONFIDENCE_THRESHOLD and verdict != "needs_review"
    if not passed and verdict != "needs_review":
        expl, verdict = f"Proposed: {verdict}. {expl}", "needs_review"
    return Finding(requirement=req, product_fact=model_fact, verdict=verdict, explanation=expl,
                   gate=GateResult(citations_verified=cite_ok, confidence=conf, passed=passed, reasons=reasons))


_SILENCER = re.compile(r"silencer|muffler", re.I)
_SILENCER_GRADE = re.compile(r"\b(super[\s-]*critical|critical|hospital(?:\s+plus)?|residential|industrial|"
                             r"commercial)\b", re.I)


def _silencer_grades(req: Requirement, facts: list[ProductFact]):
    """('hospital plus', 'super critical') when the spec and the data sheet name different silencer grades.
    Grades are each maker's own names for attenuation levels: no common scale says which is quieter."""
    rt = f"{req.parameter} {req.value_text or ''} {req.citation.quote}"
    ft = " ".join(f"{f.parameter} {f.value_text or ''} {f.citation.quote}" for f in facts)
    if not (_SILENCER.search(rt) and _SILENCER.search(ft)):
        return None
    norm = lambda g: re.sub(r"[\s-]+", " ", g.lower())  # noqa: E731
    want = {norm(g) for g in _SILENCER_GRADE.findall(rt)}
    have = {norm(g) for g in _SILENCER_GRADE.findall(ft)}
    if want and have and not (want & have):
        return sorted(want)[0], sorted(have)[0]
    return None


def _decide(req: Requirement, m: Optional[_Match], facts: list[ProductFact],
            spec_pages: list[Page], sub_pages: list[Page]) -> Finding:
    reasons: list[str] = []
    if req.value is not None and not (req.unit or "").strip() and \
            re.search(r"\bbil\b|basic\s+(?:lightning\s+)?impulse", f"{req.parameter} {req.citation.quote}", re.I):
        req = req.model_copy(update={"unit": "kV"})   # a BIL is always in kV ('95 kV BIL')
        reasons.append("rule: a BIL value with no unit is read in kV")
    if req.operator == "range" and req.value_max is None:   # AI kept only one end of '0-15 minute adjustable'
        mt = _RANGE_FULL.search(f"{req.citation.quote} {req.value_text or ''}".replace(",", "")) or re.search(
            r"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*([a-zA-Z°%]+)", req.citation.quote or "")
        if mt and to_base(1, _norm_unit(mt.groups()[-1])):
            req = req.model_copy(update={"value": float(mt.group(1)), "value_max": float(mt.group(2)),
                                         "unit": _norm_unit(mt.groups()[-1])})
            reasons.append("both ends of the required range read by code from the spec quote")
    if m is not None and m.product_value is not None and m.product_value_max is not None and \
            abs(m.product_value_max - m.product_value) < 1e-9:
        m = m.model_copy(update={"product_value_max": None})   # "35 to 35 kV" is one number, not a range

    # --- Evidence Gate part 1: citations -----------------------------------
    cite_ok = verify_citation(req.citation, spec_pages).verified
    if not cite_ok:
        reasons.append("spec quote not found in spec")
    for f in facts:
        if not verify_citation(f.citation, sub_pages).verified:
            cite_ok = False
            reasons.append(f"product quote for '{f.parameter}' not found in data sheet")

    # --- verdict -------------------------------------------------------------
    if m is None:
        verdict, conf, expl = "needs_review", 0.3, "Not assessed by the matcher."
    elif not facts:
        if m.judgement == "missing":
            verdict, conf, expl = "missing", 0.8, m.reason or "The data sheet does not state this."
        else:  # an opinion without any product fact as evidence is never trusted
            verdict, conf, expl = "needs_review", 0.4, m.reason
            reasons.append("AI gave a judgement without matching any product fact")
    else:
        verdict, conf, expl = None, 0.8, m.reason
        numeric = req.value is not None and req.operator in (">=", "<=", "==", "range")
        read_from_text = False
        if numeric and m.product_value is None:
            got = _number_from_facts(req, facts)
            if got:
                m = m.model_copy(update={"product_value": got[0], "product_value_max": got[1], "product_unit": got[2]})
                read_from_text = got[3] == "text"
                reasons.append("product number read by code from the matched fact"
                               + (" text" if read_from_text else ""))
        if numeric and m.product_value is not None:
            printed_units = _printed_units(m.product_value, facts)
            ai_dim = to_base(1, m.product_unit)
            if printed_units and (ai_dim is None or ai_dim[0] not in printed_units):
                # AI took a number printed with another unit (60 kW for 60 Hz): look for the right one
                got = _number_from_facts(req, facts)
                if got and got[3] == "text":
                    m = m.model_copy(update={"product_value": got[0], "product_value_max": got[1],
                                             "product_unit": got[2]})
                    read_from_text = True
                    reasons.append("AI's number had the wrong unit; code read the right one from the fact text")
                    printed_units, ai_dim = {}, to_base(1, got[2])
            rdim = to_base(1, req.unit)
            cap = _best_capability(req, m, facts, rdim[0]) if rdim else None
            if cap is not None and m.product_value_max is None and _is_range_end(m.product_value, m.product_unit, cap) \
                    and req.operator in ("==", "<=", ">=") and not _is_site_condition(req):
                # AI gave one end of an offered range ("2.4 through 35 kV"): use the whole range
                m = m.model_copy(update={"product_value": cap.value, "product_value_max": cap.value_max,
                                         "product_unit": cap.unit})
                reasons.append("code used the full offered range")
            if req.operator == "range" and m.product_value_max is None:
                # AI gave one end of a printed range ("0-3600 sec"): use the whole range
                got = _number_from_facts(req, facts)
                if got and got[1] is not None and m.product_value in (got[0], got[1]):
                    m = m.model_copy(update={"product_value": got[0], "product_value_max": got[1],
                                             "product_unit": got[2]})
                    reasons.append("code used the full printed range")
            count_clash = (ai_dim is not None and ai_dim[0] == "count" and to_base(1, req.unit) is not None
                           and to_base(1, req.unit)[0] == "count" and not _same_count(req, m.product_unit))
            if count_clash:
                reasons.append(f"different things counted ({m.product_unit} vs {req.unit or req.parameter})")
            elif not _value_is_printed(m, facts):
                verdict, conf = "needs_review", 0.3
                reasons.append("product value not printed in the matched facts")
            elif printed_units and (ai_dim is None or ai_dim[0] not in printed_units):
                verdict, conf = "needs_review", 0.3
                shown = ", ".join(sorted(set(printed_units.values())))
                reasons.append(f"product number {m.product_value:g} is printed in {shown}, "
                               f"not {m.product_unit or 'no unit'}: wrong fact matched")
            elif _is_site_condition(req) and (unnamed := _site_item_not_named(req, facts)):
                # the number comes from a line about something else ('generator temperature rise is based on a 40 C
                # ambient' for a radiator's ambient rating): code does not compare it
                verdict, conf = "needs_review", min(conf, 0.5)
                reasons.append(f"site-condition value is from a line that does not name the {unnamed} "
                               f"(checked by code)")
            elif _is_site_condition(req) and not (req.operator == "range" and m.product_value_max is not None):
                # site conditions: the product's rated limit must reach the site maximum
                site_max = req.value_max if req.value_max is not None else req.value
                limit = m.product_value_max if m.product_value_max is not None else m.product_value
                ok = upper_limit_covers(site_max, req.unit, limit, m.product_unit)
                if ok is None and verdict == "needs_review":
                    reasons.append("numeric check by code")
                elif ok is None:
                    reasons.append("units could not be compared by code; AI judgement used")
                    conf = 0.6
                elif not ok:
                    verdict, conf = "deviates", 0.9
                    reasons.append("site maximum is above the product's rated limit (checked by code)")
                elif "temp" in req.parameter.lower() and req.value_max is not None:
                    verdict, conf = "needs_review", 0.6
                    expl = (f"The product's rated limit covers the site maximum, but the data sheet does not "
                            f"state the lowest temperature it is rated for (site minimum {req.value:g} {req.unit or ''}).")
                    reasons.append("upper limit checked by code; lower limit not stated")
                else:
                    verdict, conf = "complies", 0.9
                    reasons.append("product's rated limit covers the site maximum (checked by code)")
            else:
                op, rv, rmax, runit, use_abs, note = _effective_rule(req, m.product_unit)
                pv, pmax = m.product_value, m.product_value_max
                if use_abs:
                    pv, pmax = abs(pv), (abs(pmax) if pmax is not None else None)
                offered = pmax is not None and pmax != pv and _capability_fact(facts, (to_base(1, m.product_unit) or ("",))[0])
                capability = pmax is not None and pmax != pv and req.value_max is None and (
                    op == "==" or (op in ("<=", ">=") and offered))
                if capability and op == "<=":   # "14,400 V and below": can it be supplied at or below the limit?
                    op_note = "at or below"
                elif capability and op == ">=":
                    op_note = "at or above"
                else:
                    op_note = None
                if capability and _maximum_only_mv(pv, pmax, m.product_unit):
                    ok = None
                    verdict, conf = "needs_review", 0.5
                    expl = (f"The data sheet only states a maximum ({pmax:g} {m.product_unit or ''}); it does not show "
                            f"that {rv:g} {runit or ''} is an offered rating. Ask the supplier to confirm.")
                    note = "catalog maximum only on medium voltage: a person confirms"
                elif capability and op_note:   # offered range vs a limit: is some offered rating on the right side?
                    ok = compare(op, rv, None, runit, min(pv, pmax) if op == "<=" else max(pv, pmax), None, m.product_unit)
                    note = (f"the product is offered from {pv:g} to {pmax:g} {m.product_unit or ''}; it "
                            + ("can" if ok else "cannot") + f" be supplied {op_note} {rv:g} {runit or ''}"
                            + ("; confirm the rating on the order" if ok else ""))
                elif capability:  # the product is offered across a range: the required value must lie inside it
                    ok = within(rv, runit, pv, pmax, m.product_unit)
                    note = (f"the product is offered from {pv:g} to {pmax:g} {m.product_unit or ''}; "
                            f"the required {rv:g} {runit or ''} " + ("lies inside" if ok else "is outside")
                            + " that range" + ("; confirm the rating on the order" if ok else ""))
                else:
                    ok = compare(op, rv, rmax, runit, pv, pmax, _counted_unit(req, m.product_unit))
                    if ok is not None and _usable_mismatch(req, facts):
                        ok, note = None, "usable and total capacity are not compared (only one side says usable)"
                if ok is not None and _is_voltage_req(req):
                    rq = f"{req.citation.quote} {req.unit or ''}"
                    pu = f"{m.product_unit or ''}"
                    if (re.search(r"\bv?dc\b", pu, re.I) and re.search(r"\bac\b|vac", rq, re.I)) or \
                            (re.search(r"\bv?ac\b", pu, re.I) and re.search(r"\bdc\b|vdc", rq, re.I)):
                        ok, note = None, "AC and DC voltages are not compared (a control or battery voltage)"
                if note:
                    reasons.append(f"rule: {note}")
                if ok is None and verdict == "needs_review":
                    reasons.append("numeric check by code")
                elif ok is None:
                    reasons.append("units could not be compared by code; AI judgement used")
                    conf = 0.6
                else:
                    verdict, conf = ("complies" if ok else "deviates"), (0.85 if read_from_text else 0.95)
                    reasons.append("numeric check by code")
                    if not ok and op == "==" and "impedance" in req.parameter.lower() and rv:
                        # IEC 60076-1: impedance tolerance +-10% of the declared value (+-7.5% if >= 10%)
                        tol = 0.075 if rv >= 10 else 0.10
                        if abs(pv - rv) <= tol * abs(rv):
                            verdict, conf = "needs_review", 0.6
                            expl = (f"Product impedance {pv:g}% differs from the specified {rv:g}% but is within the "
                                    f"standard tolerance of ±{tol * 100:g}% of the declared value (IEC 60076-1). "
                                    f"Engineer to decide.")
                            reasons.append("within standard impedance tolerance (checked by code)")
        elif req.operator == "one_of" and req.unit and len(numbers_in(req.value_text or "")) >= 2 and \
                to_base(1, req.unit) and (cap := _capability_fact(facts, to_base(1, req.unit)[0])) is not None:
            vals = numbers_in(req.value_text)
            inside = [v for v in vals if within(v, req.unit, cap.value, cap.value_max, cap.unit)]
            if len(inside) == len(vals):
                verdict, conf = "complies", 0.85
                reasons.append(f"all {len(vals)} listed ratings lie inside the offered {cap.value:g}-{cap.value_max:g} "
                               f"{cap.unit}; confirm the ratings on the order")
            else:
                verdict, conf = "needs_review", 0.5
                reasons.append(f"{len(vals) - len(inside)} listed rating(s) outside the offered range")
        elif "volt" in req.parameter.lower() and req.value_text and len(numbers_in(req.value_text)) >= 2 and \
                not _STD_REF.search(f"{req.parameter} {req.value_text}") and "%" not in req.value_text and \
                not re.search(r"\btaps?\b", req.parameter, re.I):   # 'two (2) 2.5% taps' is not a voltage
            need = frozenset(numbers_in(req.value_text))
            # "480VAC or 600VAC" = alternatives; "208Y/120" = one system (a pair)
            alts = (voltage_options(req.value_text) if req.operator == "one_of" or "|" in req.value_text
                    else [need])
            offered = [o for f in facts if _is_voltage_fact(f)   # never a frequency or a test voltage
                       for o in voltage_options(f"{f.value_text or ''} {f.value or ''}")]
            if offered:
                hit = next((ro for ro in alts for o in offered if ro == o or (len(ro) == 1 and ro <= o)), None)
                verdict, conf = ("complies" if hit is not None else "deviates"), 0.9
                reasons.append("voltage options checked by code" + (
                    f"; {'/'.join(f'{x:g}' for x in sorted(hit))} V is an offered configuration (confirm on the order)"
                    if hit is not None and len(alts) > 1 else ""))
            if verdict != "complies":
                cap = _voltage_capability(facts)
                if cap is not None and _maximum_only_mv(cap[0], cap[1], "V"):
                    verdict, conf = "needs_review", 0.5
                    reasons.append(f"catalog maximum only ({cap[1]:g} V) on medium voltage: a person confirms")
                    cap = None
                if cap is not None:
                    inside = any(max(ro) <= cap[1] * 1.0001 and min(ro) >= cap[0] * 0.9999 for ro in alts)
                    verdict, conf = ("complies", 0.85) if inside else ("deviates", 0.85)
                    reasons.append(f"voltage capability {cap[0]:g}-{cap[1]:g} V checked by code"
                                   + ("; confirm the rating on the order" if inside else ""))
        rb = to_base(req.value, req.unit) if numeric else None
        if rb and rb[0] == "voltage_v" and req.operator == "==" and verdict in (None, "deviates", "needs_review") \
                and m.judgement != "deviates":
            for f in facts:
                if any(any(abs(n - rb[1]) < 0.5 or abs(n * 1000 - rb[1]) < 0.5 for n in o if n == max(o))
                       for o in voltage_options(f"{f.value_text or ''} {f.citation.quote}") if len(o) >= 2):
                    # only the SYSTEM (line-to-line, highest) number counts: in '24940GrdY/14400' the 14400 is the
                    # line-to-neutral leg of a 24.94 kV system, not a 14.4 kV rating
                    verdict, conf = "complies", 0.85
                    reasons.append(f"required {req.value:g} {req.unit} is printed as part of the voltage rating "
                                   f"'{(f.value_text or f.citation.quote)[:40]}' (checked by code)")
                    break
        if verdict is None and numeric:  # code could not check the number: the AI may not decide it
            verdict, conf = "needs_review", 0.4
            reasons.append("number requirement not checked by code (no comparable product number)")
        if verdict is None and m.judgement in ("unclear", "complies") and facts:
            codes = _codes(f"{req.value_text or ''} {req.parameter}")
            have = _norm_code(" ".join(f"{f.value_text or ''} {f.citation.quote}" for f in facts
                                       if not _is_optional(f)))   # an option is not what is supplied
            if codes and all(c in have for c in codes):
                verdict, conf = "complies", 0.85
                reasons.append(f"code(s) {', '.join(sorted(codes))} printed on the data sheet (checked by code)")
        if verdict is None and facts and _INSUL.search(f"{req.parameter} {req.citation.quote}") and \
                not re.search(r"\brise\b", f"{req.parameter} {req.citation.quote}", re.I):
            want = _classes(f"{req.value_text or ''} {req.citation.quote}")
            have = _classes(" ".join(f"{f.value_text or ''} {f.citation.quote}" for f in facts))
            if len(want) == 1 and have and all(c in _CLASS_ORDER for c in want | have):
                need = _CLASS_ORDER.index(next(iter(want)))
                ok = [_CLASS_ORDER.index(c) >= need for c in have]
                if all(ok) or not any(ok):
                    reasons.append("insulation class is a minimum (A < E < B < F < H < N), checked by code")
                if all(ok):
                    verdict, conf = "complies", 0.9
                    expl = (f"Insulation class {', '.join(sorted(c[-1].upper() for c in have))} printed; the spec "
                            f"requires at least Class {next(iter(want))[-1].upper()}.")
                elif not any(ok):
                    verdict, conf = "deviates", 0.85
                    expl = (f"Insulation class {', '.join(sorted(c[-1].upper() for c in have))} is below the "
                            f"required Class {next(iter(want))[-1].upper()}.")
                # mixed ('Class H ... Class F' for LV and HV windings): which winding the spec means is read in
                # context by the AI; an AI 'deviates' there already went to review above
        if verdict is None and m.judgement == "deviates" and facts:
            want = _classes(f"{req.value_text or ''} {req.parameter} {req.citation.quote}") | \
                ({f"class {req.value_text.strip().lower()}"} if re.fullmatch(r"\s*[A-HN]\s*", req.value_text or "")
                 and "class" in req.parameter.lower() else set()) | \
                _codes(f"{req.value_text or ''} {req.parameter}")
            have = " ".join(f"{f.value_text or ''} {f.citation.quote}" for f in facts)
            if want and want <= (_classes(have) | _codes(have)):
                verdict, conf = "needs_review", 0.5
                reasons.append(f"AI said deviates, but the required {', '.join(sorted(want))} is printed in the "
                               "linked data sheet text (checked by code): a person confirms which configuration "
                               "is offered")
        if verdict is None and m.judgement == "deviates" and facts and _STD_REF.search(req.value_text or "") and \
                any(_STD_REF.search(f"{f.value_text or ''} {f.citation.quote}") for f in facts):
            verdict, conf = "needs_review", 0.5
            reasons.append("the data sheet cites another standard (checked by code): whether it is equivalent is an "
                           "engineering decision")
            expl = (f"The spec names {req.value_text}; the data sheet cites a different standard "
                    f"('{facts[0].citation.quote[:70]}'). An engineer decides whether it is equivalent. AI note: {m.reason}")
        if verdict is None and m.judgement == "deviates" and "impedance" in req.parameter.lower():
            want = [v for v in ([req.value] if req.value is not None else []) + numbers_in(req.value_text or "") if v < 30]
            have = [v for f in facts for v in ([f.value] if f.value is not None else []) + numbers_in(f.value_text or "")
                    if v < 30]
            for rv in want:
                tol = 0.075 if rv >= 10 else 0.10
                pv = next((x for x in have if abs(x - rv) <= tol * rv), None)
                if pv is not None:
                    verdict, conf = "needs_review", 0.6
                    expl = (f"Product impedance {pv:g}% differs from the specified {rv:g}% but is within the standard "
                            f"tolerance of ±{tol * 100:g}% of the declared value (IEC 60076-1). Engineer to decide.")
                    reasons.append("within standard impedance tolerance (checked by code)")
                    break
        if verdict is None and m.judgement == "deviates" and _PART_NO.search(req.citation.quote) and \
                (why_open := _open_list(req, spec_pages)):
            verdict, conf = "needs_review", 0.5
            reasons.append(f"named part under a basis-of-design spec: {why_open} (checked by code)")
            expl = (f"The spec names a specific part ('{req.citation.quote[:60]}') but {why_open}; another make is a "
                    f"substitution an engineer approves. Judge the rating, not the brand. AI note: {m.reason}")
        if verdict is None and m.judgement == "deviates" and facts and \
                (grades := _silencer_grades(req, facts)) is not None:
            verdict, conf = "needs_review", 0.5
            reasons.append("silencer grades are maker names for attenuation levels (checked by code): an engineer "
                           "compares the attenuation in dB")
            expl = (f"The spec asks for a {grades[0]} grade silencer; the data sheet offers a {grades[1]} one. Grade "
                    f"names differ between makers, so compare the attenuation (dB). AI note: {m.reason}")
        if verdict is None:  # text requirement: AI judgement
            verdict = {"complies": "complies", "deviates": "deviates"}.get(m.judgement, "needs_review")
            conf = 0.75 if verdict == "deviates" else 0.8 if verdict == "complies" else 0.4
            # AI-only text deviations were right only about 4 times in 11 at 0.8-0.85 on a real submittal: lower bucket
            reasons.append("text requirement judged by AI")
        elif verdict == "complies" and m.judgement == "deviates" and "code used the full offered range" in reasons:
            conf = min(conf, 0.85)   # the AI judged one END of an offered range ('up to 35 kV') as the rating itself
            reasons.append("AI read one end of the offered range as the rating; code compares the whole offered range")
        elif m.judgement in ("complies", "deviates") and verdict in ("complies", "deviates") and m.judgement != verdict \
                and any(r.startswith("insulation class is a minimum") for r in reasons):
            conf = min(conf, 0.85)   # every printed class is above (or below) the minimum: no winding can change it
            reasons.append(f"code overrules the AI ({m.judgement}): every printed insulation class was compared")
        elif m.judgement in ("complies", "deviates") and verdict in ("complies", "deviates") and m.judgement != verdict:
            conf = min(conf, 0.5)
            reasons.append(f"code says {verdict} but AI said {m.judgement}")
        elif verdict == "deviates" and numeric and facts and \
                not _same_quantity(req.parameter, (_evidence_fact(m, facts) or facts[0]).parameter) and \
                not _named_in_requirement(req, _evidence_fact(m, facts) or facts[0]) and \
                not _number_names_item(req, m.product_value, _evidence_fact(m, facts) or facts[0]):
            conf = min(conf, 0.5)  # the matched fact may describe a different quantity: a person checks
            ev = _evidence_fact(m, facts) or facts[0]
            reasons.append(f"matched fact '{ev.parameter}' may not be the same quantity as '{req.parameter}'")
        elif read_from_text and verdict == "deviates" and not (
                m.judgement == "deviates" and facts and
                (_same_quantity(req.parameter, (_evidence_fact(m, facts) or facts[0]).parameter) or
                 _named_in_requirement(req, _evidence_fact(m, facts) or facts[0]) or
                 _number_names_item(req, m.product_value, _evidence_fact(m, facts) or facts[0]))):
            conf = min(conf, 0.6)  # a number picked out of printed text may be the wrong number
            reasons.append("deviation based on a number read from printed text: a person confirms")
        elif read_from_text and verdict == "deviates":
            reasons.append("deviation read from printed text, confirmed by the AI on the same quantity")
        elif read_from_text and verdict == "complies" and m.judgement in ("deviates", "missing"):
            conf = min(conf, 0.5)
            reasons.append(f"number read from text; AI did not confirm ({m.judgement})")
        if numeric and facts and cite_ok:
            cfg = _configuration_check(req, facts, sub_pages, verdict)
            if cfg is not None:
                verdict, conf, expl = cfg[0], cfg[1], cfg[2]
                reasons.append(cfg[3])
        tier = _tier_check(req, facts)
        if tier is not None:
            if tier[0] != verdict:
                expl = f"{tier[1][0].upper()}{tier[1][1:]}. AI note: {m.reason}"
            verdict, conf = tier[0], (0.5 if tier[0] == "needs_review" else 0.85)
            reasons.append(f"EPA tier compared as an ordered level (checked by code): {tier[1]}")
        text_judged = "text requirement judged by AI" in reasons
        missing_ids = _missing_ids(req, facts) if (verdict == "complies" or
                                                   (verdict == "deviates" and text_judged)) else set()
        if tier is not None:
            missing_ids = {i for i in missing_ids if not i.startswith("Tier")}   # the tier was compared above
        if missing_ids:
            verdict, conf = "needs_review", 0.5
            expl = (f"The spec names {', '.join(sorted(missing_ids))}; the data sheet does not print it, "
                    f"so compliance cannot be confirmed.")
            reasons.append("standard named in the spec not printed in the data sheet (checked by code)")
        if verdict == "complies" and facts and all(_is_optional(f) for f in facts):
            conf = min(conf, 0.6)
            expl = (expl + " " if expl else "") + "Only offered as an option: confirm it is included in the order."
            reasons.append("met only by an optional feature")

    if verdict == "complies" and m is not None and m.judgement in ("unclear", "missing") and facts and \
            req.value is not None:   # numbers only: an exact code printed on the sheet (Munsell, Dyn11) is its own proof
        ev0 = _evidence_fact(m, facts)
        ka_rating = bool(_SHORT_CIRCUIT.search(f"{req.parameter} {req.citation.quote}")) and ev0 is not None and \
            bool(re.search(r"\d\s*kA\b", f"{ev0.value_text or ''} {ev0.citation.quote}"))   # a kA rating IS one
        if ev0 is not None and not ka_rating and not (_quantity_words(req.parameter) & _quantity_words(ev0.parameter)):
            verdict, conf = "needs_review", 0.5
            reasons.append(f"code's number came from '{ev0.parameter}', which is not the same quantity as "
                           f"'{req.parameter}': a person confirms")
            expl = (f"The only number found is '{ev0.parameter}' ({ev0.citation.quote[:60]}), a different quantity. "
                    f"{m.reason}")

    # Voltage system connection: '12.47 kV Grounded Y' is not met by '12470 V Delta' even though the numbers match.
    if facts and verdict in ("complies", "needs_review") and _is_voltage_req(req):
        need = connection(f"{req.citation.quote} {req.value_text or ''}")
        side = _winding(req.parameter)
        for f in facts:
            if side and _winding(f.parameter) not in (None, side):
                continue   # a fact about the other winding says nothing about this one
            ftxt = f"{f.value_text or ''} {f.citation.quote}"
            if len({o for o in voltage_options(ftxt) if o}) > 1 or re.search(r"up to|through|available|option", ftxt, re.I):
                continue   # a LIST of offered voltages ('24940GrdY/14400 13800'): one entry's connection says nothing
            have = connection(f"{f.parameter} {ftxt}")
            if need and have and need != have and _same_system_voltage(req, f):
                verdict, conf = "deviates", 0.85
                reasons.append(f"connection checked by code: the spec requires {need}, the data sheet states {have}")
                expl = (f"The spec requires a {need} system ('{req.citation.quote[:60]}'); the data sheet states "
                        f"{have} ('{f.citation.quote[:60]}'). The voltage number alone is not enough.")
                break

    # A row of a size table ('impedance 100 kVA', 'run time at 270 gallon tank') for a size the requirement does not
    # name: the AI may have picked the wrong row, so it cannot prove a deviation.
    if verdict == "deviates" and facts:
        req_txt = f"{req.parameter} {req.value_text or ''} {req.citation.quote}".replace(",", "")
        for f in facts:
            mt = _SIZE_ROW.search(f.parameter.replace(",", ""))
            if mt and mt.group(1) not in req_txt:
                verdict, conf = "needs_review", min(conf, 0.5)
                reasons.append(f"the number comes from the '{mt.group(0).strip()}' row of a size table, a size the "
                               f"requirement does not name: a person confirms the row (checked by code)")
                expl = f"Proposed: deviates. {expl} The value read is for {mt.group(0).strip()}; confirm the right row."
                break

    # When code overrules the AI, the explanation must say what code checked (not the AI's contrary sentence).
    _AI_SAYS = {"complies": "complies", "deviates": "deviates", "missing": "missing", "unclear": "needs_review"}
    if m is not None and m.reason and expl == m.reason and verdict in ("complies", "deviates") and \
            _AI_SAYS.get(m.judgement) != verdict:
        code = [x for x in reasons if x.startswith("rule:")] or \
               [x for x in reasons if "by code" in x and x != "numeric check by code"][::-1]   # most specific last
        if code:
            expl = f"Checked by code: {code[0].removeprefix('rule: ')}. (AI note, overruled: {m.reason})"

    ev = _evidence_fact(m, facts) if m is not None else None
    if verdict == "deviates" and ev is not None and ev.value_max is None and \
            _SETTING.search(f"{ev.parameter} {ev.value_text or ''} {ev.citation.quote}"):
        verdict, conf = "needs_review", 0.5
        expl = (f"The data sheet value is only a default setting ('{ev.citation.quote[:80]}'); it can usually be set "
                f"to the required value at commissioning. Ask the supplier to confirm.")
        reasons.append("product value is a default setting, not a product limit (checked by code)")

    # --- Evidence Gate part 2: confidence ------------------------------------
    if "text requirement judged by AI" in reasons and not any(
            "by code" in r for r in reasons[reasons.index("text requirement judged by AI") + 1:]):
        conf = min(conf, 0.8)   # a verdict no code check backs never joins the 0.9+ group
    if not cite_ok:
        conf = min(conf, 0.3)
    passed = cite_ok and conf >= CONFIDENCE_THRESHOLD and verdict != "needs_review"
    if not passed and verdict in ("complies", "deviates", "missing"):
        expl = f"Proposed: {verdict}. {expl}"
        verdict = "needs_review"
    gate = GateResult(citations_verified=cite_ok, confidence=round(conf, 2), passed=passed, reasons=reasons)
    return Finding(requirement=req, product_fact=_evidence_fact(m, facts), verdict=verdict,
                   explanation=expl.strip(), gate=gate)


def _val(r: Requirement) -> str:
    return (r.value_text or "") if r.value is None else f"{r.value:g} {r.unit or ''}".strip()


# Dimensionless indices: the sheet may write "TIF < 50%" for "TIF shall be less than 50"; it is the same number.
_INDEX = re.compile(r"\bTIF\b|telephone influence|\bTHF\b|telephone harmonic|\bTHD\b|harmonic (?:distortion|factor)|"
                    r"\bpower factor\b", re.I)


_KIND_WORDS = {
    "generator": r"generator|gen-?set|\bd\.?\s?g\.?\b|\bdg\b|engine|alternator",
    "transformer": r"transformer",
    "switchgear": r"switchgear|switchboard|\bpanel|breaker|\bmccb|\bacb|\bvcb|\bsfu|switch\s*fuse|feeder\s*pillar|"
                  r"capacitor|bus\s*bar",
}
_NOBODY = r"\bups\b|bus\s*duct|bus\s*trunking|\blift\b|elevator|chiller"   # pumps, lights: often part of the set


def _other_equipment(req: Requirement, kind: Optional[str]) -> bool:
    """Long tenders (IIT Kanpur: 600 requirements) mix many items. A requirement whose NAME is about other
    equipment ('approved makes for DG set engine', 'capacitor supply voltage') - or whose sentence starts with it
    ('The switchgear shall be finished...') - is not checked against a transformer or switchboard data sheet."""
    if kind not in _KIND_WORDS:
        return False
    own = re.compile(_KIND_WORDS[kind], re.I)
    # a generator set carries its own breakers and control panel: only clearly separate switchgear counts there
    gen_others = r"switchgear|switchboard|feeder\s*pillar|capacitor|\bsfu|switch\s*fuse"
    words = [(gen_others if k == "switchgear" and kind == "generator" else w)
             for k, w in _KIND_WORDS.items() if k != kind]
    others = re.compile("|".join(words + [_NOBODY]), re.I)
    name = req.parameter
    if own.search(name) or own.search(req.value_text or ""):
        return False
    if others.search(name):
        return True
    subj = re.match(r"\s*(?:the|all|each|a|an)?\s*([\w/ .-]{0,40}?)\s+(?:shall|will|should|must)\b",
                    req.citation.quote, re.I)
    return bool(subj and others.search(subj.group(1)) and not own.search(subj.group(1)))


_STD_REF = re.compile(r"\b(?:IS|IEC|EN|BS|UL|ANSI|IEEE|NEMA|NFPA|DIN|CSA|ISO)\s*[:\-/]?\s*[A-Z]{0,3}\s*\d{2,}|"
                      r"\bstandard\b|\bcomplian|\bconform", re.I)
_TEST_V = re.compile(r"dielectric|withstand|\btest|impulse|\bbil\b|hi-?pot|power frequency", re.I)


def _is_test_voltage(param: str) -> bool:
    """'dielectric test voltage', 'impulse withstand voltage', 'BIL' - not 'short-circuit withstand' (a current)."""
    return bool(_TEST_V.search(param) and re.search(r"volt|\bkv\b|\bbil\b|impulse|dielectric|hi-?pot", param, re.I))


def _is_voltage_fact(f: ProductFact) -> bool:
    b = to_base(1, f.unit) if f.unit else None
    named = re.search(r"\bvolt|\bkv\b", f"{f.parameter} {f.value_text or ''}", re.I)
    return bool((b and b[0] == "voltage_v") or (named and not (b and b[0] != "voltage_v"))) \
        and not _is_test_voltage(f.parameter)


def _is_voltage_req(req: Requirement) -> bool:
    b = to_base(1, req.unit) if req.unit else None
    return bool((b and b[0] == "voltage_v") or re.search(r"\bvoltage|\bvolts?\b|\bkv\b", req.parameter, re.I))


_SIZE_ROW = re.compile(r"(?:\bat\s+|\bfor\s+)?(\d+(?:\.\d+)?)\s*(?:kva|mva|kw|gallons?|gal\b|litres?|liters?)\b", re.I)
_INSUL = re.compile(r"insulat", re.I)
_CLASS_ORDER = ["class a", "class e", "class b", "class f", "class h", "class n"]
_CLASS_RX = re.compile(r"\bclass\s*[:\-–]?\s*([A-HN]|I{1,3})\b(?!\s*(?:\d|kv|v\b))", re.I)
_CLASS_AFTER = re.compile(r"\b([A-HN])\s+class\b", re.I)   # 'H class with temp. rise to that of class H'


def _classes(text: str | None) -> set[str]:
    """Insulation/temperature class letters: 'Insulation Class: H' -> {'class h'}; 'H class' -> {'class h'};
    'Class 1 Div 2' -> no letter."""
    t = text or ""
    return {f"class {c.lower()}" for c in _CLASS_RX.findall(t) + _CLASS_AFTER.findall(t)}


def _system_volts(value, unit, text) -> float | None:
    """Line-to-line system voltage in V: the requirement's value, else the HIGHEST number printed
    ('12.47GrdY/7.2kV' -> 12470; '24940GrdY/14400' -> 24940)."""
    b = to_base(value, unit) if value is not None else None
    if b and b[0] == "voltage_v":
        return b[1]
    nums = numbers_in(text)
    if not nums:
        return None
    n = max(nums)
    # '12.47 kV' -> 12470; '138 kV' -> 138000; but in 'HV 12470D 95 kV BIL' the kV belongs to the BIL: 12470 stays
    return n * 1000 if n < 100 or (n < 1000 and re.search(r"\bkv", text or "", re.I)) else n


def _same_system_voltage(req: Requirement, f: ProductFact) -> bool:
    """The connection check only counts when both sides talk about the SAME system voltage. '14,400 V Delta'
    vs '24940GrdY/14400' is a different system (14400 is only its line-to-neutral leg) -> not this check."""
    rv = _system_volts(req.value, req.unit, req.value_text or req.citation.quote)
    fv = _system_volts(f.value, f.unit, f.value_text or f.citation.quote)
    return bool(rv and fv and abs(rv - fv) <= 0.01 * rv)


def _winding(text: str) -> str | None:
    t = (text or "").lower()
    hv = bool(re.search(r"\bprimary|\bhv\b|high[- ]voltage|\bh\.v\.", t))
    lv = bool(re.search(r"\bsecondary|\blv\b|low[- ]voltage|\bl\.v\.", t))
    return "hv" if hv and not lv else "lv" if lv and not hv else None


_QTY_SKIP = {"temper", "rated", "rating", "maximu", "minimu", "allowa", "value", "level", "nomina", "capaci",
             "capabi", "for", "the", "and", "with", "per", "unit", "system", "standa"}


def _quantity_words(text: str) -> set[str]:
    """Distinctive word stems that say WHICH quantity ('radiator', 'ambient' vs 'combustion', 'inlet')."""
    words = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
             for w in re.findall(r"[a-z]+", (text or "").lower())]          # 'taps' = 'tap'
    return {w[:6] for w in words if len(w) >= 3} - _QTY_SKIP


def _same_index_units(r: Requirement, m, facts: list[ProductFact]):
    """Drop a stray '%' on one side of a dimensionless index so code can compare the numbers."""
    def clean(u):   # an index name used as its own unit ('TIF') is no unit
        u = (u or "").strip()
        return "" if u.upper() in ("TIF", "THF", "THD", "PF", "INDEX") else u
    units = {clean(x) for x in [r.unit, getattr(m, "product_unit", None)] + [f.unit for f in facts]}
    if not units <= {"", "%"}:
        return r, m, facts
    r = r.model_copy(update={"unit": "%"})
    if m is not None:
        m = m.model_copy(update={"product_unit": "%" if m.product_value is not None else m.product_unit})
    facts = [f.model_copy(update={"unit": "%"}) if f.value is not None else f for f in facts]
    return r, m, facts


def _spec_contradictions(reqs: list[Requirement]) -> dict[str, Requirement]:
    """Two '==' requirements with the same parameter but different values (e.g. '1 x' vs '2 x 2250 kVA
    DG sets'): the spec contradicts itself, so neither can be checked without a person."""
    out: dict[str, Requirement] = {}
    for i, a in enumerate(reqs):
        for b in reqs[i + 1:]:
            if a.operator == b.operator == "==" and _norm_text(a.parameter) == _norm_text(b.parameter) \
                    and a.value is not None and b.value is not None and a.value != b.value \
                    and _norm_text(a.unit) == _norm_text(b.unit):
                out.setdefault(a.req_id, b)
                out.setdefault(b.req_id, a)
    return out


def _garbled_evidence(fact: ProductFact | None, sub_pages: list[Page], verdict: str) -> Optional[int]:
    """The page number when a verdict rests on an unreadable text layer: the cited page is garbled and vision did
    not read it (any verdict), or the cited line itself is run-together letters (a deviation: a name or maker read
    from it, e.g. 'CREATEDBYMAKER.ITWASDISCLOSEDIN', cannot prove a different maker)."""
    if fact is None or verdict not in ("complies", "deviates"):
        return None
    pg = next((p for p in sub_pages if p.page == fact.citation.page), None)
    if pg is not None and pg.garbled and not pg.from_image:
        return pg.page
    if verdict == "deviates" and garbled_tokens(fact.citation.quote):
        return fact.citation.page
    return None


def unreadable_report(spec_path, submittal_path, model, error: Exception) -> ComplianceReport:
    """A spec or submittal that cannot be read (not a PDF, empty, a scan without vision, a broken file): one
    needs_review finding that says which file and why, so the result is clean and a person takes over."""
    which = Path(submittal_path).name
    try:
        read_pdf(spec_path)
    except Exception:
        which = Path(spec_path).name
    reason = str(error).split(": ", 1)[-1][:160] or type(error).__name__
    req = Requirement(req_id="R1", parameter="document could not be read", operator="present",
                      value_text=which, citation=Citation(doc_id=which, page=1, quote=""))
    f = Finding(requirement=req, verdict="needs_review",
                explanation=f"Could not read {which}: {reason}. Nothing was checked; a person reviews this document.",
                gate=GateResult(citations_verified=False, confidence=0.0, passed=False,
                                reasons=["document could not be read (checked by code)"]))
    return ComplianceReport(spec_doc=Path(spec_path).name, submittal_doc=Path(submittal_path).name,
                            model_number=model, findings=[f], counts={"needs_review": 1, "unreadable_documents": 1})


def check_submittal(spec_path: str | Path, submittal_path: str | Path, model: str | None = None,
                    llm: LLM | None = None) -> ComplianceReport:
    """S1 end to end: extract both documents, match, decide, gate."""
    llm = llm or LLM()
    from speccheck import pdf_reader
    pdf_reader.VISION_LLM = llm   # picture pages are read with the run's own LLM, so their cost is counted
    try:
        spec_pages, sub_pages = read_pdf(spec_path), _load(submittal_path, model, submittal=True)
    except Exception as e:   # a file nobody can read is reported and sent to a person, never a crash
        return unreadable_report(spec_path, submittal_path, model, e)
    spec = extract_spec(spec_path, llm, equipment_of(sub_pages))
    sub = extract_submittal(submittal_path, llm, model)
    from speccheck import s1_pages
    judged: list[ProductFact] = []   # page judge: one cited fact per judged requirement (S1_JUDGE=pages)
    if s1_pages.enabled():
        matches, judged = s1_pages.judge(llm, spec, sub, sub_pages, Path(submittal_path).name, equipment_of(sub_pages),
                                         len(sub.facts), spec_pages, model)
    else:
        matches = _second_look(llm, spec, sub, _match(llm, spec, sub))
    pool = sub.facts + judged   # what match fact ids point to; the passes over all facts still read sub.facts only

    extra = _find_model_list(spec_path, spec_pages, llm, spec.requirements)
    if extra:
        spec.requirements.append(extra)
    model_fact = _model_fact(model or sub.model_number, sub_pages)
    maker_fact = _model_fact(_maker_word(sub.manufacturer), sub_pages)
    if maker_fact:
        maker_fact.parameter, maker_fact.value_text = "manufacturer", sub.manufacturer
    from speccheck.s1_docrules import (ORDER_REASONS, apply_doc_rules, breaker_percent_requirements,
                                       exception_findings, is_alternate_only, warranty_start_requirements)
    from speccheck.s1_evidence import (Lines, apply_evidence_rules, standard_requirements,
                                       voltage_line_requirements)
    kind = equipment_of(sub_pages)
    own_spec = scope_pages(spec_pages, kind)[0]
    # parts of a spec sentence no extracted requirement holds, added by code (decided by the document rules)
    derived = warranty_start_requirements(spec.requirements, spec_pages, Path(spec_path).name) + \
        breaker_percent_requirements(spec.requirements, spec_pages, Path(spec_path).name)
    derived += standard_requirements(spec.requirements + derived, own_spec, Path(spec_path).name)
    derived += voltage_line_requirements(spec.requirements + derived, own_spec, Path(spec_path).name)
    for i, r in enumerate(derived, len(spec.requirements) + 1):
        r.req_id = f"R{i}"
    spec.requirements += derived
    derived_ids = {r.req_id for r in derived}
    alternate = {r.req_id for r in spec.requirements if is_alternate_only(r, spec_pages)}
    contradictions = _spec_contradictions([r for r in spec.requirements if r.req_id not in alternate])
    basis_only = {r.req_id for r in spec.requirements
                  if r.value is None and re.fullmatch(r"\s*(standby|prime|continuous)(\s+(power|rating))?\s*",
                                                      r.value_text or "", re.I)
                  and any(o.req_id != r.req_id and o.citation.quote == r.citation.quote and o.value is not None
                          and (to_base(1, o.unit) or ("",))[0] in ("power_kw", "apparent_kva")
                          for o in spec.requirements)}
    other = {r.req_id for r in spec.requirements if _other_equipment(r, kind)}
    lines, unread = Lines(sub_pages), unread_pages(sub_pages)
    if other:
        print(f"  [S1] {len(other)} requirement(s) are about other equipment than the submitted {kind}: not checked")
    findings = []
    for r in spec.requirements:
        if r.req_id in basis_only or r.req_id in other:   # 'standby' basis is checked inside the kW rating requirement of the same sentence
            continue
        if _is_model_list(r):
            findings.append(_decide_model_list(r, model_fact, spec_pages, sub_pages, maker_fact))
            continue
        m = matches.get(r.req_id)
        ids = [i for i in (m.fact_ids if m else []) if 0 <= i < len(pool)]
        facts_r = [pool[i] for i in ids]
        set_aside = 0
        if len(facts_r) > 1:   # one unverifiable extra quote should not block a row that a verified quote supports
            ok = [x for x in facts_r if verify_citation(x.citation, sub_pages).verified]
            if ok and len(ok) < len(facts_r):
                set_aside, facts_r = len(facts_r) - len(ok), ok
                m = m.model_copy(update={"fact_ids": [i for i in ids if pool[i] in ok]})
        rdim = to_base(1, r.unit) if r.unit else None
        if rdim and r.value_max is None and _capability_fact(facts_r, rdim[0]) is None:
            cap_all = _capability_fact(sub.facts, rdim[0])
            if cap_all is not None and _same_quantity(r.parameter, cap_all.parameter):
                facts_r = facts_r + [cap_all]   # an offered range applies to every requirement of that kind
        if _INDEX.search(f"{r.parameter} {r.citation.quote}"):
            r, m, facts_r = _same_index_units(r, m, facts_r)
        f = _decide(r, m, facts_r, spec_pages, sub_pages)
        f = apply_doc_rules(r, f, facts_r, sub.facts, sub_pages, spec_pages, model or sub.model_number,
                            Path(submittal_path).name)
        f = apply_evidence_rules(r, f, facts_r, sub.facts, sub_pages, lines, unread)
        if r.req_id in derived_ids and m is None and f.verdict == "needs_review" and f.product_fact is None:
            f.explanation = (f"Added by code from the spec sentence ('{r.citation.quote[:80]}'); no line in the "
                             f"submittal could be compared with it by code. A person checks it.")
            f.gate.reasons.append("requirement added by code from the spec sentence; not decided by code")
        if set_aside:
            f.gate.reasons.append(f"{set_aside} linked quote(s) not found on the page were set aside")
        from_order = any(x in ORDER_REASONS for x in f.gate.reasons)   # the order itself: an unselected option is not the offer
        if f.verdict == "deviates" and "numeric check by code" not in f.gate.reasons and not from_order and \
                (opt := _optional_evidence(r, sub.facts)) is not None:
            f.verdict = "needs_review"
            f.explanation = (f"The standard version differs, but the sheet offers this as an option "
                             f"('{opt.citation.quote[:80]}'): confirm the option is ordered. {f.explanation}")
            f.gate.passed, f.gate.confidence = False, 0.5
            f.gate.reasons.append("required variant offered as an option (found by code)")
        if f.verdict == "missing" and (opt := _optional_evidence(r, sub.facts)) is not None:
            f.verdict, f.product_fact = "needs_review", opt
            f.explanation = (f"The data sheet offers this only as an option ('{opt.citation.quote[:80]}'): "
                             f"confirm it is included in the order.")
            f.gate.passed, f.gate.confidence = False, 0.5
            f.gate.reasons.append("only offered as an option (found by code)")
        if r.req_id in contradictions:
            other = contradictions[r.req_id]
            f.explanation = (f"The spec states different values for this: {_val(r)} (p.{r.citation.page}) and "
                             f"{_val(other)} (p.{other.citation.page}). Engineer to confirm which applies. "
                             + (f"Proposed: {f.verdict}." if f.verdict != "needs_review" else ""))
            f.verdict = "needs_review"
            f.gate.passed = False
            f.gate.reasons.append("spec contradicts itself (checked by code)")
        findings.append(f)

    # the submittal's own exceptions to the specification (may add requirements the first read missed)
    findings += exception_findings(spec.requirements, findings, scope_pages(spec_pages, kind)[0], sub_pages,
                                   Path(submittal_path).name, len(spec.requirements) + 1)

    pictures = {("sub", p.page) for p in sub_pages if p.from_image} | {("spec", p.page) for p in spec_pages
                                                                         if p.from_image}
    for f in findings:   # evidence read from a picture page is marked, and never carries top confidence
        hits = ([f"data sheet p.{f.product_fact.citation.page}"] if f.product_fact and
                ("sub", f.product_fact.citation.page) in pictures else []) + \
               ([f"spec p.{f.requirement.citation.page}"] if ("spec", f.requirement.citation.page) in pictures else [])
        if hits:
            f.gate.reasons.append(f"read from image ({', '.join(hits)} is a picture, read by Claude vision)")
            f.gate.confidence = min(f.gate.confidence, 0.75)

    for f in findings:   # C9: a text layer nobody can read never proves anything
        n = _garbled_evidence(f.product_fact, sub_pages, f.verdict)
        if n is not None:
            was = f.verdict
            f.verdict = "needs_review"
            f.explanation = (f"Text layer unreadable on page {n} ('{f.product_fact.citation.quote[:50]}'): the "
                             f"{'name' if 'acceptable' in ' '.join(f.gate.reasons) else 'value'} cannot be read "
                             f"reliably. Proposed: {was}. {f.explanation}")
            f.gate.passed, f.gate.confidence = False, min(f.gate.confidence, 0.5)
            f.gate.reasons.append(f"text layer unreadable on page {n} (checked by code)")

    if unread:   # a page nobody read may hold the item: never conclude "not in the submittal"
        print(f"  [S1] {Path(submittal_path).name}: pages not read: {page_list(unread)}")
        for f in findings:
            if f.verdict == "missing":
                f.verdict = "needs_review"
                f.explanation = (f"Not concluded missing: submittal pages {page_list(unread)} were not read "
                                 f"(pictures beyond the vision cap or not readable). {f.explanation}")
                f.gate.passed, f.gate.confidence = False, min(f.gate.confidence, 0.5)
                f.gate.reasons.append("submittal pages not read: missing not concluded")

    if s1_pages.enabled():
        mt = llm.meta
        print(f"  [S1 pages] {Path(submittal_path).name}: AI use for this pair: {mt.llm_calls} calls, "
              f"{mt.input_tokens:,} in / {mt.output_tokens:,} out tokens, ${mt.cost_usd:.4f}")

    counts: dict[str, int] = {}
    for f in findings:
        counts[f.verdict] = counts.get(f.verdict, 0) + 1
    counts["citations_blocked"] = sum(1 for f in findings if not f.gate.citations_verified)
    if unread:
        counts["pages_not_read"] = len(unread)
    return ComplianceReport(spec_doc=Path(spec_path).name, submittal_doc=Path(submittal_path).name,
                            vendor=sub.manufacturer, model_number=sub.model_number or model,
                            findings=findings, counts=counts)
