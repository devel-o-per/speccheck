"""
Reading bid files and the facts code takes from them (S2 helpers; no AI here).

  read_bid_pages(path)       -> pages of a bid: Excel (.xlsx / .xlsm) by the workbook reader, anything else by the
                                PDF reader. Raises BidReadError("could not read <file>: <reason>").
  expand_bids(paths, folder) -> the bid files to read: a .zip of bids is unpacked (safely) into `folder` first.
  delivery_weeks(...)        -> the delivery time printed in the bid, converted to weeks by code.
  cost_risks(pages)          -> escalation / price-adjustment lines (a cost risk, cited).
  printed_vendor(pages)      -> the bidder's name from a labelled line ('Company name: ...').
  malformed_amount(...)      -> a printed amount whose digit grouping is broken ('$1544,000.00').

Person A owns this file.
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional

from speccheck.pdf_reader import Page, read_pdf
from speccheck.schemas import Citation

EXCEL = {".xlsx", ".xlsm"}
BID_TYPES = {".pdf"} | EXCEL
ZIP_MAX_FILE = 50 * 1024 * 1024     # one unpacked bid
ZIP_MAX_TOTAL = 200 * 1024 * 1024   # all bids in one zip


class BidReadError(Exception):
    """A bid that cannot be read. The message is 'could not read <file>: <reason>'."""


# ---------------------------------------------------------------------------
# reading files
# ---------------------------------------------------------------------------

def _unrotate(path: Path, pages: list[Page]) -> list[Page]:
    """A bid page saved rotated (90/180/270) loses its text order in the plain reader: read that page's text again
    in reading order. Pages that are not rotated are left exactly as read."""
    try:
        import fitz
        doc = fitz.open(str(path))
    except Exception:
        return pages
    with doc:
        for p in pages:
            if 1 <= p.page <= len(doc) and doc[p.page - 1].rotation and not p.from_image:
                t = doc[p.page - 1].get_text(sort=True) or ""
                if t.strip():
                    p.text = p.raw_text = t
    return pages


def read_bid_pages(path: str | Path) -> list[Page]:
    path = Path(path)
    try:
        if path.suffix.lower() in EXCEL:
            from speccheck.xlsx_reader import read_xlsx
            pages = read_xlsx(path)
        else:
            pages = _unrotate(path, read_pdf(path))
    except BidReadError:
        raise
    except Exception as e:   # a broken file, a renamed file, an old .xls ...
        msg = str(e)
        if msg.startswith("could not read"):
            raise BidReadError(msg) from e
        raise BidReadError(f"could not read {path.name}: {type(e).__name__}: {msg[:120]}") from e
    if not any((p.text or "").strip() for p in pages):
        raise BidReadError(f"could not read {path.name}: no text on any page (a scan that could not be read)")
    return pages


def expand_bids(paths: list, folder: Path) -> tuple[list[Path], list[str]]:
    """The bid files to read, in order. A .zip is unpacked into `folder`; each .pdf / .xlsx / .xlsm inside is one bid.
    Unsafe or unsupported members are skipped and listed (second return value), never unpacked."""
    out, skipped = [], []
    for p in map(Path, paths):
        if p.suffix.lower() != ".zip":
            out.append(p)
            continue
        try:
            with zipfile.ZipFile(p) as z:
                total = 0
                for info in z.infolist():
                    name = info.filename
                    pure = PurePosixPath(name.replace("\\", "/"))
                    if info.is_dir():
                        continue
                    if pure.is_absolute() or ".." in pure.parts or re.match(r"^[a-zA-Z]:", name):
                        skipped.append(f"{p.name}: '{name}' skipped (unsafe path)")
                        continue
                    if pure.suffix.lower() not in BID_TYPES:
                        skipped.append(f"{p.name}: '{name}' skipped (not a .pdf / .xlsx / .xlsm file)")
                        continue
                    total += info.file_size
                    if info.file_size > ZIP_MAX_FILE or total > ZIP_MAX_TOTAL:
                        skipped.append(f"{p.name}: '{name}' skipped (too large)")
                        continue
                    target = folder / p.stem / Path(*pure.parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(z.read(info))
                    out.append(target)
        except (zipfile.BadZipFile, OSError) as e:
            skipped.append(f"could not read {p.name}: {type(e).__name__}: {str(e)[:100]}")
    return out, skipped


def _lines(pages: list[Page]):
    for p in pages:
        for ln in (p.text or "").split("\n"):
            if ln.strip():
                yield p, ln.strip()


# ---------------------------------------------------------------------------
# delivery time -> weeks after order
# ---------------------------------------------------------------------------
_UNIT = r"(calendar\s+|working\s+|business\s+)?(days?|weeks?|wks?|months?|mos?)\b"
_DUR = re.compile(r"(?<![\d.,%])(\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d+(?:\.\d+)?))?\s*" + _UNIT, re.I)
_BARE = re.compile(r"^\s*(\d+(?:\.\d+)?)(?:\s*(?:-|–|to)\s*(\d+(?:\.\d+)?))?\s*$")
_DELIVERY = re.compile(r"deliver|lead\s*-?\s*time|\bARO\b|after\s+receipt|ship(?:ment|ping)?\s+(?:in|within)", re.I)
_NOT_DELIVERY = re.compile(r"warrant|valid|payment|\bnet\s+\d|invoice|escalat|per\s+month|storage|demurrage|"
                           r"after\s+(?:the\s+)?(?:scheduled\s+|actual\s+)?delivery", re.I)   # counted FROM delivery
# a sentence about issuing the submittals is not the delivery time ('Submittals will be issued within 3 weeks')
_SUBMITTAL_ISSUE = re.compile(r"submittals?\s+(?:will\s+be\s+|are\s+|shall\s+be\s+)?(?:issued|submitted|provided)|"
                              r"issue\s+(?:the\s+)?submittals?", re.I)


def _delivery_sentences(line: str) -> list[str]:
    """The sentences of a printed line that name delivery (a line may hold two sentences)."""
    parts = [x for x in re.split(r"(?<=[.;])\s+(?=[A-Z])", line) if x.strip()]
    return [x for x in parts if _DELIVERY.search(x) and not _NOT_DELIVERY.search(x) and not _SUBMITTAL_ISSUE.search(x)]
_AFTER_ORDER = re.compile(r"after\s+(?:the\s+)?(?:receipt\s+of\s+)?(?:a\s+|the\s+)?(?:purchase\s+)?order|\bARO\b|"
                          r"after\s+(?:the\s+)?P\.?O\b", re.I)


@dataclass
class Delivery:
    weeks_min: float
    weeks_max: float
    basis: Optional[str]
    citation: Citation
    note: str = ""


_ONES = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()) if i >= 2}
_NUMWORD = re.compile(r"\b(?:(?P<tens>twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[\s-]+(?P<unit>one|two|three|"
                      r"four|five|six|seven|eight|nine))?|(?P<ones>zero|one|two|three|four|five|six|seven|eight|nine|ten|"
                      r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen))"
                      r"(?P<half>\s+and\s+a\s+half)?\b(?:\s*\(\s*\d+(?:\.\d+)?\s*\))?", re.I)


def numbers_from_words(text: str) -> str:
    """'twelve (12) weeks' -> '12 weeks'; 'twenty-six weeks' -> '26 weeks'; 'six and a half months' -> '6.5 months';
    'three to four months' -> '3 to 4 months'. A number written in brackets after the word is dropped (it repeats it)."""
    def one(mt):
        if mt.group("tens"):
            v = _TENS[mt.group("tens").lower()] + (_ONES[mt.group("unit").lower()] if mt.group("unit") else 0)
        else:
            v = _ONES[mt.group("ones").lower()]
        return f"{v + 0.5:g}" if mt.group("half") else str(v)
    text = _NUMWORD.sub(one, text or "")
    return re.sub(r"(\d+)\s+and\s+a\s+half\b", lambda m: f"{int(m.group(1)) + 0.5:g}", text, flags=re.I)


def _parse_duration(line: str):
    """(lo, hi, unit word, qualifier) from one line, or None. A unit written in the value beats the label's
    ('NUMBER OF DAYS ...: 13-15 Weeks' = weeks); a bare number takes the label's unit ('NUMBER OF DAYS ...: 90').
    A table row ('1.1 | ... | 280 Calendar Days | 46716 | 233580'): the cell that prints a duration with its own unit
    is the time; a bare amount in another cell never takes a unit from a neighbouring cell."""
    line = numbers_from_words(line)
    if re.search(r"[:|]", line):   # 'label: value' -> only the value may give the time
        label, value = (re.split(r"[:|]\s*(?=[^:|]*$)", line, maxsplit=1) + [""])[:2]
    else:
        label, value = "", line
    mt = _DUR.search(value)
    if mt:
        return float(mt.group(1)), float(mt.group(2) or mt.group(1)), mt.group(4).lower(), \
            (mt.group(3) or "").strip().lower()
    if "|" in line:
        for cell in reversed(line.split("|")):
            mc = _DUR.match(cell.strip())
            if mc:
                return float(mc.group(1)), float(mc.group(2) or mc.group(1)), mc.group(4).lower(), \
                    (mc.group(3) or "").strip().lower()
        if not _DELIVERY.search(label):
            return None   # a row of cells: a bare number is an amount unless the row names delivery
    mb = _BARE.match(value or "")
    lu = re.search(r"\b(days?|weeks?|months?)\b", label, re.I)
    if mb and lu:
        return float(mb.group(1)), float(mb.group(2) or mb.group(1)), lu.group(1).lower(), ""
    return None


MAX_WEEKS = 260   # five years: a longer 'lead time' is a misread number, never a delivery time


def _to_weeks(lo: float, hi: float, unit: str, qual: str) -> tuple[float, float, str]:
    if unit.startswith(("week", "wk")):
        return lo, hi, ""
    if unit.startswith("day"):
        if qual in ("working", "business"):
            return round(lo / 5, 2), round(hi / 5, 2), f"{qual} days / 5 (assumed 5 {qual} days per week)"
        return round(lo / 7, 2), round(hi / 7, 2), "days / 7"
    return round(lo * 52 / 12, 2), round(hi * 52 / 12, 2), "months x 52/12 (assumed 4.33 weeks per month)"


_LEAD_HEAD = re.compile(r"lead\s*-?\s*time|deliver", re.I)
_NO_BID = re.compile(r"^\s*no\s*-?\s*bid\s*$", re.I)


def column_lead_times(pages: list[Page]) -> list[tuple[float, float, str, str, str, Citation]]:
    """Per-line lead times printed in a table column headed 'LEAD TIME' / 'DELIVERY' (one per line item):
    (weeks lo, weeks hi, how converted, item label, basis hint, citation of the row). A bare number takes the unit
    printed in the column heading ('LEAD TIME (days)'); a cell without a unit and without one in the heading, and a
    'NO BID' cell, give nothing."""
    out = []
    for p in pages:
        for table in p.tables or []:
            col, head_unit = None, None
            for row in table:
                if col is None:
                    for j, cell in enumerate(row):
                        if _LEAD_HEAD.search(cell or "") and len(cell) <= 40:
                            col = j
                            hu = re.search(r"\b(days?|weeks?|wks?|months?)\b", cell, re.I)
                            head_unit = hu.group(1).lower() if hu else None
                            break
                    continue
                cell = (row[col] if col < len(row) else "") or ""
                if not cell.strip() or _NO_BID.match(cell):
                    continue
                mt = _DUR.match(cell.strip())
                if mt:
                    lo, hi, unit, qual = float(mt.group(1)), float(mt.group(2) or mt.group(1)), mt.group(4).lower(), \
                        (mt.group(3) or "").strip().lower()
                else:
                    mb = _BARE.match(cell)
                    if not (mb and head_unit):
                        continue
                    lo, hi, unit, qual = float(mb.group(1)), float(mb.group(2) or mb.group(1)), head_unit, ""
                wlo, whi, how = _to_weeks(lo, hi, unit, qual)
                if whi > MAX_WEEKS:
                    continue
                quote = " | ".join(c for c in row if c)
                if quote not in (p.text or ""):
                    continue
                basis = "after approved drawings" if re.search(r"drawing|submittal|approv", cell, re.I) else None
                out.append((wlo, whi, how, (row[0] or "").strip(), basis,
                            Citation(doc_id=p.doc_id, page=p.page, quote=quote[:200], verified=True)))
    return out


def delivery_weeks(pages: list[Page], ai_citation: Optional[Citation], ai_basis: Optional[str]) -> tuple[
        Optional[Delivery], str]:
    """The delivery time printed in the bid, in weeks, by code. First the line the AI cited (if its quote was
    verified), else the one bid line that names delivery and gives a duration. Returns (Delivery or None, note).
    No printed duration -> None (never invented); delivery lines that disagree -> None and the note says so.
    A duration that reads as more than MAX_WEEKS -> None, 'lead time unclear'.
    Per-line lead times (a LEAD TIME column) that differ: the order is late as its longest line, so the line with the
    longest time governs, and the note gives the range and the lines."""
    unclear = []

    def found(page: Page, line: str, basis_hint: Optional[str]):
        got = _parse_duration(line)
        if not got:
            return None
        lo, hi, unit, qual = got
        wlo, whi, how = _to_weeks(lo, hi, unit, qual)
        if whi > MAX_WEEKS:
            unclear.append(f"'{line[:70]}' (p.{page.page}) reads as {whi:g} weeks")
            return None
        if _AFTER_ORDER.search(line):
            basis = "after receipt of order"
        elif re.search(r"submittal|approv|drawing", line, re.I):
            basis = basis_hint or "after approved submittals"
        else:
            basis = basis_hint
        return Delivery(wlo, whi, basis, Citation(doc_id=page.doc_id, page=page.page, quote=line[:200], verified=True),
                        how)

    def by_line(d: Optional[Delivery]) -> Optional[Delivery]:
        rows = column_lead_times(pages)
        spans = {(r[0], r[1]) for r in rows}
        if not rows or (d is not None and (len(spans) < 2 or max(r[1] for r in rows) <= d.weeks_max)):
            return d
        if len(spans) == 1:   # every line gives the same time: that is the lead time
            r = rows[0]
            return Delivery(r[0], r[1], r[4], r[5], r[2])
        top = max(rows, key=lambda r: (r[1], r[0]))
        groups = {}
        for r in rows:
            groups.setdefault((r[0], r[1]), []).append(r[3])
        shown = "; ".join(f"{lo:g}-{hi:g} weeks ({', '.join(items)})" for (lo, hi), items in sorted(groups.items()))
        basis = top[4] or (d.basis if d else None)
        return Delivery(top[0], top[1], basis, top[5],
                        f"per-line lead times {min(r[0] for r in rows):g}-{max(r[1] for r in rows):g} weeks: {shown}; "
                        f"the longest line governs" + (f" ({top[2]})" if top[2] else ""))

    if ai_citation is not None and ai_citation.verified:
        q = " ".join(ai_citation.quote.split())
        for p, ln in _lines(pages):
            if p.page == ai_citation.page and q and (q in " ".join(ln.split()) or " ".join(ln.split()) in q):
                d = found(p, ln, ai_basis)
                if d:
                    return by_line(d), ""
    cands = []
    for p, ln in _lines(pages):
        for sent in _delivery_sentences(ln):
            d = found(p, sent, None)
            if d:
                d.citation = Citation(doc_id=p.doc_id, page=p.page, quote=ln[:200], verified=True)   # the printed line
                cands.append(d)
    spans = {(d.weeks_min, d.weeks_max) for d in cands}
    if len(spans) == 1:
        return by_line(cands[0]), ""
    if len(spans) > 1:
        shown = "; ".join(f"'{d.citation.quote[:70]}' (p.{d.citation.page})" for d in cands[:3])
        return None, f"delivery lines disagree: {shown}"
    d = by_line(None)
    if d is not None:
        return d, ""
    if unclear:
        return None, "lead time unclear: " + "; ".join(unclear[:2])
    return None, "no delivery time printed"


def not_bid_rows(pages: list[Page]) -> list[tuple[str, Citation]]:
    """Line items the bidder did not bid: a table row with a 'NO BID' cell (item label, citation of the row).
    Text that only explains what 'no bid' means (in quotes, in a sentence) is not a row."""
    out = []
    for p in pages:
        for table in p.tables or []:
            for row in table:
                cells = [c for c in row if c]
                if len(cells) >= 3 and any(_NO_BID.match(c) for c in cells):
                    quote = " | ".join(cells)
                    if quote in (p.text or ""):
                        out.append((cells[0].strip(), Citation(doc_id=p.doc_id, page=p.page, quote=quote[:200],
                                                                verified=True)))
    return out


# ---------------------------------------------------------------------------
# escalation / price adjustment: a cost risk
# ---------------------------------------------------------------------------
_RISK = re.compile(r"escalat\w*|price\s+adjust\w*|prices?\s+(?:will\s+|shall\s+|may\s+|are\s+subject\s+to\s+)?"
                   r"(?:increase|adjust|escalat)\w*|\d+(?:\.\d+)?\s*%\s*(?:per|a|each|every)\s+"
                   r"(?:month|year|annum|week|quarter)", re.I)
_PRICE_WORD = re.compile(r"price|cost|charge|invoice|amount|escalat", re.I)
_NO_RISK = re.compile(r"\b(?:shall\s+not|will\s+not|may\s+not|not\s+subject|no\s+(?:price\s+)?(?:escalation|increase|"
                      r"adjustment)|firm\s+(?:and\s+fixed|price)|fixed\s+price)\b", re.I)


def cost_risks(pages: list[Page]) -> list[Citation]:
    """Lines that let the price rise after award ('Escalation: prices increase 1% per month if shipment is delayed').
    A negated line ('shall not charge separately for ... surcharges', 'no escalation') is not a risk."""
    out, seen = [], set()
    for p, ln in _lines(pages):
        if _RISK.search(ln) and _PRICE_WORD.search(ln) and not _NO_RISK.search(ln) and ln not in seen:
            seen.add(ln)
            out.append(Citation(doc_id=p.doc_id, page=p.page, quote=ln[:200], verified=True))
    return out


# freight, shipping or FOB terms that put the delivery cost on top of the price. 'FOB destination, prepaid and
# allowed' (the buyer's standard term) is not a charge.
_FREIGHT = re.compile(r"add(?:ed)?\s+to\s+(?:the\s+)?invoice|"
                      r"\b(?:freight|shipping|delivery\s+charges?)\b[^.;|]{0,30}?\b(?:extra|additional|not\s+included|"
                      r"excluded|billed|charged|added|prepaid\s*(?:/|and|&)\s*add)|"
                      r"\bF\.?O\.?B\.?\s*[:\-]?\s*(?!dest)(?:origin|factory|plant|mill|works|shipping\s+point|"
                      r"[A-Z][a-z]+,\s*[A-Z]{2}\b)", re.I)


def freight_charges(pages: list[Page]) -> list[Citation]:
    """Lines that add freight / shipping to the price ('FOB Chino, CA: Prepaid / Add to Invoice', 'Prices are FOB
    factory; freight to site is not included'). A negated line ('shall not charge separately for ... shipping') is not
    a charge."""
    out, seen = [], set()
    for p, ln in _lines(pages):
        if _FREIGHT.search(ln) and not _NO_RISK.search(ln) and ln not in seen:
            seen.add(ln)
            out.append(Citation(doc_id=p.doc_id, page=p.page, quote=ln[:200], verified=True))
    return out


# ---------------------------------------------------------------------------
# the bidder's name
# ---------------------------------------------------------------------------
_NAME_LABEL = re.compile(r"^\s*(?:(?:legal\s+)?name\s+of\s+(?:company|bidder|offeror|vendor|firm|supplier|proposer|"
                         r"respondent)|(?:company|bidder|offeror|vendor|firm|supplier|proposer|respondent)(?:'s)?"
                         r"(?:\s+(?:legal\s+)?name)?|submitted\s+by)\s*[:|]"
                         r"[\s|]*(?P<name>.*?)\s*$", re.I)
GENERIC_VENDOR = {"", "unknown", "notstated", "na", "none", "null", "unnamed", "bidder", "vendor", "notprinted"}


def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


_TITLE = re.compile(r"^[^,]*\b(?:director|manager|president|engineer|representative|rep|sales|owner|ceo|officer|"
                    r"estimator|agent|vp|principal|partner)\b[^,]*,\s*", re.I)


def printed_vendor(pages: list[Page]) -> Optional[tuple[str, Citation]]:
    """The bidder's name from a labelled line ('COMPANY NAME: | Example Engineering Inc.'). A blank label gives None.
    A name label ('Bidder's name', 'Company name') outranks 'Submitted by'; a job title before a comma
    ('Submitted by: Sales Director, Example Power LLC') is not part of the company name."""
    found = []
    for p, ln in _lines(pages):
        mt = _NAME_LABEL.match(ln)
        if mt:
            name = _TITLE.sub("", mt.group("name").strip(" |"))
            if re.search(r"[A-Za-z]{2}", name) and "@" not in name and len(name) <= 80:
                rank = 1 if re.match(r"\s*submitted\s+by", ln, re.I) else 0
                found.append((rank, name, Citation(doc_id=p.doc_id, page=p.page, quote=ln[:200], verified=True)))
    if not found:
        return None
    rank, name, cite = min(found, key=lambda x: x[0])
    return name, cite


def vendor_name(ai_vendor: Optional[str], pages: list[Page], file_name: str) -> tuple[str, str]:
    """(name, how). The labelled name wins when the AI's name is generic, not printed in the bid, or shares no word
    with it. With no labelled name, the AI's name stays unless it is generic; then 'Unnamed bidder (<file>)'.
    Never 'UNKNOWN'."""
    ai = (ai_vendor or "").strip()
    generic = _norm(ai) in GENERIC_VENDOR
    lab = printed_vendor(pages)
    if lab:
        printed = _norm(ai) in _norm(" ".join(p.text or "" for p in pages))
        words = lambda t: {w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) >= 3}   # noqa: E731
        if generic or not printed or not (words(ai) & words(lab[0])):
            return lab[0], f"bidder name read from '{lab[1].quote[:60]}' (p.{lab[1].page})"
    if not generic:
        return ai, ""
    return f"Unnamed bidder ({file_name})", "no bidder name printed in the bid"


# ---------------------------------------------------------------------------
# malformed amounts
# ---------------------------------------------------------------------------
_MONEY = re.compile(r"[$€£₹]?\s*\d[\d,]*(?:\.\d+)?")
_WESTERN = re.compile(r"^\d{1,3}(?:,\d{3})+(?:\.\d+)?$")
_INDIAN = re.compile(r"^\d{1,2}(?:,\d{2})*,\d{3}(?:\.\d+)?$")


def malformed_amount(amount: Optional[float], quote: str, currency: str = "") -> Optional[str]:
    """The printed form of `amount` in `quote` when its digit grouping is broken ('$1544,000.00'), else None.
    Western grouping (1,544,000) is fine; Indian grouping (15,44,000) is fine for INR."""
    if amount is None:
        return None
    for mt in _MONEY.finditer(quote or ""):
        tok = mt.group(0).strip()
        digits = re.sub(r"^[$€£₹]\s*", "", tok)
        if "," not in digits:
            continue
        try:
            value = float(digits.replace(",", ""))
        except ValueError:
            continue
        if abs(value - amount) > 0.01:
            continue
        ok = _WESTERN.match(digits) or ((currency or "").upper() == "INR" and _INDIAN.match(digits))
        if not ok:
            return tok
    return None
