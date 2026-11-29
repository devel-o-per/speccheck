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
from speccheck.pdf_reader import Page, chunk_pages, is_scanned, pages_to_prompt, read_pdf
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

def _load(path: str | Path) -> list[Page]:
    pages = read_pdf(path)
    if is_scanned(pages):
        raise ValueError(f"{Path(path).name} looks like a scanned (image-only) PDF; out of scope for now.")
    return pages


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
    for i, r in enumerate(merged, 1):
        r.req_id = f"R{i}"
    return SpecExtraction(equipment_type=equipment, spec_style=style, requirements=merged)


_CONTRACTOR = re.compile(
    r"\b(test|tests|testing|load bank|spare parts?|training|instruct\w*|submittals?|installation|installed|"
    r"field|start-?up|commissioning|measuring instrument|drawings?|manuals?|delivery|shipping|warranty administration)\b")
_PRODUCT_RATING = re.compile(r"\b(voltage|kv|withstand|impulse|bil|dielectric)\b")


def _is_contractor_item(r) -> bool:
    """Contractor duties (tests, training, spare parts, submittals) are not product properties a data
    sheet can confirm. Kept out of S1. Ratings like 'impulse test voltage' are kept."""
    p = r.parameter.lower()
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
            "of the parameter (e.g. \"C60D6C standby rating 60 hz\").\n")


_PLACEHOLDERS = {"", "unknown", "not stated", "not printed", "none", "null", "n/a", "na", "not specified", "various"}


def _real(text: str | None) -> str | None:
    """The AI sometimes fills '<UNKNOWN>' or 'not stated' instead of leaving a field empty."""
    t = (text or "").strip()
    return None if t.strip("<>[]() .").lower() in _PLACEHOLDERS else t


def extract_submittal(path: str | Path, llm: LLM | None = None, model: str | None = None) -> SubmittalExtraction:
    """Read a whole product data sheet PDF and return one de-duplicated list of product facts.
    model = the model the vendor actually submitted (data sheets often cover a whole series)."""
    llm = llm or LLM()
    pages = _load(path)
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
from speccheck.schemas import ComplianceReport, Finding, GateResult, ProductFact, Requirement  # noqa: E402
from speccheck.units import (compare, fractions_to_decimals, mva_to_ka, numbers_in, split_unit_lists,  # noqa: E402
                             to_base, upper_limit_covers, voltage_options, within)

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
        allw = name | _key_words(r.value_text or "")
        rd = to_base(1, r.unit) if r.unit else None
        same_dim = {i for i, f in enumerate(sub.facts)
                    if rd and rd[0] != "count" and (to_base(1, f.unit) or ("",))[0] == rd[0]}
        cands = [i for i, fw in enumerate(fact_words) if (name & fw) or len(allw & fw) >= 2 or i in same_dim][:8]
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


def _value_is_printed(m: _Match, facts: list[ProductFact]) -> bool:
    """The AI's product number must be printed in the matched facts (value, text or quote)."""
    if m.product_value is None:
        return True
    printed = set()
    for f in facts:
        for x in (f.value, f.value_max):
            if x is not None:
                printed.add(round(x, 6))
        printed.update(round(n, 6) for n in numbers_in(fractions_to_decimals(f"{f.value_text or ''} {f.citation.quote}")))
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
_ALWAYS_MIN = re.compile(r"efficiency|\bbil\b|basic\s+(?:lightning\s+)?impulse|insulation\s+resistance", re.I)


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
        if _ALWAYS_MAX.search(req.parameter) and op != "<=":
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
              {"overshoot", "rise", "surge"}, {"dip", "drop", "sag"}]   # "voltage overshoot" = "voltage rise" on test sheets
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
    hr, hf = _head(req_param), _head(fact_param)
    if not hr or not hf or hr == hf:
        return True
    words_r, words_f = set(_norm_text(req_param).split()), set(_norm_text(fact_param).split())
    if hr in words_f or hf in words_r:
        return True
    return any(hr in g and hf in g for g in _SAME_KIND)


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
        # "4-cycle", "4 pole": the number sits before the word with a hyphen
        if rd[0] == "count" and req.unit:
            word = re.escape(req.unit.lower().strip().rstrip("s"))
            for mt in re.finditer(rf"(\d+)\s*-\s*{word}s?\b", text.lower()):
                cands.append((float(mt.group(1)), None, req.unit, "text"))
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


def _is_site_condition(req: Requirement) -> bool:
    """Ambient temperature, altitude/elevation...: the spec states the SITE, the product states its LIMIT."""
    return req.operator in ("range", "==", "<=", ">=") and any(w in req.parameter.lower() for w in _SITE_WORDS)


