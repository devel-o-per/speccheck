"""ONE command for the held-out run (Person B runs it, once per held-out set, after "S1 ready").

What it does, in order:
  1. Stops unless LLM_CACHE=0 is set in .env (llm.py reads .env with override, so a value typed
     in the terminal is ignored). A cached run would replay old answers instead of testing S1.
  2. Records exactly what was used: the git commit, and md5 of eval/score.py and the label file.
  3. Copies the held-out PDFs from the private folder into data/heldout/ (git-ignored).
  4. Runs S1 on every held-out pair and scores it with eval/score.py, writing everything into the
     PRIVATE folder (results_<date>/). The full report shows on your screen only.
  5. Prints a short block of overall numbers: the ONLY part that may be sent to Person A.
  With --s2 it also scores S2 on the held-out bid key in the private folder (if there is one).

Usage (repo root; one round = one command, see heldout_private\\RUNBOOK.md):
  Round 1:  v3 was run on Dec 1 (missed) and moved to dev as P23-P26.
  Round 2:  v4 was run on Dec 2 (missed) and moved to dev as P27 + the Austin switchgear bids.
  Final:    venv\\Scripts\\python.exe scripts\\run_heldout.py --set v6 --s2   (run ONCE; the published number)
  v5 was NOT run: moved on Dec 3 to the BLIND dev group (eval/blind_labels.csv as P28-P29, and
            eval/s2_real_keys/austin_autotransformer.json); the scorers print totals only for it.
            Reason: v5 shares its spec with the v7 progress set, so v6 is the cleaner final test.
  Progress check after every batch (repeatable, never published):
            venv\\Scripts\\python.exe scripts\\run_heldout.py --set v7 --s2 --progress
  Each set is used ONCE: a second run of the same set stops unless --again is given (only for a run that
  crashed before scoring, e.g. no internet).
  (private folder default: ..\\heldout_private\\<set>; change with --private)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest() if p.exists() else "missing"


def env_cache_value() -> str | None:
    """Reads only the LLM_CACHE line of .env; nothing else in .env is read or printed."""
    env = ROOT / ".env"
    if not env.exists():
        return None
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("LLM_CACHE=") or s.startswith("LLM_CACHE ="):
            return s.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def main() -> None:
    ap = argparse.ArgumentParser(description="Run and score one held-out set (private).")
    ap.add_argument("--set", required=True, help="held-out set name, e.g. v3 or v4")
    ap.add_argument("--private", default="", help="private folder (default: ../heldout_private/<set>)")
    ap.add_argument("--s2", action="store_true", help="also score S2 on the set's private bid key")
    ap.add_argument("--again", action="store_true", help="allow a second run of a set (only after a crashed run)")
    ap.add_argument("--progress", action="store_true",
                    help="PROGRESS CHECK on the set kept for that purpose (see RUNBOOK): may be run after every batch, "
                         "results go to results_progress_<time>, and the numbers are never published as accuracy")
    args = ap.parse_args()
    PROGRESS_SET = "v7"   # decided Dec 2: v7 tracks progress after every batch; v6 is the one-time final round
    if args.progress and args.set != PROGRESS_SET:
        sys.exit(f"STOP: --progress is only for {PROGRESS_SET}. {args.set} is a one-time held-out round.")
    if args.set == "v5":
        sys.exit("STOP: v5 was moved to the blind dev group on Dec 3 (P28-P29, austin_autotransformer); "
                 "it is no longer held-out. The final round is v6.")
    if args.set == PROGRESS_SET and not args.progress:
        sys.exit(f"STOP: {PROGRESS_SET} is the progress-check set; run it with --progress (its numbers are never published).")

    private = Path(args.private) if args.private else ROOT.parent / "heldout_private" / args.set
    labels = private / f"heldout_{args.set}_labels.csv"
    tags = private / f"heldout_{args.set}_tags.csv"
    if not labels.exists():
        sys.exit(f"No label file: {labels}")

    earlier = [d for d in private.glob("results_*") if (d / "report.txt").exists()
               and not d.name.startswith("results_progress_")]
    if earlier and not args.again and not args.progress:
        sys.exit(f"STOP: held-out {args.set} was already run ({earlier[-1].name}). Each held-out set is used once; "
                 f"if that run crashed before scoring, run again with --again.")

    cache = env_cache_value()
    if cache != "0":
        sys.exit(f"STOP: .env has LLM_CACHE={cache!r}. Put the line LLM_CACHE=0 in .env (the terminal value is "
                 f"ignored), run again, and set it back to 1 afterwards.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    out = private / (f"results_progress_{stamp}" if args.progress else f"results_{stamp}")
    out.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    used = {"set": args.set, "time": stamp, "git_commit": commit,
            "md5_score_py": md5(ROOT / "eval" / "score.py"), "md5_labels": md5(labels), "md5_tags": md5(tags)}
    (out / "run_info.json").write_text(json.dumps(used, indent=2), encoding="utf-8")
    print(f"Held-out {args.set}: commit {commit}, score.py md5 {used['md5_score_py']}, labels md5 {used['md5_labels']}")

    dest = ROOT / "data" / "heldout"
    dest.mkdir(parents=True, exist_ok=True)
    for pdf in private.glob("**/*.pdf"):
        if "results_" in str(pdf):
            continue
        if not (dest / pdf.name).exists():
            shutil.copy2(pdf, dest / pdf.name)

    cmd = [sys.executable, str(ROOT / "eval" / "score.py"), "--labels", str(labels), "--results", str(out), "--run"]
    if tags.exists():
        cmd += ["--tags", str(tags)]
    print("Running S1 on every held-out pair (uses the AI; a few minutes) ...")
    proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    (out / "report.txt").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    print(proc.stdout[-6000:] if proc.stdout else proc.stderr[-3000:])

    s2_line = ""
    if args.s2:
        key = private / f"heldout_{args.set}_s2_key.json"
        if key.exists():
            p2 = subprocess.run([sys.executable, str(ROOT / "eval" / "score_s2_real.py"), "--key", str(key),
                                 "--results", str(out)], cwd=ROOT, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
            (out / "report_s2.txt").write_text(p2.stdout + p2.stderr, encoding="utf-8")
            print(p2.stdout[-4000:] or p2.stderr[-2000:])
            sj = out / f"{key.stem}_summary.json"
            if sj.exists():
                s = json.loads(sj.read_text(encoding="utf-8"))
                s2_line = f"S2 on held-out bids: {s['passed']}/{s['checks']} checks passed"
        else:
            print(f"(no S2 key at {key})")

    summ = out / f"score_summary_{labels.stem}.json"
    if not summ.exists():
        sys.exit(f"No summary written; see {out / 'report.txt'}")
    s = json.loads(summ.read_text(encoding="utf-8"))
    hi = [c for c in s["calibration"] if c["bucket"].startswith("0.9")]
    hi_txt = f"{hi[0]['correct']}/{hi[0]['rows']}" if hi and hi[0]["rows"] else "n/a"
    rec = s.get("deviation_recall")
    print("=" * 72)
    kind = "PROGRESS CHECK, repeatable, never published as accuracy" if args.progress else "held-out"
    print(f"SAFE TO SEND TO PERSON A (overall numbers only, {kind} {args.set}):")
    print(f"  S1 accuracy {s['correct']}/{s['rows']} = {100 * s['accuracy']:.1f}%")
    if s.get("accuracy_answered") is not None:
        print(f"  accuracy on answered rows {s['answered_correct']}/{s['answered_rows']} = "
              f"{100 * s['accuracy_answered']:.1f}% (rows not sent to review and found)")
    print(f"  deviations caught {'n/a' if rec is None else f'{100 * rec:.0f}%'} | false alarms {s['false_alarms']} | "
          f"safe misses {s['safe_misses']} | not found {s['not_found']}")
    print(f"  needs_review rate (labeled rows) {100 * s['needs_review_rate_labeled']:.0f}% | confidence 0.9+ right {hi_txt}")
    # Every pair must be checked: a pair S1 refuses or crashes on is not scored, so the accuracy above would
    # leave its rows out. Such a round never passes (added Dec 1 after held-out v3: 2 of 4 pairs refused).
    p_done, p_all = s.get("pairs_scored"), s.get("pairs_total")
    all_checked = p_done is not None and p_done == p_all
    if p_done is not None:
        print(f"  pairs checked {p_done} of {p_all}" + ("" if all_checked else "  (pairs not checked count as a MISS)"))
    if "needs_review_rate_expected" in s:
        passed = bool(s.get("cutoff_passed")) and all_checked
        print(f"  review rate {100 * s['needs_review_rate_labeled']:.0f}% (answer sheet {100 * s['needs_review_rate_expected']:.0f}%)"
              f" | S1 cutoff {'PASSED' if passed else 'MISSED'}")
    if s2_line:
        print(f"  {s2_line}")
    print(f"  (commit {commit}; scorer md5 {used['md5_score_py'][:8]})")
    print("=" * 72)
    print(f"Everything else (wrong rows, details) stays private in: {out}")


if __name__ == "__main__":
    main()
