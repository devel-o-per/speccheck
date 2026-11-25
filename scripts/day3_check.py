"""
Day 3 checkpoint: S1 end to end (spec + submittal -> verdict per requirement).

Usage:
    python scripts/day3_check.py <spec.pdf> <submittal.pdf> [MODEL]
    e.g. python scripts/day3_check.py data/specs/spec_generator_us_vre.pdf data/submittals/ds_generator_cummins_c60d6c_60hz.pdf C60D6C

Prints every requirement with its verdict, confidence and reason; saves JSON to out/.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speccheck.llm import LLM  # noqa: E402
from speccheck.s1_compliance import check_submittal  # noqa: E402

ICON = {"complies": "OK  ", "deviates": "DEV ", "missing": "MISS", "needs_review": "REV "}


def short(v, unit, text):
    if v is None:
        return f"{text or ''} {unit or ''}".strip()
    return f"{v:g} {unit or ''}".strip()


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    spec, sub = Path(sys.argv[1]), Path(sys.argv[2])
    model = sys.argv[3] if len(sys.argv) > 3 else None

    llm = LLM()
    t0 = time.time()
    report = check_submittal(spec, sub, model, llm)
    wall = time.time() - t0

    print(f"\n{report.spec_doc}  vs  {report.submittal_doc}  ({report.vendor} {report.model_number})\n")
    for f in report.findings:
        r = f.requirement
        need = f"{r.operator} {short(r.value, r.unit, r.value_text)}"
        got = short(f.product_fact.value, f.product_fact.unit, f.product_fact.value_text) if f.product_fact else "-"
        print(f"[{ICON[f.verdict]}] {r.req_id:>4} {r.parameter[:38]:38} need {need[:28]:28} | product {got[:28]:28} "
              f"| conf {f.gate.confidence:.2f}")
        if f.verdict != "complies":
            print(f"            -> {f.explanation[:150]}")

    out = Path("out")
    out.mkdir(exist_ok=True)
    fp = out / f"{spec.stem}__{sub.stem}.compliance.json"
    fp.write_text(json.dumps(report.model_dump(mode="json"), indent=2))

    m = llm.meta
    print(f"\nCounts: {report.counts}")
    print(f"Saved {fp}")
    print(f"Model {m.model} | calls {m.llm_calls} | tokens {m.input_tokens}/{m.output_tokens} | wall time {wall:.1f}s")


if __name__ == "__main__":
    main()