# Identifiers of standards/regulations. If the spec names one, the data sheet must print it.
_ID_PATTERNS = [
    (re.compile(r"\bsubpart\s+([a-z]{1,5})\b", re.I), lambda g: f"Subpart {g[0].upper()}"),
    (re.compile(r"\b(\d+)\s*cfr\s*,?\s*(?:part\s*)?(\d+)", re.I), lambda g: f"{g[0]} CFR {g[1]}"),
    (re.compile(r"\b(ul|nfpa|ieee|ansi|nema|iec|csa|iso|astm)\s*[-:]?\s*([a-z]{0,3})\s*(\d+)", re.I),
     lambda g: f"{g[0].upper()} {g[1].upper()}{g[2]}".replace("  ", " ")),
    (re.compile(r"\bIS\s*[-:]?\s*(\d{3,5})\b"), lambda g: f"IS {g[0]}"),  # Indian Standard (upper case only)
    (re.compile(r"\btier\s*(\d)\b", re.I), lambda g: f"Tier {g[0]}"),
]
_COMPLIANCE_WORDS = ("standard", "listing", "listed", "emission", "certif", "complian", "code", "regulation")


def _standard_ids(text: str | None) -> set[str]:
    """'40 CFR Part 60, Subpart IIII' -> {'40 CFR 60', 'Subpart IIII'}; 'Listed to UL2200' -> {'UL 2200'}."""
    ids = set()
    for pat, fmt in _ID_PATTERNS:
        for g in pat.findall(text or ""):
            ids.add(fmt(g if isinstance(g, tuple) else (g,)))
    return ids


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
as printed, separated by "|" (e.g. "Bobcat PG70|Generac MDG75DF4|Cummins C60D6C"), citation = the line that introduces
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
    """'Cummins Power Generation' -> 'Cummins' (the word printed on the sheet's lines)."""
    words = [w for w in re.findall(r"[A-Za-z]{3,}", manufacturer or "")
             if w.lower() not in {"power", "generation", "inc", "ltd", "limited", "company", "corp", "the", "and"}]
    return words[0] if words else None


def _is_model_list(req: Requirement) -> bool:
    p = req.parameter.lower()
    return req.operator == "one_of" and any(w in p for w in ("manufacturer", "model", "make"))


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
    if not cite_ok:
        conf = min(conf, 0.3)
        reasons.append("citation not verified")
    passed = cite_ok and conf >= CONFIDENCE_THRESHOLD and verdict != "needs_review"
    if not passed and verdict != "needs_review":
        expl, verdict = f"Proposed: {verdict}. {expl}", "needs_review"
    return Finding(requirement=req, product_fact=model_fact, verdict=verdict, explanation=expl,
                   gate=GateResult(citations_verified=cite_ok, confidence=conf, passed=passed, reasons=reasons))


def _decide(req: Requirement, m: Optional[_Match], facts: list[ProductFact],
            spec_pages: list[Page], sub_pages: list[Page]) -> Finding:
    reasons: list[str] = []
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
                    ok = compare(op, rv, rmax, runit, pv, pmax, m.product_unit)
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
        elif "volt" in req.parameter.lower() and req.value_text and len(numbers_in(req.value_text)) >= 2:
            need = frozenset(numbers_in(req.value_text))
            # "480VAC or 600VAC" = alternatives; "208Y/120" = one system (a pair)
            alts = (voltage_options(req.value_text) if req.operator == "one_of" or "|" in req.value_text
                    else [need])
            offered = [o for f in facts for o in voltage_options(f"{f.value_text or ''} {f.value or ''}")]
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
                if any(any(abs(n - rb[1]) < 0.5 or abs(n * 1000 - rb[1]) < 0.5 for n in o)
                       for o in voltage_options(f"{f.value_text or ''} {f.citation.quote}") if len(o) >= 2):
                    verdict, conf = "complies", 0.85
                    reasons.append(f"required {req.value:g} {req.unit} is printed as part of the voltage rating "
                                   f"'{(f.value_text or f.citation.quote)[:40]}' (checked by code)")
                    break
        if verdict is None and numeric:  # code could not check the number: the AI may not decide it
            verdict, conf = "needs_review", 0.4
            reasons.append("number requirement not checked by code (no comparable product number)")
        if verdict is None and m.judgement in ("unclear", "complies") and facts:
            codes = _codes(f"{req.value_text or ''} {req.parameter}")
            have = _norm_code(" ".join(f"{f.value_text or ''} {f.citation.quote}" for f in facts))
            if codes and all(c in have for c in codes):
                verdict, conf = "complies", 0.85
                reasons.append(f"code(s) {', '.join(sorted(codes))} printed on the data sheet (checked by code)")
        if verdict is None:  # text requirement: AI judgement
            verdict = {"complies": "complies", "deviates": "deviates"}.get(m.judgement, "needs_review")
            conf = 0.8 if verdict != "needs_review" else 0.4
            reasons.append("text requirement judged by AI")
        elif verdict == "complies" and m.judgement == "deviates" and "code used the full offered range" in reasons:
            conf = min(conf, 0.85)   # the AI judged one END of an offered range ('up to 35 kV') as the rating itself
            reasons.append("AI read one end of the offered range as the rating; code compares the whole offered range")
        elif m.judgement in ("complies", "deviates") and verdict in ("complies", "deviates") and m.judgement != verdict:
            conf = min(conf, 0.5)
            reasons.append(f"code says {verdict} but AI said {m.judgement}")
        elif verdict == "deviates" and numeric and facts and \
                not _same_quantity(req.parameter, (_evidence_fact(m, facts) or facts[0]).parameter):
            conf = min(conf, 0.5)  # the matched fact may describe a different quantity: a person checks
            ev = _evidence_fact(m, facts) or facts[0]
            reasons.append(f"matched fact '{ev.parameter}' may not be the same quantity as '{req.parameter}'")
        elif read_from_text and verdict == "deviates" and not (
                m.judgement == "deviates" and facts and
                _same_quantity(req.parameter, (_evidence_fact(m, facts) or facts[0]).parameter)):
            conf = min(conf, 0.6)  # a number picked out of printed text may be the wrong number
            reasons.append("deviation based on a number read from printed text: a person confirms")
        elif read_from_text and verdict == "deviates":
            reasons.append("deviation read from printed text, confirmed by the AI on the same quantity")
        elif read_from_text and verdict == "complies" and m.judgement in ("deviates", "missing"):
            conf = min(conf, 0.5)
            reasons.append(f"number read from text; AI did not confirm ({m.judgement})")
        text_judged = "text requirement judged by AI" in reasons
        missing_ids = _missing_ids(req, facts) if (verdict == "complies" or
                                                   (verdict == "deviates" and text_judged)) else set()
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


