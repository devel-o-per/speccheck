"""Score S2 (bid leveling) and S3 (delivery risk) against a frozen answer key.

Person B owns this file. Person A runs it after each S2/S3 change; nobody edits the answer keys
except Person B (with a written reason in the key's change_log).

Two tests:
  Test A (default): S2/S3 get the S1 results written in the key (s1_inputs_for_test_a), so S1
                    mistakes cannot hide S2/S3 mistakes. Checks S2 and S3 exactly.
  Test B (--test b): the full chain with the REAL S1 reports. S3 expectations are worked out from
                    the real deviation counts with Person A's written rule (key: s3_rule_used).

Usage (from the repo folder):
  venv\\Scripts\\python.exe eval\\score_s2s3.py
  venv\\Scripts\\python.exe eval\\score_s2s3.py --test b
  venv\\Scripts\\python.exe eval\\score_s2s3.py --key eval\\s2s3_keys\\vregen_4bids.json --results out\\s2s3

Uses the AI for S2 (reading the bids), so the first run costs a few cents; with LLM_CACHE=1 a
repeat run on the same bids is free. Writes s2s3_details_<key>_<test>.csv and
s2s3_summary_<key>_<test>.json (plus the raw S2/S3/package output) to the results folder.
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

DOC_FOLDERS = ["data/specs", "data/submittals", "data/bids", "data/schedules"]
CLAIM_KIND = "bid_claims_compliance_but_deviations_found"


# ---------------------------------------------------------------------------- helpers

def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (t or "").lower())


def find_doc(name: str) -> Path:
    for folder in DOC_FOLDERS:
        p = ROOT / folder / name
        if p.exists():
            return p
    sys.exit(f"Document not found in {', '.join(DOC_FOLDERS)}: {name}")


def same_vendor(a: str, b: str) -> bool:
    """'Vendor C (synthetic)' matches 'Vendor C (synthetic)', 'Vendor C' or 'VENDOR C (SYNTHETIC)'."""
    na, nb = norm(a).replace("synthetic", ""), norm(b).replace("synthetic", "")
    return bool(na) and bool(nb) and (na == nb or na.startswith(nb) or nb.startswith(na))


def pick(items, vendor: str):
    for it in items:
        if same_vendor(getattr(it, "vendor", "") or "", vendor):
            return it
    return None


def cycles(deviations: int) -> int:
    """Person A's written rule (PROGRESS_6_A): 1-2 deviations = 1 cycle, 3 or more = 2."""
    return 0 if deviations <= 0 else (1 if deviations <= 2 else 2)


def risk_level(slack_min: int, slack_max: int) -> str:
    """Person A's rule as written in s3_delivery._level: high if even the best case is late or the
    worst case is more than 14 days late; medium if the worst case has under 14 days of slack."""
    if slack_max < 0 or slack_min < -14:
        return "high"
    if slack_min < 14:
        return "medium"
    return "low"


# ---------------------------------------------------------------------------- S1 inputs

def fake_s1_reports(key: dict) -> list:
    """Test A: ComplianceReports with exactly the deviation counts written in the key."""
    from speccheck.schemas import Citation, ComplianceReport, Finding, GateResult, Requirement
    spec = key["spec"]
    reports = []
    for sheet, info in key["s1_inputs_for_test_a"].items():
        if sheet == "note":
            continue
        n = int(info["deviations"])
        cite = Citation(doc_id=spec, page=3, quote="Subject to compliance with the Contract Documents", verified=True)
        findings = [Finding(requirement=Requirement(req_id=f"T{i + 1}", parameter=f"test deviation {i + 1}: {info['detail']}",
                                                    operator="present", citation=cite),
                            verdict="deviates", explanation=f"Test A input from the answer key: {info['detail']}",
                            gate=GateResult(citations_verified=True, confidence=0.95, passed=True))
                    for i in range(n)]
        reports.append(ComplianceReport(spec_doc=spec, submittal_doc=sheet, model_number=info["model"],
                                        findings=findings, counts={"deviates": n}))
    return reports


