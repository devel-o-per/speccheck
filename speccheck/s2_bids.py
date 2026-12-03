"""
S2 - Bid Leveling: which bid is really the cheapest, on the SAME scope?

  1. The AI reads each bid  -> BidExtraction (price, line items, lead time, exclusions), every item cited.
  2. The AI lines the bids up against the scope the spec asks for (one row per scope item),
     citing the spec line that requires it. It only points at line items and exclusions by id.
  3. CODE does everything with money: checks the line items add up to the total, plugs a scope item
     one bidder excluded with the price another bidder quoted for it (cited), and lists gaps that
     nobody priced. CODE also joins the S1 results (deviations) and ranks the bids.
  4. Every citation is checked on its page (Evidence Gate). An unverified price is never used as a plug.
  5. CODE reads what must not depend on the AI (speccheck/bid_files.py): the file type (Excel or PDF, a .zip of
     bids unpacked first), the delivery time in weeks, escalation clauses (cost risk), the printed bidder name, and
     amounts whose printing looks malformed (that bid's price stays unconfirmed and it cannot be recommended).
     A bid that cannot be read is listed as 'could not read <file>: <reason>'; the other bids are still leveled.

Public functions (signature agreed with Person B for the MCP tool):
  level_bids(spec_path, bid_paths, compliance=None, llm=None)        -> list[LeveledBid]
  level_bids_report(spec_path, bid_paths, compliance=None, llm=None) -> S2Report (bids + recommendation)

Person A owns this file.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from speccheck.bid_files import (BidReadError, cost_risks, delivery_weeks, expand_bids, freight_charges,
                                 malformed_amount, not_bid_rows, read_bid_pages, vendor_name)
from speccheck.citations import verify_citation
from speccheck.llm import LLM
from speccheck.pdf_reader import Page, pages_to_prompt, read_pdf
from speccheck.schemas import (Assumption, BidExtraction, Citation, ComplianceReport, Conflict,
                               LeveledBid)

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

BID_INSTRUCTIONS = """You are reading a supplier's bid (proposal / quotation) for construction equipment.

Fill the form:
- vendor: the bidder's name exactly as printed. currency: as printed (e.g. "USD", "INR").
- total_price: the total proposal price as printed (number only). total_price_citation: the line that states it.
- lead_time_weeks_min / lead_time_weeks_max: the quoted delivery time in weeks ("14-16 weeks" -> 14 and 16;
  a single number -> the same number twice). lead_time_basis: what the time counts from, in the bid's words
  (e.g. "after approved submittals", "after receipt of purchase order"). lead_time_citation: that line.
- claims_full_compliance: true ONLY if the bid states it fully complies with the specification without exception.
- line_items: every priced line in the price table, one per line, with its amount. A line marked "Included"
  has amount null. Options NOT included in the total: start the description with "OPTION:" and give the amount.
- exclusions: EVERY scope item the bidder does not provide. Read the whole bid, including terms and conditions
  and fine print. Look for: "excluded", "not included", "by others", "not part of this proposal",
  "at additional cost", "shall be provided by others". One exclusion per item.
- Every citation: page = the number in the "--- PAGE n ---" marker; quote = copied word for word from that
  page, one line or less, under 30 words. For a price table row, quote the row as printed.
Never guess a value that is not printed.
"""


class _ScopeRef(BaseModel):
    bid: int = Field(description="Bid number, e.g. 0 for B0")
    refs: list[str] = Field(default_factory=list,
                            description="Ids of this bid's line items (L3) and exclusions (X1) that cover this scope item")


class _ScopeRow(BaseModel):
    scope: str = Field(description="Short plain name, e.g. 'load bank test', 'operator training'")
    spec_status: Literal["required", "option", "by_others", "not_in_spec"] = Field(
        description="required = the spec asks the bidder to provide it; option = spec asks for a priced option; "
                    "by_others = spec says another contract provides it; not_in_spec = spec does not mention it")
    spec_citation: Optional[Citation] = None
    per_bid: list[_ScopeRef]


class _ScopePlan(BaseModel):
    rows: list[_ScopeRow]


SCOPE_INSTRUCTIONS = """You line up several bids for the same specification on a COMMON SCOPE.

Make one row per scope item that appears in ANY bid (a priced line, an included item, an option, or an
exclusion). Split bundled lines: if one line covers equipment + fuel tank + enclosure, make a row for the
main equipment only and do NOT make rows for the parts bundled inside it.

