"""S1 document rules: code reads the submittal DOCUMENT itself where the AI's facts are not enough.

Owner: Person A. All rules are general (no document names). They run after the normal S1 decision and
can only use what is printed on the pages, always with a verified citation of the exact line.

  1. alternate bid:      a requirement that applies only to the ALTERNATE bid is never a deviation of the base offer
  2. rating table:       multi-model table 'DFEJ 450 (563) 410 (513)': the submitted model's row, the column of
                         the rating basis the spec names (standby / prime / continuous); 'X (Y)' = kW (kVA)
  3. either / or:        'Class F <= 105 C or Class H <= 125 C': complies if a branch is met; the condition
                         (insulation class) picks the branch; condition not stated and values disagree -> review
  4. warranty:           durations compared in one unit; the selected (bill of materials / base) warranty counts
  5. exclusive types:    spec requires PMG excitation; the sheet states only other types (S.E, AREP, shunt) -> deviates
  6. bill of materials:  in a submittal package the selected options are the offer: a standard / listing on a BOM
                         line confirms it (overrides generic 'available' text); numbers on a BOM line count
  7. standard vs option: a feature stated as standard here and offered as an option elsewhere in the same
                         document, not confirmed by the BOM -> review
  8. dual-unit rows:     'BMEP at set rated load, kPa (psi) 2433.9 (353.0)': the value in the spec's unit

  apply_doc_rules(req, finding, match, facts_r, sub_facts, sub_pages, spec_pages, model) -> Finding
"""
from __future__ import annotations

import re
from typing import Optional

from speccheck.citations import verify_citation
from speccheck.pdf_reader import Page
from speccheck.schemas import Citation, Finding, GateResult, ProductFact, Requirement
from speccheck.units import compare, to_base

THRESHOLD = 0.7
_WORD = re.compile(r"[a-z0-9]+")
_GENERIC = {"shall", "provided", "provide", "required", "equipment", "generator", "generators", "set", "sets",
            "engine", "unit", "units", "rated", "rating", "type", "standard", "system", "with", "from", "than",
            "each", "both", "have", "minimum", "maximum", "least", "more", "less", "there", "this", "that",
            "support", "supply", "all", "the", "and", "for", "not", "any", "per", "its"}


def _stems(text: str, n: int = 6) -> set[str]:
    return {w[:n] for w in _WORD.findall((text or "").lower()) if len(w) >= 3 and w not in _GENERIC}


def _lines(pages: list[Page]):
    for pg in pages:
        for ln in pg.text.split("\n"):
            s = ln.strip()
            if s:
                yield pg.page, s


def _cite(doc_id: str, page: int, quote: str) -> Citation:
    return Citation(doc_id=doc_id, page=page, quote=quote[:300])


def _finding(req: Requirement, fact: Optional[ProductFact], verdict: str, conf: float, expl: str,
             reasons: list[str], spec_pages: list[Page], sub_pages: list[Page]) -> Finding:
    cite_ok = verify_citation(req.citation, spec_pages).verified
    if fact is not None:
        cite_ok = verify_citation(fact.citation, sub_pages).verified and cite_ok
    if not cite_ok:
        conf = min(conf, 0.3)
        reasons = reasons + ["a quote was not found on its page"]
    passed = cite_ok and conf >= THRESHOLD and verdict != "needs_review"
    if not passed and verdict in ("complies", "deviates", "missing"):
        expl, verdict = f"Proposed: {verdict}. {expl}", "needs_review"
    return Finding(requirement=req, product_fact=fact, verdict=verdict, explanation=expl,
                   gate=GateResult(citations_verified=cite_ok, confidence=round(conf, 2), passed=passed, reasons=reasons))


# ---------------------------------------------------------------------------
# 1. alternate bid
# ---------------------------------------------------------------------------

def is_alternate_only(req: Requirement, spec_pages: list[Page]) -> bool:
    """The spec text just before the quote says the requirement is for the ALTERNATE bid."""
    q = re.sub(r"\s+", " ", req.citation.quote or "").strip()[:40]
    for pg in spec_pages:
        t = re.sub(r"\s+", " ", pg.text)
        i = t.find(q) if q else -1
        if i >= 0:
            before = t[max(0, i - 300):i].lower()
            a, b = before.rfind("alternate bid"), before.rfind("base bid")
            a = max(a, before.rfind("alternative bid"))
            return a >= 0 and a > b
    return False


# ---------------------------------------------------------------------------
# 2. multi-model rating table
# ---------------------------------------------------------------------------

_PAIR = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*\((\d[\d,]*(?:\.\d+)?)\)")
_BASIS = re.compile(r"\b(standby|prime|continuous)\s+(?:power\s+)?rating", re.I)


def rating_row(model: Optional[str], pages: list[Page], doc_id: str):
    """{basis: (kW, kVA)} and the cited row, from a table like
       'Standby rating Prime rating ... Model kW (kVA) kW (kVA) ... / DFEJ 450 (563) 410 (513) D-3400'."""
    if not model:
        return None
    rx = re.compile(rf"^\s*{re.escape(model)}\s+(.*)$")
    for pg in pages:
        lines = pg.text.split("\n")
        for i, ln in enumerate(lines):
            mt = rx.match(ln)
            if not mt:
                continue
            pairs = _PAIR.findall(mt.group(1))
            if not pairs:
                continue
            before = "\n".join(lines[max(0, i - 60):i])
            if len(re.findall(r"kW\s*\(kVA\)", before, re.I)) < len(pairs):
                continue
            order = []
            for b in _BASIS.findall(before):
                b = b.lower()
                if b not in order:
                    order.append(b)
            if len(order) < len(pairs):
                continue
            vals = {order[k]: (float(a.replace(",", "")), float(v.replace(",", ""))) for k, (a, v) in enumerate(pairs)}
            return vals, _cite(doc_id, pg.page, ln.strip())
    return None


# A plant-level requirement ('total generation capacity 3000 kW', 'with any single set out of service 2500 kW')
# cannot be answered by one set's data sheet: never compare it with one row of a rating table.
_PLANT = re.compile(r"\b(total(?! harmonic| demand)|combined|aggregate|plant|on-site|out of service|redundan\w*|"
                    r"all (?:sets|units|generators)|any (?:single|one) (?:set|unit))\b", re.I)
_PLANT_DIMS = {"power_kw", "apparent_kva", "time_s", "volume_l"}


def is_plant_level(req: Requirement) -> bool:
    """'Total generation capacity 3000 kW', 'with any single set out of service 2500 kW', 'total on-site fuel storage
    run time 48 hours': about the whole plant, so one unit's data sheet cannot decide it."""
    b = to_base(1, req.unit) if req.unit else None
    return bool(b and b[0] in _PLANT_DIMS and _PLANT.search(f"{req.parameter} {req.citation.quote} {req.value_text or ''}"))