def real_s1_reports(key: dict, s1_folder: Path) -> list:
    """Test B: saved real S1 reports (out/<spec>__<sheet>.compliance.json); runs S1 if one is missing."""
    from speccheck.schemas import ComplianceReport
    spec = find_doc(key["spec"])
    reports = []
    for sheet, info in key["s1_inputs_for_test_a"].items():
        if sheet == "note":
            continue
        f = s1_folder / f"{spec.stem}__{Path(sheet).stem}.compliance.json"
        if f.exists():
            reports.append(ComplianceReport.model_validate_json(f.read_text(encoding="utf-8")))
            print(f"  S1 report reused: {f.name}")
            continue
        from speccheck.s1_compliance import check_submittal
        print(f"  Running S1: {spec.name} vs {sheet} ({info['model']}) ...")
        rep = check_submittal(spec, find_doc(sheet), info["model"])
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(rep.model_dump_json(indent=2), encoding="utf-8")
        reports.append(rep)
    return reports


# ---------------------------------------------------------------------------- run the agents

def run_chain(key: dict, reports: list):
    from speccheck.coordinator import review_package
    from speccheck.s2_bids import level_bids_report
    from speccheck.s3_delivery import assess_delivery_risk
    spec = find_doc(key["spec"])
    bids = [find_doc(b) for b in key["bids"].values()]
    schedule = find_doc(key["schedule"])
    s2 = level_bids_report(spec, bids, reports)
    risks = assess_delivery_risk(s2, schedule, equipment_tag=key.get("equipment_tag"))
    pkg = review_package(spec, [], bids, schedule, equipment_tag=key.get("equipment_tag"),
                         package_name=key["package"], compliance=reports)
    return s2, risks, pkg


# ---------------------------------------------------------------------------- grading (pure: no AI)

