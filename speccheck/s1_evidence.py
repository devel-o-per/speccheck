"""
S1 evidence rules: code reads the submittal's own printed lines to settle what the AI left open.

Every rule here is code only (no AI call) and works on lines the citation checker can find:
  - conflict_check        a numeric 'complies' while another printed value of the same quantity would deviate
                          -> needs_review (the submittal contradicts itself)
  - ai_complies_guard     the AI said 'complies' on a text requirement, but most of the required words are not
                          printed in the text it linked -> needs_review
  - search_before_missing the AI said 'missing', but the item is printed (spelling variants, synonyms):
                          value printed with it -> complies; value 'to be stamped / TBD / by test' -> needs_review;
                          otherwise needs_review
  - stated_term (b1)      the required value or term AND the requirement's item words are printed on ONE line
                          (or table row), with no condition, footnote, negation or option word on it -> complies
  - standard_ids (b2)     every standard the requirement names is printed word for word -> complies
  - voltage rules (b2)    a printed voltage list that includes the required system voltage -> complies;
                          same system voltage printed with another connection (delta vs wye) -> deviates
  - order_page (b2)       a requirement with no value: its item printed on the order page (bill of material,
                          selected options) -> complies
  - derived_kva (b2)      kVA from kW and power factor only when both are printed on one line
  - printed_nowhere (7)   the requirement's own item is printed nowhere, every page was read -> missing (0.75)
Requirements code adds from spec text no extracted requirement holds:
  - standard_requirements a standard ID in a 'shall / conforming / per' sentence
  - voltage_line_requirements a voltage-with-connection line ('12470 GRD Y/7200 VOLTS')

Person A owns this file.
"""
from __future__ import annotations

import re
from typing import Optional

from speccheck.citations import verify_citation
from speccheck.pdf_reader import Page, page_list
from speccheck.schemas import Citation, Finding, GateResult, ProductFact, Requirement
from speccheck.units import compare, connection, numbers_in, to_base, voltage_options

# ---------------------------------------------------------------------------
# Words: spelling variants and a small table of names for the same thing
# ---------------------------------------------------------------------------


def norm(t: str | None) -> str:
    """lower case; hyphens, slashes, punctuation -> spaces ('Dead-Front' = 'dead front'); keeps '%' and decimals."""
    t = (t or "").lower().replace("º", "°")
    t = re.sub(r"\.(?!\d)", " ", t)
    t = re.sub(r"[^a-z0-9%.°]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def joined(t: str | None) -> str:
    """letters and digits only: 'Loop-Feed' = 'loopfeed'; also reads drawing text printed without spaces."""
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


# Each group: names for the same item or the same value. Kept small and general (no document's own words).
SYNONYMS: list[set[str]] = [
    {"temperature rise", "rise", "awr", "average winding rise", "winding rise", "temp rise"},
    {"impedance", "%z", "%iz", "percent impedance", "impedance voltage"},
    {"insulating fluid", "insulating liquid", "dielectric fluid", "dielectric liquid"},
    {"vector group", "connection", "winding connection", "phase displacement"},
    {"natural ester", "fr3", "envirotemp fr3", "natural ester fluid", "seed oil", "vegetable oil"},
    {"mineral oil", "transformer oil"},
    {"battery charger", "charger"},
    {"dead front", "deadfront"},
    {"live front", "livefront"},
    {"loop feed", "loop in loop out"},
    {"radial feed"},
    {"bil", "basic impulse level", "basic insulation level", "basic lightning impulse"},
    {"losses", "loss"},
    {"nameplate", "name plate", "rating plate"},
    {"permanent magnet", "pmg"},
    {"automatic transfer switch", "ats", "transfer switch"},
    {"circuit breaker", "breaker"},
    {"tap changer", "taps", "tap"},
    {"liquid level gauge", "oil level gauge", "fluid level gauge", "level gauge"},
    {"pressure relief", "pressure relief valve", "relief valve"},
    {"pressure vacuum gauge", "pressure vacuum", "vacuum gauge"},
    {"temperature gauge", "liquid temperature gauge", "oil temperature gauge", "thermometer"},
]
# a value name that also names its item: 'FR3' alone is an insulating fluid, 'AWR' alone is a temperature rise
SELF_NAMING = {"fr3": "insulating fluid", "envirotemp fr3": "insulating fluid", "natural ester": "insulating fluid",
               "mineral oil": "insulating fluid", "awr": "temperature rise", "%iz": "impedance", "%z": "impedance"}


def names_for(phrase: str) -> set[str]:
    p = norm(phrase)
    out = {p} if p else set()
    for g in SYNONYMS:
        if p in g:
            out |= g
    return out


def printed(phrase: str, text_norm: str, text_joined: str = "") -> bool:
    """The phrase is printed in the text: as words (plural allowed), or letters-only for longer phrases."""
    p = norm(phrase)
    if not p:
        return False
    if re.search(rf"(?<![a-z0-9]){re.escape(p)}(?:s|es)?(?![a-z0-9])", text_norm):
        return True
    j = joined(phrase)
    code = len(j) >= 3 and bool(re.search(r"\d", j)) and bool(re.search(r"[a-z]", j))   # 'FR3' in '...AWRFR3'
    return (len(j) >= 6 or code) and j in text_joined


def stem(word: str) -> str:
    """'fusing' / 'fuses' -> 'fus'; 'padlocking' -> 'padlo'; at most 5 letters."""
    w = norm(word)
    for suf in ("ings", "ing", "es", "ed", "s"):
        if len(w) - len(suf) >= 3 and w.endswith(suf):
            w = w[:-len(suf)]
            break
    return w[:5]


def stem_printed(word: str, text_norm: str) -> bool:
    """A word printed at the start of a word: 'padlock' finds 'padlocking', 'fusing' finds 'fuses';
    short words must be whole."""
    w = norm(word)
    if len(w) >= 5:
        return re.search(rf"(?<![a-z0-9]){re.escape(stem(w))}", text_norm) is not None
    return re.search(rf"(?<![a-z0-9]){re.escape(w)}s?(?![a-z0-9])", text_norm) is not None


_GENERIC_ITEM = {
    "type", "types", "rating", "ratings", "rated", "provision", "provisions", "means", "device", "devices",
    "construction", "design", "system", "systems", "unit", "units", "standard", "standards", "requirement",
    "requirements", "minimum", "maximum", "max", "min", "nominal", "total", "overall", "value", "values", "level",
    "size", "quantity", "number", "of", "for", "with", "the", "a", "an", "and", "or", "per", "to", "in", "on", "at",
    "by", "shall", "be", "required", "provided", "kind", "style", "spec", "specification", "data", "product",
    "equipment", "transformer", "transformers", "generator", "generators", "set", "sets", "genset", "switchgear",
    "switchboard", "item", "items", "feature", "features", "capability", "compliance", "complies", "listing",
    "listed", "certification", "certified", "approved", "acceptable", "manufacturer", "manufacturers", "make",
    "makes", "model", "models", "all", "each", "every", "any", "is", "are", "as", "from", "than", "not", "no",
    "per", "shown", "stated", "state", "show", "shows", "include", "includes", "including", "included",
    "available", "option", "options", "optional", "kva", "kw", "v", "kv", "a", "hz", "c", "f", "in", "mm"}
_MATERIAL = {"stainless", "steel", "copper", "aluminum", "aluminium", "galvanized", "galvanised", "brass", "bronze",
             "plastic", "epoxy", "polyester", "polyurethane", "cast", "iron", "heavy", "duty"}


def item_words(req: Requirement) -> list[str]:
    """The requirement's own item, from its parameter: 'stainless steel hinges and pins' -> hinges, pins."""
    words = [w for w in norm(req.parameter).split() if w not in _GENERIC_ITEM and w not in _MATERIAL
             and not re.fullmatch(r"[\d.%°]+", w) and len(w) >= 2]
    return words


def item_phrase(req: Requirement) -> str:
    return " ".join(item_words(req))


# ---------------------------------------------------------------------------
# The submittal's printed lines
# ---------------------------------------------------------------------------
_ORDER_PAGE = re.compile(r"bill\s+of\s+materials?|selected\s+options?|options?\s+selected|order\s+summary", re.I)
_NEG_START = re.compile(r"^\s*(?:[\w./-]*\d[\w./-]*\s+)?(?:no|without|less|excluding|excludes)\b", re.I)


_WEIGHT = re.compile(r"weight|untank|\blbs?\b|dimension|\bwt\b", re.I)
_NAME_NUMBER = re.compile(r"^[^\d]{2,60}?[\s|:]+[\d,.]+\s*\|?\s*$")


def _weight_rows(lines: list[str]) -> set[int]:
    """Rows of a weight / dimension table: the line says weight, untanking, lbs, kg, dimension, or it is a
    'name number' row within 4 lines below such a heading ('TANK & FITTINGS 1701' under 'APPROX. WEIGHT IN LBS.')."""
    out, last = set(), -99
    for i, l in enumerate(lines):
        if _WEIGHT.search(l):
            out.add(i)
            last = i
        elif _NAME_NUMBER.match(l) and i - last <= 4:
            out.add(i)
            last = i
    return out


class Lines:
    """Every printed line and table row of the submittal, once, with normalized and letters-only forms.
    A row of a weight / dimension table names parts only to give their weight: it never states an item."""

    def __init__(self, pages: list[Page]):
        self.pages = pages
        self.rows: list[tuple[Page, str, str, str, bool]] = []   # page, line, norm, joined, on an order page
        self.weight_rows: set[int] = set()                       # indexes into rows
        for p in pages:
            order = bool(_ORDER_PAGE.search(p.raw_text or ""))
            seen = set()
            raw = [l.strip() for l in (p.raw_text or "").splitlines()]
            weights = {raw[i] for i in _weight_rows(raw)}
            for line in raw + [" | ".join(c or "" for c in r) for t in p.tables for r in t]:
                s = line.strip()
                if len(s) < 2 or s in seen:
                    continue
                seen.add(s)
                if s in weights or _WEIGHT.search(s):
                    self.weight_rows.add(len(self.rows))
                self.rows.append((p, s, norm(s), joined(s), order))
        self.all_norm = " \n ".join(r[2] for r in self.rows)
        self.all_joined = "|".join(r[3] for r in self.rows)   # '|': a letters-only match never crosses two lines
        items = [r for i, r in enumerate(self.rows) if i not in self.weight_rows]
        self.item_norm = " \n ".join(r[2] for r in items)        # the same, without weight / dimension rows
        self.item_joined = "|".join(r[3] for r in items)

    def item_rows(self):
        """Rows that may state an item (weight / dimension rows left out)."""
        return [r for i, r in enumerate(self.rows) if i not in self.weight_rows]


def _fact(param: str, page: Page, line: str) -> ProductFact:
    return ProductFact(parameter=param, value_text=line[:200],
                       citation=Citation(doc_id=page.doc_id, page=page.page, quote=line[:200], verified=True))


_BLOCK = re.compile(r"(?<![a-z0-9])(?:if|when|unless|except|only|no|not|without|less|optional|option|options|or|"
                    r"available|upon request|extra|excluding|excluded|by others)(?![a-z0-9])|[*†‡]|\(\d\)", re.I)
_LATER = re.compile(r"to be stamped|stamped in after|tbd|to be determined|to be confirmed|by test|after test|"
                    r"after testing|later|to follow|tba\b|to be advised|to be supplied", re.I)
_LATER_J = re.compile(r"tobestamped|stampedinafter|tobedetermined|tobeconfirmed|aftertesting|tobeadvised")


def _blocked(line: str) -> bool:
    return bool(_BLOCK.search(line))


def _later(line: str) -> bool:
    return bool(_LATER.search(line) or _LATER_J.search(joined(line)))


# ---------------------------------------------------------------------------
# Which findings code may settle
# ---------------------------------------------------------------------------
_OPEN = ("text requirement judged by AI", "AI gave a judgement without matching any product fact",
         "number requirement not checked by code", "units could not be compared by code", "numeric check by code",
         "product number read by code", "product value not printed in the matched facts", "rule: ",
         "linked quote(s) not found on the page were set aside", "AI 'deviates' cites only a material line")


def is_open(f: Finding) -> bool:
    """needs_review only because the AI was unsure or code found no number to compare; never a review that a
    rule put there on purpose (alternate bid, plant level, option, contradiction, substitution...)."""
    return f.verdict == "needs_review" and all(any(o in r for o in _OPEN) for r in f.gate.reasons)


def _set(f: Finding, verdict: str, conf: float, expl: str, reason: str, fact: ProductFact | None = None) -> Finding:
    f.verdict = verdict
    f.explanation = expl
    if fact is not None:
        f.product_fact = fact
    f.gate.confidence = conf
    f.gate.passed = verdict != "needs_review" and conf >= 0.7
    f.gate.citations_verified = True
    f.gate.reasons.append(reason)
    return f


# ---------------------------------------------------------------------------
# Standard and regulation IDs: the one reader every S1 file uses
# ---------------------------------------------------------------------------
# One table of standards bodies, three views of the same IDs:
#   std_ids        ('ANSI', 'C57.12.26') pairs, edition year dropped        (evidence rules)
#   std_keys       {'UL2200', 'IEEEC57.12.28'} compact keys                 (bill-of-material and listing rules)
#   regulation_ids {'UL 2200', '40 CFR 60', 'Subpart IIII', 'Tier 2'}       (requirement merge, 'ID not printed')
_STD = re.compile(r"\b(UL|CSA|NFPA|IEEE|ANSI|IEC|NEMA|ULC|ASTM)[\s\-/]*(?:Std\.?\s*)?([A-Z]?\d[\w.]*(?:-\d+)*)", re.I)
_STD_KEY = re.compile(r"\b(UL|CSA|NFPA|IEEE|ANSI|IEC|NEMA|ULC)[\s\-]?([A-Z]?\d[\w.\-]*)", re.I)
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10}


