"""
S3 - Delivery Risk: will the equipment be on site in time?

No AI here: everything is code and dates.
  1. Read the schedule CSV (P6-style): the purchase order / award date and the need-by date
     (required_on_site) of the equipment.
  2. Take each bid's lead time counted from the PO (from S2, code-normalized, with its quote).
  3. Ripple Check: deviations found by S1 mean the submittal comes back for a resubmittal. Each cycle adds
     a LABELED ASSUMPTION range (vendor revises 1-2 weeks + engineer re-reviews 2-4 weeks = 3-6 weeks).
     1-2 deviations -> 1 cycle, 3 or more -> 2 cycles.
  4. Expected delivery = PO + lead time (+ delay) as a RANGE; slack = need-by - delivery, worst and best case.
  5. Risk level, drivers and actions in plain words; every date cites the CSV row or the bid line.

Public function:
  assess_delivery_risk(s2, schedule_path, equipment_tag=None, submittal_log_path=None,
                       resubmittal_weeks=(3, 6)) -> list[RiskItem]

Person A owns this file.
"""
from __future__ import annotations

import csv
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from speccheck.s2_bids import S2Report
from speccheck.schemas import Assumption, Citation, RiskItem

RESUBMITTAL_WEEKS = (3.0, 6.0)  # assumption: vendor revises 1-2 weeks + engineer re-reviews 2-4 weeks
_DATE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_PO = re.compile(r"\b(po|p\.o\.|purchase order|award)\b", re.I)


# ---------------------------------------------------------------------------
# Reading the schedule and submittal log (CSV files written by Person B)
# ---------------------------------------------------------------------------

def _rows(path: str | Path) -> list[tuple[int, dict, str]]:
    """(line number, row as dict, the raw line) for every data row."""
    text = Path(path).read_text(encoding="utf-8-sig")
    lines = text.splitlines()
    out = []
    for i, row in enumerate(csv.DictReader(lines), start=2):
        out.append((i, {(k or "").strip().lower(): (v or "").strip() for k, v in row.items()}, lines[i - 1]))
    return out


def _row_date(row: dict, prefer: str = "required_on_site") -> Optional[date]:
    for text in [row.get(prefer, "")] + list(row.values()):
        mt = _DATE.search(text or "")
        if mt:
            return date(int(mt.group(1)), int(mt.group(2)), int(mt.group(3)))
    return None


def _cite(path: str | Path, line_no: int, raw: str) -> Citation:
    # CSV files have no pages: 'page' holds the line number in the file.
    return Citation(doc_id=Path(path).name, page=line_no, quote=raw.strip()[:200], verified=True)


def read_schedule(path: str | Path, equipment_tag: Optional[str] = None):
    """Returns (po_date, po_citation, need_by, need_by_citation, tag). Raises ValueError if not found."""
    rows = _rows(path)
    po = need = None
    for line_no, row, raw in rows:
        name = f"{row.get('activity_name', '')} {row.get('activity_id', '')}"
        if po is None and _PO.search(name) and _row_date(row):
            po = (_row_date(row), _cite(path, line_no, raw))
    for line_no, row, raw in rows:
        tag = row.get("equipment_tag", "")
        if not tag or not _row_date(row, "required_on_site"):
            continue
        if equipment_tag and tag.lower() != equipment_tag.lower():
            continue
        if _PO.search(row.get("activity_name", "")):
            continue
        need = (_row_date(row, "required_on_site"), _cite(path, line_no, raw), tag)
        break
    if po is None:
        raise ValueError(f"{Path(path).name}: no purchase order / award row with a date")
    if need is None:
        raise ValueError(f"{Path(path).name}: no equipment row with required_on_site"
                         + (f" for tag {equipment_tag}" if equipment_tag else ""))
    return po[0], po[1], need[0], need[1], need[2]


def read_submittal_status(path: str | Path | None) -> Optional[tuple[str, Citation]]:
    if not path or not Path(path).exists():
        return None
    for line_no, row, raw in _rows(path):
        status = row.get("status", "")
        if status:
            return status, _cite(path, line_no, raw)
    return None


# ---------------------------------------------------------------------------
# The risk calculation (code only)
# ---------------------------------------------------------------------------

def _cycles(deviations: int) -> int:
    return 0 if deviations <= 0 else (1 if deviations <= 2 else 2)


def _level(slack_min: int, slack_max: int) -> str:
    if slack_max < 0 or slack_min < -14:
        return "high"
    if slack_min < 14:
        return "medium"
    return "low"


def _fmt(d: date) -> str:
    return d.strftime("%b %d, %Y").replace(" 0", " ")


