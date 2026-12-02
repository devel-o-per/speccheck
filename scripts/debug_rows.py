"""Replay chosen dev label rows through S1 and write what the code saw for each one (saved AI answers only: ~$0).

Usage:
    python scripts\\debug_rows.py P03-02 P04-02 P05-02 ...  > out\\dbg_rows.txt
    python scripts\\debug_rows.py --wrong out\\haiku\\score_details_dev_labels.csv  > out\\dbg_rows.txt

For each label row: the expected verdict, the spec requirement(s) S1 extracted near it (same page / similar name),
the AI's match, the linked facts, the verdict before and after the document rules, and the reasons.
A row with no nearby requirement means S1 never extracted it (look at the closest names printed).
Changes nothing. If "AI calls made" at the end is not 0, some answers were not saved (that part cost money).
"""
import csv
import difflib
import re
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from speccheck import s1_compliance as s1  # noqa: E402
from speccheck.citations import verify_citation  # noqa: E402
from speccheck.llm import LLM  # noqa: E402
from speccheck.pdf_reader import read_pdf  # noqa: E402
from speccheck.s1_docrules import apply_doc_rules  # noqa: E402
from speccheck.units import to_base  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def words(t):
    return set(re.findall(r"[a-z0-9]+", (t or "").lower()))


def near(label, reqs):
    """Requirements close to a label row: same page and overlapping quote, or a similar name."""
    lq, lp = words(label["spec_quote"]), int(label["spec_page"] or 0)
    scored = []
    for r in reqs:
        q = words(r.citation.quote)
        overlap = len(lq & q) / max(1, min(len(lq), len(q)))
        name = difflib.SequenceMatcher(None, label["parameter"].lower(), r.parameter.lower()).ratio()
        score = (overlap if r.citation.page == lp else overlap * 0.5) + 0.6 * name
        scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    return scored


def replay(r, matches, sub, spec_pages, sub_pages, model, sub_doc):
    m = matches.get(r.req_id)
    ids = [i for i in (m.fact_ids if m else []) if 0 <= i < len(sub.facts)]
    facts_r = [sub.facts[i] for i in ids]
    print(f"    AI match: judgement={getattr(m, 'judgement', None)} value={getattr(m, 'product_value', None)} "
          f"max={getattr(m, 'product_value_max', None)} unit={getattr(m, 'product_unit', None)!r} "
          f"text={getattr(m, 'product_value_text', None)!r}\n    AI reason: {getattr(m, 'reason', '')[:220]}")
    for i in ids:
        f = sub.facts[i]
        ok = verify_citation(f.citation, sub_pages).verified
        print(f"    fact[{i}] {f.parameter!r} value={f.value} max={f.value_max} unit={f.unit!r} text={f.value_text!r}"
              f"\n            p.{f.citation.page} {'OK ' if ok else 'NOT FOUND'} {f.citation.quote[:150]!r}")
    if len(facts_r) > 1:
        ok = [x for x in facts_r if verify_citation(x.citation, sub_pages).verified]
        if ok and len(ok) < len(facts_r):
            facts_r = ok
    if s1._INDEX.search(f"{r.parameter} {r.citation.quote}"):
        r, m, facts_r = s1._same_index_units(r, m, facts_r)
    rdim = to_base(1, r.unit) if r.unit else None
    if rdim and r.value_max is None and s1._capability_fact(facts_r, rdim[0]) is None:
        cap_all = s1._capability_fact(sub.facts, rdim[0])
        if cap_all is not None and s1._same_quantity(r.parameter, cap_all.parameter):
            facts_r = facts_r + [cap_all]
    f = s1._decide(r, m, facts_r, spec_pages, sub_pages)
    before = f.verdict
    f = apply_doc_rules(r, f, facts_r, sub.facts, sub_pages, spec_pages, model or sub.model_number, sub_doc)
    print(f"    VERDICT {before} -> {f.verdict} (conf {f.gate.confidence})\n    reasons: {f.gate.reasons}"
          f"\n    explanation: {f.explanation[:260]}")


def main():
    args = sys.argv[1:]
    labels = list(csv.DictReader(open(ROOT / "eval/dev_labels.csv", encoding="utf-8-sig")))
    if args[:1] == ["--wrong"]:
        det = list(csv.DictReader(open(args[1], encoding="utf-8-sig")))
        key = next((k for k in det[0] if k.lower() in ("correct", "is_correct", "ok")), None)
        want = {d["case_id"] for d in det if key and str(d[key]).strip().lower() in ("false", "0", "no")}
    else:
        want = set(args)
    if not want:
        print(__doc__)
        return
    rows = [x for x in labels if x["case_id"] in want]
    by_pair = defaultdict(list)
    for x in rows:
        by_pair[(x["spec_doc"], x["submittal_doc"], x["submitted_model"] or None)].append(x)
    llm = LLM()
    from speccheck import pdf_reader
    pdf_reader.VISION_LLM = llm   # picture pages: same saved answers as the scored run
    for (spec_doc, sub_doc, model), items in by_pair.items():
        sp, sb = ROOT / "data/specs" / spec_doc, ROOT / "data/submittals" / sub_doc
        spec_pages, sub_pages = read_pdf(sp), s1._load(sb, model, submittal=True)   # same pages as the scored run
        kind = s1.equipment_of(sub_pages)
        spec = s1.extract_spec(sp, llm, s1.equipment_of(sub_pages))
        sub = s1.extract_submittal(sb, llm, model)
        matches = s1._second_look(llm, spec, sub, s1._match(llm, spec, sub))
        print("#" * 110 + f"\n# {spec_doc}  vs  {sub_doc}  (model {model})  requirements={len(spec.requirements)} "
              f"facts={len(sub.facts)}")
        for x in items:
            print("=" * 110 + f"\n{x['case_id']}  expected={x['expected_verdict']}  {x['parameter']!r}\n"
                  f"  label spec p.{x['spec_page']}: {x['spec_quote'][:140]!r}\n"
                  f"  label product p.{x['product_page']}: {x['product_quote'][:140]!r}")
            cands = near(x, spec.requirements)
            top = [c for c in cands[:3] if c[0] >= 0.45]
            if not top:
                print("  NO NEARBY REQUIREMENT (S1 did not extract it). Closest names:")
                for sc, r in cands[:5]:
                    print(f"    {sc:.2f} {r.req_id} {r.parameter!r} p.{r.citation.page} {r.citation.quote[:90]!r}")
                continue
            for sc, r in top:
                print(f"  -- {r.req_id} (closeness {sc:.2f}) {r.parameter!r} op={r.operator} value={r.value} "
                      f"max={r.value_max} unit={r.unit!r} text={r.value_text!r}\n     spec p.{r.citation.page}: "
                      f"{r.citation.quote[:140]!r}")
                if s1._other_equipment(r, kind):
                    print(f"     SET ASIDE: about other equipment than the submitted {kind} (not checked)")
                    continue
                replay(r, matches, sub, spec_pages, sub_pages, model, sub_doc)
    print(f"\nAI calls made: {llm.meta.llm_calls} (0 means everything came from the saved answers)")


if __name__ == "__main__":
    main()