def tier_level(num: str, suffix: str | None) -> tuple[float, float, str]:
    """(lowest, highest, label) of an EPA tier: 'III' -> (3, 3, '3'); '4i' / '4 interim' -> (4, 4, '4i');
    '4F' / '4 Final' -> (4.5, 4.5, '4 Final'); a plain '4' could be either -> (4, 4.5, '4')."""
    n = int(num) if num.isdigit() else _ROMAN.get(num.lower(), 0)
    s = (suffix or "").lower()
    if n == 4 and s in ("i", "interim"):
        return 4.0, 4.0, "4i"
    if n == 4 and s in ("f", "final"):
        return 4.5, 4.5, "4 Final"
    if n == 4:
        return 4.0, 4.5, "4"
    return float(n), float(n), str(n)


_REG_PATTERNS = [
    (re.compile(r"\bsubpart\s+([a-z]{1,5})\b", re.I), lambda g: f"Subpart {g[0].upper()}"),
    (re.compile(r"\b(\d+)\s*cfr\s*,?\s*(?:part\s*)?(\d+)", re.I), lambda g: f"{g[0]} CFR {g[1]}"),
    (re.compile(r"\b(ul|nfpa|ieee|ansi|nema|iec|csa|iso|astm)\s*[-:]?\s*([a-z]{0,3})\s*(\d+)", re.I),
     lambda g: f"{g[0].upper()} {g[1].upper()}{g[2]}".replace("  ", " ")),
    (re.compile(r"\bIS\s*[-:]?\s*(\d{3,5})\b"), lambda g: f"IS {g[0]}"),  # Indian Standard (upper case only)
    (re.compile(r"\btier\s*[-:]?\s*(\d{1,2}|[ivx]{1,4})\s*(i|f|interim|final)?\b", re.I),
     lambda g: f"Tier {tier_level(g[0], g[1])[2]}"),
]
TIER_RX = _REG_PATTERNS[-1][0]


def std_ids(text: str | None) -> list[tuple[str, str]]:
    """('ANSI', 'C57.12.26') from 'ANSI C57.12.26-1987'; a year or edition suffix is dropped."""
    out = []
    for org, num in _STD.findall(text or ""):
        core = re.sub(r"[-:]\s*(?:19|20)\d\d$", "", num.rstrip("."))
        out.append((org.upper(), core.upper()))
    return out


def std_keys(text: str | None) -> set[str]:
    """Compact keys for matching a spec's standard against a bill-of-material or listing line: 'UL2200'."""
    return {f"{a.upper()}{b.upper()}" for a, b in _STD_KEY.findall(text or "")}


def regulation_ids(text: str | None) -> set[str]:
    """'40 CFR Part 60, Subpart IIII' -> {'40 CFR 60', 'Subpart IIII'}; 'Listed to UL2200' -> {'UL 2200'}."""
    ids = set()
    for pat, fmt in _REG_PATTERNS:
        for g in pat.findall(text or ""):
            ids.add(fmt(g if isinstance(g, tuple) else (g,)))
    return ids


