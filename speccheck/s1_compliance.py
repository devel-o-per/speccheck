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
from speccheck.units import compare, numbers_in, to_base, upper_limit_covers, voltage_options  # noqa: E402

CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.7"))
MATCH_BATCH = 25  # requirements per AI call


class _Match(BaseModel):
    req_id: str
    fact_ids: list[int] = []
    product_value: Optional[float] = None
    product_value_max: Optional[float] = None
    product_value_text: Optional[str] = None
    product_unit: Optional[str] = None
    judgement: Literal["complies", "deviates", "missing", "unclear"]
    reason: str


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
- judgement: complies | deviates | missing (no fact addresses it) | unclear (facts are ambiguous or partial).
- reason: one short sentence a procurement manager understands.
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
        printed.update(round(n, 6) for n in numbers_in(f"{f.value_text or ''} {f.citation.quote}"))
    need = [m.product_value] + ([m.product_value_max] if m.product_value_max is not None else [])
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
    return req.operator == "range" and any(w in req.parameter.lower() for w in _SITE_WORDS)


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


def _is_model_list(req: Requirement) -> bool:
    p = req.parameter.lower()
    return req.operator == "one_of" and any(w in p for w in ("manufacturer", "model", "make"))


def _decide_model_list(req: Requirement, model_fact: ProductFact | None, spec_pages, sub_pages) -> Finding:
    """'Acceptable manufacturers/models' is checked by code: is the submitted model in the list?"""
    cite_ok = verify_citation(req.citation, spec_pages).verified
    reasons = ["acceptable-models list checked by code"]
    if model_fact is None:
        verdict, conf, expl = "needs_review", 0.4, "Submitted model not stated or not printed in the data sheet."
        cite_ok = cite_ok and True
    else:
        cite_ok = cite_ok and verify_citation(model_fact.citation, sub_pages).verified
        key = re.sub(r"[^a-z0-9]", "", (model_fact.value_text or "").lower())
        options = [re.sub(r"[^a-z0-9]", "", o.lower()) for o in (req.value_text or "").split("|")]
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
        if numeric and m.product_value is not None:
            printed_units = _printed_units(m.product_value, facts)
            ai_dim = to_base(1, m.product_unit)
            if not _value_is_printed(m, facts):
                verdict, conf = "needs_review", 0.3
                reasons.append("product value not printed in the matched facts")
            elif printed_units and (ai_dim is None or ai_dim[0] not in printed_units):
                verdict, conf = "needs_review", 0.3
                shown = ", ".join(sorted(set(printed_units.values())))
                reasons.append(f"product number {m.product_value:g} is printed in {shown}, "
                               f"not {m.product_unit or 'no unit'}: wrong fact matched")
            elif _is_site_condition(req) and m.product_value_max is None:
                # site conditions: the product's rated limit must reach the site maximum
                site_max = req.value_max if req.value_max is not None else req.value
                ok = upper_limit_covers(site_max, req.unit, m.product_value, m.product_unit)
                if ok is None:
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
                ok = compare(req.operator, req.value, req.value_max, req.unit,
                             m.product_value, m.product_value_max, m.product_unit)
                if ok is None:
                    reasons.append("units could not be compared by code; AI judgement used")
                    conf = 0.6
                else:
                    verdict, conf = ("complies" if ok else "deviates"), 0.95
                    reasons.append("numeric check by code")
        elif "volt" in req.parameter.lower() and req.value_text and len(numbers_in(req.value_text)) >= 2:
            need = frozenset(numbers_in(req.value_text))
            offered = [o for f in facts for o in voltage_options(f"{f.value_text or ''} {f.value or ''}")]
            if offered:
                verdict, conf = ("complies" if need in offered else "deviates"), 0.9
                reasons.append("voltage options checked by code")
        if verdict is None:  # text requirement: AI judgement
            verdict = {"complies": "complies", "deviates": "deviates"}.get(m.judgement, "needs_review")
            conf = 0.8 if verdict != "needs_review" else 0.4
            reasons.append("text requirement judged by AI")
        elif m.judgement in ("complies", "deviates") and verdict in ("complies", "deviates") and m.judgement != verdict:
            conf = min(conf, 0.5)
            reasons.append(f"code says {verdict} but AI said {m.judgement}")
        missing_ids = _missing_ids(req, facts) if verdict == "complies" else set()
        if missing_ids:
            verdict, conf = "needs_review", 0.5
            expl = (f"The spec names {', '.join(sorted(missing_ids))}; the data sheet does not print it, "
                    f"so compliance cannot be confirmed.")
            reasons.append("standard named in the spec not printed in the data sheet (checked by code)")
        if verdict == "complies" and facts and all(_is_optional(f) for f in facts):
            conf = min(conf, 0.6)
            expl = (expl + " " if expl else "") + "Only offered as an option: confirm it is included in the order."
            reasons.append("met only by an optional feature")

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


def check_submittal(spec_path: str | Path, submittal_path: str | Path, model: str | None = None,
                    llm: LLM | None = None) -> ComplianceReport:
    """S1 end to end: extract both documents, match, decide, gate."""
    llm = llm or LLM()
    spec = extract_spec(spec_path, llm)
    sub = extract_submittal(submittal_path, llm, model)
    spec_pages, sub_pages = read_pdf(spec_path), read_pdf(submittal_path)
    matches = _match(llm, spec, sub)

    model_fact = _model_fact(model or sub.model_number, sub_pages)
    findings = []
    for r in spec.requirements:
        if _is_model_list(r):
            findings.append(_decide_model_list(r, model_fact, spec_pages, sub_pages))
            continue
        m = matches.get(r.req_id)
        ids = [i for i in (m.fact_ids if m else []) if 0 <= i < len(sub.facts)]
        findings.append(_decide(r, m, [sub.facts[i] for i in ids], spec_pages, sub_pages))

    counts: dict[str, int] = {}
    for f in findings:
        counts[f.verdict] = counts.get(f.verdict, 0) + 1
    counts["citations_blocked"] = sum(1 for f in findings if not f.gate.citations_verified)
    return ComplianceReport(spec_doc=Path(spec_path).name, submittal_doc=Path(submittal_path).name,
                            vendor=sub.manufacturer, model_number=sub.model_number or model,
                            findings=findings, counts=counts)