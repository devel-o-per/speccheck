"""
Coordinator - review_package: S1 -> S2 -> S3 in order, then the Ripple Check.

  S1  checks each vendor's submitted product against the spec (ComplianceReport per product).
  S2  levels the bids on a common scope and joins S1's deviations (LeveledBid + conflicts).
  S3  turns lead times + S1 deviations into delivery ranges against the need-by date (RiskItem).
  Coordinator (code only):
    - collects conflicts (a bid claims full compliance but S1 found deviations; the spec contradicts itself),
    - ranks vendors: complete bids first (no line printed 'NO BID'), then fewest deviations, then delivery risk,
      then unpriced gaps, then leveled price,
    - writes the Ripple Check: price -> deviations (cited) -> resubmittal delay (assumption) -> delivery vs need-by,
    - counts the human review queue.

Public function:
  review_package(spec_path, submittals, bid_paths, schedule_path, submittal_log_path=None,
                 equipment_tag=None, package_name=None, llm=None) -> PackageReport
  submittals: list of (submittal_path, model) pairs, e.g. [("data/submittals/x.pdf", "MODEL-1"), ...]

Person A owns this file.
"""
from __future__ import annotations

import re
import time
from datetime import date
from pathlib import Path
from typing import Optional

from speccheck.llm import LLM
from speccheck.s1_compliance import check_submittal
from speccheck.s2_bids import S2Report, level_bids_report
from speccheck.s3_delivery import assess_delivery_risk
from speccheck.schemas import ComplianceReport, Conflict, PackageReport, RiskItem, RunMeta

_RISK_ORDER = {"low": 0, "medium": 1, "high": 2, "unknown": 3}


def _money(cur: str, x: Optional[float]) -> str:
    return "n/a" if x is None else f"{cur} {x:,.0f}"


def _fmt(d: Optional[date]) -> str:
    return "?" if d is None else d.strftime("%b %d, %Y").replace(" 0", " ")


def _reports_by_vendor(s2: S2Report, bid_paths: list, reports: list[ComplianceReport]) -> dict:
    """The S1 report for each vendor: the one S2 joined to that bid (its model number is printed in the bid; code).
    S2 may drop a bid it cannot read, so the bids are matched by vendor, not by position."""
    by_model = {r.model_number: r for r in reports or [] if r.model_number}
    return {lb.vendor: by_model.get(s2.s1_models.get(lb.vendor)) if reports else None for lb in s2.bids}


def _spec_conflicts(reports: list[ComplianceReport]) -> list[Conflict]:
    out, seen = [], set()
    for r in reports:
        for f in r.findings:
            if any("spec contradicts itself" in x for x in f.gate.reasons):
                key = (f.requirement.parameter.lower(), f.requirement.citation.page)
                if key not in seen:
                    seen.add(key)
                    out.append(Conflict(kind="spec_contradicts_itself", description=f.explanation,
                                        citations=[f.requirement.citation]))
    return out


def _slack_words(lo: int, hi: int) -> str:
    """Slack range in plain words: positive = early, negative = late."""
    if lo >= 0:
        return f"{lo} to {hi} days of slack"
    if hi < 0:
        return f"{-hi} to {-lo} days late"
    if hi == 0:
        return f"up to {-lo} days late"
    return f"between {-lo} days late and {hi} days early"


def _ripple(vendor: str, s2: S2Report, risk: Optional[RiskItem], rep: Optional[ComplianceReport]) -> str:
    """One sentence per link of the chain, every number from code, every fact cited by page."""
    lb = next(b for b in s2.bids if b.vendor == vendor)
    parts = [f"{vendor}: leveled price {_money(lb.currency, lb.leveled_price)}"]
    if rep and lb.deviations:
        devs = [f for f in rep.findings if f.verdict == "deviates"]
        shown = devs if len(devs) <= 4 else devs[:3]   # up to 4 named; more: 3 named and the rest counted
        named = "; ".join(f"{f.requirement.parameter}, spec p.{f.requirement.citation.page}" for f in shown)
        if len(devs) > len(shown):
            named += f"; and {len(devs) - len(shown)} more"
        parts.append(f"{lb.deviations} deviation(s) on {rep.model_number} ({named})")
    elif not lb.deviations:
        parts.append("no deviations found by S1")
    if risk and risk.assumptions:
        a = risk.assumptions[0]
        parts.append(f"resubmittal adds {a.value_min:g}-{a.value_max:g} weeks (assumption)")
    if risk and risk.expected_delivery_earliest:
        slack = _slack_words(risk.slack_days_min, risk.slack_days_max)
        parts.append(f"delivery {_fmt(risk.expected_delivery_earliest)} - {_fmt(risk.expected_delivery_latest)} "
                     f"vs need-by {_fmt(risk.need_by)}: {slack} ({risk.risk_level} risk)")
    return " -> ".join(parts) + "."


