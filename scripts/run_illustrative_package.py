"""Run the full chain (S1 -> S2 -> S3 -> Ripple Check) on the ILLUSTRATIVE Riverside package and score it.
(Person B owns this file. The package itself is built by scripts/build_illustrative_package.py.)

The package is SYNTHETIC (fictional vendors, clearly marked). It is a demo and a sanity check that S1/S2/S3 read
documents shaped like real configured submittals and bids; it is never an accuracy claim.

Usage (repo root; uses the AI, a few cents):
    venv\\Scripts\\python.exe scripts\\run_illustrative_package.py            the illustrative package
    venv\\Scripts\\python.exe scripts\\run_illustrative_package.py --real-scf  REAL demo: Southcentral Foundation
        spec Part 2 - Products only (data/specs/spec_generator_us_scf_vnpcc_part2.pdf, pp.3-14 of the real spec)
        against Cummins' real 110-page DQFAC submittal -> out/demo_real/ (S1 only; dev data, P16)
Writes out/illustrative/: the 3 S1 reports (*.compliance.json), package_riverside.json, and prints:
  - S1 score against eval/illustrative_labels.csv (incl. the cutoff check and the review rate)
  - S2 checks against eval/illustrative_s2_key.json
  - the package recommendation, Ripple Check and review queue (what the demo shows)
"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from speccheck.coordinator import review_package  # noqa: E402
from speccheck.llm import LLM  # noqa: E402
from speccheck.review_queue import package_review_summary  # noqa: E402

OUT = ROOT / "out" / "illustrative"
PKG = dict(
    package_name="Riverside Pump Station generator (ILLUSTRATIVE - synthetic documents)",
    spec_path=str(ROOT / "data/specs/spec_synthetic_generator_riverside_263213.pdf"),
    submittals=[(str(ROOT / f"data/submittals/ds_generator_synthetic_riverside_vendor{c}.pdf"), m)
                for c, m in (("a", "X-200D"), ("b", "Y-200"), ("c", "Z-200C"))],
    bid_paths=[str(ROOT / f"data/bids/bid_riverside_vendor{c}_synthetic.pdf") for c in "abc"],
    schedule_path=str(ROOT / "data/schedules/schedule_riverside_synthetic.csv"),
    submittal_log_path=str(ROOT / "data/schedules/submittal_log_riverside_synthetic.csv"),
    equipment_tag="GEN-1",
)


def real_scf():
    """S1 on a REAL configured submittal, with only the part of the spec a product submittal can answer."""
    from collections import Counter
    from speccheck.s1_compliance import check_submittal
    out = ROOT / "out" / "demo_real"
    out.mkdir(parents=True, exist_ok=True)
    spec = ROOT / "data/specs/spec_generator_us_scf_vnpcc_part2.pdf"
    sub = ROOT / "data/submittals/ds_generator_cummins_dqfac_scf_submittal.pdf"
    rep = check_submittal(spec, sub, "DQFAC", LLM())
    fp = out / f"{spec.stem}__{sub.stem}.compliance.json"
    fp.write_text(rep.model_dump_json(indent=2), encoding="utf-8")
    c = Counter(f.verdict for f in rep.findings)
    n = sum(c.values()) or 1
    print(f"REAL demo (SCF Part 2 vs Cummins DQFAC submittal): {n} requirements")
    for v in ("complies", "deviates", "missing", "needs_review"):
        print(f"  {v:<13} {c[v]:>4}  {100 * c[v] / n:5.1f}%")
    print("  (full spec run on Nov 29: 204 requirements, needs_review 45%, missing 29%)")
    print(f"Saved {fp}")


def main():
    if "--real-scf" in sys.argv:
        return real_scf()
    OUT.mkdir(parents=True, exist_ok=True)
    rep = review_package(**PKG, llm=LLM())
    for c in rep.compliance:
        name = f"{Path(c.spec_doc).stem}__{Path(c.submittal_doc).stem}.compliance.json"
        (OUT / name).write_text(c.model_dump_json(indent=2), encoding="utf-8")
    (OUT / "package_riverside.json").write_text(json.dumps(rep.model_dump(mode="json"), indent=2), encoding="utf-8")

    print(f"\n=== {rep.package_name} ===")
    for c in rep.compliance:
        print(f"S1 {c.model_number}: {c.counts}")
    for b in rep.bids:
        lp = f"{b.leveled_price:,.0f}" if b.leveled_price is not None else "n/a"
        print(f"S2 {b.vendor}: leveled {b.currency} {lp} | deviations {b.deviations} | gaps {len(b.unpriced_gaps)}")
    for r in rep.risks:
        print(f"S3 {r.vendor}: {r.expected_delivery_earliest} to {r.expected_delivery_latest} vs need-by {r.need_by} "
              f"| {r.risk_level.upper()}")
    print(f"\nRECOMMENDATION: {rep.recommendation}")
    for x in rep.recommendation_reasons:
        print(f"  - {x}")
    print(f"\nHuman review queue: {rep.review_queue_count} item(s)")
    for v in package_review_summary(rep, top=5):
        print(f"  {v['model_number']}: {v['items_to_review']} item(s) in {v['groups']} group(s)")
    ok = "Vendor B" in (rep.recommendation or "")
    late = {r.vendor.split(" (")[0]: r.risk_level for r in rep.risks}
    print("Expected by construction: award Vendor B; Vendor A cheapest but 4 deviations; Vendor C late.")
    print(f"PACKAGE CHECK  {'PASS' if ok else 'FAIL'}  recommendation names Vendor B")
    print(f"PACKAGE CHECK  {'PASS' if late.get('Vendor B') == 'low' else 'FAIL'}  Vendor B low delivery risk"
          f" | Vendor C risk {late.get('Vendor C')} (expected high)\n")

    py = sys.executable
    subprocess.run([py, str(ROOT / "eval/score.py"), "--labels", str(ROOT / "eval/illustrative_labels.csv"),
                    "--results", str(OUT)], cwd=ROOT)
    subprocess.run([py, str(ROOT / "eval/score_s2_real.py"), "--key", str(ROOT / "eval/illustrative_s2_key.json"),
                    "--results", str(OUT / "s2")], cwd=ROOT)
    print(f"Saved in {OUT}  (give package_riverside.json to the app as a sample once it looks right)")


if __name__ == "__main__":
    main()
