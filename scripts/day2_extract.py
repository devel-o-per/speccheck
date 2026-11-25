"""
Day 2 checkpoint: extract a WHOLE document and save the result.

Usage:
    python scripts/day2_extract.py spec data/specs/spec_generator_us_vre.pdf
    python scripts/day2_extract.py submittal data/submittals/<datasheet>.pdf [MODEL]
    e.g. python scripts/day2_extract.py submittal data/submittals/ds_generator_cummins_c60d6c_60hz.pdf C60D6C

Saves JSON to out/<file>.<kind>.json and prints a readable list.
Checkpoint passes when the list is correct when read by eye and every item has a page
whose quote is really on that page.
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speccheck.citations import verify_citation  # noqa: E402
from speccheck.llm import LLM  # noqa: E402
from speccheck.pdf_reader import read_pdf  # noqa: E402
from speccheck.s1_compliance import extract_spec, extract_submittal  # noqa: E402


def main():
    if len(sys.argv) < 3 or sys.argv[1] not in ("spec", "submittal"):
        print(__doc__)
        sys.exit(1)
    kind, path = sys.argv[1], Path(sys.argv[2])
    model = sys.argv[3] if len(sys.argv) > 3 else None
    llm = LLM()
    t0 = time.time()
    result = extract_spec(path, llm) if kind == "spec" else extract_submittal(path, llm, model)
    wall = time.time() - t0
    items = result.requirements if kind == "spec" else result.facts

    pages = read_pdf(path)
    bad, methods = 0, {}
    print(f"\n{path.name} | equipment: {result.equipment_type}"
          + (f" | style: {result.spec_style}" if kind == "spec" else
             f" | manufacturer: {result.manufacturer} | model: {result.model_number}"))
    print(f"Items: {len(items)}\n")
    for it in items:
        val = it.value_text if it.value is None else f"{it.value:g}" + (f"-{it.value_max:g}" if it.value_max else "")
        op = f"{it.operator} " if kind == "spec" else ""
        stated = it.citation.page
        res = verify_citation(it.citation, pages)  # may correct the page number
        methods[res.method] = methods.get(res.method, 0) + 1
        bad += not res.verified
        tag = {"relocated": f"   [page corrected from {stated}]",
               "fuzzy": f"   [near-match {res.score:.0f}]",
               "blocked": "   <-- BLOCKED: quote not found in document"}.get(res.method, "")
        rid = f"[{it.req_id}] " if kind == "spec" else "- "
        print(f"{rid}{it.parameter} {op}{val} {it.unit or ''}  (p.{it.citation.page}){tag}")

    out = Path("out")
    out.mkdir(exist_ok=True)
    f = out / f"{path.stem}.{kind}.json"
    f.write_text(json.dumps(result.model_dump(mode="json"), indent=2))

    m = llm.meta
    print(f"\nSaved {f}")
    print(f"Model {m.model} | calls {m.llm_calls} | tokens {m.input_tokens}/{m.output_tokens} "
          f"| wall time {wall:.1f}s (sum of call times {m.seconds:.1f}s)")
    print(f"Quotes verified: {len(items) - bad}/{len(items)}  | by method: {methods}")


if __name__ == "__main__":
    main()