# S1-A reads IDs in one canonical form: body, number, edition year (kept, not dropped)
#   'UL2200' = 'UL-2200' = 'ANSI/UL 2200' = 'UL 2200';  'CSA C22.2 No. 282' keeps its 'No.';  'ISO 8528-4' = 'ISO 8528
#   Part 4';  'IBC2006' / 'IBC 2018' is the code body with its edition year;  'NEMA ICS 10-1993' -> year 1993.
_REF = re.compile(r"\b(UL|ULC|CSA|NFPA|IEEE|ANSI|IEC|NEMA|ASTM|ISO)[\s\-/]*(?:Std\.?\s*)?"
                  r"((?:(?!UL|CSA|ANSI|IEEE)[A-Z]{1,3}\s?)?\d[\w.]*(?:\s*(?:-|part)\s*\d{1,2}(?!\d))*(?:\s*No\.?\s*\d+(?:\.\d+)?)?)"
                  r"(?:\s*[-:]\s*((?:19|20)\d\d))?(?![\w])|\b(IBC)\s*[-:]?\s*((?:19|20)\d\d)?", re.I)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d\d)(?!\d)")


def std_refs(text: str | None) -> list[tuple[str, str, Optional[int]]]:
    """[(body, number, edition year or None)]: ('NEMA', 'ICS 10', 1993) from 'NEMA ICS 10-1993'; ('IBC', '', 2006)."""
    out = []
    for m in _REF.finditer(text or ""):
        if m.group(4):
            out.append(("IBC", "", int(m.group(5)) if m.group(5) else None))
            continue
        org, num, yr = m.group(1).upper(), m.group(2).upper().rstrip("."), m.group(3)
        if not yr:
            tail = re.match(r"\s*[-:]\s*((?:19|20)\d\d)\b|,?\s*((?:19|20)\d\d)\s+edition", (text or "")[m.end():], re.I)
            yr = (tail.group(1) or tail.group(2)) if tail else None
        num = re.sub(r"\s+", " ", num)
        if org == "IEC" and (mn := re.fullmatch(r"(\d{1,3})((?:[\s\-].*)?)", num)):
            num = f"{60000 + int(mn.group(1))}{mn.group(2)}"   # IEC's 1997 renumbering: IEC 34-1 = IEC 60034-1
        out.append((org, num, int(yr) if yr else None))
    return out


def _ref_pattern(org: str, core: str) -> re.Pattern:
    """The ID on a normalized line: separators, 'Part', 'No.' and spacing do not matter; a plain number needs its
    body next to it ('ul 2200', 'ansi ul 2200', 'ul2200'); the IBC needs only its name."""
    if org == "IBC":
        return re.compile(r"(?<![a-z0-9])ibc")
    toks = [t for t in re.split(r"[\s.\-]+|(?<=\d)(?=[a-z])|(?<=[a-z])(?=\d)", core.lower().replace("part", " "))
            if t]
    parts = [re.escape(t) for t in toks]
    if org == "IEC" and parts and re.fullmatch(r"600\d\d", toks[0]):
        parts[0] = f"(?:{toks[0]}|{int(toks[0]) - 60000})"   # printed in the old or the new IEC number
    body = r"(?:\s*part\s*|\s*no\s*|[\s.]?)".join(parts)
    specific = bool(re.search(r"[a-z]", core.lower()) or "." in core)
    return re.compile(rf"(?<![a-z0-9.]){body}(?![0-9])" if specific else
                      rf"(?<![a-z0-9]){re.escape(org.lower())}\s*{body}(?![0-9])")


def _years_on(line: str) -> list[int]:
    return [int(y) for y in _YEAR.findall(line)]


def edition_too_old(spec_year: Optional[int], line: str) -> Optional[int]:
    """Guard 3: the newest year printed on the submittal line, when it is older than the year the spec writes for this
    standard (then needs_review, never complies). No year in the spec, or none on the line: None (not older)."""
    have = _years_on(line)
    if spec_year is None or not have:
        return None
    return max(have) if max(have) < spec_year else None


_NEGATED = re.compile(r"\b(?:not|without|excluded|excluding|deleted|by\s+others|n/a|not\s+available|"
                      r"not\s+selected|optional|option)\b", re.I)


# a word in the requirement's name that asks for more than the standard: a test, a construction, a rating, a category...
_ASPECT = re.compile(r"\b(?:tests?|testing|construction|ratings?|category|class|containment|gauge|thickness|material|"
                     r"finish|capacity|performance|connections?|loads?|design|type)\b", re.I)


def standard_only(req: Requirement) -> bool:
    """The requirement is the standard / listing itself ('listing standard: UL 2200'), not a detail the ID alone does
    not prove ('UL 142 listed for both primary and secondary containment', 'rain test ... for NEMA 3R enclosures')."""
    return _only_standards(req) and not _ASPECT.search(req.parameter or "")


def order_page_listing(req: Requirement, sub_pages: list[Page]) -> Optional[tuple[str, Page, str]]:
    """S1-A: a standard the requirement names printed on a line of an order page (bill of material, selected options,
    order summary), whatever the code format ('XYZ_L090-2 Listing - UL 2200'). Returns ('ok' | 'negated' |
    'older', page, line), or None when no order page prints it. Guard 1: 'not / without / excluded / deleted /
    by others / N/A / not available / optional' on that line or the next -> 'negated'. Guard 3: an older edition
    year than the spec's -> 'older'."""
    refs = std_refs(f"{req.parameter} {req.value_text or ''} {req.citation.quote}")
    if not refs or not standard_only(req):
        return None   # extra-detail guard: the ID alone proves only the standard / listing itself
    best = None
    for p in sub_pages or []:
        if not _ORDER_PAGE.search(p.raw_text or ""):
            continue
        raw = [ln.strip() for ln in (p.raw_text or "").splitlines()]
        for i, ln in enumerate(raw):
            n = norm(ln)
            hit = [(o, c, y) for o, c, y in refs if _ref_pattern(o, c).search(n)]
            if not hit:
                continue
            nxt = raw[i + 1] if i + 1 < len(raw) else ""
            if _NEGATED.search(ln) or _NEGATED.search(nxt):
                return "negated", p, ln
            if any(edition_too_old(y, ln) for _, _, y in hit):
                return "older", p, ln
            best = best or ("ok", p, ln)
    return best


def _std_printed(org: str, core: str, lines: Lines) -> Optional[tuple[Page, str]]:
    """Word for word: a dotted / lettered number alone is specific enough ('C57.12.28'); a plain number needs its
    organization next to it ('UL 142')."""
    specific = bool(re.search(r"[A-Z]|\.", core))
    pat = re.compile(rf"(?<![a-z0-9.]){re.escape(core.lower())}(?![0-9])" if specific else
                     rf"(?<![a-z0-9]){re.escape(org.lower())}\s*{re.escape(core.lower())}(?![0-9])")
    for p, line, n, j, _ in lines.rows:
        if pat.search(n) and not _blocked(line):
            return p, line
    return None


# ---------------------------------------------------------------------------
# C1: the submittal states two different values for the same quantity
# ---------------------------------------------------------------------------
_USABLE = re.compile(r"\b(?:usable|useable)\b", re.I)
_SIZE_ROW = re.compile(r"(?:\bat\s+|\bfor\s+)?(\d+(?:\.\d+)?)\s*(?:kva|mva|kw|gallons?|gal\b|litres?|liters?)\b", re.I)
_QSKIP = {"temper", "rated", "rating", "maximu", "minimu", "allowa", "value", "level", "nomina", "capaci", "capabi",
          "for", "the", "and", "with", "per", "unit", "system", "standa", "total", "type"}


def _qwords(text: str) -> set[str]:
    words = [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
             for w in re.findall(r"[a-z]+", (text or "").lower().replace("useable", "usable"))]
    return {w[:6] for w in words if len(w) >= 3} - _QSKIP


_KIND_CHANGERS = re.compile(r"\b(maximum|minimum|max|min|gross|peak|test|dielectric|withstand|excitation|dip|rise|"
                            r"recovery|difference|adjust\w*|setting|range|option\w*|prime|continuous|standby|"
                            r"overspeed|starting|inrush|no[- ]load|idle|ambient|derat\w*|surge|transient)\b", re.I)