For each row:
- scope: short plain name.
- spec_status: look in the SPECIFICATION text. "required" if the spec asks the bidder/contractor to provide it,
  "option" if the spec asks for it as a priced option, "by_others" if the spec says another contract or the
  owner provides it, "not_in_spec" if the spec does not mention it (e.g. taxes).
- spec_citation: the spec line that shows this (doc_id, page from the "--- PAGE n ---" marker, word-for-word
  quote under 30 words). Null for not_in_spec.
- per_bid: one entry per bid with the ids of that bid's line items (L..) and exclusions (X..) that cover this
  scope. Empty refs if the bid does not mention it.
Only use ids listed below. Do not invent prices.
"""

# ---------------------------------------------------------------------------
# Result wrapper (bids + recommendation): S2's output for the MCP tool and the coordinator
# ---------------------------------------------------------------------------


class ScopeLine(BaseModel):
    scope: str
    spec_status: str
    spec_citation: Optional[Citation] = None
    status_by_vendor: dict[str, str] = Field(default_factory=dict,
                                             description="vendor -> priced | included | option | excluded | not_mentioned")


class LeadTime(BaseModel):
    """A bid's delivery time counted from the purchase order (code-normalized; used by S3)."""
    vendor: str
    weeks_after_po_min: Optional[float] = None
    weeks_after_po_max: Optional[float] = None
    quoted: str = ""                       # e.g. "14-16 weeks after approved submittals"
    how: str = ""                          # how code converted it to "after PO"
    citation: Optional[Citation] = None


class CostRisk(BaseModel):
    """A clause that lets the price rise after award (escalation, price adjustment), read by code and cited."""
    vendor: str
    description: str
    citation: Citation


class S2Report(BaseModel):
    bids: list[LeveledBid]
    lead_times: list[LeadTime] = []
    scope: list[ScopeLine] = []
    recommendation: Optional[str] = None
    recommendation_reasons: list[str] = []
    conflicts: list[Conflict] = []
    assumptions: list[Assumption] = []
    notes: list[str] = []
    clarifications: dict[str, list[str]] = {}   # vendor -> questions that are NOT unpriced gaps (ranking ignores them)
    # optional fields added later (older readers ignore them)
    unreadable: list[str] = []                  # 'could not read <file>: <reason>' per bid that could not be read
    cost_risks: list[CostRisk] = []             # escalation / price-adjustment clauses
    unconfirmed_prices: dict[str, str] = {}     # vendor -> why its leveled price is unconfirmed (malformed amount)
    incomplete: dict[str, int] = {}             # vendor -> line items printed 'NO BID' (ranked after complete bids)
    bid_files: list[str] = []                   # the file each leveled bid was read from, same order as bids
    s1_models: dict[str, str] = {}              # vendor -> model number of the S1 report joined to that bid


# ---------------------------------------------------------------------------
# Step 1: read each bid
# ---------------------------------------------------------------------------

def _read_bid(path: str | Path, llm: LLM) -> tuple[BidExtraction, list[Page]]:
    pages = read_bid_pages(path)   # Excel or PDF by file type; raises BidReadError
    doc_id = Path(path).name
    prompt = (f"{BID_INSTRUCTIONS}\nDocument: {doc_id} (use doc_id='{doc_id}' in every citation)\n\n"
              f"{pages_to_prompt(pages)}")
    bid = llm.extract(prompt, BidExtraction)
    for c in _all_citations(bid):
        c.doc_id = doc_id
        verify_citation(c, pages)  # sets c.verified (and fixes the page if the quote is elsewhere)
    return bid, pages


def _code_reads(bid: BidExtraction, pages: list[Page], doc_id: str) -> list[str]:
    """Overwrite what code reads better than the AI: the bidder name and the delivery time in weeks. Notes back."""
    notes = []
    name, how = vendor_name(bid.vendor, pages, doc_id)
    if name != bid.vendor:
        notes.append(f"{name}: {how} (the AI read '{bid.vendor}').")
        bid.vendor = name
    d, why = delivery_weeks(pages, bid.lead_time_citation, bid.lead_time_basis)
    if d is not None:
        if (bid.lead_time_weeks_min, bid.lead_time_weeks_max) != (d.weeks_min, d.weeks_max) and d.note:
            notes.append(f"{bid.vendor}: delivery '{d.citation.quote[:80]}' (p.{d.citation.page}) = "
                         f"{d.weeks_min:g}-{d.weeks_max:g} weeks ({d.note}), converted by code.")
        bid.lead_time_weeks_min, bid.lead_time_weeks_max = d.weeks_min, d.weeks_max
        bid.lead_time_basis, bid.lead_time_citation = d.basis, d.citation
    else:
        if bid.lead_time_weeks_min is not None:
            notes.append(f"{bid.vendor}: lead time not used ({why}); the AI's "
                         f"{bid.lead_time_weeks_min:g} weeks is not printed as a delivery time.")
        bid.lead_time_weeks_min = bid.lead_time_weeks_max = None
        bid.lead_time_basis, bid.lead_time_citation = None, None
    return notes