def review_package(spec_path: str | Path, submittals: list, bid_paths: list, schedule_path: str | Path,
                   submittal_log_path: str | Path | None = None, equipment_tag: Optional[str] = None,
                   package_name: Optional[str] = None, llm: LLM | None = None,
                   compliance: list[ComplianceReport] | None = None, today: Optional[date] = None) -> PackageReport:
    """The full chain. Pass `compliance` to reuse S1 reports already made (no S1 calls then).
    It never stops on a missing piece: no schedule, an unreadable bid or no confirmed price is said in the reasons.
    `today` goes to S3 (default: the real date)."""
    t0 = time.time()
    llm = llm or LLM()
    reports = list(compliance or [])
    if not reports:
        for item in submittals:
            path, model = (item if isinstance(item, (tuple, list)) else (item, None))
            reports.append(check_submittal(spec_path, path, model, llm))

    s2 = level_bids_report(spec_path, bid_paths, reports, llm)
    missing = []   # what the package could not assess, in plain words (goes to the reasons)
    if not schedule_path or not Path(schedule_path).exists():
        risks = []
        missing.append("Delivery risk not assessed: no schedule file"
                       + (f" ({Path(schedule_path).name} not found)." if schedule_path else " was given."))
    else:
        try:
            risks = assess_delivery_risk(s2, schedule_path, equipment_tag, submittal_log_path, today=today)
        except (ValueError, OSError, UnicodeDecodeError) as e:
            risks = []
            missing.append(f"Delivery risk not assessed: {e}.")
    missing += [f"{u}: not leveled or ranked." for u in s2.unreadable]
    missing += [f"{v}: leveled price {why}; ranked after every bid with a confirmed price and never recommended "
                f"until it is confirmed." for v, why in s2.unconfirmed_prices.items()]
    risk_of = {r.vendor: r for r in risks}

    conflicts = list(s2.conflicts) + _spec_conflicts(reports)
    rep_of = _reports_by_vendor(s2, bid_paths, reports)

    priced = [b for b in s2.bids if b.leveled_price is not None]
    rec, reasons = None, []
    if priced:
        def key(b):
            r = risk_of.get(b.vendor)
            return (b.vendor in s2.incomplete, b.deviations, _RISK_ORDER[r.risk_level] if r else 3,
                    len(b.unpriced_gaps), b.leveled_price)   # a bid with lines not bid ranks after complete bids
        ranked = sorted(priced, key=key)
        best, cheapest = ranked[0], min(priced, key=lambda b: b.leveled_price)
        rb = risk_of.get(best.vendor)
        rec = (f"Award to {best.vendor} (leveled {_money(best.currency, best.leveled_price)}, "
               f"{best.deviations} deviation(s), {rb.risk_level if rb else 'unknown'} delivery risk)")
        if best.deviations:
            rec += f", conditional on resolving its {best.deviations} deviation(s) before the PO"
        rec += "."
        mt = re.search(rf"Conditional: confirm {re.escape(best.vendor)}'s total[^.]*\.", s2.recommendation or "")
        if mt:
            rec += " " + mt.group(0)   # S2 found the printed total and the line items disagree
        reasons.append("Ripple Check: " + _ripple(cheapest.vendor, s2, risk_of.get(cheapest.vendor),
                                                 rep_of.get(cheapest.vendor)))
        if best is not cheapest:
            reasons.append("Ripple Check: " + _ripple(best.vendor, s2, rb, rep_of.get(best.vendor)))
            reasons.append(f"{cheapest.vendor} is {_money(cheapest.currency, best.leveled_price - cheapest.leveled_price)} "
                           f"cheaper after leveling, but its deviations ripple into the award and the delivery date.")
        # every other vendor whose product has S1 deviations gets its own line too (cheapest first)
        for b in sorted(priced, key=lambda b: b.leveled_price):
            if b is not cheapest and b is not best and b.deviations:
                reasons.append("Ripple Check: " + _ripple(b.vendor, s2, risk_of.get(b.vendor), rep_of.get(b.vendor)))
        for vendor, asks in (s2.clarifications or {}).items():
            reasons.append(f"{vendor}: ask before award: " + "; ".join(a.rstrip(". ") for a in asks[:3]) + ".")
        off_list = {v: [f for f in (rep.findings if rep else []) if f.verdict == "deviates"
                        and "not on the acceptable list" in f.explanation] for v, rep in rep_of.items()}
        for r in risks:
            for a in r.actions[:1]:
                off = off_list.get(r.vendor) or []
                if off and a.startswith("Resolve the "):
                    # an off-list model cannot be fixed by an RFI: say so, and send only the other deviations to RFI
                    rest = (rep_of[r.vendor].counts.get("deviates", 0) - len(off)) if rep_of.get(r.vendor) else 0
                    tail = a.split(": ", 1)[1] if ": " in a else ""
                    a = (f"{rep_of[r.vendor].model_number} is not on the spec's acceptable list "
                         f"(spec p.{off[0].requirement.citation.page}): an RFI cannot fix this; it needs an approved "
                         f"substitution or an acceptable model"
                         + (f", and the other {rest} deviation(s) need an RFI or clarification before the PO" if rest > 0
                            else " before the PO")
                         + (f". Even then, {tail}" if tail else "."))
                reasons.append(f"{r.vendor}: {a}")
    else:
        reasons.append("No recommendation: no bid has a confirmed price"
                       + (" (no bid could be read)." if not s2.bids else "."))
    reasons += missing
    review = (sum(r.counts.get("needs_review", 0) for r in reports) + len(conflicts)
              + sum(len(b.unpriced_gaps) for b in s2.bids)
              + sum(1 for r in risks if r.risk_level in ("high", "unknown"))
              + len(s2.unreadable) + len(s2.unconfirmed_prices))
    meta = getattr(llm, "meta", None)
    meta = meta.model_copy() if meta else RunMeta(model="none")
    meta.seconds = round(time.time() - t0, 1)
    return PackageReport(package_name=package_name or Path(spec_path).stem, compliance=reports, bids=s2.bids,
                         risks=risks, conflicts=conflicts, recommendation=rec, recommendation_reasons=reasons,
                         review_queue_count=review, meta=meta)