def assess_delivery_risk(s2: S2Report, schedule_path: str | Path, equipment_tag: Optional[str] = None,
                         submittal_log_path: str | Path | None = None,
                         resubmittal_weeks: tuple[float, float] = RESUBMITTAL_WEEKS,
                         today: Optional[date] = None) -> list[RiskItem]:
    """`today` (default: the real date) decides whether the need-by date or the latest order date is already past;
    tests and demo samples pass a fixed date so their output never changes with the calendar."""
    today = today or date.today()
    po_date, po_cite, need_by, need_cite, tag = read_schedule(schedule_path, equipment_tag)
    sub = read_submittal_status(submittal_log_path)
    devs = {b.vendor: b.deviations for b in s2.bids}
    past = (f"The need-by date ({_fmt(need_by)}) is already past (today {_fmt(today)}): every delivery is late; "
            f"agree a new need-by date with the owner.") if need_by < today else None
    risks = []
    for lt in s2.lead_times:
        cites = [po_cite, need_cite] + ([lt.citation] if lt.citation else [])
        if lt.weeks_after_po_min is None and lt.weeks_after_po_max is None:
            risks.append(RiskItem(vendor=lt.vendor, need_by=need_by, order_date=po_date,
                                  risk_level="high" if past else "unknown",
                                  drivers=([past] if past else []) + ["The bid states no lead time."],
                                  actions=[f"Ask {lt.vendor} for a firm lead time."], citations=cites))
            continue
        lo = lt.weeks_after_po_min if lt.weeks_after_po_min is not None else lt.weeks_after_po_max
        hi = lt.weeks_after_po_max if lt.weeks_after_po_max is not None else lo
        d = devs.get(lt.vendor, 0)
        n = _cycles(d)
        add_lo, add_hi = n * resubmittal_weeks[0], n * resubmittal_weeks[1]
        early = po_date + timedelta(weeks=lo + add_lo)
        late = po_date + timedelta(weeks=hi + add_hi)
        slack_min, slack_max = (need_by - late).days, (need_by - early).days
        level = "high" if past else _level(slack_min, slack_max)

        drivers = ([past] if past else []) + [f"Lead time {lt.quoted} ({lt.how})" if lt.quoted else lt.how]
        assumptions = []
        if n:
            drivers.append(f"{d} deviation(s) found by S1 -> {n} resubmittal cycle(s), adding "
                           f"{add_lo:g}-{add_hi:g} weeks (assumption).")
            assumptions.append(Assumption(name=f"{lt.vendor}: resubmittal delay", value_min=add_lo, value_max=add_hi,
                                          unit="weeks", note=f"{n} cycle(s) x {resubmittal_weeks[0]:g}-"
                                          f"{resubmittal_weeks[1]:g} weeks (vendor revises 1-2 weeks + engineer "
                                          f"re-reviews 2-4 weeks); 1-2 deviations = 1 cycle, 3+ = 2 cycles."))
        if slack_min < 0:
            drivers.append(f"Worst case arrives {-slack_min} days after the need-by date ({_fmt(need_by)}).")
        if sub:
            drivers.append(f"Submittal log status: {sub[0]}.")
            cites.append(sub[1])

        actions = []
        if n:
            base_late = po_date + timedelta(weeks=hi)
            base_slack = (need_by - base_late).days
            actions.append(f"Resolve the {d} deviation(s) with {lt.vendor} before the PO (RFI or clarification): "
                           f"without the resubmittal delay the worst case is {_fmt(base_late)}, "
                           + (f"{base_slack} days before the need-by date." if base_slack >= 0
                              else f"still {-base_slack} days late."))
        latest_po = need_by - timedelta(weeks=hi + add_hi)
        if slack_min < 0:
            if latest_po < today:
                actions.append(f"The order would have had to be placed by {_fmt(latest_po)} to be on time in the "
                               f"worst case: ask {lt.vendor} for an expedited delivery or move the need-by date.")
            else:
                actions.append(f"To be on time in the worst case, place the order by {_fmt(latest_po)} "
                               f"(planned {_fmt(po_date)}), or ask {lt.vendor} for an expedited delivery.")
        elif level == "medium":
            actions.append(f"Little float: release the order on {_fmt(po_date)} as planned and track the submittal.")
        risks.append(RiskItem(vendor=lt.vendor, need_by=need_by, order_date=po_date,
                              expected_delivery_earliest=early, expected_delivery_latest=late,
                              slack_days_min=slack_min, slack_days_max=slack_max, risk_level=level,
                              drivers=drivers, actions=actions, assumptions=assumptions, citations=cites))
    return risks