def _not_bid_items(bid: BidExtraction, rows: list) -> frozenset:
    """Indexes of the AI's line items whose printed row is a 'NO BID' row (matched by the row text, by code)."""
    norm = lambda t: re.sub(r"\s+", " ", t or "").strip().lower()
    keys = [norm(c.quote) for _, c in rows]
    out = set()
    for i, li in enumerate(bid.line_items):
        q = norm(li.citation.quote)
        if len(q) >= 10 and any(q in k or k.startswith(q[:40]) for k in keys):
            out.add(i)
    return frozenset(out)


def _malformed(bid: BidExtraction) -> Optional[str]:
    """'amount printed as '<text>' looks malformed (p.N)' for the total or a priced line item, else None."""
    items = [(bid.total_price, bid.total_price_citation)] + \
        [(li.amount, li.citation) for li in bid.line_items if not _is_option(li.description)]
    for amount, cite in items:
        if amount is not None and cite is not None:
            tok = malformed_amount(amount, cite.quote, bid.currency)
            if tok:
                return f"amount printed as '{tok}' looks malformed (p.{cite.page})"
    return None


def _all_citations(bid: BidExtraction) -> list[Citation]:
    cs = [c for c in (bid.total_price_citation, bid.lead_time_citation) if c]
    cs += [li.citation for li in bid.line_items] + [x.citation for x in bid.exclusions]
    return cs


def _is_option(description: str) -> bool:
    return description.strip().lower().startswith("option")


# ---------------------------------------------------------------------------
# Step 2: line the bids up on a common scope (AI points at ids; code does the rest)
# ---------------------------------------------------------------------------

def _ids_block(bids: list[BidExtraction]) -> str:
    out = []
    for b, bid in enumerate(bids):
        out.append(f"B{b}: {bid.vendor}")
        for i, li in enumerate(bid.line_items):
            amt = "included" if li.amount is None else f"{li.amount:,.2f}"
            out.append(f"  L{i}: {li.description} | {amt}")
        for i, x in enumerate(bid.exclusions):
            out.append(f"  X{i}: EXCLUDED: {x.description}")
    return "\n".join(out)


def _align(spec_pages: list[Page], bids: list[BidExtraction], llm: LLM) -> _ScopePlan:
    doc_id = spec_pages[0].doc_id if spec_pages else "spec"
    prompt = (f"{SCOPE_INSTRUCTIONS}\nBIDS:\n{_ids_block(bids)}\n\n"
              f"SPECIFICATION ({doc_id}, use doc_id='{doc_id}'):\n{pages_to_prompt(spec_pages)}")
    plan = llm.extract(prompt, _ScopePlan)
    for row in plan.rows:
        if row.spec_citation:
            row.spec_citation.doc_id = doc_id
            verify_citation(row.spec_citation, spec_pages)
    return plan


def _refs(row: _ScopeRow, b: int) -> tuple[list[int], list[int]]:
    """Line item and exclusion indexes this row points at, for bid b (bad ids are dropped)."""
    lines, excl = [], []
    for r in row.per_bid:
        if r.bid != b:
            continue
        for ref in r.refs:
            mt = re.fullmatch(r"\s*(?:B\d+[-.:]?)?\s*([LX])\s*(\d+)\s*", ref, re.I)
            if mt:
                (lines if mt.group(1).upper() == "L" else excl).append(int(mt.group(2)))
    return lines, excl


# ---------------------------------------------------------------------------
# Step 3: code levels the prices
# ---------------------------------------------------------------------------