def _same_quantity_strict(req: Requirement, g: ProductFact) -> bool:
    """Every distinctive word of the requirement is printed with the other value, and the other value carries no
    word that makes it a different quantity ('Maximum speed', 'Dielectric test voltage', 'Voltage dip')."""
    want = _qwords(req.parameter)
    have = _qwords(f"{g.parameter} {g.citation.quote}")
    if not want or not want <= have:
        return False
    extra = {m.lower() for m in _KIND_CHANGERS.findall(f"{g.parameter} {g.citation.quote}")}
    mine = {m.lower() for m in _KIND_CHANGERS.findall(f"{req.parameter} {req.citation.quote}")}
    return not (extra - mine)


def conflict_check(req: Requirement, f: Finding, sub_facts: list[ProductFact], sub_pages: list[Page]) -> Finding:
    if f.verdict != "complies" or "numeric check by code" not in f.gate.reasons or req.value is None or \
            req.operator not in (">=", "<=", "==", "range"):
        return f
    rd = to_base(1, req.unit) if req.unit else None
    if rd is None or rd[0] in ("count", "time_s"):
        return f   # durations differ by part and basis (a component's 12-month warranty is not the system's)
    ev = f.product_fact
    usable = bool(_USABLE.search(f"{req.parameter} {req.value_text or ''} {req.citation.quote}"))
    known = _qwords(req.parameter) | (_qwords(ev.parameter) if ev else set())
    for g in sub_facts:
        if g.value is None or g.parameter.strip().lower().startswith("optional") or \
                (ev is not None and g.citation.quote == ev.citation.quote):
            continue
        gd = to_base(1, g.unit) if g.unit else None
        if gd is None or gd[0] != rd[0] or _SIZE_ROW.search(g.parameter) or not _same_quantity_strict(req, g):
            continue
        if _qwords(g.parameter) - known:
            continue   # 'Regenerative power' is not 'rated power': the other value must name the same thing
        if usable != bool(_USABLE.search(f"{g.parameter} {g.value_text or ''} {g.citation.quote} {g.unit or ''}")):
            continue
        if _blocked(g.citation.quote) or not verify_citation(g.citation, sub_pages).verified:
            continue
        if compare(req.operator, req.value, req.value_max, req.unit, g.value, g.value_max, g.unit) is False:
            first = f"'{ev.citation.quote[:70]}' (p.{ev.citation.page})" if ev else "one line"
            return _set(f, "needs_review", 0.5,
                        f"The submittal states different values for this: {first} meets the requirement, but "
                        f"'{g.citation.quote[:70]}' (p.{g.citation.page}) does not. Proposed: complies. A person "
                        f"confirms which value applies.",
                        "the submittal states conflicting values for this quantity (checked by code)")
    return f


# ---------------------------------------------------------------------------
# C3: an AI 'complies' whose required words are not printed in the linked text
# ---------------------------------------------------------------------------
_STOP = _GENERIC_ITEM | {"inch", "one", "two", "three", "four", "five", "six"}


def _term_groups(req: Requirement) -> list[set[str]]:
    """Distinctive required words, 'A or B' kept together as one group (either one printed is enough)."""
    text = norm(f"{req.parameter} {req.value_text or ''}")
    toks = text.split()
    groups, i = [], 0
    while i < len(toks):
        w = toks[i]
        if i + 2 < len(toks) and toks[i + 1] == "or":
            g = {x for x in (w, toks[i + 2]) if x not in _STOP and not re.fullmatch(r"[\d.%°]+", x) and len(x) >= 3}
            if g:
                groups.append(g)
            i += 3
            continue
        if w not in _STOP and not re.fullmatch(r"[\d.%°]+", w) and len(w) >= 3:
            groups.append({w})
        i += 1
    uniq = []
    for g in groups:
        if g not in uniq:
            uniq.append(g)
    return uniq


def _group_printed(g: set[str], text_norm: str, text_joined: str) -> bool:
    for w in g:
        if stem_printed(w, text_norm) or (len(w) >= 4 and w[:5] in text_joined):
            return True
        if any(printed(s, text_norm, text_joined) for s in names_for(w) if s != w):
            return True
    return False


# type words that exclude each other: one product is one of them, never both
EXCLUSIVE_TYPES = [{"wound", "stacked"}, {"copper", "aluminum", "aluminium"}, {"delta", "wye"},
                   {"dry", "liquid", "oil", "fluid"}, {"indoor", "outdoor"}, {"dead", "live"}, {"loop", "radial"},
                   {"mineral", "ester", "silicone"}, {"brushless", "brush"}, {"single", "three"}]


def _exclusive(a: str, b: str) -> bool:
    return a != b and any(a in g and b in g for g in EXCLUSIVE_TYPES)


def _type_clash(req: Requirement, tn: str) -> Optional[tuple[str, str, str]]:
    """'wound core' required, 'stacked core' printed: the same noun with a type word in front that excludes the
    required one (EXCLUSIVE_TYPES), and the required word printed nowhere in the linked text.
    Returns (required word, noun, printed word)."""
    words = [w for w in norm(re.split(r"\(|\bwith\b|,", req.value_text or "")[0]).split()
             if not re.search(r"\d", w)]
    toks = tn.split()
    for a, b in zip(words, words[1:]):
        if a in _STOP or b in _STOP or len(a) < 4 or len(b) < 3 or stem_printed(a, tn):
            continue
        for i, t in enumerate(toks[1:], 1):
            if stem(t) == stem(b):
                prev = toks[i - 1]
                if _exclusive(a, prev):
                    return a, b, prev
    return None


def _item_not_named(req: Requirement, facts: list[ProductFact]) -> Optional[list[str]]:
    """The requirement's item words when the linked text names NONE of them (nor a table name, a required term or
    a noun of the value's own name): the text is about another item. None when it names the item.
    Abbreviations ('E-STOP', 'LCB', 'SA LEVEL 2') keep at least one item word; a material ('Mild Steel') alone
    never names an item ('stainless steel hinges')."""
    text = " ".join(x.citation.quote for x in facts)
    tn, tj = norm(text), joined(text)
    head = Requirement(**{**req.model_dump(), "parameter": req.parameter.split("(")[0]})
    words = item_words(head)
    if not words:
        return None
    if any(stem_printed(w, tn) or (len(w) >= 4 and stem(w) in tj) or
           any(printed(s, tn, tj) for s in names_for(w) if len(norm(s)) >= 3) for w in words):
        return None
    if any(printed(s, tn, tj) for s in names_for(" ".join(words))):
        return None
    if any(printed(s, tn, tj) for t in _value_terms(req) for s in names_for(t)):
        return None
    # the value may name the item itself ('8-hole spade' for a terminal, 'brushless PMG excitation'): the words of
    # the value's own name, before 'with' / '(' / ','
    vhead = [w for w in norm(re.split(r"\(|\bwith\b|,", req.value_text or "")[0]).split()
             if w not in _STOP and w not in _MATERIAL and not re.search(r"\d", w) and len(w) >= 3]
    if any(stem_printed(w, tn) or (len(w) >= 4 and stem(w) in tj) for w in vhead):
        return None
    return words


def ai_complies_guard(req: Requirement, f: Finding, facts: list[ProductFact]) -> Finding:
    """C3. An AI 'complies' on a text requirement whose linked text is about ANOTHER item goes to review: a line about
    something else proves nothing. An AI 'complies' where the printed type word excludes the required one
    ('stacked core' for 'wound core') goes to review too."""
    if f.verdict not in ("complies", "deviates") or "text requirement judged by AI" not in f.gate.reasons or \
            any("by code" in r for r in f.gate.reasons) or not facts:
        return f
    if f.verdict == "complies":
        clash = _type_clash(req, norm(" ".join(x.citation.quote for x in facts)))
        if clash:
            return _set(f, "needs_review", 0.5,
                        f"The spec asks for '{clash[0]} {clash[1]}'; the linked text says '{clash[2]} {clash[1]}' "
                        f"('{facts[0].citation.quote[:60]}'). A different type may be a deviation. Proposed: complies. "
                        f"A person confirms.", "AI 'complies' but the printed type word differs (checked by code)")
    # only 'complies': an AI 'deviates' often cites the product's ALTERNATIVE in its own words ('Munsell Green
    # Topcoat' for a required bronze paint, 'Vacuum Fault Interrupter' for required fusing): that is the deviation
    words = _item_not_named(req, facts) if f.verdict == "complies" else None
    if words is None:
        return f
    return _set(f, "needs_review", 0.5,
                f"The AI judged this as met, but the linked text ('{facts[0].citation.quote[:70]}') does not name the "
                f"{' '.join(words)} at all: it may be about another item. Proposed: complies. A person confirms.",
                "AI 'complies' not backed by the printed words (checked by code)")


