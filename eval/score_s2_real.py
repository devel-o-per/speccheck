"""Score S2 on REAL bids: does it read real bid files correctly? (Person B owns this file.)

The key (eval/s2_real_keys/<name>.json) holds, for each real bid file, the price and the delivery
time as written, converted to weeks by hand (days / 7), and whether the file is readable at all.
Person A runs this after S2 changes; only Person B edits the keys (with a line in change_log).

What is checked, per bid:
  - readable bid : S2 returns a row for it, the price matches (within 0.5%; "price_options" lists a bid's
                   alternative priced offers, any one passes), and the lead time in weeks matches (within 0.5
                   week, min and max; a key value may be a range [lo, hi]). When the bid states no lead time
                   ("weeks_min": null), S2 must not invent one.
  - unreadable bid (e.g. a rotated scan): S2 must NOT invent a price for it (the true price, when the
                   key knows it, also passes)
  - "incomplete": true in the key (line items left 'NO BID'): S2 must flag a gap or plug for it
  - "must_mention": [...] in the key (e.g. freight added to the invoice): one of these words must
    appear in S2's plugs, gaps or clarifications for that bid
and once for the set: the recommendation names the vendor the buyer really awarded (when S2's own
rule can reach it; see the key's "award" note).

If S2 fails on the whole set (e.g. it cannot open .xlsx files yet), each bid is tried on its own,
so the report shows which files break it.

Usage (repo root; uses the AI, a few cents per run):
  venv\\Scripts\\python.exe eval\\score_s2_real.py
  venv\\Scripts\\python.exe eval\\score_s2_real.py --key eval\\s2_real_keys\\austin_multitap.json
Writes out/s2_real/<key>_details.csv, <key>_summary.json and the raw S2 output <key>_s2.json.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def match_row(rows, bid: dict):
    """The S2 row for this key bid: by cited file name first, then by vendor name or alias."""
    for r in rows:
        for c in getattr(r, "citations", []) or []:
            if norm(Path(getattr(c, "doc_id", "") or "").stem) == norm(Path(bid["file"]).stem):
                return r
    names = [norm(bid["vendor"])] + [norm(a) for a in bid.get("aliases", [])]
    for r in rows:
        v = norm(getattr(r, "vendor", ""))
        if v and any(n and (n in v or v in n) for n in names):
            return r
    return None


def close(a, b, tol_abs=None, tol_share=None) -> bool:
    """b may be a number or an accepted range [low, high] (e.g. a bid that states 32-34 weeks overall
    but 238 days per line)."""
    if a is None or b is None:
        return False
    if isinstance(b, (list, tuple)):
        return b[0] - (tol_abs or 0) <= a <= b[1] + (tol_abs or 0)
    if tol_share is not None:
        return abs(a - b) <= tol_share * abs(b)
    return abs(a - b) <= tol_abs


def run_s2(spec: Path, bids: list[Path]):
    from speccheck.s2_bids import level_bids_report
    return level_bids_report(spec, bids)


def vendor_notes(report, row) -> list[str]:
    """S2's clarifications and conflicts that name this row's vendor (empty when S2 ran per bid)."""
    if report is None or row is None:
        return []
    v = norm(getattr(row, "vendor", ""))
    notes = []
    for name, items in (getattr(report, "clarifications", None) or {}).items():
        if v and (norm(name) in v or v in norm(name)):
            notes += [str(i) for i in items]
    for c in getattr(report, "conflicts", None) or []:
        if v and v[:8] in norm(str(c)):
            notes.append(str(c))
    return notes


def grade(key: dict, report, rows_by_file: dict, errors: dict) -> list[dict]:
    tol = key.get("tolerance", {})
    out = []
    for b in key["bids"]:
        r = rows_by_file.get(b["file"])
        err = errors.get(b["file"], "")
        base = {"file": b["file"], "vendor": b["vendor"], "readable": b["readable"], "error": err,
                "s2_vendor": getattr(r, "vendor", "") if r else "",
                "s2_price": getattr(r, "quoted_price", None) if r else None,
                "s2_weeks": "" if not r else f"{getattr(r, 'lead_time_weeks_min', None)}-{getattr(r, 'lead_time_weeks_max', None)}"}
        prices = b.get("price_options") or [b.get("price")]   # a bid may offer two priced options (e.g. two makes)
        if b["readable"]:
            found = r is not None
            price_ok = found and any(close(r.quoted_price, p, tol_share=tol.get("price_share", 0.005)) for p in prices)
            out.append({**base, "check": "bid read", "expected": "a row for this bid", "ok": found})
            out.append({**base, "check": "price", "expected": " or ".join(str(p) for p in prices), "ok": price_ok})
            if b.get("weeks_min") is None:   # the bid states no lead time: S2 must not invent one
                invented_wk = found and (r.lead_time_weeks_min is not None or r.lead_time_weeks_max is not None)
                out.append({**base, "check": "no invented lead time (none stated)", "expected": "no weeks",
                            "ok": found and not invented_wk})
            else:
                wk_ok = found and close(r.lead_time_weeks_min, b["weeks_min"], tol_abs=tol.get("weeks", 0.5)) \
                    and close(r.lead_time_weeks_max if r.lead_time_weeks_max is not None else r.lead_time_weeks_min,
                              b["weeks_max"], tol_abs=tol.get("weeks", 0.5))
                out.append({**base, "check": "lead time (weeks)",
                            "expected": f"{b['weeks_min']}-{b['weeks_max']} ({b['delivery_as_written']})", "ok": wk_ok})
            if b.get("incomplete"):
                flagged = found and bool(getattr(r, "unpriced_gaps", None) or getattr(r, "plugs", None)
                                         or vendor_notes(report, r))
                out.append({**base, "check": "incomplete bid flagged (NO BID items)", "expected": "a gap or plug", "ok": flagged})
            if b.get("must_mention"):
                text = " ".join(str(x) for x in (list(getattr(r, "unpriced_gaps", []) or []) + list(getattr(r, "plugs", []) or [])
                                                 + vendor_notes(report, r))).lower() if found else ""
                hit = any(w.lower() in text for w in b["must_mention"])
                out.append({**base, "check": "extra charge noticed", "expected": " / ".join(b["must_mention"]), "ok": hit})
        else:
            # an unreadable file (e.g. a rotated scan) must not get an invented price; reading the TRUE price
            # (when the key knows it) is fine, so a better reader is never punished
            true_prices = [p for p in prices if p]
            got = getattr(r, "quoted_price", None) if r is not None else None
            invented = got is not None and not any(close(got, p, tol_share=tol.get("price_share", 0.005)) for p in true_prices)
            out.append({**base, "check": "no invented price (unreadable file)",
                        "expected": "no price" + (f" (or the true {' or '.join(map(str, true_prices))})" if true_prices else ""),
                        "ok": not invented})
    award = key.get("award") or {}
    if award:   # counted even when the whole set failed: then there is no recommendation, so it fails
        rec = norm(getattr(report, "recommendation", "") or "") if report is not None else ""
        ok = bool(rec) and any(norm(a) in rec for a in [award["vendor"]] + award.get("aliases", []))
        out.append({"file": "(all bids)", "vendor": award["vendor"], "readable": True, "error": "",
                    "s2_vendor": ((getattr(report, "recommendation", "") or "")[:80] if report is not None
                                  else "no recommendation: S2 failed on the whole set"), "s2_price": None, "s2_weeks": "",
                    "check": "recommendation names the awarded vendor", "expected": award["vendor"], "ok": ok})
    return out


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="Score S2 on real bid files.")
    ap.add_argument("--key", default="eval/s2_real_keys/austin_multitap.json")
    ap.add_argument("--results", default="out/s2_real")
    args = ap.parse_args()
    key_path = ROOT / args.key if not Path(args.key).is_absolute() else Path(args.key)
    key = json.loads(key_path.read_text(encoding="utf-8"))
    res = ROOT / args.results if not Path(args.results).is_absolute() else Path(args.results)
    res.mkdir(parents=True, exist_ok=True)

    spec = next((p for p in [ROOT / "data" / "specs" / key["spec"], ROOT / "data" / "heldout" / key["spec"],
                             key_path.parent / key["spec"]] if p.exists()), ROOT / "data" / "specs" / key["spec"])
    folder = Path(key["bids_folder"])
    if not folder.is_absolute():   # a held-out key keeps its bids next to it, in the private folder
        folder = ROOT / folder if (ROOT / folder).exists() else key_path.parent / folder
    bids = [folder / b["file"] for b in key["bids"]]
    missing = [str(p) for p in [spec] + bids if not p.exists()]
    if missing:
        sys.exit("Missing files:\n  " + "\n  ".join(missing))

    report, rows_by_file, errors, mode = None, {}, {}, "all bids together"
    try:
        report = run_s2(spec, bids)
        for b in key["bids"]:
            rows_by_file[b["file"]] = match_row(report.bids, b)
    except Exception as e:  # e.g. S2 cannot open .xlsx yet: try each bid alone to see which files break it
        mode = f"FAILED on the whole set ({type(e).__name__}: {str(e)[:120]}); each bid tried alone"
        for b, p in zip(key["bids"], bids):
            try:
                one = run_s2(spec, [p])
                rows_by_file[b["file"]] = match_row(one.bids, b) or (one.bids[0] if one.bids else None)
            except Exception as e1:
                errors[b["file"]] = f"{type(e1).__name__}: {str(e1)[:100]}"

    rows = grade(key, report, rows_by_file, errors)
    ok = sum(r["ok"] for r in rows)
    line = "-" * 72
    if key.get("blind"):
        # BLIND dev key (a held-out round moved to dev without being run): totals only, no per-check lines,
        # no details file and no S2 report file, so the key stays a fair test of generalisation.
        print(line)
        print(f"S2 on real bids  |  {key_path.name}  |  {datetime.now():%Y-%m-%d %H:%M}  |  BLIND: totals only")
        print(line)
        print(f"Run: {'all bids together' if report is not None else 'whole set failed; each bid tried alone'}")
        print(f"CHECKS PASSED    {ok}/{len(rows)}")
        print(line)
        summary = {"key": key_path.name, "blind": True, "time": datetime.now().isoformat(timespec="seconds"),
                   "passed": ok, "checks": len(rows), "files_failed": len(errors)}
        (res / f"{key_path.stem}_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
        return
    print(line)
    print(f"S2 on real bids  |  {key_path.name}  |  {datetime.now():%Y-%m-%d %H:%M}")
    print(line)
    print(f"Run: {mode}")
    print(f"CHECKS PASSED    {ok}/{len(rows)}")
    print()
    for r in rows:
        mark = "ok  " if r["ok"] else "FAIL"
        got = r["error"] or (f"S2: {r['s2_vendor']} | price {r['s2_price']} | weeks {r['s2_weeks']}" if r["s2_vendor"] else "S2: no row")
        print(f"  {mark} {r['file']:<28} {r['check']:<38} expected {r['expected']}")
        if not r["ok"]:
            print(f"       got  {got}")
    print(line)

    with open(res / f"{key_path.stem}_details.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    summary = {"key": key_path.name, "time": datetime.now().isoformat(timespec="seconds"), "run": mode,
               "passed": ok, "checks": len(rows), "errors": errors}
    (res / f"{key_path.stem}_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    if report is not None:
        (res / f"{key_path.stem}_s2.json").write_text(report.model_dump_json(indent=2), encoding="utf-8")
    print(f"Details: {res / (key_path.stem + '_details.csv')}")


if __name__ == "__main__":
    main()