def _status(bid: BidExtraction, lines: list[int], excl: list[int], not_bid: frozenset = frozenset()) -> str:
    """not_bid: line items whose printed row says 'NO BID' (read by code): never 'included'."""
    if any(i in not_bid for i in lines) and not any(i not in not_bid for i in lines):
        return "excluded"
    items = [bid.line_items[i] for i in lines if 0 <= i < len(bid.line_items) and i not in not_bid]
    if any(not _is_option(li.description) for li in items):
        return "priced" if any(li.amount is not None and not _is_option(li.description) for li in items) else "included"
    if items:
        return "option"
    if any(0 <= i < len(bid.exclusions) for i in excl):
        return "excluded"
    return "not_mentioned"


_SCOPE_GENERIC = {"supply", "provide", "including", "include", "included", "required", "system", "equipment",
                  "generator", "complete", "services", "service", "price", "standard", "owner", "owners"}


def _named_in_priced_line(scope: str, bid: BidExtraction):
    """Code's keyword search: a priced line whose own words name the scope item ('...and one training session for
    Owner's operation and maintenance personnel' names 'Training'). Returns (line number from 1, line) or None."""
    words = {w[:6] for w in re.findall(r"[a-z]+", scope.lower()) if len(w) >= 5 and w not in _SCOPE_GENERIC}
    if not words:
        return None
    for i, li in enumerate(bid.line_items):
        if li.amount is None or _is_option(li.description):
            continue
        have = {w[:6] for w in re.findall(r"[a-z]+", li.description.lower())}
        if words <= have:
            return i + 1, li
    return None


def _single_scope_price(plan: _ScopePlan, b: int, li_index: int, bid: BidExtraction):
    """A line item can price a plug only if it covers exactly ONE scope row, has an amount,
    and its quote was verified on the page."""
    if not (0 <= li_index < len(bid.line_items)):
        return None
    li = bid.line_items[li_index]
    if li.amount is None or _is_option(li.description) or not li.citation.verified:
        return None
    used_by = sum(1 for row in plan.rows if li_index in _refs(row, b)[0])
    return li if used_by == 1 else None


def _sum_check(bid: BidExtraction) -> Optional[str]:
    if bid.total_price is None:
        return None
    s = sum(li.amount for li in bid.line_items if li.amount is not None and not _is_option(li.description))
    if abs(s - bid.total_price) <= 0.5:
        return f"{bid.vendor}: line items add up to the total ({bid.currency} {bid.total_price:,.2f}), checked by code."
    return (f"{bid.vendor}: line items add up to {bid.currency} {s:,.2f} but the total says "
            f"{bid.total_price:,.2f}. Check the bid. Leveled from the larger amount ({bid.currency} "
            f"{max(s, bid.total_price):,.2f}) to be safe.")