# ---------------------------------------------------------------------------
# b1: the required value or term printed on the same line as the item
# ---------------------------------------------------------------------------
_NUM_TOKEN = re.compile(r"(-?\d+(?:\.\d+)?)\s*([°º]?\s*[a-z%]+)?", re.I)


def _item_on_line(req: Requirement, n: str, j: str) -> bool:
    words = item_words(req)
    if not words:
        return False
    phrase = " ".join(words)
    if any(printed(s, n, j) for s in names_for(phrase)):
        return True
    if all(stem_printed(w, n) for w in words):
        return True
    return any(printed(s, n, j) for w in words for s in names_for(w) if len(norm(s)) >= 3 and s != w)


def _value_terms(req: Requirement) -> list[str]:
    """The required term(s): a short value text, else the table names found in the value text or quote."""
    vt = norm(req.value_text)
    if vt and len(vt.split()) <= 5 and not numbers_in(vt):
        alts = [a.strip() for a in re.split(r"\bor\b|\|", vt) if a.strip()]
        return alts
    found = []
    src = norm(f"{req.value_text or ''} {req.citation.quote}")
    for g in SYNONYMS:
        for s in g:
            if s in SELF_NAMING and printed(s, src):
                found.append(s)
    return found


def _number_ok(req: Requirement, line: str, n: str, j: str) -> bool:
    """A printed number that meets the requirement, with the requirement's unit, or right next to the item word
    ('65 AWR' for a 65 C temperature rise)."""
    rd = to_base(1, req.unit) if req.unit else None
    item_names = {s for w in [item_phrase(req)] + item_words(req) for s in names_for(w) if len(norm(s)) >= 2}
    toks = n.split()
    for mt in _NUM_TOKEN.finditer(n):
        v = float(mt.group(1))
        u = (mt.group(2) or "").strip()
        b = to_base(1, u) if u else None
        if b and rd and b[0] == rd[0]:
            if compare(req.operator if req.operator != "present" else "==", req.value, req.value_max, req.unit,
                       v, None, u):
                return True
            continue
        if b and b[0] != "count":
            continue   # a number with another unit ('65 kVA') is not this value
        # unit not printed: only right next to the item's own word
        before = n[:mt.start()].split()[-1:] or [""]
        after_txt = n[mt.end():].split()
        nxt = (u.split() or [""])[0] if u else (after_txt[0] if after_txt else "")
        if any(norm(x) in item_names for x in before + [nxt]) and rd is not None and \
                compare(req.operator if req.operator != "present" else "==", req.value, req.value_max, req.unit,
                        v, None, req.unit):
            return True
    return False


def stated_term(req: Requirement, f: Finding, facts: list[ProductFact], lines: Lines) -> Finding:
    if not is_open(f):
        return f
    terms = _value_terms(req)
    numeric = req.value is not None and req.operator in ("==", ">=", "<=", "present")
    if not numeric and not terms and not (req.operator == "present" and not req.value_text):
        return f
    stds = std_ids(f"{req.parameter} {req.value_text or ''}")
    if stds and not all(_std_printed(o, c, lines) for o, c in stds):
        return f   # a standard the requirement names is not printed: never complies here
    cands = [(next((p for p in lines.pages if p.page == x.citation.page), None), x.citation.quote)
             for x in facts if not x.parameter.lower().startswith("optional")]
    cands = [(p, q) for p, q in cands if p is not None] + [(p, line) for p, line, *_ in lines.rows]
    for p, line in cands:
        if _blocked(line) or _later(line) or _NEG_START.search(line):
            continue
        n, j = norm(line), joined(line)
        self_named = any(printed(s, n, j) for t in terms for s in names_for(t) if s in SELF_NAMING)
        if not (self_named or _item_on_line(req, n, j)):
            continue
        if numeric:
            ok = _number_ok(req, line, n, j)
        elif terms:
            ok = any(any(printed(s, n, j) for s in names_for(t)) for t in terms)
        else:   # a presence requirement: the item itself is the term
            ok = True
        if ok and verify_citation(Citation(doc_id=p.doc_id, page=p.page, quote=line[:200]), lines.pages).verified:
            return _set(f, "complies", 0.85,
                        f"Printed on one line with the item: '{line[:100]}' (p.{p.page}); no condition, negation or "
                        f"option word on that line.",
                        "required value/term and its item printed on one line, no condition or option nearby "
                        "(checked by code)", _fact(req.parameter, p, line))
    return f


# ---------------------------------------------------------------------------
# b2 rules
# ---------------------------------------------------------------------------

def _only_standards(req: Requirement) -> bool:
    """The requirement asks for the standard(s) and nothing else ('UL 142', not 'NFPA 110 Level 1, Type 10')."""
    rest = _STD.sub(" ", req.value_text or "")
    return req.value is None and not [w for w in norm(rest).split()
                                      if w not in _GENERIC_ITEM and w not in {"std", "latest", "edition", "listing"}]


def _item_near(req: Requirement, page: Page, line: str) -> bool:
    """The requirement's item is on the line, or in the page title (first 3 lines): the standard is about it."""
    words = [w for w in item_words(req) if not _STD.search(w.upper()) and not re.search(r"\d", w)
             and w not in {"ul", "csa", "nfpa", "ieee", "ansi", "iec", "nema", "astm", "listing", "listed"}]
    if not words:
        return True
    title = " ".join((page.raw_text or "").splitlines()[:3])
    for t in (line, title):
        n, j = norm(t), joined(t)
        if any(stem_printed(w, n) or any(printed(s, n, j) for s in names_for(w) if len(norm(s)) >= 3) for w in words):
            return True
    return False


# ---------------------------------------------------------------------------
# Standards and listings: one rule, three branches (each runs where the pipeline needs it)
#   "caveat"  a listing claimed only in a codes list under 'may not be available in all configurations'
#             -> needs_review (runs with the document rules, before any rule can confirm it)
#   "bom"     the standard is a selected bill-of-material line -> complies 0.85 (document rules)
#   "printed" every standard a pure-standard requirement names is printed word for word, next to its item
#             -> complies 0.85 (evidence rules, only for findings the AI left open)
# ---------------------------------------------------------------------------
_NOT_ALL = re.compile(r"may not be available|not (?:be )?available (?:in|on|for) all|available (?:in|on) (?:some|select)|"
                      r"depending on (?:the )?(?:model|configuration|option)", re.I)