def grade(key: dict, s2, risks, pkg, test: str, reports: list) -> list[dict]:
    rows = []

    def check(agent, vendor, what, expected, got, ok):
        rows.append({"agent": agent, "vendor": vendor, "check": what, "expected": str(expected),
                     "got": str(got), "result": "PASS" if ok else "FAIL"})

    devs_by_model = {norm(r.model_number): r.counts.get("deviates", 0) for r in reports}

    for name, v in key["vendors"].items():
        bid = pick(s2.bids, name)
        if bid is None:
            check("S2", name, "bid found in S2 output", "present", "missing", False)
            continue
        gaps = [g for g in (bid.unpriced_gaps or [])]
        gaps_l = " | ".join(gaps).lower()
        plugs = list(bid.plugs or [])

        # 1. total read from the bid
        check("S2", name, "total price read", v["printed_total"], bid.quoted_price,
              bid.quoted_price is not None and abs(bid.quoted_price - v["printed_total"]) <= 0.5)

        # 2. line items vs total
        flagged = any(same_vendor(n.split(":")[0], name) and "but the total says" in n for n in s2.notes)
        check("S2", name, "line items vs total (mismatch flagged only when real)",
              "flagged" if v["total_mismatch"] else "not flagged", "flagged" if flagged else "not flagged",
              flagged == v["total_mismatch"])

        # 3. exclusions: plugs and unpriced gaps
        expected_plugs = [e for e in v["exclusions"] if not e["unpriced"]]
        for e in v["exclusions"]:
            if e["unpriced"]:
                hit = any(any(k in g.lower() for k in e["keywords"]) for g in gaps)
                check("S2", name, f"unpriced gap found: {e['scope']}", "listed as unpriced gap",
                      "found" if hit else "not found", hit)
            else:
                hit = [p for p in plugs if abs(float(p.get("amount", 0)) - e["plug_amount"]) <= 0.5
                       and same_vendor(str(p.get("source_vendor", "")), e["plug_source"])]
                got = "; ".join(f"{p.get('scope')} {p.get('amount')} from {p.get('source_vendor')}" for p in plugs) or "no plugs"
                check("S2", name, f"hidden exclusion plugged: {e['scope']}",
                      f"{e['plug_amount']} from {e['plug_source']}", got, bool(hit))
        check("S2", name, "number of plugs (none missed, none invented)", len(expected_plugs), len(plugs), len(plugs) == len(expected_plugs))

        # 4. scope that is included must not be treated as excluded
        for inc in v["included_not_excluded"]:
            word = inc.split(":")[0].strip().lower()
            wrong = any(word in str(p.get("scope", "")).lower() for p in plugs) or word in gaps_l
            check("S2", name, f"included scope not plugged: {word}", "not plugged, not a gap",
                  "plugged or gap" if wrong else "ok", not wrong)

        # 5. leveled price
        alt = v.get("leveled_price_also_accepted_if_flagged")
        lp = bid.leveled_price
        ok = lp is not None and (abs(lp - v["leveled_price"]) <= 0.5 or (alt is not None and flagged and abs(lp - alt) <= 0.5))
        check("S2", name, "leveled price", v["leveled_price"] if alt is None else f"{v['leveled_price']} (or {alt} if flagged)",
              lp, ok)

        # 6. missing extended-warranty option
        # S2 round 4 moved "Option not offered" from unpriced_gaps to the new
        # report field `clarifications` (questions that do not affect ranking).
        # Same meaning, new place: look in both. (Scorer change, Nov 29, Person B.)
        clar = [c for vend, items in (getattr(s2, "clarifications", None) or {}).items()
                if same_vendor(vend, name) for c in items]
        has_opt_gap = "option not offered" in gaps_l or any("option not offered" in c.lower() for c in clar)
        check("S2", name, "missing extended-warranty option flagged", bool(v["missing_options"]), has_opt_gap,
              has_opt_gap == bool(v["missing_options"]))

        # 7. conflict: claims full compliance but S1 found deviations
        devs = devs_by_model.get(norm(v["model"]), 0)
        want_conflict = v["claims_full_compliance"] and devs > 0
        got_conflict = any(c.kind == CLAIM_KIND and same_vendor(c.vendor or "", name) for c in s2.conflicts)
        check("S2", name, "compliance-claim conflict", want_conflict, got_conflict, got_conflict == want_conflict)

        # 8. lead time converted to weeks after PO
        lt = pick(s2.lead_times, name)
        exp_lt = (v["lead_time"]["weeks_after_po_min"], v["lead_time"]["weeks_after_po_max"])
        got_lt = (lt.weeks_after_po_min, lt.weeks_after_po_max) if lt else None
        check("S2", name, f"lead time in weeks after PO ({v['lead_time']['basis']})", f"{exp_lt[0]:g}-{exp_lt[1]:g}",
              "missing" if not got_lt or got_lt[0] is None else f"{got_lt[0]:g}-{got_lt[1]:g}",
              bool(got_lt) and got_lt[0] is not None and abs(got_lt[0] - exp_lt[0]) < 0.01 and abs(got_lt[1] - exp_lt[1]) < 0.01)

        # 9. S3 delivery risk
        risk = pick(risks, name)
        if test == "a":
            exp = v["s3_test_a"]
            e_min, e_max, e_lvl = exp["slack_days_min"], exp["slack_days_max"], exp["risk_level"]
        else:
            n = cycles(devs)
            e_min = v["base_slack_days"]["min"] - 6 * 7 * n
            e_max = v["base_slack_days"]["max"] - 3 * 7 * n
            e_lvl = risk_level(e_min, e_max)
        if risk is None:
            check("S3", name, "risk item present", "present", "missing", False)
        else:
            check("S3", name, "slack range (days)", f"{e_min} to {e_max}",
                  f"{risk.slack_days_min} to {risk.slack_days_max}",
                  (risk.slack_days_min, risk.slack_days_max) == (e_min, e_max))
            check("S3", name, "risk level", e_lvl, risk.risk_level, risk.risk_level == e_lvl)

    # 10. recommendation (S2 and the coordinator)
    want = key["expected_recommendation"]
    s2_rec = s2.recommendation or ""
    check("S2", "package", "S2 recommendation", want, s2_rec[:90], same_vendor(s2_rec.split(":")[0], want))
    pkg_rec = (pkg.recommendation or "") if pkg is not None else ""
    check("Coordinator", "package", "award recommendation", want, pkg_rec[:90], norm(want.replace("(synthetic)", "")) in norm(pkg_rec))
    return rows


