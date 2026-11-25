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

Do NOT extract items that only appear in a list of referenced standards (e.g. under "REFERENCES" or
"Reference Standards", where a standard is only named). Extract a standard only where the text says the
product shall comply with it, be listed to it, or be built to it.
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
Only extract facts that have a value. Skip headings or labels with no value next to them.
If a feature or listing is described as optional, "available", "option" or "consult factory", put "optional"
at the start of the parameter (e.g. "optional UL 2200 listing"), so it is not mistaken for standard equipment.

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


def _same_item(a, b) -> bool:
    """True if two extracted items state the same requirement/fact in different words.
    Conservative: different values are never merged; similar values merge only when
    the parameters are near-identical, or both are 'present' standards/listings."""
    pa, pb = _norm_text(a.parameter), _norm_text(b.parameter)
    param_sim = SequenceMatcher(None, pa, pb).ratio()
    op_a, op_b = getattr(a, "operator", None), getattr(b, "operator", None)
    if op_a != op_b:
        return False
    if a.value is not None or b.value is not None:
        same_val = (a.value == b.value and a.value_max == b.value_max
                    and _norm_text(a.unit) == _norm_text(b.unit))
        return same_val and param_sim >= 0.85
    ta, tb = _norm_text(a.value_text), _norm_text(b.value_text)
    if not ta or not tb:
        return param_sim >= 0.95 and ta == tb
    contained = ta in tb or tb in ta
    if ta == tb and (param_sim >= 0.85 or op_a == "present"):
        return True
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


def extract_spec(path: str | Path, llm: LLM | None = None) -> SpecExtraction:
    """Read a whole spec PDF and return one de-duplicated, numbered list of requirements."""
    llm = llm or LLM()
    pages = _load(path)
    doc_id = Path(path).name
    parts = _run_chunks(llm, SPEC_INSTRUCTIONS, doc_id, chunk_pages(pages), SpecExtraction)

    equipment, style, items = "other", "other", []
    for part in parts:
        if equipment == "other" and part.equipment_type != "other":
            equipment = part.equipment_type
        if style == "other" and part.spec_style != "other":
            style = part.spec_style
        for r in part.requirements:
            r.citation.doc_id = doc_id
            items.append(r)

    merged = _merge(items)
    for i, r in enumerate(merged, 1):
        r.req_id = f"R{i}"
    return SpecExtraction(equipment_type=equipment, spec_style=style, requirements=merged)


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
        manufacturer = manufacturer or part.manufacturer
        model = model or part.model_number
        if equipment == "other" and part.equipment_type != "other":
            equipment = part.equipment_type
        for f in part.facts:
            f.citation.doc_id = doc_id
            items.append(f)

    return SubmittalExtraction(manufacturer=manufacturer, model_number=model,
                               equipment_type=equipment, facts=_merge(items))