def standard_listing(branch: str, req: Requirement, f: Finding, lines: Optional["Lines"] = None,
                     sub_pages: Optional[list[Page]] = None, spec_pages: Optional[list[Page]] = None,
                     doc_id: Optional[str] = None):
    """The caveat and bom branches return a Finding or None (None = not decided, the next rule runs); the printed
    branch always returns the finding."""
    from speccheck.s1_docrules import _cite, _finding, bom_lines
    if branch == "caveat":
        if f.verdict != "complies" or f.product_fact is None:
            return None
        need = std_keys(f"{req.parameter} {req.value_text or ''} {req.citation.quote}")
        if not (need & std_keys(f"{f.product_fact.value_text or ''} {f.product_fact.citation.quote}")):
            return None
        if any(need & std_keys(desc) for _, desc, _ in bom_lines(sub_pages)):
            return None   # the bill of material selects it: the bom branch confirms it
        tied = order_page_listing(req, sub_pages)
        if tied and tied[0] == "ok":
            return None   # S1-A: printed on the order page, whatever the code format: tied to the product
        pg = next((p for p in sub_pages if p.page == f.product_fact.citation.page), None)
        line = next((ln.strip() for ln in (pg.text.split("\n") if pg else [])
                     if _NOT_ALL.search(ln) and re.search(r"code|standard|complian|listing|option", ln, re.I)), None)
        if not line:
            return None
        f.explanation = (f"The listing appears in a list of codes, but the same page says '{line[:100]}'. Confirm "
                         f"it applies to the configuration ordered. Proposed: complies. {f.explanation}")
        f.verdict, f.gate.passed = "needs_review", False
        f.gate.confidence = min(f.gate.confidence, 0.5)
        f.gate.reasons.append("listing claimed under a 'not available in all configurations' note (checked by code)")
        return f
    if branch == "bom":
        if f.verdict == "complies":
            return None
        need = std_keys(f"{req.parameter} {req.citation.quote} {req.value_text or ''}")
        if not need:
            return None
        years = [y for _, _, y in std_refs(f"{req.parameter} {req.citation.quote} {req.value_text or ''}")]
        for page, desc, line in bom_lines(sub_pages):
            if need & std_keys(desc):
                pg = next((x for x in sub_pages if x.page == page), None)
                if _negated_here(pg, line) or any(edition_too_old(y, line) for y in years):
                    return None   # guards 1 and 3: a negated line, or an older edition than the spec's
                fact = ProductFact(parameter="selected option (bill of materials)", value_text=desc,
                                   citation=_cite(doc_id, page, line))
                return _finding(req, fact, "complies", 0.85,
                                f"The bill of materials selects it for this order: '{desc}'. The selected options "
                                f"override generic 'available' text in the same package.",
                                ["selected in the bill of materials (checked by code)"], spec_pages, sub_pages)
        tied = order_page_listing(req, sub_pages)
        if tied and tied[0] == "ok":
            _, page, line = tied
            fact = ProductFact(parameter="selected option (order page)", value_text=line,
                               citation=_cite(doc_id, page.page, line))
            return _finding(req, fact, "complies", 0.85,
                            f"The order page (p.{page.page}) lists it for this order: '{line[:100]}'. A line on the "
                            f"order page ties the standard to the product supplied, over generic 'available' text.",
                            ["standard printed on the order page (checked by code)"], spec_pages, sub_pages)
        return None
    # branch == "printed"
    if not is_open(f) or not _only_standards(req):
        return f
    stds = std_ids(f"{req.parameter} {req.value_text or ''}")
    if not stds:
        return f
    hits = [_std_printed(o, c, lines) for o, c in stds]
    if all(hits) and all(_item_near(req, p, line) for p, line in hits):
        p, line = hits[0]
        years = [y for _, _, y in std_refs(f"{req.parameter} {req.value_text or ''} {req.citation.quote}")]
        if any(edition_too_old(y, ln) for _, ln in hits for y in years):
            return f   # guard 3: the submittal prints an older edition than the spec's year
        return _set(f, "complies", 0.85,
                    f"The standard{'s' if len(stds) > 1 else ''} {', '.join(f'{o} {c}' for o, c in stds)} "
                    f"{'are' if len(stds) > 1 else 'is'} printed word for word: '{line[:90]}' (p.{p.page}).",
                    "standard ID printed word for word (checked by code)", _fact(req.parameter, p, line))
    return f


def _negated_here(page, line: str) -> bool:
    """Guard 1: a negation word on the line or on the line right after it."""
    raw = [ln.strip() for ln in (getattr(page, "raw_text", None) or "").splitlines()]
    nxt = next((raw[i + 1] for i, ln in enumerate(raw[:-1]) if ln == line.strip()), "")
    return bool(_NEGATED.search(line) or _NEGATED.search(nxt))


def standard_ids(req: Requirement, f: Finding, lines: "Lines") -> Finding:
    return standard_listing("printed", req, f, lines)


def _side(text: str) -> Optional[str]:
    t = (text or "").lower()
    hv = bool(re.search(r"\bprimary|\bhv\b|high[- ]voltage|\bh\.v\.", t))
    lv = bool(re.search(r"\bsecondary|\blv\b|low[- ]voltage|\bl\.v\.", t))
    return "hv" if hv and not lv else "lv" if lv and not hv else None


def _system_v(nums: list[float], text: str) -> Optional[float]:
    if not nums:
        return None
    n = max(nums)
    # '12.47 kV' -> 12470; '138 kV' -> 138000; '12470' stays (a '95 kV BIL' on the line is not it)
    return n * 1000 if n < 100 or (n < 1000 and re.search(r"\bkv", text or "", re.I)) else n


def voltage_rules(req: Requirement, f: Finding, sub_facts: list[ProductFact], sub_pages: list[Page]) -> Finding:
    """Open voltage requirements: same system voltage printed with another connection -> deviates; with the same
    connection -> complies; a printed list of voltages that includes the required system -> complies."""
    if not is_open(f) or req.value is None or req.operator != "==":
        return f
    rb = to_base(req.value, req.unit) if req.unit else None
    if not rb or rb[0] != "voltage_v":
        return f
    rtext = f"{req.citation.quote} {req.value_text or ''}"
    need = connection(rtext)
    side = _side(req.parameter)
    rsys = rb[1]
    rset = set(numbers_in((req.value_text or req.citation.quote).replace(",", "")))
    for g in sub_facts:
        if g.parameter.strip().lower().startswith("optional"):
            continue
        gt = f"{g.value_text or ''} {g.citation.quote}"
        if not re.search(r"\bvolt|\bkv\b|\d\s*v\b|grd|delta|wye", f"{g.parameter} {gt}", re.I) or \
                re.search(r"\bbil\b|impulse|withstand|test|control|battery|charger|dc\b", g.parameter, re.I):
            continue
        gside = _side(g.parameter) or _side(g.citation.quote)
        if side and gside and gside != side:
            continue
        opts = [o for o in voltage_options(gt.replace(",", "")) if o]
        if re.search(r"up to|through|thru|available|option", gt, re.I):
            continue
        if not verify_citation(g.citation, sub_pages).verified or _NEG_START.search(g.citation.quote):
            continue
        if len({o for o in opts}) == 1:
            o = next(iter(opts))
            if abs((_system_v(sorted(o), gt) or 0) - rsys) > 0.01 * rsys:
                continue
            have = connection(f"{g.parameter} {gt}")
            if need and have and need != have:
                return _set(f, "deviates", 0.85,
                            f"The spec requires a {need} system ('{req.citation.quote[:60]}'); the submittal prints "
                            f"{have} for the same voltage ('{g.citation.quote[:60]}', p.{g.citation.page}).",
                            f"connection checked by code: the spec requires {need}, the data sheet states {have}", g)
            if need and have and need == have and rset and rset <= set(o) | {x * 1000 for x in o}:
                return _set(f, "complies", 0.85,
                            f"Printed: '{g.citation.quote[:80]}' (p.{g.citation.page}), same system voltage and "
                            f"connection.", "voltage and connection printed (checked by code)", g)
        elif len(opts) >= 2 and not _blocked(re.sub(r"\bor\b", "", g.citation.quote)):
            hit = next((o for o in opts if rset and (rset <= o or max(rset) == max(o))), None)
            if hit is not None and (not need or connection(gt) in (None, need)):
                return _set(f, "complies", 0.85,
                            f"The required {req.value:g} {req.unit} is one of the printed voltages "
                            f"('{g.citation.quote[:80]}', p.{g.citation.page}); confirm the voltage on the order.",
                            "printed voltage list includes the required voltage (checked by code)", g)
    return f


_CHOICE = re.compile(r"\bor\b|,|/")
_NOT_STANDARD = re.compile(r"\b(?:optional|option|options|available|availability|extra\s+cost|additional\s+cost|"
                           r"upon\s+request|on\s+request|at\s+extra|surcharge|adder)\b", re.I)
_CONDITION = re.compile(r"(?<![a-z0-9])(?:if|when|unless|except|only|no|not|without|less|excluding|by others)"
                        r"(?![a-z0-9])|[*†‡]|\(\d\)", re.I)


def _alternatives(n: str) -> str:
    """'loop or radial feed' -> also 'loop feed', 'radial feed': an alternative shares the noun after the list."""
    extra = []
    for a, b, c in re.findall(r"([a-z0-9]+) or ([a-z0-9]+) ([a-z]+)", n):
        extra += [f"{a} {c}", f"{b} {c}"]
    return n + " | " + " | ".join(extra)


