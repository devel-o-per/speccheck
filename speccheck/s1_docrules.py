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
    if "warrant" not in text.lower():
        return None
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
def _rule_breaker_percent(req, finding, sub_pages, spec_pages, doc_id):
    """A breaker the spec wants 100 percent rated, selected in the BOM as 80% (P17-08)."""
    q = f"{req.parameter} {req.value_text or ''} {req.citation.quote}"
    mt = re.search(r"(\d{2,3})\s*(?:%|percent)\s*rated", q, re.I)
    if not mt or not re.search(r"breaker", q, re.I) or finding.verdict == "deviates":
        return None
    want = int(mt.group(1))
    amps = re.search(r"(\d{2,4})\s*a\b", q, re.I)
    for p, d, line in bom_lines(sub_pages):
        if not re.search(r"\bCB\b|breaker", d, re.I):
            continue
        if amps and not re.search(rf"\b{amps.group(1)}\s*A\b", d, re.I):
            continue
        got = re.search(r"\b(\d{2,3})\s*%", d)
        if got and int(got.group(1)) < want:
            fact = ProductFact(parameter="main circuit breaker (BOM)", value_text=line, citation=_cite(doc_id, p, line))
            expl = (f"The spec requires a {want}% rated breaker; the bill of material selects '{d}' (p.{p}), "
                    f"which is {got.group(1)}% rated.")
            return _finding(req, fact, "deviates", 0.85, expl, ["breaker percent rating read from the BOM (checked by code)"],
                            spec_pages, sub_pages)
    return None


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
        letters = [c for c in ln if c.isalpha()]
        if len(letters) < 6 or sum(c.isupper() for c in letters) / len(letters) < 0.8:
            continue
        mt = _NEG.match(ln.strip())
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
        if _ORDINAL.search(item) and not (_ORDINAL.search(want_text) or (req.value or 0) >= 2):
            continue   # 'NO 2ND BREAKER' says nothing against a requirement for one breaker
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
