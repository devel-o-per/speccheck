"""
Day 5 checkpoint: review_package runs the full chain (S1 -> S2 -> S3) and prints the Ripple Check.

Usage (VRE generator package, defaults):
    python scripts/day5_package.py
    python scripts/day5_package.py --s1 out/haiku      reuse S1 reports already made (no S1 calls, faster)
    python scripts/day5_package.py --out out/haiku      where the PackageReport JSON is saved (default: out)
    python scripts/day5_package.py --four               same package with B's 4 bids -> out/package_vregen_4bids.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speccheck.coordinator import review_package  # noqa: E402
from speccheck.llm import LLM  # noqa: E402
from speccheck.review_queue import package_review_summary  # noqa: E402
from speccheck.schemas import ComplianceReport  # noqa: E402

VRE = dict(
    package_name="VRE standby generator (synthetic bids)",
    spec_path="data/specs/spec_generator_us_vre.pdf",
    submittals=[("data/submittals/ds_generator_cummins_c60d6c_60hz.pdf", "C60D6C"),
                ("data/submittals/ds_generator_cummins_c60d6r_60hz.pdf", "C60D6R")],
    bid_paths=["data/bids/bid_vregen_vendora_synthetic.pdf", "data/bids/bid_vregen_vendorb_synthetic.pdf"],
    schedule_path="data/schedules/schedule_vregen_synthetic.csv",
    submittal_log_path="data/schedules/submittal_log_vregen_synthetic.csv",
)


# --four: the same package with B's 4 bids (answer key eval/s2s3_keys/vregen_4bids.json)
VRE4 = dict(VRE, package_name="VRE standby generator, 4 bids (synthetic)",
            bid_paths=VRE["bid_paths"] + ["data/bids/bid_vregen_vendorc_synthetic.pdf",
                                          "data/bids/bid_vregen_vendord_synthetic.pdf"])


def take(args, flag):
    if flag in args:
        i = args.index(flag)
        val = args[i + 1]
        del args[i:i + 2]
        return Path(val)
    return None


def main():
    args = sys.argv[1:]
    four = "--four" in args
    if four:
        args.remove("--four")
    pkg = VRE4 if four else VRE
    s1_dir, out = take(args, "--s1"), take(args, "--out") or Path("out")
    reports = None
    if s1_dir:
        want = {Path(p).name for p, _ in pkg["submittals"]}
        reports = [ComplianceReport.model_validate_json(fp.read_text(encoding="utf-8"))
                   for fp in sorted(s1_dir.glob("*.compliance.json"))]
        reports = [r for r in reports if r.spec_doc == Path(pkg["spec_path"]).name and r.submittal_doc in want]
        print(f"Reusing S1 reports: {[r.model_number for r in reports]}")

    rep = review_package(**pkg, llm=LLM(), compliance=reports)

    print(f"\n=== {rep.package_name} ===")
    for c in rep.compliance:
        print(f"S1 {c.model_number}: {c.counts}")
    for b in rep.bids:
        lev = "n/a (no confirmed price; see the reasons)" if b.leveled_price is None else \
            f"{b.currency} {b.leveled_price:,.0f}"
        print(f"S2 {b.vendor}: leveled {lev} | deviations {b.deviations} | "
              f"plugs {[p['scope'] for p in b.plugs]} | gaps {len(b.unpriced_gaps)}")
    for r in rep.risks:
        print(f"S3 {r.vendor}: {r.expected_delivery_earliest} to {r.expected_delivery_latest} vs need-by {r.need_by} | "
              f"slack {r.slack_days_min} to {r.slack_days_max} days | {r.risk_level.upper()}")
    print(f"\nRECOMMENDATION: {rep.recommendation}")
    for x in rep.recommendation_reasons:
        print(f"  - {x}")
    for c in rep.conflicts:
        print(f"  CONFLICT [{c.kind}] {c.description}")
    print(f"\nHuman review queue: {rep.review_queue_count} item(s)")
    for v in package_review_summary(rep, top=5):
        print(f"  {v['model_number']}: {v['items_to_review']} item(s) in {v['groups']} group(s) {v['by_priority']}")
        for t in v["top"]:
            print(f"    [{t['priority']}] {t['title']} ({t['example']['spec'][:60]})")
    out.mkdir(parents=True, exist_ok=True)
    fp = out / ("package_vregen_4bids.json" if four else "package_vregen.json")
    fp.write_text(json.dumps(rep.model_dump(mode="json"), indent=2), encoding="utf-8")
    m = rep.meta
    print(f"Saved {fp}\nModel {m.model} | calls {m.llm_calls} | tokens {m.input_tokens}/{m.output_tokens} | "
          f"cost ${m.cost_usd:.4f} | wall time {m.seconds:.1f}s")


if __name__ == "__main__":
    main()