def _rule_rating_table(req, model, sub_pages, spec_pages, doc_id):
    if _PLANT.search(f"{req.parameter} {req.citation.quote} {req.value_text or ''}"):
        return None
    rd = to_base(1, req.unit) if req.unit else None
    if not rd or rd[0] not in ("power_kw", "apparent_kva") or req.value is None or req.operator not in (">=", "==", "<="):
        return None
    text = f"{req.parameter} {req.citation.quote} {req.value_text or ''}".lower()
    basis = next((b for b in ("standby", "prime", "continuous") if b in text), None)
    got = rating_row(model, sub_pages, doc_id) if basis else None
    if not got or basis not in got[0]:
        return None
    kw, kva = got[0][basis]
    pv, pu = (kw, "kW") if rd[0] == "power_kw" else (kva, "kVA")
    ok = compare(req.operator, req.value, req.value_max, req.unit, pv, None, pu)
    if ok is None:
        return None
    fact = ProductFact(parameter=f"{model} {basis} rating", value=pv, unit=pu, citation=got[1])
    verdict = "complies" if ok else "deviates"
    expl = (f"Code read the {model} row of the rating table: {basis} {pv:g} {pu} "
            f"{'meets' if ok else 'does not meet'} the required {req.operator} {req.value:g} {req.unit}.")
    return _finding(req, fact, verdict, 0.9, expl, ["rating table row and column read by code"], spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# 3. either / or requirements
# ---------------------------------------------------------------------------

_COND = re.compile(r"\b(class|type|grade|level)\s+([A-Z0-9]{1,3})\b", re.I)
_NUMU = re.compile(r"(\d+(?:\.\d+)?)\s*(?:degrees?\s*|°\s*|º\s*)?(c|f|%|kw|kva|v|hz|db\(?a\)?)\b", re.I)
_MAXW = re.compile(r"no more than|not (?:to )?exceed|maximum|at most|or less|below", re.I)
_MINW = re.compile(r"no less than|at least|minimum|or more|not less", re.I)


def branches(req: Requirement):
    """'Class F with a rise of no more than 105 degrees C or Class H with a rise of no more than 125 degrees C'
    -> [('class', 'F', '<=', 105, 'C'), ('class', 'H', '<=', 125, 'C')] or None."""
    text = f"{req.citation.quote} {req.value_text or ''}"
    parts = re.split(r"\s+or\s+", text)
    out = []
    for part in parts:
        c, n = _COND.search(part), _NUMU.search(part)
        if not c or not n:
            continue
        op = "<=" if _MAXW.search(part) else (">=" if _MINW.search(part) else
                                                (req.operator if req.operator in ("<=", ">=") else "<="))
        out.append((c.group(1).lower(), c.group(2).upper(), op, float(n.group(1)), n.group(2)))
    keys = {(b[0], b[1]) for b in out}
    dims = {(to_base(1, b[4]) or ("?",))[0] for b in out}
    return out if len(out) >= 2 and len(keys) == len(out) and len(dims) == 1 else None


def _subject_words(req: Requirement) -> set[str]:
    return _stems(req.parameter) - {"class", "temper", "degree", "rise"}


def _rule_either_or(req, finding, sub_facts, sub_pages, spec_pages, doc_id):
    br = branches(req)
    if not br:
        return None
    word, dim_unit = br[0][0], br[0][4]
    dim = to_base(1, dim_unit)[0]
    measured = (_stems(req.parameter) & {"rise", "temper"}) or {"rise"}
    # the condition stated in the document (e.g. 'Insulation system ... Class H'): one token of the branches
    toks = {b[1] for b in br}
    found = {}
    for pg in sub_pages:
        for mt in re.finditer(rf"\b{word}\s+([A-Z0-9]{{1,3}})\b", pg.text, re.I):
            tok = mt.group(1).upper()
            if tok in toks:
                ctx = pg.text[max(0, mt.start() - 80):mt.start()].lower()
                found.setdefault(tok, []).append(("insulat" in ctx, pg.page, pg.text[mt.start():mt.end()]))
    if len(found) > 1:   # both classes printed: keep only those printed next to 'insulation'
        found = {k: v for k, v in found.items() if any(x[0] for x in v)}
    conds = set(found) if len(found) == 1 else set()
    cond_cite = _cite(doc_id, found[next(iter(conds))][0][1], found[next(iter(conds))][0][2]) if conds else None
    # the offered value(s): selected BOM line, '<n> °C standby', a 'Temperature rise <n>°C <n>°C' line,
    # non-optional facts. Option lists ('• 105 °C rise') and rating tables ('150 °C Rise ratings') are not offers.
    vals, val_cite = set(), None
    for page, desc, line in bom_lines(sub_pages):
        if re.search(r"alternator|rise", desc, re.I):
            for n in re.finditer(r"(\d{2,3})\s*[°º]?\s*C\b", desc):
                vals.add(float(n.group(1)))
                val_cite = val_cite or _cite(doc_id, page, line)
    if not vals:
        for pg in sub_pages:
            for ln in pg.text.split("\n"):
                if re.search(r"option|available", ln, re.I) or ln.strip().startswith("•"):
                    continue
                hit = re.search(r"temperature\s+rise\b(.*)$", ln, re.I)
                seg = hit.group(1) if hit else ""
                std = re.match(r"\s*(\d{2,3})\s*[°º]\s*C\s+(?:standby|prime|continuous)\b", ln, re.I)
                nums = [float(n.group(1)) for n in re.finditer(r"(\d{2,3})\s*[°º]\s*C\b(?!\s*ambient)", seg)]
                if std:
                    nums.append(float(std.group(1)))
                if nums:
                    vals.update(nums)
                    val_cite = val_cite or _cite(doc_id, pg.page, ln.strip())
    if not vals:
        for f in sub_facts:
            b = to_base(1, f.unit) if f.unit else None
            if f.value is not None and b and b[0] == dim and (_stems(f.parameter) & measured) and not \
                    f.parameter.lower().startswith("optional"):
                vals.add(f.value)
                val_cite = val_cite or f.citation
    if not vals:
        if finding.verdict == "deviates":   # never judge an either/or requirement on one branch
            return _finding(req, finding.product_fact, "needs_review", 0.5,
                            "The spec allows alternatives; the data sheet value for the alternatives is not clear.",
                            finding.gate.reasons + ["either/or requirement: one branch is not enough to deviate"],
                            spec_pages, [])
        return None
    use = [b for b in br if b[1] in conds] if len(conds) == 1 else br
    res = {compare(b[2], b[3], None, b[4], v, None, dim_unit) for b in use for v in vals}
    shown = ", ".join(f"{v:g} {dim_unit}" for v in sorted(vals))
    alts = " or ".join(f"{b[0]} {b[1]} {b[2]} {b[3]:g} {b[4]}" for b in br)
    cond_txt = f"{word} {next(iter(conds))} stated" if len(conds) == 1 else f"{word} not stated"
    fact = ProductFact(parameter="measured value (either/or check)", value=min(vals), unit=dim_unit,
                       citation=val_cite) if val_cite else finding.product_fact
    if res == {True}:
        return _finding(req, fact, "complies", 0.85, f"Code checked the alternatives ({alts}): {shown}, {cond_txt}: met.",
                        ["either/or requirement checked by code"], spec_pages, sub_pages)
    if res == {False}:
        return _finding(req, fact, "deviates", 0.85, f"Code checked the alternatives ({alts}): {shown}, {cond_txt}: "
                        f"no alternative is met.", ["either/or requirement checked by code"], spec_pages, sub_pages)
    return _finding(req, fact, "needs_review", 0.5,
                    f"The spec allows {alts}. The data sheet gives {shown} and {cond_txt}: whether it complies "
                    f"depends on the configuration. Ask the supplier.",
                    ["either/or requirement: condition or configuration decides (checked by code)"], spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# 6. bill of materials (selected options)
# ---------------------------------------------------------------------------

_BOM_LINE = re.compile(r"^(\S{2,12})\s+(.+?)\s+(\d{1,3})$")


_FCODE = re.compile(r"^[A-Z][A-Z0-9]{1,5}-\d{1,2}$")   # Cummins feature codes: A331-2, KV45-2, L193-2


def _coded_lines(pg: Page) -> list[tuple[str, str, str]]:
    out = []
    for ln in pg.text.split("\n"):
        mt = _BOM_LINE.match(ln.strip())
        if mt and _FCODE.match(mt.group(1)):
            out.append((mt.group(1), mt.group(2), ln.strip()))
    return out


def bom_lines(pages: list[Page]) -> list[tuple[int, str, str]]:
    """(page, description, line) for each line of a 'Bill of Materials' with feature codes and quantities.
    A page counts when it says 'bill of material(s)' and has a 'Feature code' header or 5+ coded lines, or when it
    directly follows such a page with 5+ coded lines (the list runs on)."""
    out, prev = [], False
    for pg in pages:
        bill = bool(re.search(r"bill\s+of\s+materials?", pg.text, re.I))
        coded = _coded_lines(pg)
        if bill and re.search(r"feature\s+code", pg.text, re.I):
            rows = [(mt.group(2), ln.strip()) for ln in pg.text.split("\n")
                    if (mt := _BOM_LINE.match(ln.strip())) and not re.match(r"feature", mt.group(1), re.I)]
        elif (bill or prev) and len(coded) >= 5:
            rows = [(desc, line) for _, desc, line in coded]
        else:
            prev = False
            continue
        out += [(pg.page, d, l) for d, l in rows]
        prev = True
    return out


def bom_codes(pages: list[Page]) -> set[str]:
    """Feature codes selected in the bill of material ('B943-2')."""
    return {ln.split()[0] for _, _, ln in bom_lines(pages) if _FCODE.match(ln.split()[0])}


_STD_ID = re.compile(r"\b(UL|CSA|NFPA|IEEE|ANSI|IEC|NEMA|ULC)[\s\-]?([A-Z]?\d[\w.\-]*)", re.I)


def _ids(text: str) -> set[str]:
    return {f"{a.upper()}{b.upper()}" for a, b in _STD_ID.findall(text or "")}


def _rule_bom_listing(req, finding, sub_pages, spec_pages, doc_id):
    """A standard / listing the spec names that is a selected BOM line -> complies."""
    if finding.verdict == "complies":
        return None
    need = _ids(f"{req.parameter} {req.citation.quote} {req.value_text or ''}")
    if not need:
        return None
    for page, desc, line in bom_lines(sub_pages):
        if need & _ids(desc):
            fact = ProductFact(parameter="selected option (bill of materials)", value_text=desc,
                               citation=_cite(doc_id, page, line))
            return _finding(req, fact, "complies", 0.85,
                            f"The bill of materials selects it for this order: '{desc}'. The selected options "
                            f"override generic 'available' text in the same package.",
                            ["selected in the bill of materials (checked by code)"], spec_pages, sub_pages)
    return None


def _bom_confirms(req, sub_pages) -> Optional[str]:
    want = _stems(req.parameter) | _stems(req.value_text or "")
    for _, desc, _ in bom_lines(sub_pages):
        if len(want & _stems(desc)) >= 2 or (_ids(req.citation.quote) & _ids(desc)):
            return desc
    return None


def _rule_bom_number(req, finding, sub_pages, spec_pages, doc_id):
    """A number on a selected BOM line about the same quantity ('E074-2 Engine Cooling-Radiator, 50C Ambient')
    decides a numeric requirement the catalog pages left open (the catalog's standard 40 C radiator is not the offer)."""
    from speccheck.s1_compliance import _is_site_condition, _quantity_words
    if finding.verdict == "complies" or req.value is None or not req.unit:
        return None
    rd = to_base(1, req.unit)
    if not rd:
        return None
    want = _quantity_words(req.parameter)
    best = None
    for page, desc, line in bom_lines(sub_pages):
        share = len(want & _quantity_words(desc))
        if share < 2:
            continue
        volt_groups = re.findall(r"\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)*\s*V(?:AC|DC)?\b", desc, re.I)
        if len(volt_groups) > 1 and rd[0] == "voltage_v":
            continue   # 'Battery Charger-20Amp, 120/208/240VAC, 12/24V': input and output voltages on one line
        for n in _NUMU.finditer(desc):
            b = to_base(1, n.group(2))
            if b and b[0] == rd[0] and (best is None or share > best[0]):
                best = (share, float(n.group(1)), n.group(2), page, desc, line)
    if best is None:
        return None
    _, v, unit, page, desc, line = best
    op = ">=" if _is_site_condition(req) else req.operator
    ok = compare(op, req.value, req.value_max, req.unit, v, None, unit)
    if ok is None:
        return None
    fact = ProductFact(parameter="selected option (bill of materials)", value=v, unit=unit, value_text=desc,
                       citation=_cite(doc_id, page, line))
    return _finding(req, fact, "complies" if ok else "deviates", 0.85,
                    f"The bill of materials selects '{desc}' for this order: {v:g} {unit} "
                    f"{'meets' if ok else 'does not meet'} {req.value:g} {req.unit}"
                    + (" (site condition: the product's rating must cover it)" if op != req.operator else "") + ".",
                    ["selected in the bill of materials (checked by code)"], spec_pages, sub_pages)


_AGENCY = re.compile(r"\b(DOE|EPA|CARB|FCC|OSHA|NFPA|NEMA|UL|CSA|IEEE|ANSI)\b")
_REG_REF = re.compile(r"\b\d+\s*CFR\s*(?:Part\s*)?\d+(?:\.\d+)?|\bsubpart\s+\w+", re.I)


def _rule_agency_compliant(req, finding, facts_r, spec_pages, sub_pages):
    """'Meet the efficiency requirements of the U.S. Department of Energy (DOE 10 CFR Part 431)' vs a sheet line
    '2016 DOE Compliant': the agency's compliance is stated. The regulation reference itself (10 CFR 431) need not be
    printed, but every other qualifier the spec names (e.g. 'Tier 2') must be."""
    if finding.verdict != "needs_review" or "text requirement judged by AI" not in finding.gate.reasons:
        return None
    rtext = f"{req.citation.quote} {req.value_text or ''}"
    agencies = set(_AGENCY.findall(rtext))
    if "Department of Energy" in rtext:
        agencies.add("DOE")
    if not agencies:
        return None
    quals = set(re.findall(r"\b\d+[A-Za-z]?\b", _REG_REF.sub(" ", rtext)))
    for f in facts_r:
        t = f"{f.parameter} {f.value_text or ''} {f.citation.quote}"
        if f.parameter.lower().startswith("optional"):
            continue
        for a in agencies:
            if re.search(rf"\b{a}\b[^.\n]{{0,25}}\b(compliant|compliance|certified|approved)\b|"
                         rf"\b(complies with|meets|certified to)\b[^.\n]{{0,25}}\b{a}\b", t, re.I) and \
                    quals <= set(re.findall(r"\b\d+[A-Za-z]?\b", t)) | set(re.findall(r"\b\d{4}\b", t)):
                return _finding(req, f, "complies", 0.85,
                                f"The data sheet states {a} compliance ('{f.citation.quote[:70]}'); the regulation "
                                f"reference itself is not printed.",
                                finding.gate.reasons + [f"{a} compliance stated on the data sheet (checked by code)"],
                                spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# 4. warranty durations
# ---------------------------------------------------------------------------

_YEARS = re.compile(r"\(?(\d+)\)?\s*(years?|yrs?|months?)\b", re.I)
_HOURS = re.compile(r"\(?(\d[\d,]*)\)?\s*(?:hours|hrs)\b(?:\s+of\s+operation)?", re.I)


def _rule_warranty(req, finding, sub_facts, sub_pages, spec_pages, doc_id):
    text = f"{req.parameter} {req.citation.quote}"
    if "warrant" not in text.lower() or re.search(r"start|commenc|begin", req.parameter, re.I):
        return None   # a 'warranty start date' requirement is about the start event, not the duration
    y = _YEARS.search(req.citation.quote)
    if not y:
        return None
    need = to_base(float(y.group(1)), y.group(2))[1]
    offered = None
    for page, desc, line in bom_lines(sub_pages):        # the selected warranty
        if "warrant" in desc.lower() and (m := _YEARS.search(desc)):
            offered = (to_base(float(m.group(1)), m.group(2))[1], f"{m.group(1)} {m.group(2)}", _cite(doc_id, page, line))
            break
    if offered is None:
        for f in sub_facts:                              # a base / standard warranty fact (never an option)
            t = f"{f.parameter} {f.value_text or ''}"
            if "warrant" in t.lower() and re.search(r"\b(base|standard)\b", t, re.I) and not \
                    re.search(r"option|extended|available", t, re.I) and (m := _YEARS.search(t)):
                offered = (to_base(float(m.group(1)), m.group(2))[1], f"{m.group(1)} {m.group(2)}", f.citation)
                break
    if offered is None:
        if finding.verdict != "missing":
            return None
        for pg in sub_pages:   # warranty terms printed only in an options list -> a person asks which is offered
            for mt in re.finditer(r"(\d+)\s*(?:-\s*)?years?\b[^\n]{0,60}(?:\n[^\n]{0,40})?warrant", pg.text, re.I):
                line = pg.text[mt.start():mt.end()].split("\n")[0].strip()
                fact = ProductFact(parameter="warranty options", value_text=line, citation=_cite(doc_id, pg.page, line))
                return _finding(req, fact, "needs_review", 0.5,
                                f"Warranty terms appear only as options ('{line[:60]}'); none is confirmed for this "
                                f"order. Ask the supplier which warranty is offered.",
                                ["warranty listed only as options (checked by code)"], spec_pages, sub_pages)
        return None
    fact = ProductFact(parameter="warranty (selected / base)", value_text=offered[1], citation=offered[2])
    years_req = f"{y.group(1)} {y.group(2)}"
    if offered[0] + 1 < need:
        return _finding(req, fact, "deviates", 0.85,
                        f"The offered warranty is {offered[1]}, shorter than the required {years_req}.",
                        ["warranty duration compared by code"], spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# 5. exclusive types (excitation)
# ---------------------------------------------------------------------------

_PMG = re.compile(r"\bPMG\b|permanent\s+magnet", re.I)
_OTHER_EXC = re.compile(r"excit\w*\s*(?:type|system|style)?\s*[:\-]?\s*((?:S\.?E\.?|self[- ]excited|shunt|AREP|"
                        r"EBS|excitation boost\w*)(?:[\s,/&]+(?:S\.?E\.?|self[- ]excited|shunt|AREP|EBS))*)", re.I)


def _rule_exclusive_excitation(req, finding, sub_pages, spec_pages, doc_id):
    if not _PMG.search(f"{req.parameter} {req.citation.quote}") or finding.verdict == "deviates":
        return None
    if any(_PMG.search(pg.text) for pg in sub_pages):
        return None                                       # PMG is mentioned somewhere: standard / option -> not code's call
    for pg in sub_pages:
        mt = _OTHER_EXC.search(pg.text)
        if mt:
            fact = ProductFact(parameter="excitation", value_text=mt.group(1),
                               citation=_cite(doc_id, pg.page, pg.text[mt.start():mt.end()].strip()))
            return _finding(req, fact, "deviates", 0.85,
                            f"The data sheet states the excitation as '{mt.group(1).strip()}' and does not mention a "
                            f"permanent magnet generator (PMG) anywhere; these excitation types are different systems.",
                            ["exclusive excitation types compared by code"], spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# 7. standard here, optional there
# ---------------------------------------------------------------------------

def _rule_standard_vs_option(req, finding, facts_r, sub_facts, sub_pages, spec_pages):
    if finding.verdict != "complies" or req.value is not None or "checked by code" in " ".join(finding.gate.reasons):
        return None
    want = _stems(req.parameter) | _stems(req.value_text or "")   # the subject AND what is required of it
    if not want:
        return None
    linked = {id(f) for f in facts_r}
    std = finding.product_fact.citation if finding.product_fact else None
    for f in sub_facts:
        if id(f) in linked or not f.parameter.lower().startswith("optional"):
            continue
        if std is not None and f.citation.page == std.page:
            continue   # a 'Default | Available' table on one page: the default is the standard offer
        share = want & (_stems(f"{f.parameter} {f.value_text or ''}") - {"option"})
        if len(share) >= 2:   # 'sill' alone is not enough: the option must be about the same thing (not its colour)
            if _bom_confirms(req, sub_pages):
                return None
            return _finding(req, f, "needs_review", 0.5,
                            f"The document states it as standard"
                            + (f" (p.{std.page}: '{std.quote[:60]}')" if std else "")
                            + f" but also offers it as an option (p.{f.citation.page}: '{f.citation.quote[:60]}'), "
                              f"and no selected configuration confirms it. Ask the supplier.",
                            finding.gate.reasons + ["standard in one place, optional in another (checked by code)"],
                            spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# 8. dual-unit rows ('kPa (psi) 2433.9 (353.0)')
# ---------------------------------------------------------------------------

_DUAL = re.compile(r"([A-Za-z°º/]+)\s*\(([A-Za-z°º/]+)\)\s+(-?\d[\d,]*(?:\.\d+)?)\s*\((-?\d[\d,]*(?:\.\d+)?)\)")
_ACRO = re.compile(r"\b([A-Z]{3,6})\b")


def _rule_dual_unit(req, finding, sub_pages, spec_pages, doc_id):
    if finding.verdict not in ("missing", "needs_review") or req.value is None or not req.unit:
        return None
    if finding.product_fact is not None and finding.product_fact.value is not None:
        return None
    rd = to_base(1, req.unit)
    acros = set(_ACRO.findall(f"{req.parameter} {req.citation.quote}")) - {"EPA", "NFPA", "UL", "IEEE", "ANSI", "NEMA"}
    if not rd or not acros:
        return None
    for pg in sub_pages:
        for ln in pg.text.split("\n"):
            if not any(re.search(rf"\b{a}\b", ln) for a in acros):
                continue
            mt = _DUAL.search(ln)
            if not mt:
                continue
            u1, u2 = mt.group(1), mt.group(2)
            for unit, val in ((u2, mt.group(4)), (u1, mt.group(3))):
                b = to_base(1, unit)
                if b and b[0] == rd[0]:
                    v = float(val.replace(",", ""))
                    ok = compare(req.operator, req.value, req.value_max, req.unit, v, None, unit)
                    if ok is None:
                        continue
                    fact = ProductFact(parameter=ln.split(",")[0][:60], value=v, unit=unit,
                                       citation=_cite(doc_id, pg.page, ln.strip()))
                    return _finding(req, fact, "complies" if ok else "deviates", 0.85,
                                    f"Code read '{ln.strip()[:80]}': {v:g} {unit} "
                                    f"{'meets' if ok else 'does not meet'} {req.operator} {req.value:g} {req.unit} "
                                    f"(first column = rated load).",
                                    ["dual-unit row read by code"], spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# option columns: the bill of material's feature code picks the column of a data-sheet table
# ---------------------------------------------------------------------------
_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")


def column_value(req: Requirement, sub_pages: list[Page]):
    """For a numeric requirement: (value, unit, page, row line, code) read from the table column whose feature code
    the BOM selects. Example (Cummins C150N6 p.11): 'Feature code BB88-2 B986-2 B946-2 B943-2 ...' and
    'Surge kW 152 156 156 156 ...'; the BOM selects B943-2, the 4th column, so surge = 156 kW (not 152)."""
    if req.value is None:
        return None
    chosen = bom_codes(sub_pages)
    if not chosen:
        return None
    want = _stems(req.parameter) - {"altern", "genera", "minimu", "maximu", "capabi", "rating"}
    for pg in sub_pages:
        lines = [ln.strip() for ln in pg.text.split("\n")]
        for i, ln in enumerate(lines):
            if not re.match(r"feature\s+code\b", ln, re.I):
                continue
            codes = ln.split()[2:]
            hit = [j for j, c in enumerate(codes) if c in chosen]
            if len(codes) < 3 or len(hit) != 1:
                continue
            j = hit[0]
            for row in lines[i + 1:]:
                if re.match(r"feature\s+code\b", row, re.I):
                    break
                label = _NUM.split(row)[0]
                nums = _NUM.findall(row)
                if len(nums) > j and want and want & _stems(label):
                    unit = next((u for u in ("kW", "kVA", "A", "V", "Hz", "%") if re.search(rf"\b{u}\b", label)), req.unit)
                    return float(nums[j]), unit, pg.page, row, codes[j]
    return None


def _rule_option_column(req, finding, sub_pages, spec_pages, doc_id):
    got = column_value(req, sub_pages)
    if not got:
        return None
    value, unit, page, row, code = got
    ok = compare(req.operator if req.operator in ("<=", ">=", "==", "<", ">") else ">=", req.value, req.value_max,
                 req.unit, value, None, unit)
    if ok is None:
        return None
    verdict = "complies" if ok else "deviates"
    fact = ProductFact(parameter=f"{req.parameter} (column {code})", value=value, unit=unit,
                       citation=_cite(doc_id, page, row))
    expl = (f"The bill of material selects {code}; in that column of the table on p.{page} the value is {value:g} "
            f"{unit or ''} ('{row[:70]}'). Spec: {req.operator} {req.value:g} {req.unit or ''}.")
    return _finding(req, fact, verdict, 0.9, expl,
                    ["option column picked by the BOM feature code (checked by code)"], spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# column headers that carry feature codes: 'Weather protective enclosure (F200, F203)' over one column of values
# ---------------------------------------------------------------------------
_HEAD_CODE = re.compile(r"\b([A-Z]{1,2}\d{3})(?:-\d{1,2})?\b")
_PLAIN_NUM = re.compile(r"\d+(?:\.\d+)?")


def _word_rows(words: list, tol: float = 3.0) -> list[list]:
    rows: list[list] = []
    for w in sorted(words, key=lambda w: (round(w[3]), w[1])):
        if rows and abs(rows[-1][0][3] - w[3]) <= tol:
            rows[-1].append(w)
        else:
            rows.append([w])
    return [sorted(r, key=lambda w: w[1]) for r in rows]


def _code_groups(row: list) -> list[tuple[set, float, float, float]]:
    """'(F201, F204)' in a header line -> ({'F201', 'F204'}, x0, x1, top). Only groups in brackets."""
    out, cur = [], None
    for text, x0, x1, top in row:
        if cur is None and text.startswith("(") and _HEAD_CODE.match(text[1:]):
            cur = [set(), x0, x1, top]
        if cur is not None:
            cur[0] |= set(_HEAD_CODE.findall(text))
            cur[2] = x1
            if text.endswith(")"):
                out.append(tuple(cur))
                cur = None
    return out


def code_column_row(fact: ProductFact, sub_pages: list[Page]):
    """The linked fact quotes a row of a table whose column HEADERS name feature codes (Cummins sound data:
    'Weather protective enclosure (F200, F203)', 'QuietSite level 1 ... (F201, F204)', '... level 2 ... (F202,
    F205)' over the row '500 DFEK 89 87 73'). Each header is lined up with one number of the row by its position
    on the page (never by the AI's names for the columns). Returns (page, row, [(codes, value)], selected column
    or None, (page, line) of the selecting BOM line or None); the selected column is the one whose code the bill of
    material lists."""
    pg = next((p for p in sub_pages if p.page == fact.citation.page and p.words), None)
    quote = " ".join((fact.citation.quote or "").split())
    if pg is None or len(quote) < 6:
        return None
    rows = _word_rows(pg.words)
    hit = [r for r in rows if quote in " ".join(w[0] for w in r)]
    if len(hit) != 1:
        return None
    row = hit[0]
    groups = [g for r in rows if r[0][3] < row[0][3] for g in _code_groups(r)]
    if len(groups) < 2:
        return None
    band = max(g[3] for g in groups)
    groups = sorted((g for g in groups if g[3] >= band - 40), key=lambda g: g[1])   # the header nearest the row
    if len(groups) < 2 or any(a[2] + 5 > b[1] for a, b in zip(groups, groups[1:])):
        return None       # one header, or headers that overlap: the layout is not understood
    nums = [w for w in row if _PLAIN_NUM.fullmatch(w[0])]
    cols = []
    for codes, x0, x1, _ in groups:
        under = [w for w in nums if x0 - 15 <= (w[1] + w[2]) / 2 <= x1 + 15]
        if len(under) != 1:
            return None   # a header without exactly one number under it: the layout is not understood
        cols.append((codes, float(under[0][0])))
    bom = {ln.split()[0].split("-")[0]: (p, re.sub(r"\s+\d{1,3}$", "", ln))   # without the quantity column
           for p, _, ln in bom_lines(sub_pages) if _FCODE.match(ln.split()[0])}
    sel = [j for j, (codes, _) in enumerate(cols) if codes & set(bom)]
    if len(sel) == 1:
        line = next(bom[c] for c in sorted(cols[sel[0]][0]) if c in bom)
        return pg.page, " ".join(w[0] for w in row), cols, sel[0], line
    return pg.page, " ".join(w[0] for w in row), cols, None, None


# ---------------------------------------------------------------------------
# footnote conditions: 'Class G3*' ... '*- with heavy-duty engine air cleaner option installed'
# ---------------------------------------------------------------------------
_FOOT = re.compile(r"^\s*(\*{1,3})\s*[-–:]?\s*((?:with|when|requires?|only with|if)\b.+)$", re.I)
_COND_SKIP = {"option", "instal", "requir", "only", "with", "when", "includ"}


def _rule_footnote_condition(req, finding, sub_pages, spec_pages, doc_id):
    """A value that holds only under a footnote condition counts only when the bill of material shows that
    condition. The BOM picks the same item without it -> deviates (P17-05); no BOM line on it -> needs_review."""
    if finding.verdict == "deviates":
        return None
    req_text = f" {req.parameter} {req.value_text or ''} {req.citation.quote} ".lower()
    for pg in sub_pages:
        notes = [(m.group(1), m.group(2).strip()) for ln in pg.text.split("\n") if (m := _FOOT.match(ln))]
        for star, cond in notes:
            starred = {t.lower() for t in re.findall(rf"\b([A-Za-z0-9][\w.-]{{0,10}}){re.escape(star)}(?!\*)", pg.text)}
            if not any(re.search(rf"\b{re.escape(t)}\b", req_text) for t in starred if len(t) >= 2):
                continue
            need = _stems(cond) - _COND_SKIP
            same = [(p, d, l) for p, d, l in bom_lines(sub_pages) if len(need & _stems(d)) >= 2]
            note = f"{star}{cond}"
            if same and not any(need <= _stems(d) for _, d, _ in same):
                p, d, line = same[0]
                fact = ProductFact(parameter=f"{req.parameter} (condition not ordered)", value_text=line,
                                   citation=_cite(doc_id, p, line))
                expl = (f"The data sheet's value holds only '{cond}' (footnote, p.{pg.page}), but the bill of material "
                        f"selects '{d}' (p.{p}). As configured, the requirement is not met.")
                return _finding(req, fact, "deviates", 0.85, expl,
                                ["footnote condition not met by the BOM (checked by code)"], spec_pages, sub_pages)
            if not same:
                finding.explanation = (f"The value holds only under a footnote condition ('{note}', p.{pg.page}) and the "
                                       f"bill of material does not show it. Proposed: {finding.verdict}. "
                                       f"{finding.explanation}")
                finding.verdict, finding.gate.passed = "needs_review", False
                finding.gate.confidence = min(finding.gate.confidence, 0.5)
                finding.gate.reasons.append("footnote condition not shown in the BOM (checked by code)")
                return finding
    return None


# ---------------------------------------------------------------------------
# breaker rating: '225A,3P,600VAC,80%' against 'percent rated' / '100% rated'
# ---------------------------------------------------------------------------
_BREAKER = re.compile(r"breaker|\bL?CB\b", re.I)
_ORDER_PAGE = re.compile(r"bill\s+of\s+materials?|selected\s+options?", re.I)


def breaker_percent_lines(sub_pages: list[Page]) -> list[tuple[int, str, int, bool]]:
    """(page, line, percent, on an order page) for every line that names a breaker and prints 'N%': a bill of
    material line ('CB,Loc A,225A,3P,600VAC,80%,UL', 'Main line circuit breaker 400 A, 80% rated'), an order summary
    ('400A LSI 100% RATED BREAKER', 'Rating, LCB 1 Right 100% Rated') or a catalog line ('80% rated circuit breakers')."""
    out = []
    for pg in sub_pages:
        order = bool(_ORDER_PAGE.search(pg.text))
        for ln in pg.text.split("\n"):
            s = ln.strip()
            if _BREAKER.search(s) and (mt := re.search(r"\b(\d{2,3})\s*%", s)):
                out.append((pg.page, s, int(mt.group(1)), order))
    return out


def _rule_breaker_percent(req, finding, sub_pages, spec_pages, doc_id):
    """A breaker the spec wants 'N percent rated', against every line of the submittal that states a breaker's percent
    rating. Lines on an order page (bill of material, selected options) count first; when the requirement names the
    amps, lines with those amps count first. All below N -> deviates. All at or above N -> complies (only when nothing
    else decided it). The lines disagree -> needs_review."""
    q = f"{req.parameter} {req.value_text or ''} {req.citation.quote}"
    mt = re.search(r"(\d{2,3})\s*(?:%|percent)\s*rated", q, re.I)
    if not mt or not re.search(r"breaker", q, re.I) or finding.verdict == "deviates":
        return None
    about_percent = (to_base(1, req.unit) or ("",))[0] == "percent" or \
        bool(re.search(r"%|percent", f"{req.parameter} {req.value_text or ''}", re.I))
    if not about_percent:
        return None   # a requirement for the breaker's amps or poles from the same sentence stays about amps or poles
    want = int(mt.group(1))
    lines = breaker_percent_lines(sub_pages)
    if not lines:
        return None
    group = [x for x in lines if x[3]] or lines
    amps = re.search(r"(\d{2,4})\s*a\b", q, re.I)
    if amps:
        group = [x for x in group if re.search(rf"\b{amps.group(1)}\s*A\b", x[1], re.I)] or group
    below = [x for x in group if x[2] < want]
    page, line, got, order = (below or group)[0]
    fact = ProductFact(parameter="circuit breaker percent rating (submittal)", value_text=line,
                       citation=_cite(doc_id, page, line))
    where = "the bill of material / selected options" if order else "the submittal"
    reason = ["breaker percent rating read from the BOM (checked by code)"] if order else \
        ["breaker percent rating read from a submittal line (checked by code)"]
    if below and len(below) == len(group):
        return _finding(req, fact, "deviates", 0.85,
                        f"The spec requires a {want}% rated breaker; {where} states '{line}' (p.{page}), which is "
                        f"{got}% rated.", reason, spec_pages, sub_pages)
    if not below:
        if finding.verdict not in ("needs_review", "missing"):
            return None
        return _finding(req, fact, "complies", 0.85,
                        f"The spec requires a {want}% rated breaker; {where} states '{line}' (p.{page}).",
                        reason, spec_pages, sub_pages)
    shown = "; ".join(f"p.{p}: '{s[:60]}'" for p, s, _, _ in group[:3])
    return _finding(req, fact, "needs_review", 0.5,
                    f"The submittal states different breaker ratings ({shown}); the spec requires {want}% rated. "
                    f"Ask which breaker is offered.", reason + ["breaker lines disagree"], spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# the submittal contradicts itself on the set's rating: 'C7.1 - 200kw' (cover) vs 'C13GC - 400kw' (BOM header)
# ---------------------------------------------------------------------------
_TITLE_KW = re.compile(r"^(?P<model>[A-Z][\w.()/ ]{0,30}?)\s*[-–]\s*(?P<kw>\d{2,4})\s*e?kw\s*$", re.I)


def rating_titles(sub_pages: list[Page]) -> list[tuple[int, str, float]]:
    """(page, line, kW) for short title lines that name a model and its kW ('C13GC - 400kw')."""
    return [(pg.page, ln.strip(), float(m.group("kw"))) for pg in sub_pages for ln in pg.text.split("\n")
            if (m := _TITLE_KW.match(ln.strip()))]


def _rule_rating_conflict(req, finding, sub_pages, spec_pages, doc_id):
    """A power-rating requirement while the submittal's own title lines name two different ratings -> needs_review,
    citing the line that disagrees with the spec and naming the other (B's S1-6, Cat D200 GC P18-01)."""
    b = to_base(1, req.unit) if req.unit else None
    if req.value is None or not b or b[0] != "power_kw":
        return None
    titles = rating_titles(sub_pages)
    if len({kw for _, _, kw in titles}) < 2:
        return None
    want = to_base(req.value, req.unit)[1]
    off = next((t for t in titles if abs(t[2] - want) > 0.01 * want), None)
    on = next((t for t in titles if abs(t[2] - want) <= 0.01 * want), None)
    if not off:
        return None
    fact = ProductFact(parameter="rating named in the submittal", value=off[2], unit="kW",
                       citation=_cite(doc_id, off[0], off[1]))
    other = f"p.{on[0]} says '{on[1]}'" if on else "other pages name another rating"
    expl = (f"The submittal contradicts itself: p.{off[0]} says '{off[1]}', while {other}. Ask the supplier which "
            f"unit is offered before deciding. Proposed: {finding.verdict}.")
    return _finding(req, fact, "needs_review", 0.5, expl,
                    ["the submittal names two different ratings (checked by code)"], spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# a requirement that points to another spec section that was not supplied
# ---------------------------------------------------------------------------
_SECTION_REF = re.compile(r"\b(?:section|sect\.|ref\.?)\s*(\d{2})\s?(\d{2})\s?(\d{2})(?:\.\d+)?", re.I)


def referenced_sections_missing(req: Requirement, spec_pages: list[Page]) -> list[str]:
    """'Warranty per Section 01 78 30' while the spec supplied has no 'SECTION 01 78 30' -> ['01 78 30']."""
    refs = {" ".join(m) for m in _SECTION_REF.findall(f"{req.citation.quote} {req.value_text or ''}")}
    if not refs:
        return []
    # a section is supplied when its own heading starts a line ('SECTION 26 32 13'), not when it is mentioned
    have = {"".join(m) for p in spec_pages
            for m in re.findall(r"(?m)^\s*SECTION\s+(\d{2})\s?(\d{2})\s?(\d{2})", p.text)}
    return sorted(r for r in refs if r.replace(" ", "") not in have)


def _rule_referenced_section(req, finding, spec_pages):
    """The full requirement lives in a section we were not given: never 'complies' (B's S1-1, Ellington 01 78 30)."""
    if finding.verdict not in ("complies", "missing"):
        return None   # the term lives in a section we do not have: 'missing' is not provable either
    gone = referenced_sections_missing(req, spec_pages)
    if not gone:
        return None
    finding.explanation = (f"The spec points to Section {', '.join(gone)} for this, and that section was not "
                           f"supplied, so the full requirement cannot be checked. Proposed: {finding.verdict}. "
                           f"{finding.explanation}")
    finding.verdict, finding.gate.passed = "needs_review", False
    finding.gate.confidence = min(finding.gate.confidence, 0.5)
    finding.gate.reasons.append(f"referenced section not supplied: {', '.join(gone)} (checked by code)")
    return finding


# ---------------------------------------------------------------------------
# a listing claimed in a codes list that carries a 'may not be available in all configurations' note
# ---------------------------------------------------------------------------
_NOT_ALL = re.compile(r"may not be available|not (?:be )?available (?:in|on|for) all|available (?:in|on) (?:some|select)|"
                      r"depending on (?:the )?(?:model|configuration|option)", re.I)


def _rule_conditional_listing(req, finding, sub_pages):
    """'UL2200' in a list of codes under 'Codes may not be available in all model configurations' (P15-08): the
    listing depends on the configuration ordered, so it is a question for the supplier, not 'complies'."""
    if finding.verdict != "complies" or finding.product_fact is None:
        return None
    if not (_ids(f"{req.parameter} {req.value_text or ''} {req.citation.quote}") & _ids(
            f"{finding.product_fact.value_text or ''} {finding.product_fact.citation.quote}")):
        return None
    need = _ids(f"{req.parameter} {req.value_text or ''} {req.citation.quote}")
    if any(need & _ids(desc) for _, desc, _ in bom_lines(sub_pages)):
        return None   # the bill of material selects it: _rule_bom_listing confirms it
    pg = next((p for p in sub_pages if p.page == finding.product_fact.citation.page), None)
    line = next((ln.strip() for ln in (pg.text.split("\n") if pg else [])
                 if _NOT_ALL.search(ln) and re.search(r"code|standard|complian|listing|option", ln, re.I)), None)
    if not line:
        return None
    finding.explanation = (f"The listing appears in a list of codes, but the same page says '{line[:100]}'. Confirm "
                           f"it applies to the configuration ordered. Proposed: complies. {finding.explanation}")
    finding.verdict, finding.gate.passed = "needs_review", False
    finding.gate.confidence = min(finding.gate.confidence, 0.5)
    finding.gate.reasons.append("listing claimed under a 'not available in all configurations' note (checked by code)")
    return finding


# ---------------------------------------------------------------------------
# negative configuration lines: "NO 2ND CIRCUIT BREAKER", "LESS BATTERY CHARGER", "SPACE HEATER: NONE"
# ---------------------------------------------------------------------------
_NEG = re.compile(r"^(?:[\w./-]*\d[\w./-]*\s+)?(?:NO|WITHOUT|LESS)\s+(?P<item>[A-Z0-9][A-Z0-9 &/,.'()-]{2,80})$"
                  r"|^(?P<item2>[A-Z][A-Z0-9 &/,.'()-]{2,60}?)\s*[:-]\s*NONE\s*$")
_ORDINAL = re.compile(r"\b(2nd|second|two|2|dual|additional|extra|3rd|third|three|3)\b", re.I)
_NEG_GENERIC = {"option", "option", "standa", "provid", "includ", "requir", "suppli"}


def negative_lines(pages: list[Page]) -> list[tuple[int, str, str]]:
    """(page, item, line) for configuration lines that say something is NOT provided. Only lines printed in
    capitals (bills of material, order sheets), so ordinary prose ('No fuel spills...') never counts."""
    out = []
    for page, ln in _lines(pages):
        for cell in ln.split("|"):   # a table row read from a picture: '1 | NO 2ND CIRCUIT BREAKER'
            cell = cell.strip()
            letters = [c for c in cell if c.isalpha()]
            if len(letters) < 6 or sum(c.isupper() for c in letters) / len(letters) < 0.8:
                continue
            mt = _NEG.match(cell)
            if mt:
                out.append((page, (mt.group("item") or mt.group("item2")).strip(" .,"), ln.strip()))
    return out


def _rule_negative_line(req, finding, sub_pages, spec_pages, doc_id):
    """The configuration says the required item is NOT provided -> deviates, citing that line. A numbered item
    ('NO 2ND CIRCUIT BREAKER') only counts against a requirement that also asks for a second / two of them."""
    if finding.verdict == "deviates":
        return None
    want_text = f"{req.parameter} {req.value_text or ''}"
    want = _stems(want_text) - _NEG_GENERIC
    for page, item, line in negative_lines(sub_pages):
        words = {w for w in _stems(_ORDINAL.sub(" ", item)) if not w.isdigit()} - _NEG_GENERIC
        if not words or not words <= want:
            continue
        is_count = (to_base(1, req.unit) or ("",))[0] == "count"   # '2 heaters', not '400 A'
        if _ORDINAL.search(item) and not (_ORDINAL.search(want_text) or (is_count and (req.value or 0) >= 2)):
            continue   # 'NO 2ND BREAKER' says nothing against a requirement for one breaker (e.g. a 400 A breaker)
        fact = ProductFact(parameter=f"{item.lower()} (not provided)", value_text=line,
                           citation=_cite(doc_id, page, line))
        expl = (f"The submittal's configuration says this is not provided: '{line}' (p.{page}). The spec requires "
                f"it ('{req.citation.quote[:80]}').")
        return _finding(req, fact, "deviates", 0.85, expl,
                        finding.gate.reasons + ["configuration line says NOT provided (checked by code)"],
                        spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# conflicting values: the sheet prints another range for the same item that DOES meet the spec
# ---------------------------------------------------------------------------
_ADJ_RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*(?:-|–|—|to|through)\s*(\d+(?:\.\d+)?)\s*"
                        r"(seconds?|secs?|s|minutes?|mins?|hours?|hrs?|h|%|hz|v|kv|a|°\s*[cf]|º\s*[cf])(?![a-z])", re.I)
_WEAK = {"time", "delay", "adjust", "adjustable", "range", "value", "control", "contro", "config", "settin",
         "setting", "period", "functi", "minute", "second", "hour", "hours", "provid"}


def _join(text: str) -> str:
    """'cool down' / 'cool-down' / 'COOLDOWN' -> 'cooldown', so the same item is found however it is printed."""
    return re.sub(r"\b(cool|warm|start|shut|time)[\s-]+(down|up|out)\b", r"\1\2", (text or "").lower())


def _covers(req: Requirement, lo: float, hi: float, unit: str) -> Optional[bool]:
    b_lo, b_hi = to_base(lo, unit), to_base(hi, unit)
    r = to_base(req.value, req.unit) if req.value is not None else None
    if not (b_lo and b_hi and r) or b_lo[0] != r[0]:
        return None
    if req.value_max is not None:
        rmax = to_base(req.value_max, req.unit)
        return bool(rmax) and b_lo[1] <= r[1] + 1e-9 and b_hi[1] >= rmax[1] - 1e-9   # adjustable over the whole range
    if req.operator == ">=":
        return b_hi[1] >= r[1] - 1e-9
    if req.operator == "<=":
        return b_lo[1] <= r[1] + 1e-9
    return None


def _rule_conflicting_values(req, finding, sub_pages, spec_pages, doc_id):
    """A deviation decided from one printed range, while the same sheet prints another range for the SAME item that
    meets the spec ('Time delay of 0-600 seconds prior to shutdown' vs 'time delay engine cooldown (0-3600 sec)'):
    the sheet contradicts itself, so a person checks. Never turns a deviation into complies."""
    if finding.verdict != "deviates" or req.value is None:
        return None
    want = {w for w in _stems(_join(req.parameter)) if w not in _WEAK}
    if not want:
        return None
    for pg in sub_pages:
        text = pg.text.replace("\n", " ")
        for mt in _ADJ_RANGE.finditer(text.replace(",", "")):
            lead = _join(text.replace(",", "")[max(0, mt.start() - 50):mt.start()])
            if not want <= _stems(lead):
                continue   # the words just before the range must name the same item
            unit = re.sub(r"\s", "", mt.group(3))
            if _covers(req, float(mt.group(1)), float(mt.group(2)), unit):
                quote = text.replace(",", "")[max(0, mt.start() - 40):mt.end() + 1].strip()
                q = next((ln for ln in pg.text.split("\n") if mt.group(0).split()[0] in ln.replace(",", "")), quote)
                fact = ProductFact(parameter=req.parameter, value=float(mt.group(1)), value_max=float(mt.group(2)),
                                   unit=unit, value_text=mt.group(0), citation=_cite(doc_id, pg.page, q.strip()))
                expl = (f"The data sheet is not consistent: this finding's value does not meet the spec, but page "
                        f"{pg.page} also prints '{q.strip()[:80]}', which does. A person confirms which applies. "
                        f"Proposed: deviates. {finding.explanation}")
                return _finding(req, fact, "needs_review", 0.5, expl, finding.gate.reasons +
                                ["the data sheet prints another value for the same item that meets the spec "
                                 "(checked by code)"], spec_pages, sub_pages)
    return None


# ---------------------------------------------------------------------------
# the whole spec sentence a requirement's quote comes from
# ---------------------------------------------------------------------------
_SENTENCE_INDEX: dict[int, tuple[list[Page], list[tuple[int, str, str]]]] = {}


def _sentence_index(pages: list[Page]) -> list[tuple[int, str, str]]:
    """(page, sentence, normalised sentence) for every sentence, built once per document."""
    from speccheck.s1_compliance import _sentences
    from speccheck.citations import norm
    hit = _SENTENCE_INDEX.get(id(pages))
    if hit is None or hit[0] is not pages:
        hit = (pages, [(pg.page, s, norm(s)) for pg in pages for s in _sentences(pg.text)])
        if len(_SENTENCE_INDEX) >= 4:
            _SENTENCE_INDEX.clear()
        _SENTENCE_INDEX[id(pages)] = hit
    return hit[1]


def spec_sentence(req: Requirement, spec_pages: list[Page]) -> Optional[tuple[int, str]]:
    """(page, sentence) holding the requirement's quote. The AI often quotes only part of a sentence."""
    from speccheck.citations import norm
    q = norm(req.citation.quote)[:60]
    if len(q) < 8:
        return None
    found = [(p, s) for p, s, n in _sentence_index(spec_pages) if q in n]
    return next((x for x in found if x[0] == req.citation.page), found[0] if found else None)   # cited page first


def _new_req(parameter: str, operator: str, page: int, quote: str, doc_id: str, value=None, unit=None,
             value_text=None) -> Requirement:
    return Requirement(req_id="", parameter=parameter, operator=operator, value=value, unit=unit,
                       value_text=value_text, citation=Citation(doc_id=doc_id, page=page, quote=quote[:300]))


# ---------------------------------------------------------------------------
# warranty start: 'five years ... from the date of generator commissioning' is two checks, the duration and the
# event the warranty starts from. A start tied to the factory ship date can end the cover before the spec's term.
# ---------------------------------------------------------------------------
_EVENTS = [(0, re.compile(r"\bship(?:ped|ment|ping)?\b|\bdispatch|\binvoice|\bmanufactur|\bdate of sale|\bpurchase", re.I)),
           (1, re.compile(r"\bdeliver|\breceipt\b|\barriv", re.I)),
           (2, re.compile(r"\binstall", re.I)),
           (3, re.compile(r"start[\s-]?up|\binitial start|\bcommission", re.I)),
           (4, re.compile(r"\bacceptance|substantial completion|final completion|beneficial (?:use|occupancy)", re.I))]
_EVENT_NAMES = {0: "shipment", 1: "delivery", 2: "installation", 3: "start-up / commissioning",
                4: "acceptance / completion"}
_FROM_EVENT = re.compile(r"\b(?:from|(?:starting|beginning|commencing)\s+(?:at|from|on|with))\s+(?:the\s+)?"
                         r"(?:date\s+of\s+)?(?:the\s+)?([^,.;]{3,80})", re.I)
_SOONER = re.compile(r"whichever\s+(?:is|occurs|comes)?\s*(?:sooner|earlier|first|earliest)", re.I)
_PRODUCT_START = re.compile(r"warranty\s+start(?:\s+date)?|warranty\s+(?:period\s+)?(?:begins|starts|commences|"
                            r"shall\s+begin|will\s+begin)", re.I)


def _event_ranks(text: str) -> set[int]:
    return {rank for rank, rx in _EVENTS if rx.search(text or "")}


def _from_ranks(text: str) -> set[int]:
    """Events named in 'from (the date of) ...' clauses only ('warranted by the manufacturer' is not an event)."""
    return set().union(*(_event_ranks(mt.group(1)) for mt in _FROM_EVENT.finditer(text or ""))) \
        if _FROM_EVENT.search(text or "") else set()


def warranty_start_requirements(reqs: list[Requirement], spec_pages: list[Page], doc_id: str) -> list[Requirement]:
    """One 'warranty start date' requirement per spec warranty sentence that names the event the warranty runs
    from. Not added when one exists already, or when the spec itself allows a shipment-based start."""
    if any("warrant" in r.parameter.lower() and re.search(r"start|commenc|begin", r.parameter, re.I) for r in reqs):
        return []
    out, seen = [], set()
    for r in reqs:
        if "warrant" not in f"{r.parameter} {r.citation.quote}".lower():
            continue
        found = spec_sentence(r, spec_pages)
        if not found or found[1] in seen:
            continue
        page, sent = found
        if "warrant" not in sent.lower():
            continue
        clause = next((mt for mt in _FROM_EVENT.finditer(sent) if _event_ranks(mt.group(1))), None)
        if clause is None or 0 in _from_ranks(sent):
            continue   # the spec itself lets the warranty run from shipment / dispatch
        seen.add(sent)
        event = re.sub(r"\s+", " ", clause.group(0)).strip()
        quote = r.citation.quote if event.lower() in re.sub(r"\s+", " ", r.citation.quote).lower() else sent
        out.append(_new_req("warranty start date", "present", page, quote, doc_id, value_text=event))
    return out


def warranty_start_statements(sub_pages: list[Page]) -> list[tuple[int, str, frozenset]]:
    """(page, text, event ranks) for each place the submittal says when its warranty starts: a sentence such as
    'The warranty start date is the date of initial start up ... or 18 months after factory ship date', or a warranty
    line such as 'Warranty 5 years / 2,500 hours, parts, labor and travel, from date of startup'."""
    out = [(p, s, frozenset(_event_ranks(s))) for p, s, _ in _sentence_index(sub_pages)
           if len(s) <= 400 and _PRODUCT_START.search(s) and _event_ranks(s)]
    for page, ln in _lines(sub_pages):   # a warranty TERM line: it states a duration ('5 years') and its start
        if "warrant" in ln.lower() and _YEARS.search(ln) and not _PRODUCT_START.search(ln) and (r := _from_ranks(ln)):
            out.append((page, ln, frozenset(r)))
    return out


def _rule_warranty_start(req, finding, sub_pages, spec_pages, doc_id):
    """The spec's start event against the submittal's own warranty-start statement, by the order of events:
    shipment < delivery < installation < start-up / commissioning < acceptance / completion.
    A 'warranty start date' requirement: same or later -> complies; a shipment-based start against a start-up or
    later event -> deviates; any other earlier start -> needs_review.
    A whole warranty requirement ('5 years ... starting at Owner acceptance') that the AI called a deviation: when the
    offered term is not shorter and the start is earlier but not shipment-based -> needs_review (a person decides)."""
    if "warrant" not in req.parameter.lower():
        return None
    start_req = bool(re.search(r"start|commenc|begin", req.parameter, re.I))
    text_dev = finding.verdict == "deviates" and "text requirement judged by AI" in finding.gate.reasons
    if not start_req and not text_dev:
        return None
    need = (_event_ranks(req.value_text or "") if start_req else set()) or \
        _from_ranks(f"{req.value_text or ''} {req.citation.quote}")
    if not need:
        return None
    spec_rank = min(need)
    stated = warranty_start_statements(sub_pages)
    if not stated:
        return None
    page, sent, _ = stated[0]
    fact = ProductFact(parameter="warranty start (submittal)", value_text=sent[:200], citation=_cite(doc_id, page, sent))
    reason = ["warranty start events compared by code"]
    if len({r for _, _, r in stated}) > 1:
        if not start_req:
            return None
        return _finding(req, fact, "needs_review", 0.5,
                        f"The submittal states the warranty start in more than one way (e.g. p.{page}: '{sent[:90]}'). "
                        f"Ask the supplier which applies.", reason, spec_pages, sub_pages)
    have = set(stated[0][2])
    earliest = min(have)
    shipment_start = earliest == 0 and spec_rank >= 3 and (len(have) == 1 or bool(_SOONER.search(sent)))
    if not start_req:   # only soften an AI deviation whose term is met and whose start is earlier but not shipment
        y_req, y_off = _YEARS.search(f"{req.value_text or ''} {req.citation.quote}"), _YEARS.search(sent)
        h_req, h_off = _HOURS.search(f"{req.value_text or ''} {req.citation.quote}"), _HOURS.search(sent)
        if earliest >= spec_rank or shipment_start or not (y_req and y_off):
            return None
        if to_base(float(y_off.group(1)), y_off.group(2))[1] < to_base(float(y_req.group(1)), y_req.group(2))[1]:
            return None
        if h_req and h_off and float(h_off.group(1).replace(",", "")) < float(h_req.group(1).replace(",", "")):
            return None
        return _finding(req, fact, "needs_review", 0.5,
                        f"The offered term meets the spec, but the warranty starts at {_EVENT_NAMES[earliest]} "
                        f"(p.{page}: '{sent[:100]}'), while the spec starts it at {_EVENT_NAMES[spec_rank]}. A person "
                        f"decides. Proposed: deviates. {finding.explanation}", reason, spec_pages, sub_pages)
    if earliest >= spec_rank:
        return _finding(req, fact, "complies", 0.8,
                        f"The warranty starts at {_EVENT_NAMES[earliest]} (p.{page}), not before the spec's "
                        f"start ({req.value_text or req.citation.quote[:60]}).", reason, spec_pages, sub_pages)
    if shipment_start:
        return _finding(req, fact, "deviates", 0.85,
                        f"The spec runs the warranty {req.value_text or 'from a later event'}; the submittal starts it "
                        f"at {_EVENT_NAMES[earliest]} or earlier events (p.{page}: '{sent[:120]}'), so the cover can "
                        f"end before the term the spec requires.", reason, spec_pages, sub_pages)
    return _finding(req, fact, "needs_review", 0.5,
                    f"The submittal ties the warranty start to {_EVENT_NAMES[earliest]} (p.{page}: '{sent[:120]}'); the "
                    f"spec runs it {req.value_text or ''}. Which comes first depends on the project schedule.",
                    reason, spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# a breaker sentence that says 'N percent rated' but no requirement holds the percent rating
# ---------------------------------------------------------------------------
_PCT_RATED = re.compile(r"(\d{2,3})\s*(?:%|percent)\s*rated", re.I)


def breaker_percent_requirements(reqs: list[Requirement], spec_pages: list[Page], doc_id: str) -> list[Requirement]:
    near = [r for r in reqs if re.search(r"breaker|percent|%", f"{r.parameter} {r.value_text or ''} {r.citation.quote}",
                                         re.I)]
    sent_of = {id(r): spec_sentence(r, spec_pages) for r in near}
    out, seen = [], set()
    for r in near:
        found = sent_of[id(r)]
        if not found or found[1] in seen or not re.search(r"breaker", found[1], re.I):
            continue
        mt = _PCT_RATED.search(found[1])
        if not mt:
            continue
        seen.add(found[1])
        n = float(mt.group(1))
        held = any((to_base(1, o.unit) or ("",))[0] == "percent" and o.value == n or
                   re.search(rf"\b{mt.group(1)}\s*(?:%|percent)", f"{o.parameter} {o.value_text or ''}", re.I)
                   for o in near if sent_of[id(o)] == found)
        if not held:
            out.append(_new_req("circuit breaker percent rating", ">=", found[0], found[1], doc_id, value=n, unit="%",
                                value_text=f"{mt.group(1)} percent rated"))
    return out


# ---------------------------------------------------------------------------
# the submittal's own list of exceptions to the specification
# ---------------------------------------------------------------------------
_EXC_HEAD = re.compile(r"^\s*(?:exceptions?|deviations?)(?:\s+(?:and|&)\s+clarifications?\s*:?|"
                       r"\s*(?:to|from)\s+(?:the\s+)?(?:spec\w*|specified)\b.*|\s*:)\s*$", re.I)
_EXC_ITEM = re.compile(r"^\s*(?:[-•*·]|\d{1,2}[.)]|(?:exception|deviation|clarification)\s*\d{0,2}\s*[:.)-])\s+(.+)$",
                       re.I)
_SPEC_REF = re.compile(r"^\s*(\d{1,2}\.\d{1,2}(?:\.[A-Za-z0-9]{1,3})*)\.?\s+(.+)$")
_OMIT = re.compile(r"\bnot\s+(?:be\s+)?(?:included|provided|supplied|furnished|offered)\b|\bby others\b|\bexcluded\b|"
                   r"\bomitted\b|\bdeleted\b", re.I)
_OMIT_WORDS = {"includ", "provid", "suppli", "furnis", "offere", "others", "exclud", "omitte", "delete", "above",
               "below", "follow"}
_ENUM = re.compile(r"^\s*(?:\d{1,2}\.\d{2}\b|(?:\d{1,2}|[A-Z]|[a-z])[.)]\s)")


def exception_items(sub_pages: list[Page]) -> list[tuple[int, Optional[str], str, str]]:
    """(page, spec ref or None, item text, first line) for each item under an 'Exception(s) to the specification' or
    'Exceptions and clarifications' heading. Items start with a bullet, a number, or 'Exception 1:' / 'Clarification:';
    following lines continue the item."""
    out = []
    for pg in sub_pages:
        lines = [ln.strip() for ln in pg.text.split("\n")]
        for i, ln in enumerate(lines):
            if not _EXC_HEAD.match(ln):
                continue
            cur = None
            for nxt in lines[i + 1:i + 40]:
                if not nxt:
                    continue
                mt = _EXC_ITEM.match(nxt)
                if mt:
                    if cur:
                        out.append(cur)
                    body = mt.group(1).strip()
                    ref = _SPEC_REF.match(body)
                    cur = (pg.page, ref.group(1) if ref else None, ref.group(2) if ref else body, nxt)
                elif cur and not re.match(r"^[A-Z][A-Za-z /]{2,30}:\s", nxt):
                    cur = (cur[0], cur[1], f"{cur[2]} {nxt}", cur[3])
                else:
                    break
            if cur:
                out.append(cur)
    return out


def _spec_lines(spec_pages: list[Page]) -> list[tuple[int, str]]:
    return [(p, ln) for p, ln in _lines(spec_pages)]


def spec_paragraph(ref: str, spec_pages: list[Page]) -> Optional[tuple[int, str, str]]:
    """'2.04.I.6' -> (page, first line, paragraph text) of item 6 under I. under 2.04, else None."""
    parts = ref.split(".")
    if len(parts) < 2:
        return None
    lines = _spec_lines(spec_pages)
    want = [rf"^\s*{re.escape(parts[0])}\.{re.escape(parts[1])}\b"] + [rf"^\s*{re.escape(x)}[.)]\s" for x in parts[2:]]
    i = 0
    for rx in want:
        while i < len(lines) and not re.match(rx, lines[i][1]):
            i += 1
        if i >= len(lines):
            return None
        start = i
        i += 1
    page, first = lines[start]
    text = [first]
    for _, ln in lines[start + 1:start + 12]:
        if _ENUM.match(ln):
            break
        text.append(ln)
    return page, first, " ".join(text)


def _item_words(text: str) -> set[str]:
    return {w for w in _stems(_OMIT.sub(" ", text)) if not w.isdigit()} - _OMIT_WORDS


def exception_findings(reqs: list[Requirement], findings: list[Finding], spec_pages: list[Page], sub_pages: list[Page],
                       doc_id: str, next_id: int) -> list[Finding]:
    """Apply the submittal's own exceptions. An item that says the spec item is NOT included / by others is a
    deviation of every requirement that names it; when no requirement names it, the one spec line that does becomes
    a requirement. Any other exception (a declared change) only sends a 'complies' on the paragraph it cites to a
    person. Returns the new findings; existing ones are changed in place."""
    from speccheck.s1_compliance import _covered
    new = []
    by_id = {f.requirement.req_id: i for i, f in enumerate(findings)}
    for page, ref, text, first in exception_items(sub_pages):
        words = _item_words(text)
        para = spec_paragraph(ref, spec_pages) if ref else None
        fact = ProductFact(parameter="exception to the specification (submittal)", value_text=text[:200],
                           citation=_cite(doc_id, page, first))
        if _OMIT.search(text):
            if len(words) < 2:
                continue
            hit = [f for f in findings if words <= _stems(
                f"{f.requirement.parameter} {f.requirement.value_text or ''} {f.requirement.citation.quote}")]
            for f in hit:
                if f.verdict != "deviates":
                    findings[by_id[f.requirement.req_id]] = _finding(
                        f.requirement, fact, "deviates", 0.85,
                        f"The submittal lists this as an exception to the specification: '{text[:120]}' (p.{page}).",
                        f.gate.reasons + ["listed in the submittal's exceptions (checked by code)"], spec_pages, sub_pages)
            if hit:
                continue
            cands = ([(para[0], para[1])] if para and words <= _stems(para[2]) else
                     [(p, ln) for p, ln in _spec_lines(spec_pages) if words <= _stems(ln)])
            if len({ln for _, ln in cands}) != 1:
                continue   # no spec line, or several: nothing is claimed
            sp, line = cands[0]
            if _covered(line, [r.citation.quote for r in reqs]):
                continue
            clean = re.sub(r"^\s*(?:\d{1,2}|[A-Za-z])[.)]\s*", "", line).strip()
            clean_param = re.sub(r"^(?:one|two|three|four|five|six)\s*\(\d+\)\s*", "", clean, flags=re.I).rstrip(".")
            r = _new_req(clean_param.lower()[:80], "present", sp, clean, spec_pages[0].doc_id if spec_pages else "",
                         value_text=clean_param)
            r.req_id = f"R{next_id + len(new)}"
            new.append(_finding(r, fact, "deviates", 0.85,
                                f"The submittal lists this as an exception to the specification: '{text[:120]}' "
                                f"(p.{page}). The spec requires '{clean[:100]}' (p.{sp}).",
                                ["listed in the submittal's exceptions (checked by code)",
                                 "requirement line found by code from the exception"], spec_pages, sub_pages))
        elif para and len(words & _stems(para[2])) >= 2:
            pnorm = re.sub(r"\s+", " ", para[2]).lower()
            for f in findings:
                q = re.sub(r"\s+", " ", f.requirement.citation.quote).lower()[:60]
                if f.verdict == "complies" and q and q in pnorm:
                    f.explanation = (f"The submittal lists an exception to this paragraph ({ref}): '{text[:120]}' "
                                     f"(p.{page}). A person checks what is offered instead. Proposed: complies. "
                                     f"{f.explanation}")
                    f.verdict, f.gate.passed = "needs_review", False
                    f.gate.confidence = min(f.gate.confidence, 0.5)
                    f.gate.reasons.append("paragraph listed in the submittal's exceptions (checked by code)")
    return new


# ---------------------------------------------------------------------------
# a different finish-coat material: 'Finish coat two-part aliphatic urethane' vs 'top coated with polysiloxane'
# ---------------------------------------------------------------------------
_COAT_ROLE = re.compile(r"\b(?:finish|top|final)[\s-]*coat(?:ed|ing|s)?\b(?:\s+(?:with|in|of))?([^.;]{0,50})", re.I)
_COAT_FAMILY = [("urethane", re.compile(r"(?:poly)?urethane", re.I)), ("polysiloxane", re.compile(r"(?:poly)?siloxane", re.I)),
                ("epoxy", re.compile(r"\bepoxy", re.I)), ("alkyd", re.compile(r"\balkyd", re.I)),
                ("acrylic", re.compile(r"\bacrylic", re.I)), ("polyester", re.compile(r"\bpolyester", re.I)),
                ("latex", re.compile(r"\blatex", re.I)), ("fluoropolymer", re.compile(r"fluoropolymer|\bpvdf\b", re.I))]


def _coat_families(text: str) -> set[str]:
    out = set()
    for mt in _COAT_ROLE.finditer(text or ""):
        out |= {name for name, rx in _COAT_FAMILY if rx.search(mt.group(1))}
    return out


_COAT_WORDS = {"finish", "coat", "coatin", "top", "topcoa", "final", "dry", "film", "thickn", "mils", "dft", "paint",
                "primer", "color", "colour", "system", "materi"}


def _rule_coating_material(req, finding, sub_pages, spec_pages, doc_id):
    """The spec names the finish (top) coat material; the submittal's top coat is a different material family.
    The item the requirement is about (tank, enclosure, doors...) must be named on the page of that coating line
    -> deviates; otherwise the line may be about another item -> needs_review. Same family -> no verdict here."""
    if finding.verdict == "deviates":
        return None
    want = _coat_families(f"{req.value_text or ''} {req.citation.quote}")
    if len(want) != 1:
        return None
    hits = [(p, s, fam) for p, s, _ in _sentence_index(sub_pages) if (fam := _coat_families(s))]
    have = set().union(*(h[2] for h in hits)) if hits else set()
    if len(have) != 1 or have & want:
        return None
    page, sent, _ = hits[0]
    fact = ProductFact(parameter="finish coat (submittal)", value_text=sent[:200], citation=_cite(doc_id, page, sent))
    item = _stems(req.parameter) - _COAT_WORDS
    page_words = _stems(next((p.text for p in sub_pages if p.page == page), ""))
    if item and item <= page_words:
        return _finding(req, fact, "deviates", 0.85,
                        f"The spec requires a {next(iter(want))} finish coat; the submittal's top coat is "
                        f"{next(iter(have))} (p.{page}: '{sent[:100]}'), a different material.",
                        ["finish coat material compared by code"], spec_pages, sub_pages)
    return _finding(req, fact, "needs_review", 0.5,
                    f"The spec requires a {next(iter(want))} finish coat for the {req.parameter}; the submittal's top "
                    f"coat is {next(iter(have))} (p.{page}: '{sent[:100]}'), but that page does not show it covers this "
                    f"item. A person checks.", ["finish coat material compared by code; item not shown on that page"],
                    spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# a labelled duration line in an order summary: 'Loadbank Testing Hours - 2'
# ---------------------------------------------------------------------------
_LABELLED_TIME = re.compile(r"^(?P<label>[A-Za-z][A-Za-z /&-]{2,60}?)\s+(?P<unit>hours?|hrs?|minutes?|mins?)\s*"
                            r"[-:–]\s*(?P<n>\d+(?:\.\d+)?)\s*$", re.I)


def _stems4(text: str) -> set[str]:
    return {w[:4] for w in _WORD.findall((text or "").lower()) if len(w) >= 4 and w not in _GENERIC}


def _rule_labelled_duration(req, finding, sub_pages, spec_pages, doc_id):
    """A test duration the spec requires, against a line that prints the unit in its label ('Loadbank Testing
    Hours - 2'). The label must name a test and share 2+ words with the requirement ('loadbank' = 'load bank')."""
    if finding.verdict in ("complies", "deviates") or req.value is None or not req.unit:
        return None
    if (to_base(1, req.unit) or ("",))[0] != "time_s" or not re.search(r"\btest", f"{req.parameter} {req.citation.quote}", re.I):
        return None
    want = _stems4(f"{req.parameter} {req.value_text or ''} {req.citation.quote}")
    found = []
    for page, ln in _lines(sub_pages):
        mt = _LABELLED_TIME.match(ln)
        if not mt or not re.search(r"test", mt.group("label"), re.I):
            continue
        label = re.sub(r"(?i)loadbank", "load bank", mt.group("label"))
        if len(want & _stems4(label)) < 2:
            continue
        v, unit = float(mt.group("n")), mt.group("unit")
        ok = compare(req.operator, req.value, req.value_max, req.unit, v, None, unit)
        if ok is None:
            return None
        found.append((page, ln, mt.group("label").strip().lower(), v, unit, ok))
    if not found:
        return None
    page, ln, label, v, unit, ok = found[0]
    fact = ProductFact(parameter=label, value=v, unit=unit, value_text=ln, citation=_cite(doc_id, page, ln))
    if len({f[5] for f in found}) > 1:   # the lines disagree (one meets the requirement, another does not)
        shown = "; ".join(f"'{f[1]}' (p.{f[0]})" for f in found[:4])
        return _finding(req, fact, "needs_review", 0.5,
                        f"The submittal states different durations: {shown}. A person confirms which one is supplied "
                        f"(required {req.value:g} {req.unit}).",
                        ["labelled lines read by code disagree"], spec_pages, sub_pages)
    return _finding(req, fact, "complies" if ok else "deviates", 0.85,
                    f"The submittal states '{ln}' (p.{page}): {v:g} {unit} "
                    f"{'meets' if ok else 'does not meet'} the required {req.value:g} {req.unit}."
                    + (f" {len(found) - 1} other line(s) agree." if len(found) > 1 else ""),
                    ["labelled line read by code", "numeric check by code"], spec_pages, sub_pages)


# ---------------------------------------------------------------------------
# derived fuel runtime: tank capacity / fuel use at the same load, both printed in the submittal
# ---------------------------------------------------------------------------
_TANK_CAP = re.compile(r"(\d[\d,]*(?:\.\d+)?)(?:\s+(?:us|u\.s\.|usable|useable))*\s*(gallons?|gal|litres?|liters?|l)\b"
                       r"(?!\s*/)", re.I)
_FUEL_USE = re.compile(r"(\d+(?:\.\d+)?)\s*(gal(?:lons?)?|l(?:itres?|iters?)?)\s*/\s*h(?:r|our)?\b", re.I)
_FULL_LOAD = re.compile(r"\b(?:100\s*%|full)\s*load\b", re.I)


def _rule_fuel_runtime(req, finding, sub_pages, spec_pages, doc_id):
    """'The sub-base fuel tank shall hold at least 24 hours of operation at full load' against two printed lines:
    the tank capacity ('UL 142 double-wall sub-base tank, 360 gal') and the fuel use at full load ('Fuel consumption
    at 100% load: 14.2 gal/h'). Runtime = capacity / use, by code. Only when exactly one capacity and one full-load
    fuel use are printed. A capacity not stated as usable must beat the requirement by 10%, else a person checks."""
    if finding.verdict in ("complies", "deviates") or req.value is None or not req.unit:
        return None
    rd = to_base(req.value, req.unit)
    text = f"{req.parameter} {req.value_text or ''} {req.citation.quote}"
    if not rd or rd[0] != "time_s" or not re.search(r"fuel|tank", text, re.I) or not _FULL_LOAD.search(text):
        return None
    caps, uses = [], []
    for page, ln in _lines(sub_pages):
        if re.search(r"\btank\b", ln, re.I) and not _FUEL_USE.search(ln) and (mt := _TANK_CAP.search(ln)):
            caps.append((page, ln, float(mt.group(1).replace(",", "")), mt.group(2)))
        if re.search(r"\bfuel\b", ln, re.I) and _FULL_LOAD.search(ln) and (mt := _FUEL_USE.search(ln)):
            uses.append((page, ln, float(mt.group(1)), mt.group(2)))
    if len({to_base(c[2], c[3])[1] for c in caps if to_base(c[2], c[3])}) != 1 or \
            len({to_base(u[2], u[3])[1] for u in uses if to_base(u[2], u[3])}) != 1:
        return None
    (cp, cl, cv, cu), (up, ul, uv, uu) = caps[0], uses[0]
    use_cite = _cite(doc_id, up, ul)
    if not verify_citation(use_cite, sub_pages).verified:
        return None
    hours = to_base(cv, cu)[1] / to_base(uv, uu)[1]
    need = rd[1] / 3600
    usable = bool(re.search(r"\b(?:usable|useable)\b", cl, re.I))
    fact = ProductFact(parameter="fuel tank capacity (submittal)", value=cv, unit=cu, value_text=cl,
                       citation=_cite(doc_id, cp, cl))
    calc = (f"{cv:g} {cu} (p.{cp}: '{cl[:70]}') / {uv:g} {uu}/h (p.{up}: '{ul[:70]}') = {hours:.1f} h; "
            f"the spec requires {need:g} h")
    reason = ["runtime worked out from two printed lines (checked by code)", "numeric check by code"]
    if hours < need:
        return _finding(req, fact, "deviates", 0.85, f"{calc}. Even the stated capacity does not reach it.",
                        reason, spec_pages, sub_pages)
    if usable or hours >= 1.1 * need:
        return _finding(req, fact, "complies", 0.85,
                        f"{calc}." + ("" if usable else " The capacity is not stated as usable, but the margin is "
                                                         "at least 10%."), reason, spec_pages, sub_pages)
    return _finding(req, fact, "needs_review", 0.5,
                    f"{calc}. The usable capacity is not stated, and the margin is under 10%: a person confirms.",
                    reason, spec_pages, sub_pages)


# deviations read from the order itself: an unselected catalog option does not change them
ORDER_REASONS = ("breaker percent rating read from the BOM (checked by code)",
                 "configuration line says NOT provided (checked by code)",
                 "listed in the submittal's exceptions (checked by code)",
                 "selected in the bill of materials (checked by code)")


def apply_doc_rules(req: Requirement, finding: Finding, facts_r: list[ProductFact], sub_facts: list[ProductFact],
                    sub_pages: list[Page], spec_pages: list[Page], model: Optional[str], doc_id: str) -> Finding:
    if is_alternate_only(req, spec_pages):
        if finding.verdict in ("deviates", "complies"):
            finding.explanation = (f"This requirement applies to the ALTERNATE bid only; the submittal is checked "
                                   f"against the base bid. Proposed: {finding.verdict}. {finding.explanation}")
            finding.verdict, finding.gate.passed = "needs_review", False
            finding.gate.reasons.append("alternate-bid requirement (checked by code)")
        return finding
    if is_plant_level(req):
        if finding.verdict in ("deviates", "complies"):
            finding.explanation = (f"This is a plant-level requirement (several sets together); one set's data sheet "
                                   f"cannot decide it. Proposed: {finding.verdict}. {finding.explanation}")
            finding.verdict, finding.gate.passed = "needs_review", False
            finding.gate.confidence = min(finding.gate.confidence, 0.5)
            finding.gate.reasons.append("plant-level requirement: a person checks it (checked by code)")
        return finding
    for rule in (lambda: _rule_negative_line(req, finding, sub_pages, spec_pages, doc_id),   # the order says NO
                 lambda: _rule_referenced_section(req, finding, spec_pages),
                 lambda: _rule_conditional_listing(req, finding, sub_pages),
                 lambda: _rule_option_column(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_footnote_condition(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_breaker_percent(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_warranty_start(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_coating_material(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_labelled_duration(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_fuel_runtime(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_rating_conflict(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_rating_table(req, model, sub_pages, spec_pages, doc_id),
                 lambda: _rule_either_or(req, finding, sub_facts, sub_pages, spec_pages, doc_id),
                 lambda: _rule_warranty(req, finding, sub_facts, sub_pages, spec_pages, doc_id),
                 lambda: _rule_exclusive_excitation(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_bom_listing(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_bom_number(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_dual_unit(req, finding, sub_pages, spec_pages, doc_id),
                 lambda: _rule_agency_compliant(req, finding, facts_r, spec_pages, sub_pages),
                 lambda: _rule_standard_vs_option(req, finding, facts_r, sub_facts, sub_pages, spec_pages),
                 lambda: _rule_conflicting_values(req, finding, sub_pages, spec_pages, doc_id)):
        out = rule()
        if out is not None:
            return out
    return finding