def choice_list(req: Requirement, f: Finding, facts: list[ProductFact], lines: Lines) -> Finding:
    """D1: a standard-feature line that lists alternatives the buyer chooses from ('Temperature Rise: 55º, 65º or
    75º', 'Fluid: Mineral Oil or FR3') and includes the required value or term -> complies (0.8), confirm it on the
    order. A line that says optional / available / extra cost, or carries a condition or negation, is not decided.
    Only for open findings: never turns a deviation into complies."""
    if not is_open(f):
        return f
    terms = [t for t in _value_terms(req)]
    vt = norm(re.split(r"\(", req.value_text or "")[0])
    if vt and not numbers_in(vt) and len(vt.split()) <= 4 and vt not in terms:
        terms.append(vt)
    numeric = req.value is not None and req.operator == "==" and req.unit
    if not terms and not numeric:
        return f
    cands = [(next((p for p in lines.pages if p.page == x.citation.page), None), x.citation.quote)
             for x in facts if not x.parameter.lower().startswith("optional")]
    cands = [(p, q) for p, q in cands if p is not None] + [(p, l) for p, l, *_ in lines.item_rows()]
    for p, line in cands:
        if not _CHOICE.search(line) or _NOT_STANDARD.search(line) or _CONDITION.search(line) or _NEG_START.search(line):
            continue
        n, j = norm(line), joined(line)
        alts = _alternatives(n)
        ok = False
        if numeric:
            nums = [float(x) for x in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.])", line.replace(",", " "))]
            if len(nums) >= 2 and _item_on_line(req, n, j):
                rb = to_base(req.value, req.unit)
                ok = any(rb and (to_base(v, req.unit) or (None, None))[1] == rb[1] for v in nums)
        else:
            hit = [t for t in terms if any(printed(s, alts, j) for s in names_for(t))]
            named = _item_on_line(req, n, j) or any(len(norm(t).split()) >= 2 or any(s in SELF_NAMING for s in
                                                                                      names_for(t)) for t in hit)
            ok = bool(hit) and named
        if ok and verify_citation(Citation(doc_id=p.doc_id, page=p.page, quote=line[:200]), lines.pages).verified:
            return _set(f, "complies", 0.8,
                        f"Offered as one of the listed configurations: '{line[:100]}' (p.{p.page}); confirm the "
                        f"required one on the order.",
                        "required value is one of the alternatives on a standard-feature line (checked by code)",
                        _fact(req.parameter, p, line))
    return f


def order_page(req: Requirement, f: Finding, lines: Lines) -> Finding:
    """Only for requirements with no value or rating: the item on the order page is the item supplied."""
    if not is_open(f) or req.value is not None or re.search(r"\d", req.value_text or ""):
        return f
    if not item_words(req):
        return f
    for p, line, n, j, order in lines.rows:
        if not order or _NEG_START.search(line) or _blocked(line):
            continue
        if _item_on_line(req, n, j):
            return _set(f, "complies", 0.85,
                        f"Listed on the order page (bill of material / selected options): '{line[:90]}' (p.{p.page}).",
                        "item listed on the order page (checked by code)", _fact(req.parameter, p, line))
    return f


_PF = re.compile(r"(?:power\s*factor|\bpf\b|p\.f\.)\s*[:=]?\s*(0?\.\d+|1\.0)|(0?\.\d+|1\.0)\s*(?:power\s*factor|pf\b|p\.f\.)",
                 re.I)
_KW = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(?:e?kw|kwe)\b", re.I)


def derived_kva(req: Requirement, f: Finding, lines: Lines) -> Finding:
    """kVA = kW / power factor, only when both are printed on one line (every input printed)."""
    if not is_open(f) or req.value is None:
        return f
    rb = to_base(1, req.unit) if req.unit else None
    if not rb or rb[0] != "apparent_kva":
        return f
    for p, line, n, j, _ in lines.rows:
        kw, pf = _KW.findall(line), _PF.search(line)
        if len(kw) != 1 or not pf or _blocked(line):
            continue
        k = float(kw[0].replace(",", ""))
        v = float(pf.group(1) or pf.group(2))
        if not 0.5 <= v <= 1.0:
            continue
        kva = k / v
        ok = compare(req.operator, req.value, req.value_max, req.unit, kva, None, "kVA")
        if ok is None:
            continue
        return _set(f, "complies" if ok else "deviates", 0.85,
                    f"Derived by code from one printed line '{line[:90]}' (p.{p.page}): {k:g} kW / {v:g} pf = "
                    f"{kva:.0f} kVA vs required {req.value:g} {req.unit}.",
                    "value derived from printed inputs only (checked by code)", _fact(req.parameter, p, line))
    return f


# ---------------------------------------------------------------------------
# C5 and rule 7: search before concluding 'missing'; printed nowhere -> missing
# ---------------------------------------------------------------------------
_NOT_PRODUCT = re.compile(r"warrant|test|start-?up|training|instruct|submit|submittal|manual|drawing|deliver|"
                          r"install|commission|spare|service|documentation|o\s*&\s*m|shipping|site|ambient|altitude|"
                          r"elevation|seismic|contractor|owner|engineer|inspect|witness|certificat|report|record",
                          re.I)


_STRICT_SKIP = {"of", "for", "the", "a", "an", "and", "or", "per", "to", "in", "on", "at", "by", "with", "maximum",
                "minimum", "max", "min", "rated", "rating", "nominal", "total", "overall", "type", "required"}


def _strict_hits(req: Requirement, lines: Lines) -> list[tuple[Page, str]]:
    """Lines where the requirement's item is printed: EVERY word of its name on one line ('sound level' needs
    both words), or a table name for it. Lines that say NO / WITHOUT the item are not counted."""
    name = norm(req.parameter.split("(")[0])
    words = [w for w in name.split() if w not in _STRICT_SKIP and not re.fullmatch(r"[\d.%°]+", w)]
    if not words:
        return []
    names = names_for(" ".join(words))   # ALL words of the name (or a table name for the whole name), never a part
    out = []
    for p, line, n, j, _ in lines.item_rows():
        if _NEG_START.search(line):
            continue
        if all(stem_printed(w, n) for w in words) or any(printed(s, n, j) for s in names if len(norm(s)) >= 2):
            out.append((p, line))
    return out


def search_before_missing(req: Requirement, f: Finding, lines: Lines) -> Finding:
    if f.verdict != "missing" or f.product_fact is not None or any("by code" in r for r in f.gate.reasons):
        return f
    if not item_words(req):
        return f
    hits = _strict_hits(req, lines)
    if not hits:
        return f
    probe = f.model_copy(deep=True)
    probe.verdict, probe.gate.reasons = "needs_review", []
    done = stated_term(req, probe, [], lines)
    if done.verdict == "complies":
        done.gate.reasons.insert(0, "AI said missing; the item is printed (searched by code)")
        return done
    p, line = hits[0]
    if any(_later(x) for _, x in hits):
        p, line = next((q, x) for q, x in hits if _later(x))
        return _set(f, "needs_review", 0.5,
                    f"The item is printed but its value is given later: '{line[:90]}' (p.{p.page}). A person "
                    f"checks the value when it is issued.",
                    "AI said missing; the item is printed and its value comes later (searched by code)",
                    _fact(req.parameter, p, line))
    return _set(f, "needs_review", 0.5,
                f"The item is printed ('{line[:90]}', p.{p.page}), but not the required value or detail. A person "
                f"checks it.", "AI said missing; the item is printed (searched by code)", _fact(req.parameter, p, line))


def _loosely_printed(req: Requirement, lines: Lines) -> bool:
    """Rule 7's search, on purpose generous: any word of the item, any table name, or the required term printed
    anywhere counts as 'printed' (then the finding stays needs_review)."""
    n, j = lines.item_norm, lines.item_joined   # a weight / dimension row names parts, it does not state them
    words = [w for w in item_words(req) if len(w) >= 4 or w in ("bil", "ats")]
    for w in words:
        if stem_printed(w, n) or any(printed(s, n, j) for s in names_for(w) if len(norm(s)) >= 3):
            return True
        # no letters-only stem search: 'hing' sits inside 'bushing'; run-together pages are read by vision (G1)
    if any(printed(s, n, j) for s in names_for(item_phrase(req))):
        return True
    for t in _value_terms(req):
        if any(printed(s, n, j) for s in names_for(t)):
            return True
    return False


