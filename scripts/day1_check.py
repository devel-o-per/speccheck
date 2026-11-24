"""
Day 1 checkpoint.

Sends ONE page of a real spec PDF to the LLM and asks it to fill the
SpecExtraction form. Passing = valid form back, every requirement has a
page number and a quote.

Usage:
    python scripts/day1_check.py data/specs/<your_spec>.pdf 3
"""
import sys
from pathlib import Path

import pdfplumber

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speccheck.llm import LLM  # noqa: E402
from speccheck.schemas import SpecExtraction  # noqa: E402


def main():
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)
    path, page_no = Path(sys.argv[1]), int(sys.argv[2])

    with pdfplumber.open(path) as pdf:
        if not 1 <= page_no <= len(pdf.pages):
            sys.exit(f"Page {page_no} out of range (1..{len(pdf.pages)})")
        text = pdf.pages[page_no - 1].extract_text() or ""
    if not text.strip():
        sys.exit("No text on that page (scanned PDF?). Try another page or document.")

    prompt = (
        f"Document: {path.name}\n"
        f"--- PAGE {page_no} ---\n{text}\n--- END PAGE {page_no} ---\n\n"
        "Extract every checkable equipment requirement on this page. "
        f"Use doc_id='{path.name}' and page={page_no} in every citation."
    )

    llm = LLM()
    result = llm.extract(prompt, SpecExtraction)

    print(f"\nEquipment: {result.equipment_type} | Spec style: {result.spec_style}")
    print(f"Requirements found: {len(result.requirements)}\n")
    problems = 0
    for r in result.requirements:
        val = r.value_text if r.value is None else f"{r.value}{'-' + str(r.value_max) if r.value_max else ''}"
        print(f"[{r.req_id}] {r.parameter} {r.operator} {val} {r.unit or ''}")
        print(f"      p.{r.citation.page}: \"{r.citation.quote[:90]}\"")
        quote_ok = r.citation.quote.strip() and " ".join(r.citation.quote.split()).lower() in " ".join(text.split()).lower()
        if r.citation.page != page_no or not quote_ok:
            problems += 1
            print("      ^ WARNING: quote not found on this page (the Evidence Gate will catch this later)")

    m = llm.meta
    print(f"\nModel {m.model} | calls {m.llm_calls} | tokens in/out {m.input_tokens}/{m.output_tokens} "
          f"| cost ${m.cost_usd:.4f} | {m.seconds:.1f}s")
    print("CHECKPOINT PASSED" if result.requirements and problems == 0
          else f"CHECKPOINT: form is valid, {problems} quote(s) need attention")


if __name__ == "__main__":
    main()
