"""
Day 4 checkpoint: S2 bid leveling end to end.

Usage:
    python scripts/day4_bids.py <spec.pdf> <bid1.pdf> <bid2.pdf> [...] [--s1 FOLDER] [--out FOLDER]
    e.g. python scripts/day4_bids.py data/specs/spec_generator_us_vre.pdf data/bids/bid_vregen_vendora_synthetic.pdf
             data/bids/bid_vregen_vendorb_synthetic.pdf --s1 out/haiku

--s1 FOLDER : join S1 results: every *.compliance.json in FOLDER made for this spec (default: out)
--out FOLDER: where the result JSON is saved (default: out)
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from speccheck.llm import LLM  # noqa: E402
from speccheck.s2_bids import level_bids_report  # noqa: E402
from speccheck.schemas import ComplianceReport  # noqa: E402


def take(args, flag, default):
    if flag in args:
        i = args.index(flag)
        if i + 1 >= len(args):
            sys.exit(f"{flag} needs a folder name")
        val = args[i + 1]
        del args[i:i + 2]
        return Path(val)
    return Path(default)


def money(cur, x, why=None):
    """A price for printing: 'n/a' when there is none, 'unconfirmed (...)' when S2 could not confirm it."""
    if why:
        return f"{cur} unconfirmed ({why})"
    return "n/a" if x is None else f"{cur} {x:,.0f}"


def weeks(lo, hi):
    if lo is None:
        return "no lead time stated"
    return f"{lo:g}-{(hi if hi is not None else lo):g} wk"


def main():
    args = sys.argv[1:]
    s1_dir, out = take(args, "--s1", "out"), take(args, "--out", "out")
    if len(args) < 3:
        print(__doc__)
        sys.exit(1)
    spec, bids = Path(args[0]), [Path(a) for a in args[1:]]

    reports = []
    for fp in sorted(s1_dir.glob("*.compliance.json")):
        r = ComplianceReport.model_validate_json(fp.read_text(encoding="utf-8"))
        if r.spec_doc == spec.name:
            reports.append(r)
    print(f"S1 reports joined: {[r.model_number for r in reports] or 'none'}")

    llm = LLM()
    t0 = time.time()
    rep = level_bids_report(spec, bids, reports, llm)
    wall = time.time() - t0

    print("\nSCOPE (who covers what)")
    vendors = [b.vendor for b in rep.bids]
    for s in rep.scope:
        cells = " | ".join(f"{s.status_by_vendor.get(v, '-'):13}" for v in vendors)
        ok = "" if (s.spec_citation is None or s.spec_citation.verified) else "  (spec quote NOT verified)"
        print(f"  {s.scope[:32]:32} {s.spec_status:11} | {cells}{ok}")

    print("\nLEVELED BIDS")
    for b in rep.bids:
        print(f"  {b.vendor}: quoted {money(b.currency, b.quoted_price)} -> leveled "
              f"{money(b.currency, b.leveled_price, rep.unconfirmed_prices.get(b.vendor))}"
              f" | lead {weeks(b.lead_time_weeks_min, b.lead_time_weeks_max)} | S1 deviations {b.deviations}")
        for p in b.plugs:
            print(f"      + plug {p['scope']}: {b.currency} {p['amount']:,.0f} from {p['source_vendor']} "
                  f"(p.{p['citation']['page']}: \"{p['citation']['quote'][:60]}\")")
        for g in b.unpriced_gaps:
            print(f"      ! gap: {g}")
        for c in rep.clarifications.get(b.vendor, []):
            print(f"      ? ask: {c}")

    for u in rep.unreadable:
        print(f"  ! {u}")
    for cr in rep.cost_risks:
        print(f"  ! {cr.description}")
    print(f"\nRECOMMENDATION: {rep.recommendation}")
    for r in rep.recommendation_reasons:
        print(f"  - {r}")
    for c in rep.conflicts:
        print(f"  CONFLICT [{c.kind}] {c.description}")
    for n in rep.notes:
        print(f"  note: {n}")
    for a in rep.assumptions:
        print(f"  assumption: {a.name} = {a.value_min:g}-{a.value_max:g} {a.unit} ({a.note})")

    out.mkdir(parents=True, exist_ok=True)
    fp = out / f"{spec.stem}.bids.json"
    fp.write_text(json.dumps(rep.model_dump(mode="json"), indent=2), encoding="utf-8")
    m = llm.meta
    print(f"\nSaved {fp}")
    print(f"Model {m.model} | calls {m.llm_calls} | tokens {m.input_tokens}/{m.output_tokens} | "
          f"cost ${m.cost_usd:.4f} | wall time {wall:.1f}s")


if __name__ == "__main__":
    main()