def printed_nowhere(req: Requirement, f: Finding, facts: list[ProductFact], lines: Lines,
                    unread: list[int]) -> Finding:
    """Rule 7 (B's four limits): its own item; every page read; searched in all text, tables and bill-of-material
    lines with spelling variants and table names; confidence 0.75. A page not read (a picture beyond the cap, or a
    garbled text layer vision did not read) may hold the item: then never 'printed nowhere', and the page is named."""
    if not is_open(f):
        return f
    if unread:
        if item_words(req) and not _loosely_printed(req, lines) and "pages not read" not in f.explanation:
            f.explanation = (f"Not concluded missing: submittal page{'s' if len(unread) > 1 else ''} "
                             f"{page_list(unread)} {'were' if len(unread) > 1 else 'was'} not read (picture beyond the "
                             f"vision cap, or a text layer that is unreadable and vision did not read it). "
                             f"{f.explanation}")
        return f
    if _NOT_PRODUCT.search(f"{req.parameter} {req.value_text or ''}"):
        return f
    rd = to_base(1, req.unit) if req.unit else None
    if rd and rd[0] in ("length_m", "mass_kg"):
        return f   # drawings print dimensions and weights as bare numbers: never 'printed nowhere'
    stds = std_ids(f"{req.parameter} {req.value_text or ''}")
    if stds:
        if any(_std_printed(o, c, lines) for o, c in stds):
            return f
        other = [s for s in std_ids(" ".join(x[1] for x in lines.rows)) if s not in stds]
        if any(o == s[0] for s in other for o, _ in stds):
            return f   # another standard of the same body is cited: equivalence is an engineer's call
    if not item_words(req):
        return f
    linked = " ".join(x.citation.quote for x in facts)
    if linked and _group_shared(req, linked):
        return f   # the AI linked a line about this item: it is printed
    if _loosely_printed(req, lines):
        return f
    return _set(f, "missing", 0.75,
                f"Not printed anywhere in the submittal (every page read; searched text, tables and bill-of-material "
                f"lines with spelling variants and other names for '{item_phrase(req)}').",
                "item printed nowhere in the submittal (searched by code)")


def _group_shared(req: Requirement, text: str) -> bool:
    n, j = norm(text), joined(text)
    return any(_group_printed(g, n, j) for g in _term_groups(req) if any(w in item_words(req) for w in g))


# ---------------------------------------------------------------------------
# The order the rules run in
# ---------------------------------------------------------------------------

def material_only_deviation(req: Requirement, f: Finding, facts: list[ProductFact], lines: Lines) -> Finding:
    """An AI 'deviates' whose cited line only states a material ('Mild Steel Construction') that shares the
    material word with the requirement ('stainless steel hinges and pins'), names none of the requirement's item
    words, while that item is printed nowhere in the submittal: the line is about the unit, not the item.
    -> needs_review (rule 7 may then find the item printed nowhere: missing)."""
    if f.verdict != "deviates" or "text requirement judged by AI" not in f.gate.reasons or \
            any("by code" in r for r in f.gate.reasons) or not facts:
        return f
    need = {w for w in norm(f"{req.parameter} {req.value_text or ''}").split() if w in _MATERIAL}
    text = norm(" ".join(x.citation.quote for x in facts))
    shared = {w for w in need if stem_printed(w, text)}
    if not shared or _item_not_named(req, facts) is None or _loosely_printed(req, lines):
        return f
    f = _set(f, "needs_review", 0.4,
             f"The AI judged this as not met from '{facts[0].citation.quote[:60]}', a line that only states a "
             f"material ({', '.join(sorted(shared))}) and does not name the {item_phrase(req)}. Proposed: deviates.",
             "AI 'deviates' cites only a material line")
    f.product_fact = None
    return f


def apply_evidence_rules(req: Requirement, f: Finding, facts: list[ProductFact], sub_facts: list[ProductFact],
                         sub_pages: list[Page], lines: Lines, unread: list[int]) -> Finding:
    from speccheck.s1_compliance import _page_judge_on
    pages_mode = _page_judge_on()   # the page judge's evidence check and ORDER-page rule replace two rules below
    f = conflict_check(req, f, sub_facts, sub_pages)
    if not pages_mode:
        f = ai_complies_guard(req, f, facts)
    f = material_only_deviation(req, f, facts, lines)
    f = search_before_missing(req, f, lines)
    if not is_open(f):
        return f
    # b2: a linked fact that shares no word with the requirement is not evidence for it (search the whole submittal)
    related = [x for x in facts if _group_shared(req, x.citation.quote) or
               any(_group_printed(g, norm(x.citation.quote), joined(x.citation.quote)) for g in _term_groups(req))]
    for rule in (lambda: voltage_rules(req, f, sub_facts, sub_pages),
                 lambda: standard_ids(req, f, lines),
                 lambda: stated_term(req, f, related, lines),
                 lambda: choice_list(req, f, related, lines),
                 lambda: f if pages_mode else order_page(req, f, lines),
                 lambda: derived_kva(req, f, lines),
                 lambda: printed_nowhere(req, f, related, lines, unread)):
        f = rule()
        if not is_open(f):
            break
    return f


# ---------------------------------------------------------------------------
# Requirements code adds from spec text that no extracted requirement holds (C6, C7)
# ---------------------------------------------------------------------------
_REQ_SENT = re.compile(r"\bshall\b|\bmust\b|conform|comply|complying|in accordance|\bper\b|\bmeet", re.I)
_VLINE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d{3,6})\s*(?:v\b|volts?\b)?\s*(grd\.?\s*y|grdy|grounded\s*(?:y|wye)|wye|y|"
                    r"delta|d|Δ)\s*[/\-]\s*(\d{1,3}(?:,\d{3})*|\d{2,6})\s*(?:v\b|volts?\b)?", re.I)


def _held(reqs: list[Requirement], page: int, quote_part: str, key: str) -> bool:
    qn = norm(quote_part)[:40]
    for r in reqs:
        rq = norm(r.citation.quote)
        same = r.citation.page == page and (qn[:25] in rq or rq[:25] in norm(quote_part))
        if same and joined(key) in joined(f"{r.parameter} {r.value_text or ''} {r.citation.quote}"):
            return True
    return False


def standard_requirements(reqs: list[Requirement], spec_pages: list[Page], doc_id: str,
                          limit: int = 20) -> list[Requirement]:
    """A standard named in a requirement sentence ('dead-front type conforming with ANSI C57.12.26-1987') that no
    extracted requirement holds: added as 'standard ANSI C57.12.26', quoting its clause."""
    from speccheck.s1_docrules import _sentence_index
    out, seen = [], set()
    for page, sent, _ in _sentence_index(spec_pages):
        if not _REQ_SENT.search(sent):
            continue
        for mt in _STD.finditer(sent):
            org, core = std_ids(mt.group(0))[0]
            if (org, core) in seen:
                continue
            start = max(sent.rfind(",", 0, mt.start()), sent.rfind(";", 0, mt.start()), sent.rfind(":", 0, mt.start()))
            clause = sent[start + 1:mt.end()].strip()
            tail = re.match(r"[-:]\s*(?:19|20)\d\d", sent[mt.end():])
            clause = (clause + (tail.group(0) if tail else "")).strip()
            if len(clause) < 8 or _held(reqs + out, page, clause, core):
                continue
            if any(joined(core) in joined(f"{r.parameter} {r.value_text or ''} {r.citation.quote}") for r in reqs):
                continue   # an extracted requirement already names this standard: adding another would compete with it
            seen.add((org, core))
            out.append(Requirement(req_id="", parameter=f"standard {org} {core}", operator="present",
                                   value_text=f"{org} {core}",
                                   citation=Citation(doc_id=doc_id, page=page, quote=clause[:200])))
            if len(out) >= limit:
                return out
    return out


def voltage_line_requirements(reqs: list[Requirement], spec_pages: list[Page], doc_id: str) -> list[Requirement]:
    """A short spec line giving a system voltage with its connection ('12470 GRD Y/7200 VOLTS') that no extracted
    requirement holds: added as an '==' voltage requirement for the winding named just above it."""
    out = []
    for p in spec_pages:
        lines = [l.strip() for l in (p.raw_text or "").splitlines()]
        for i, line in enumerate(lines):
            mt = _VLINE.search(line)
            if not mt or len(line.split()) > 8 or not connection(line):
                continue
            v = float(mt.group(1).replace(",", ""))
            if v < 1000:
                continue   # a secondary like 208Y/120 is not a system rating line by itself
            key = mt.group(1).replace(",", "")
            if any(r.citation.page == p.page and key in r.citation.quote.replace(",", "") for r in reqs + out) or \
                    any(key in f"{r.value_text or ''} {r.citation.quote}".replace(",", "")
                        and connection(f"{r.citation.quote} {r.value_text or ''}") for r in reqs + out):
                continue
            ctx = " ".join(lines[max(0, i - 3):i + 1])
            side = _side(ctx)
            name = {"hv": "high voltage", "lv": "low voltage"}.get(side, "system voltage")
            out.append(Requirement(req_id="", parameter=f"{name} rating", operator="==", value=v, unit="V",
                                   value_text=line, citation=Citation(doc_id=doc_id, page=p.page, quote=line)))
    return out