def _level(plan: _ScopePlan, bids: list[BidExtraction], not_bid: Optional[list[frozenset]] = None
           ) -> tuple[list[LeveledBid], list[ScopeLine]]:
    not_bid = not_bid or [frozenset()] * len(bids)
    scope_lines = []
    for row in plan.rows:
        st = {bid.vendor: _status(bid, *_refs(row, b), not_bid[b]) for b, bid in enumerate(bids)}
        scope_lines.append(ScopeLine(scope=row.scope, spec_status=row.spec_status,
                                     spec_citation=row.spec_citation, status_by_vendor=st))

    out, clar = [], {}
    for b, bid in enumerate(bids):
        plugs, gaps, asks = [], [], []
        for row, sl in zip(plan.rows, scope_lines):
            status = sl.status_by_vendor[bid.vendor]
            if row.spec_status == "option":
                if status not in ("option", "priced", "included"):
                    asks.append(f"Option not offered: {row.scope} (spec asks for it as an option).")
                continue
            if status in ("priced", "included"):
                continue
            others = [sl.status_by_vendor[o.vendor] for ob, o in enumerate(bids) if ob != b]
            common = (row.spec_status == "not_in_spec" and status == "excluded" and others
                      and all(x == "priced" for x in others))
            if row.spec_status != "required" and not common:
                continue
            how = "excludes" if status == "excluded" else "does not mention"
            if status == "not_mentioned" and not common:
                # Silence is not an exclusion: never charge a bidder for something it may have bundled elsewhere.
                hit = _named_in_priced_line(row.scope, bid)
                if hit is not None:
                    n, li = hit
                    asks.append(f"{row.scope}: may be included in {bid.vendor}'s line {n} (\"{li.description[:90]}\", "
                                f"page {li.citation.page}). Confirm with {bid.vendor}; not plugged.")
                else:
                    asks.append(f"{row.scope}: {bid.vendor} does not mention it (the spec requires it). Ask "
                                f"{bid.vendor} to confirm it is included or to price it; not plugged.")
                continue
            if common:
                pass   # not in the spec, but every other bidder prices it (e.g. freight to site): same basis needed
            elif not (row.spec_citation and row.spec_citation.verified):
                gaps.append(f"{row.scope}: {bid.vendor} {how} it, but the spec line requiring it could not be "
                            f"verified. Human review.")
                continue
            prices = []
            for ob, other in enumerate(bids):
                if ob == b:
                    continue
                for i in _refs(row, ob)[0]:
                    li = _single_scope_price(plan, ob, i, other)
                    if li and other.currency == bid.currency:
                        prices.append((li.amount, other.vendor, li.citation))
            if prices:
                amount, src, cite = max(prices, key=lambda p: p[0])  # conservative: highest other price
                plugs.append({"scope": row.scope, "amount": amount, "source_vendor": src,
                              "citation": cite.model_dump(mode="json"),
                              "why": (f"{bid.vendor} {how} it; every other bidder prices it (common scope)" if common
                                      else f"{bid.vendor} {how} it; the spec requires it"),
                              "spec_citation": row.spec_citation.model_dump(mode="json") if row.spec_citation else None,
                              "rule": "highest price quoted for this scope by another bidder"})
            elif status == "excluded":
                gaps.append(f"{row.scope}: {bid.vendor} excludes it and no other bid prices it separately. "
                            f"Ask {bid.vendor} for a price.")
            else:   # silent and nobody prices it: a question for the bidder, not a priced gap
                asks.append(f"{row.scope}: {bid.vendor} does not mention it and no bid prices it separately. "
                            f"Ask {bid.vendor} to confirm it is included.")
        leveled = None
        if bid.total_price is not None:
            items = sum(li.amount for li in bid.line_items if li.amount is not None and not _is_option(li.description))
            base = max(bid.total_price, items) if bid.line_items else bid.total_price   # mismatch: the larger, to be safe
            leveled = round(base + sum(p["amount"] for p in plugs), 2)
        if (mal := _malformed(bid)):   # never level on a number that may be misprinted: ask, and do not rank it
            leveled = None
            asks.append(f"Confirm the price: {mal}. {bid.vendor}'s leveled price stays unconfirmed until it is "
                        f"confirmed.")
        if asks:
            clar[bid.vendor] = asks
        cites = [c for c in _all_citations(bid) if c.verified]
        out.append(LeveledBid(vendor=bid.vendor, currency=bid.currency, quoted_price=bid.total_price,
                              plugs=plugs, unpriced_gaps=gaps, leveled_price=leveled,
                              lead_time_weeks_min=bid.lead_time_weeks_min,
                              lead_time_weeks_max=bid.lead_time_weeks_max, citations=cites))
    return out, scope_lines, clar


# ---------------------------------------------------------------------------
# Step 4: join S1, compare lead times, recommend (all code)
# ---------------------------------------------------------------------------

def _norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def _report_for(bid_pages: list[Page], reports: list[ComplianceReport]) -> Optional[ComplianceReport]:
    """The S1 report whose model number is printed in this bid (code, not AI)."""
    text = _norm(" ".join(p.raw_text for p in bid_pages))
    hits = [r for r in reports if r.model_number and _norm(r.model_number) in text]
    return max(hits, key=lambda r: len(r.model_number)) if hits else None  # 'AB60C' beats 'AB60'


def _find_line(pages: list[Page], pattern: str) -> Optional[Citation]:
    for p in pages:
        for line in p.raw_text.splitlines():
            if re.search(pattern, line, re.I):
                return Citation(doc_id=p.doc_id, page=p.page, quote=line.strip(), verified=True)
    return None


_CLAIM = r"fully\s+compl|without\s+exception|in\s+full\s+compliance"  # the claim sentence, not a heading

REVIEW_WEEKS = (2.0, 4.0)        # assumption: engineer review + approval of submittals
PREP_WEEKS_DEFAULT = (2.0, 4.0)  # assumption when the bid does not say when submittals are issued