def check_submittal(spec_path: str | Path, submittal_path: str | Path, model: str | None = None,
                    llm: LLM | None = None) -> ComplianceReport:
    """S1 end to end: extract both documents, match, decide, gate."""
    llm = llm or LLM()
    spec_pages, sub_pages = read_pdf(spec_path), read_pdf(submittal_path)
    spec = extract_spec(spec_path, llm, equipment_of(sub_pages))
    sub = extract_submittal(submittal_path, llm, model)
    matches = _second_look(llm, spec, sub, _match(llm, spec, sub))

    extra = _find_model_list(spec_path, spec_pages, llm, spec.requirements)
    if extra:
        spec.requirements.append(extra)
    model_fact = _model_fact(model or sub.model_number, sub_pages)
    maker_fact = _model_fact(_maker_word(sub.manufacturer), sub_pages)
    if maker_fact:
        maker_fact.parameter, maker_fact.value_text = "manufacturer", sub.manufacturer
    from speccheck.s1_docrules import apply_doc_rules, is_alternate_only
    alternate = {r.req_id for r in spec.requirements if is_alternate_only(r, spec_pages)}
    contradictions = _spec_contradictions([r for r in spec.requirements if r.req_id not in alternate])
    basis_only = {r.req_id for r in spec.requirements
                  if r.value is None and re.fullmatch(r"\s*(standby|prime|continuous)(\s+(power|rating))?\s*",
                                                      r.value_text or "", re.I)
                  and any(o.req_id != r.req_id and o.citation.quote == r.citation.quote and o.value is not None
                          and (to_base(1, o.unit) or ("",))[0] in ("power_kw", "apparent_kva")
                          for o in spec.requirements)}
    findings = []
    for r in spec.requirements:
        if r.req_id in basis_only:   # 'standby' basis is checked inside the kW rating requirement of the same sentence
            continue
        if _is_model_list(r):
            findings.append(_decide_model_list(r, model_fact, spec_pages, sub_pages, maker_fact))
            continue
        m = matches.get(r.req_id)
        ids = [i for i in (m.fact_ids if m else []) if 0 <= i < len(sub.facts)]
        facts_r = [sub.facts[i] for i in ids]
        set_aside = 0
        if len(facts_r) > 1:   # one unverifiable extra quote should not block a row that a verified quote supports
            ok = [x for x in facts_r if verify_citation(x.citation, sub_pages).verified]
            if ok and len(ok) < len(facts_r):
                set_aside, facts_r = len(facts_r) - len(ok), ok
                m = m.model_copy(update={"fact_ids": [i for i in ids if sub.facts[i] in ok]})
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
        if set_aside:
            f.gate.reasons.append(f"{set_aside} linked quote(s) not found on the page were set aside")
        if f.verdict == "deviates" and "numeric check by code" not in f.gate.reasons and \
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

    counts: dict[str, int] = {}
    for f in findings:
        counts[f.verdict] = counts.get(f.verdict, 0) + 1
    counts["citations_blocked"] = sum(1 for f in findings if not f.gate.citations_verified)
    return ComplianceReport(spec_doc=Path(spec_path).name, submittal_doc=Path(submittal_path).name,
                            vendor=sub.manufacturer, model_number=sub.model_number or model,
                            findings=findings, counts=counts)