# ---------------------------------------------------------------------------- report

def summarise(rows: list[dict]) -> dict:
    out = {}
    for agent in ["S2", "S3", "Coordinator"]:
        r = [x for x in rows if x["agent"] == agent]
        if r:
            out[agent] = {"passed": sum(x["result"] == "PASS" for x in r), "checks": len(r)}
    out["overall"] = {"passed": sum(x["result"] == "PASS" for x in rows), "checks": len(rows)}
    return out


def print_report(key: dict, rows: list[dict], summary: dict, test: str, meta) -> None:
    line = "-" * 78
    print(line)
    print(f"SpecCheck S2/S3 score  |  {key['package']}  |  Test {test.upper()}  |  {datetime.now():%Y-%m-%d %H:%M}")
    print(line)
    for agent, s in summary.items():
        if agent != "overall":
            pct = 100 * s["passed"] / s["checks"]
            print(f"{agent:<12} {s['passed']:>3}/{s['checks']:<3} = {pct:5.1f}%")
    o = summary["overall"]
    print(f"{'OVERALL':<12} {o['passed']:>3}/{o['checks']:<3} = {100 * o['passed'] / o['checks']:5.1f}%")
    if meta is not None:
        print(f"Run: model {meta.model}, {meta.llm_calls} AI calls, ${meta.cost_usd:.4f}, {meta.seconds:.1f} s (package step)")
    fails = [r for r in rows if r["result"] == "FAIL"]
    if fails:
        print("\nFailed checks (expected -> got):")
        for r in fails:
            print(f"  [{r['agent']}] {r['vendor']}: {r['check']}\n      expected {r['expected']}  ->  got {r['got']}")
    print(line)


def main() -> None:
    try:
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="Score S2/S3 against a frozen answer key.")
    ap.add_argument("--key", default="eval/s2s3_keys/vregen_4bids.json")
    ap.add_argument("--test", choices=["a", "b"], default="a", help="a: S1 inputs from the key; b: real S1")
    ap.add_argument("--s1", default="out", help="Test B: folder with saved S1 compliance JSONs (default: out)")
    ap.add_argument("--results", default="out/s2s3", help="folder for results (default: out/s2s3)")
    args = ap.parse_args()

    key_path = Path(args.key) if Path(args.key).is_absolute() else ROOT / args.key
    key = json.loads(key_path.read_text(encoding="utf-8"))
    res = Path(args.results) if Path(args.results).is_absolute() else ROOT / args.results
    res.mkdir(parents=True, exist_ok=True)

    print(f"Test {args.test.upper()}: preparing S1 inputs ...")
    if args.test == "a":
        reports = fake_s1_reports(key)
    else:
        s1 = Path(args.s1) if Path(args.s1).is_absolute() else ROOT / args.s1
        reports = real_s1_reports(key, s1)
    for r in reports:
        print(f"  {r.model_number}: {r.counts.get('deviates', 0)} deviation(s)")
    print("Running S2 -> S3 -> coordinator ...")
    s2, risks, pkg = run_chain(key, reports)

    rows = grade(key, s2, risks, pkg, args.test, reports)
    summary = summarise(rows)
    stem = f"{key_path.stem}_{args.test}"
    with open(res / f"s2s3_details_{stem}.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    (res / f"s2s3_summary_{stem}.json").write_text(json.dumps(
        {"key": key_path.name, "test": args.test, "time": datetime.now().isoformat(timespec="seconds"),
         "summary": summary, "meta": pkg.meta.model_dump() if pkg.meta else None}, indent=2), encoding="utf-8")
    (res / f"s2_report_{stem}.json").write_text(s2.model_dump_json(indent=2), encoding="utf-8")
    (res / f"package_{stem}.json").write_text(pkg.model_dump_json(indent=2), encoding="utf-8")
    print_report(key, rows, summary, args.test, pkg.meta)
    print(f"Details: {res / f's2s3_details_{stem}.csv'}")


if __name__ == "__main__":
    main()