def _weeks_after_po(bid: BidExtraction, pages: list[Page]) -> tuple[Optional[tuple[float, float]], list[Assumption], str]:
    lo, hi = bid.lead_time_weeks_min, bid.lead_time_weeks_max
    if lo is None:
        return None, [], f"{bid.vendor}: no lead time stated."
    hi = hi if hi is not None else lo
    basis = (bid.lead_time_basis or "").lower()
    if "submittal" not in basis:
        return (lo, hi), [], f"{bid.vendor}: {lo:g}-{hi:g} weeks after PO (as quoted)."
    text = " ".join(p.raw_text for p in pages)
    mt = re.search(r"submittals?[^.]{0,60}?within\s+(\d+)\s+weeks?", text, re.I)
    assumptions = [Assumption(name=f"{bid.vendor}: submittal review and approval", value_min=REVIEW_WEEKS[0],
                              value_max=REVIEW_WEEKS[1], unit="weeks",
                              note="Typical engineer review time; not stated in the bid.")]
    if mt:
        prep = (float(mt.group(1)), float(mt.group(1)))
        prep_txt = f"{mt.group(1)} weeks to issue submittals (stated in the bid)"
    else:
        prep = PREP_WEEKS_DEFAULT
        assumptions.append(Assumption(name=f"{bid.vendor}: submittal preparation", value_min=prep[0],
                                      value_max=prep[1], unit="weeks", note="Not stated in the bid."))
        prep_txt = f"{prep[0]:g}-{prep[1]:g} weeks to issue submittals (assumed)"
    rng = (lo + prep[0] + REVIEW_WEEKS[0], hi + prep[1] + REVIEW_WEEKS[1])
    return rng, assumptions, (f"{bid.vendor}: {lo:g}-{hi:g} weeks after approved submittals = about "
                              f"{rng[0]:g}-{rng[1]:g} weeks after PO ({prep_txt}, plus "
                              f"{REVIEW_WEEKS[0]:g}-{REVIEW_WEEKS[1]:g} weeks review, assumed).")


def _money(cur: str, x: Optional[float]) -> str:
    return "n/a" if x is None else f"{cur} {x:,.0f}"


