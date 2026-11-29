"""Replay ONE requirement through S1 and print everything the code sees (uses the saved AI answers: about $0).

Usage:
    python scripts\\debug_req.py <spec.pdf> <submittal.pdf> "<words in the requirement name or quote>" [MODEL]
    e.g. python scripts\\debug_req.py data\\specs\\spec_transformer_us_columbus.pdf ^
             data\\submittals\\ds_transformer_ermco_padmount.pdf "primary voltage"

Prints: the requirement, the AI's match (fact ids, number, unit, judgement, reason), every linked fact,
the offered ranges code finds, and the final verdict with its reasons. Changes nothing.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from speccheck.llm import LLM  # noqa: E402
from speccheck.pdf_reader import read_pdf  # noqa: E402
from speccheck import s1_compliance as s1  # noqa: E402
from speccheck.units import to_base  # noqa: E402
from speccheck.citations import verify_citation  # noqa: E402


def show_fact(i, f):
    print(f"    [{i}] param={f.parameter!r} value={f.value} value_max={f.value_max} unit={f.unit!r} "
          f"text={f.value_text!r}\n        quote(p.{f.citation.page})={f.citation.quote[:160]!r}")


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return
    spec_path, sub_path, words = sys.argv[1], sys.argv[2], sys.argv[3].lower()
    model = sys.argv[4] if len(sys.argv) > 4 else None
    llm = LLM()
    spec_pages, sub_pages = read_pdf(spec_path), read_pdf(sub_path)
    spec = s1.extract_spec(spec_path, llm, s1.equipment_of(sub_pages))
    sub = s1.extract_submittal(sub_path, llm, model)
    matches = s1._second_look(llm, spec, sub, s1._match(llm, spec, sub))
    hits = [r for r in spec.requirements
            if words in r.parameter.lower() or words in (r.citation.quote or "").lower().replace(" ", "")
            or words in (r.citation.quote or "").lower()]
    print(f"{len(hits)} requirement(s) contain {words!r} in the name or quote  (AI calls so far: {llm.meta.llm_calls})\n")
    for r in hits:
        print("=" * 100)
        print(f"{r.req_id}  {r.parameter!r}  op={r.operator} value={r.value} value_max={r.value_max} "
              f"unit={r.unit!r} text={r.value_text!r}\n  spec p.{r.citation.page}: {r.citation.quote[:160]!r}")
        m = matches.get(r.req_id)
        print(f"  AI match: {m.model_dump() if m else None}")
        ids = [i for i in (m.fact_ids if m else []) if 0 <= i < len(sub.facts)]
        facts_r = [sub.facts[i] for i in ids]
        if len(facts_r) > 1:
            ok = [x for x in facts_r if verify_citation(x.citation, sub_pages).verified]
            if ok and len(ok) < len(facts_r):
                print(f"  ({len(facts_r) - len(ok)} linked quote(s) not found on the page: set aside)")
                facts_r = ok
        print("  linked facts:")
        for i in ids:
            show_fact(i, sub.facts[i])
        rdim = to_base(1, r.unit) if r.unit else None
        if rdim:
            caps = s1._capability_facts(facts_r, rdim[0])
            print(f"  offered ranges in linked facts ({rdim[0]}): "
                  f"{[(c.parameter[:50], c.value, c.value_max, c.unit) for c in caps]}")
            best = s1._best_capability(r, m, facts_r, rdim[0])
            print(f"  best range for this requirement: {(best.value, best.value_max, best.unit) if best else None}")
            if r.value_max is None and s1._capability_fact(facts_r, rdim[0]) is None:
                cap_all = s1._capability_fact(sub.facts, rdim[0])
                if cap_all is not None and s1._same_quantity(r.parameter, cap_all.parameter):
                    facts_r = facts_r + [cap_all]
                    print(f"  + added offered range from the whole sheet: {(cap_all.value, cap_all.value_max, cap_all.unit)}")
        if s1._INDEX.search(f"{r.parameter} {r.citation.quote}"):
            r, m, facts_r = s1._same_index_units(r, m, facts_r)
        f = s1._decide(r, m, facts_r, spec_pages, sub_pages)
        print(f"  verdict before document rules: {f.verdict} ({f.gate.reasons})")
        from speccheck.s1_docrules import apply_doc_rules
        f = apply_doc_rules(r, f, facts_r, sub.facts, sub_pages, spec_pages, model or sub.model_number, Path(sub_path).name)
        print(f"  VERDICT: {f.verdict}  conf={f.gate.confidence}\n  reasons: {f.gate.reasons}\n  explanation: {f.explanation}")
    print(f"\nAI calls made: {llm.meta.llm_calls} (0 means everything came from the saved answers)")


if __name__ == "__main__":
    main()