def _recommend(bids: list[LeveledBid], extracted: list[BidExtraction], pages: list[list[Page]],
               reports: list[ComplianceReport], incomplete: Optional[dict] = None):
    """incomplete: vendor -> number of line items printed 'NO BID'. Such a bid ranks after every complete bid: it
    cannot be awarded the whole scope, whatever its plugged total."""
    incomplete = incomplete or {}
    reasons, conflicts, assumptions, notes = [], [], [], []
    for lb, bid, pg in zip(bids, extracted, pages):
        rep = _report_for(pg, reports) if reports else None
        if rep:
            lb.deviations = rep.counts.get("deviates", 0)
            lb.missing = rep.counts.get("missing", 0)
            if bid.claims_full_compliance and lb.deviations:
                claim = _find_line(pg, _CLAIM)
                devs = [f for f in rep.findings if f.verdict == "deviates"][:3]
                conflicts.append(Conflict(
                    kind="bid_claims_compliance_but_deviations_found", vendor=lb.vendor,
                    description=(f"{lb.vendor} states full compliance, but S1 found {lb.deviations} deviation(s) "
                                 f"for {rep.model_number}: " + "; ".join(f.requirement.parameter for f in devs)),
                    citations=([claim] if claim else []) + [f.requirement.citation for f in devs]))
        elif reports:
            notes.append(f"{lb.vendor}: no S1 report matches the model in this bid; compliance not joined.")
        if (s := _sum_check(bid)) and not _malformed(bid):
            notes.append(s)
        rng, asm, txt = _weeks_after_po(bid, pg)
        assumptions += asm
        notes.append(txt)
        lb.citations += [c for c in [_find_line(pg, _CLAIM)] if c and bid.claims_full_compliance]

    priced = [b for b in bids if b.leveled_price is not None]
    unconfirmed = [(lb, m) for lb, bid in zip(bids, extracted) if (m := _malformed(bid))]
    later = [f"{lb.vendor}: leveled price unconfirmed: {m}; ranked after every bid with a confirmed price and not "
             f"eligible for award until the amount is confirmed." for lb, m in unconfirmed]
    if not priced:
        return None, ["No bid has a readable, confirmed total price."] + later, conflicts, assumptions, notes
    cur = priced[0].currency
    for b in priced:
        plug_txt = ", ".join(f"{p['scope']} +{_money(cur, p['amount'])} (from {p['source_vendor']})" for p in b.plugs)
        reasons.append(f"{b.vendor}: quoted {_money(cur, b.quoted_price)}, leveled {_money(cur, b.leveled_price)}"
                       + (f" [{plug_txt}]" if plug_txt else "") +
                       (f"; {len(b.unpriced_gaps)} unpriced gap(s)" if b.unpriced_gaps else "") +
                       (f"; S1: {b.deviations} deviation(s)" if reports else ""))
    reasons += later
    cheapest = min(priced, key=lambda b: b.leveled_price)
    best = min(priced, key=lambda b: (b.vendor in incomplete, b.deviations, len(b.unpriced_gaps), b.leveled_price))
    for b in sorted(priced, key=lambda b: b.leveled_price):
        if b.vendor in incomplete and b is not best and b.leveled_price < best.leveled_price:
            srcs = sorted({p["source_vendor"] for p in b.plugs})
            reasons.append(f"{b.vendor} would be {_money(cur, best.leveled_price - b.leveled_price)} lower but "
                           f"{incomplete[b.vendor]} line item(s) were not bid"
                           + (f" (plugged with {', '.join(srcs)}'s prices)" if srcs else "")
                           + "; price them before award. Bids with lines not bid rank after every complete bid.")
    if best is cheapest:
        rec = f"{best.vendor}: lowest leveled price" + (" and fewest deviations." if reports else ".")
    elif cheapest.vendor in incomplete and best.vendor not in incomplete:
        rec = (f"{best.vendor}: best of the complete bids ("
               + ("fewest deviations, then " if reports else "") + "lowest leveled price).")
    else:
        diff = best.leveled_price - cheapest.leveled_price
        rec = (f"{best.vendor}: fewest deviations ({best.deviations} vs {cheapest.deviations}) "
               f"for {_money(cur, diff)} more than {cheapest.vendor} after leveling.")
        reasons.append(f"{cheapest.vendor} is cheapest after leveling but has {cheapest.deviations} deviation(s): "
                       f"the low price does not buy the specified product.")
    if best.deviations:
        rec += f" Conditional: resolve its {best.deviations} deviation(s) before award."
    bx = next((x for x in extracted if x.vendor == best.vendor), None)
    if bx and (msg := _sum_check(bx)) and "but the total says" in msg:
        items = sum(li.amount for li in bx.line_items if li.amount is not None and not _is_option(li.description))
        rec += (f" Conditional: confirm {best.vendor}'s total (printed {_money(cur, bx.total_price)} vs line items "
                f"{_money(cur, items)}).")
    if conflicts:
        reasons.append(f"{len(conflicts)} conflict(s) sent to human review.")
    return rec, reasons, conflicts, assumptions, notes


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------

def _plug_assumptions(bids: list[LeveledBid]) -> list[Assumption]:
    """A common-scope plug is our assumption, not the spec's: label it (never hidden)."""
    out = []
    for b in bids:
        for pl in b.plugs:
            if "common scope" in pl.get("why", ""):
                out.append(Assumption(
                    name=f"{b.vendor}: {pl['scope']} plugged (not named in the spec)", value_min=pl["amount"],
                    value_max=pl["amount"], unit=b.currency or "USD",
                    note=f"All other bidders include it; highest other quote ({pl['source_vendor']}) used so the "
                         f"bids are compared on the same basis."))
    return out


def level_bids_report(spec_path: str | Path, bid_paths: list, compliance: list[ComplianceReport] | None = None,
                      llm: LLM | None = None) -> S2Report:
    """S2 end to end: read bids, align scope, level prices, join S1, recommend.
    A bid that cannot be read is reported ('could not read <file>: <reason>') and the others still go on."""
    llm = llm or LLM()
    spec_pages = read_pdf(spec_path)
    read, files, unreadable, notes0 = [], [], [], []
    with tempfile.TemporaryDirectory(prefix="speccheck_bids_") as tmp:
        paths, skipped = expand_bids(bid_paths, Path(tmp))
        unreadable += [x for x in skipped if x.startswith("could not read")]
        notes0 += [x for x in skipped if not x.startswith("could not read")]
        for path in paths:
            try:
                bid, pages = _read_bid(path, llm)
            except BidReadError as e:
                unreadable.append(str(e))
                continue
            except Exception as e:   # the AI's answer was unusable, or anything else: this bid only
                unreadable.append(f"could not read {Path(path).name}: {type(e).__name__}: {str(e)[:120]}")
                continue
            notes0 += _code_reads(bid, pages, Path(path).name)
            read.append((bid, pages))
            files.append(str(Path(path).relative_to(tmp)) if Path(tmp) in Path(path).parents else Path(path).name)
    notes0 += [f"{u}. Not leveled or ranked." for u in unreadable]
    if not read:
        return S2Report(bids=[], recommendation=None, recommendation_reasons=["No bid could be read."],
                        notes=notes0, unreadable=unreadable)
    extracted, pages = [r[0] for r in read], [r[1] for r in read]
    plan = _align(spec_pages, extracted, llm)
    not_bid, incomplete = [], {}
    for bid, pg in zip(extracted, pages):
        rows = not_bid_rows(pg)
        not_bid.append(_not_bid_items(bid, rows))
        if rows:
            incomplete[bid.vendor] = (len(rows), f"Incomplete: {len(rows)} line item(s) not bid "
                                      f"({', '.join(r[0] for r in rows[:8])}; p.{rows[0][1].page}: "
                                      f"'{rows[0][1].quote[:80]}'). Leveled with a plug where another bid prices the "
                                      f"line; the rest stays unpriced.")
    bids, scope, clar = _level(plan, extracted, not_bid)
    for vendor, (_, txt) in incomplete.items():
        clar.setdefault(vendor, []).insert(0, txt)
        notes0.append(f"{vendor}: {txt}")
    rec, reasons, conflicts, assumptions, notes = _recommend(bids, extracted, pages, compliance or [],
                                                             {v: n for v, (n, _) in incomplete.items()})
    assumptions += _plug_assumptions(bids)
    risks = []
    for bid, pg in zip(extracted, pages):
        for c in cost_risks(pg):
            risks.append(CostRisk(vendor=bid.vendor, citation=c,
                                  description=f"Cost risk: the price can rise after award: '{c.quote[:120]}' "
                                              f"(p.{c.page}). Ask {bid.vendor} to fix the price or cap the increase."))
            clar.setdefault(bid.vendor, []).append(risks[-1].description)
        for c in freight_charges(pg):
            risks.append(CostRisk(vendor=bid.vendor, citation=c,
                                  description=f"Cost risk: freight is charged on top of the price: '{c.quote[:120]}' "
                                              f"(p.{c.page}). Ask {bid.vendor} for the freight cost or a delivered "
                                              f"(FOB destination) price."))
            clar.setdefault(bid.vendor, []).append(risks[-1].description)
    unconfirmed = {lb.vendor: f"unconfirmed: {m}" for lb, bid in zip(bids, extracted) if (m := _malformed(bid))}
    s1_models = {}
    for lb, pg in zip(bids, pages):
        rep_ = _report_for(pg, compliance) if compliance else None
        if rep_ is not None and rep_.model_number:
            s1_models[lb.vendor] = rep_.model_number
    lead_times = []
    for bid, pg in zip(extracted, pages):
        rng, _, how = _weeks_after_po(bid, pg)
        quoted = "" if bid.lead_time_weeks_min is None else \
            f"{bid.lead_time_weeks_min:g}-{(bid.lead_time_weeks_max or bid.lead_time_weeks_min):g} weeks {bid.lead_time_basis or ''}".strip()
        lead_times.append(LeadTime(vendor=bid.vendor, weeks_after_po_min=rng[0] if rng else None,
                                   weeks_after_po_max=rng[1] if rng else None, quoted=quoted, how=how,
                                   citation=bid.lead_time_citation if bid.lead_time_citation and
                                   bid.lead_time_citation.verified else None))
    return S2Report(bids=bids, lead_times=lead_times, scope=scope, recommendation=rec,
                    recommendation_reasons=reasons, conflicts=conflicts, assumptions=assumptions,
                    notes=notes0 + notes, clarifications=clar, unreadable=unreadable, cost_risks=risks,
                    unconfirmed_prices=unconfirmed, bid_files=files, s1_models=s1_models,
                    incomplete={v: n for v, (n, _) in incomplete.items()})


def level_bids(spec_path: str | Path, bid_paths: list, compliance: list[ComplianceReport] | None = None,
               llm: LLM | None = None) -> list[LeveledBid]:
    """Signature agreed with Person B: the leveled bids only."""
    return level_bids_report(spec_path, bid_paths, compliance, llm).bids
