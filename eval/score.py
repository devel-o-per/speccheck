"""SpecCheck scoring script: compares S1 results with the expected answers.

Answer key : eval/dev_labels.csv (or eval/heldout_labels.csv)
S1 results : out/<spec_stem>__<submittal_stem>.compliance.json (ComplianceReport, from schemas.py)

Usage (from the repo root):
    python eval/score.py                                   # dev labels, results in out/
    python eval/score.py --pairs P01,P02                   # only some test pairs
    python eval/score.py --labels eval/heldout_labels.csv  # held-out run (once)
    python eval/score.py --run                             # first run S1 for each pair, then score
    python eval/score.py --tags eval/dev_tags.csv          # tag file (default: <labels>_tags.csv if present)

How a label row is matched to an S1 finding (same test pair only):
    1. Same spec page, and the evidence overlaps: after lowercasing and keeping only
       letters and digits, the label quote and the requirement's quote or value text
       contain one another or share 30+ characters, or both name the same model code
       (e.g. C60D6C). If several findings overlap, the closest requirement name wins.
       Exception: if that name fits poorly and another finding's name fits clearly
       better (>= 0.7), the other finding is used.
    2. Otherwise, the same model code or standard name (e.g. 'UL 2200') on any page.
    3. Otherwise, the most similar requirement name: >= 0.6 on the same page, >= 0.8
       on any other page.
    Names must share at least half their key words, so 'efficiency' never pairs with
    'frequency'. A label row with no match counts as wrong ("not_found": S1 missed it).
    Rows matched by name only are counted in the report, so they can be checked by eye.
    Findings that no label row points to are not scored (they only count in the
    "needs_review rate, all findings" line).

Scoring rules:
    - A row is correct only when S1's verdict equals the expected verdict.
    - Expected "deviates" but S1 said "needs_review" is a "safe miss": not correct,
      but reported separately, because a human still sees it.
    - Test pairs with no result file are skipped and listed (they do not count).

Edge-case tags (optional): a CSV with case_id + edge_case (or tag), e.g. eval/dev_tags.csv.
    The report then shows accuracy per edge case. eval/edge_case_tags.csv lists every known
    edge case, so cases with no label rows yet are shown as gaps. Tags never change a score.

Outputs: a printed report, plus two files in the results folder:
    score_details_<labels>.csv  (one line per label row: expected, got, how matched)
    score_summary_<labels>.json (the headline numbers, for the README and deck)
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VERDICTS = ["complies", "deviates", "missing", "needs_review"]
REQUIRED_COLUMNS = ["case_id", "spec_doc", "submittal_doc", "submitted_model", "parameter",
                    "spec_page", "spec_quote", "product_page", "product_quote",
                    "expected_verdict", "is_trap", "notes"]
DOC_FOLDERS = ["data/specs", "data/submittals", "data/heldout"]
BUCKETS = [(0.0, 0.5), (0.5, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.0001)]
QUOTE_MIN_SHARED = 30      # characters shared by two quotes to count as "overlapping"
QUOTE_MIN_CONTAINED = 8    # a contained quote must be at least this long
PARAM_MIN_RATIO = 0.6     # requirement names this similar can pair on the same page
PARAM_ANY_PAGE = 0.8      # ... or on any page
PARAM_OVERRIDE = 0.7      # a name this close beats a quote match whose name fits poorly
WORD_MIN_OVERLAP = 0.5    # share of key words two names must have in common
CODE_TOKEN_SCORE = 20     # overlap score for a shared model code on the same page


# --------------------------------------------------------------------------- helpers

def norm(text: str) -> str:
    """Lowercase, keep only letters and digits."""
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def clean_param(text: str) -> str:
    """'voltage regulation (max 2%)' -> 'voltage regulation'."""
    return re.sub(r"\(.*?\)", "", text or "").strip().lower()


def quote_overlap(a: str, b: str) -> int:
    """Strength of overlap between two quotes: 0 none, else a score (bigger = better)."""
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return 0
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= QUOTE_MIN_CONTAINED and short in long_:
        return 10_000 + len(short)
    m = SequenceMatcher(None, na, nb, autojunk=False).find_longest_match(0, len(na), 0, len(nb))
    return m.size if m.size >= QUOTE_MIN_SHARED else 0


STOPWORDS = {"of", "and", "the", "a", "an", "for", "to", "in", "at", "per", "on", "with", "or", "by"}


def _words(text: str) -> set[str]:
    """Key words of a requirement name: lowercase, no stopwords, plural 's' removed."""
    out = set()
    for w in re.findall(r"[a-z0-9]+", clean_param(text)):
        if w in STOPWORDS:
            continue
        if len(w) > 3 and w.endswith("s"):
            w = w[:-1]
        out.add(w)
    return out


def param_ratio(a: str, b: str) -> float:
    """Similarity of two requirement names (0-1). Names that share too few key words
    score 0, so 'alternator efficiency' never pairs with 'alternator frequency'."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb or len(wa & wb) / len(wa | wb) < WORD_MIN_OVERLAP:
        return 0.0
    # word order must not matter: 'voltage regulation steady state' is the same name as
    # 'steady-state voltage regulation', so also compare the key words sorted
    return max(SequenceMatcher(None, clean_param(a), clean_param(b)).ratio(),
               SequenceMatcher(None, " ".join(sorted(wa)), " ".join(sorted(wb))).ratio())


UNIT_VALUE = re.compile(r"^\d+(kw|kva|kv|v|hz|a|ka|mva|va|w|mm|cm|m|db|dba|ph|rpm|hp|ah|vdc|vac|c|f|s|min|hr|hrs|yr|ft|in|lb|kg|gal|l)$")
STANDARD_ID = re.compile(r"\b(UL|IEC|NEMA|IEEE|ANSI|NFPA|ASTM|BS|EN|IS)\s?(\d[\dA-Za-z.\-]*)")


def code_tokens(text: str) -> set[str]:
    """Identifiers: model codes with letters and digits mixed (e.g. 'c60d6c') and
    standard names (e.g. 'UL 2200' -> 'ul2200', 'IEC 60076-1' -> 'iec60076-1')."""
    text = text or ""
    tokens = {t for t in re.findall(r"[a-z0-9]+", text.lower())
              if len(t) >= 4 and re.search(r"[a-z]", t) and re.search(r"[0-9]", t)
              and not UNIT_VALUE.match(t)}  # '60kw', '120v', '50hz' are values, not codes
    tokens |= {(a + b).lower().rstrip(".-") for a, b in STANDARD_ID.findall(text)}
    return tokens


def find_doc(name: str) -> Path | None:
    for folder in DOC_FOLDERS:
        p = ROOT / folder / name
        if p.exists():
            return p
    return None


def result_path(results_dir: Path, spec_doc: str, submittal_doc: str) -> Path:
    return results_dir / f"{Path(spec_doc).stem}__{Path(submittal_doc).stem}.compliance.json"


# --------------------------------------------------------------------------- loading

def load_labels(path: Path) -> list[dict]:
    if not path.exists():
        sys.exit(f"Label file not found: {path}")
    # utf-8-sig also accepts a file that was re-saved with a byte-order mark
    with open(path, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            sys.exit(f"{path.name} is missing columns: {', '.join(missing)}")
        rows = [{k: (v or "").strip() for k, v in r.items()} for r in reader]
    problems = []
    for r in rows:
        if r["expected_verdict"] not in VERDICTS:
            problems.append(f"{r['case_id']}: unknown verdict '{r['expected_verdict']}'")
        if not r["spec_page"].isdigit():
            problems.append(f"{r['case_id']}: spec_page is not a number")
    if problems:
        sys.exit("Label file problems:\n  " + "\n  ".join(problems))
    return rows


def load_report(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if "findings" not in data:
        raise ValueError(f"{path.name} has no 'findings' list (is it a ComplianceReport?)")
    return data


def run_s1(spec_doc: str, submittal_doc: str, model: str, out_file: Path) -> None:
    """Run Person A's S1 for one pair and save the report where the scorer expects it."""
    sys.path.insert(0, str(ROOT))
    from speccheck.s1_compliance import check_submittal  # Person A's code
    spec, sheet = find_doc(spec_doc), find_doc(submittal_doc)
    if not spec or not sheet:
        raise FileNotFoundError(f"cannot find {spec_doc if not spec else submittal_doc} in {DOC_FOLDERS}")
    report = check_submittal(str(spec), str(sheet), model or None)
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(report.model_dump(mode="json"), f, indent=2, ensure_ascii=False)


# --------------------------------------------------------------------------- matching

def evidence_overlap(label: dict, req: dict) -> int:
    """How well a label's spec quote fits one requirement on the same page.
    Looks at the requirement's quote AND its value text (the AI often quotes only part
    of a sentence and puts the key detail, e.g. 'Subpart IIII', in the value)."""
    cit = req.get("citation") or {}
    best = max(quote_overlap(label["spec_quote"], cit.get("quote", "")),
               quote_overlap(label["spec_quote"], req.get("value_text") or ""))
    if not best:
        shared = code_tokens(label["spec_quote"]) & code_tokens(
            f"{cit.get('quote', '')} {req.get('value_text') or ''}")
        if shared:
            best = CODE_TOKEN_SCORE
    return best


_PERCENT_UNITS = {"%", "percent", "pct"}
_VALUE_WITH_UNIT = re.compile(r"(?<![\d.])\d+(?:[.,]\d+)?\s*-?\s*(?:%|[a-z]+)")


def value_in_name(name: str, req: dict) -> bool:
    """True if the requirement's own value with its unit is written in the label's name,
    e.g. name 'main line circuit breaker (100% rated)' and value 100, unit '%'.
    Needs a unit, so a bare number such as '3' never decides a pairing, and the name must hold
    exactly one number with a unit: a name such as '400 A, 480 V, service entrance' covers several
    requirements, so a value in it says nothing about which one the label is about."""
    if len(_VALUE_WITH_UNIT.findall((name or "").lower())) != 1:
        return False
    value, unit = req.get("value"), (req.get("unit") or "").strip().lower()
    if value is None or not unit:
        return False
    try:
        v = float(value)
    except (TypeError, ValueError):
        return False
    num = str(int(v)) if v == int(v) else f"{v:g}"
    units = "|".join(re.escape(u) for u in (_PERCENT_UNITS if unit in _PERCENT_UNITS else {unit}))
    return re.search(rf"(?<![\d.]){re.escape(num)}(?:\.0+)?\s*-?\s*(?:{units})(?![a-z])", (name or "").lower()) is not None


def _numbers(text) -> set:
    return {x.replace(",", "") for x in re.findall(r"\d[\d,]*(?:\.\d+)?", str(text or ""))}


def _carries_named_numbers(name: str, req: dict) -> bool:
    """True if the requirement's own numbers (value, value text) all appear in the label's name."""
    own = _numbers(req.get("value_text"))
    if req.get("value") is not None:
        v = float(req["value"])
        own.add(str(int(v)) if v == int(v) else f"{v:g}")
    return bool(own) and own <= _numbers(name)


def match_finding(label: dict, findings: list[dict]):
    """Return (finding, method) for one label row, or (None, 'not_found')."""
    page = int(label["spec_page"])

    # 1. same page + overlapping evidence; among those, the closest requirement name wins
    #    (one spec sentence can hold several requirements, e.g. kW, V and Hz)
    by_quote, by_quote_key = None, None
    for f in findings:
        req = f.get("requirement") or {}
        if (req.get("citation") or {}).get("page") != page:
            continue
        ov = evidence_overlap(label, req)
        # Rule 4 (2026-12-02): a short quote (too short for the normal overlap test) that sits inside
        # the label's sentence still counts when the finding carries the one value the label names
        # (P23-05: "(95kv BIL)" with 95 kV for "HV BIL (95 kV)").
        if not ov and value_in_name(label["parameter"], req):
            short = norm((req.get("citation") or {}).get("quote", ""))
            if len(short) >= 4 and short in norm(label["spec_quote"]):
                ov = 10_000 + len(short)
        if ov:
            ratio = round(param_ratio(label["parameter"], req.get("parameter", "")), 2)
            # shared key words break ties between names that are both below the
            # similarity bar (e.g. 'rated voltage' vs 'operating voltage' / 'frequency')
            shared = len(_words(label["parameter"]) & _words(req.get("parameter", "")))
            # A quote that contains the label's quote (or sits inside it) beats one that only
            # shares a stretch of words; then a requirement whose own value and unit appear in
            # the label's name (e.g. '100%' vs '400 A' in one sentence) beats a sibling from the
            # same sentence. Added 2026-12-01 for P17-11 / P20-13, see eval/SCORER_NOTES.md.
            key = (ov >= 10_000, value_in_name(label["parameter"], req), ratio, shared, ov)
            if by_quote_key is None or key > by_quote_key:
                by_quote, by_quote_key = f, key

    # 2. the same model code or standard name (e.g. 'UL 2200') on any page: the AI
    #    often cites a standard from the spec's standards list instead of the
    #    sentence the label quotes
    by_code, by_code_key = None, None
    label_codes = code_tokens(label["spec_quote"]) | code_tokens(label["parameter"])
    if by_quote is None and label_codes:
        for f in findings:
            req = f.get("requirement") or {}
            cit = req.get("citation") or {}
            shared = label_codes & code_tokens(f"{cit.get('quote', '')} {req.get('value_text') or ''}")
            if shared:
                ratio = round(param_ratio(label["parameter"], req.get("parameter", "")), 2)
                key = (len(shared), ratio, cit.get("page") == page)
                if by_code_key is None or key > by_code_key:
                    by_code, by_code_key = f, key

    # 3. most similar requirement name: same page needs >= 0.6, another page >= 0.8
    by_name, by_name_key = None, None
    for f in findings:
        req = f.get("requirement") or {}
        ratio = round(param_ratio(label["parameter"], req.get("parameter", "")), 2)
        same_page = (req.get("citation") or {}).get("page") == page
        if ratio >= PARAM_ANY_PAGE or (same_page and ratio >= PARAM_MIN_RATIO):
            key = (ratio, same_page)
            if by_name_key is None or key > by_name_key:
                by_name, by_name_key = f, key

    # 4. an evidence match wins, unless its name fits poorly and a finding elsewhere has
    #    a clearly matching name (S1 took the requirement from another sentence or page).
    #    On the label's own page the usual same-page bar (PARAM_MIN_RATIO) is enough:
    #    S1 often quotes only a short piece (e.g. '65° C rise') that is too short to
    #    count as quote overlap, while a sibling requirement from the same sentence does.
    if by_quote is not None:
        quote_ratio = by_quote_key[2]
        override = None
        # Tried 2026-11-30 and dropped: "a quote covering the label's whole sentence is never
        # overridden". It fixed P16-30/33/35 but broke 6 dev pairings (P03-03, P05-02, P06-02,
        # P11-02, P11-03, P12-01), because a dev sentence such as "4 wire, 415 volt, 50 Hz" holds
        # several requirements and S1 quotes it for each. Known pairing limits are listed in
        # eval/SCORER_NOTES.md.
        # Rule 5 (2026-12-02): when the matched quote IS the label's quote, word for word, and that
        # finding's own numbers are the ones the label names, the name override may only pick a finding
        # that also quotes that sentence (P24-01/P25-04: "12470 GRD Y/7200 VOLTS" must not be replaced by
        # the taps sentence). A table row of numbers quoted by a sibling column (P24-15, P11-03) does not
        # qualify, because that sibling's value is not the one the label names.
        bq = by_quote.get("requirement") or {}
        exact = (norm((bq.get("citation") or {}).get("quote", "")) == norm(label["spec_quote"])
                 and _carries_named_numbers(label["parameter"], bq))
        if quote_ratio < PARAM_MIN_RATIO:
            for f in findings:
                req = f.get("requirement") or {}
                if exact and evidence_overlap(label, req) < 10_000:
                    continue
                # Rule 3 (2026-12-01): when the quote match carries the one value the label names
                # (e.g. 100 % for "(100% rated)"), a finding with another value cannot override it by
                # name (P17-11: "rated 225 A" must not replace "100 percent rated").
                if by_quote_key[1] and not value_in_name(label["parameter"], req):
                    continue
                r = round(param_ratio(label["parameter"], req.get("parameter", "")), 2)
                same_page = (req.get("citation") or {}).get("page") == page
                bar = PARAM_MIN_RATIO if same_page else PARAM_OVERRIDE
                if r >= bar and r > quote_ratio and (override is None or r > override[0]):
                    override = (r, f)
        if override:
            return override[1], "parameter"
        return by_quote, "page+quote"
    if by_code is not None:
        return by_code, "code"
    if by_name is not None:
        return by_name, "parameter"
    return None, "not_found"


# --------------------------------------------------------------------------- scoring

def pct(a: int, b: int) -> str:
    return f"{100 * a / b:5.1f}%" if b else "   n/a"


def load_tags(path: Path | None) -> dict[str, str]:
    """case_id -> edge-case tag, from a CSV with a 'case_id' column and an 'edge_case' or 'tag' column."""
    if not path or not path.exists():
        return {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    col = "edge_case" if rows and "edge_case" in rows[0] else "tag"
    return {r["case_id"].strip(): (r.get(col) or "").strip() for r in rows if r.get("case_id")}


def load_vocab(path: Path) -> list[str]:
    """Every known edge-case tag, in the order of eval/edge_case_tags.csv."""
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return [r["tag"].strip() for r in csv.DictReader(f) if r.get("tag")]


def score(labels: list[dict], results_dir: Path, details_path: Path, summary_path: Path,
          labels_name: str, tags: dict[str, str] | None = None, vocab: list[str] | None = None,
          blind: bool = False) -> dict:
    tags, vocab = tags or {}, vocab or []
    pairs = defaultdict(list)
    for r in labels:
        pairs[r["case_id"][:3]].append(r)

    rows_out, skipped, blocked, all_findings = [], [], 0, Counter()
    model_warnings = []
    for pair_id, rows in sorted(pairs.items()):
        spec_doc, sheet_doc = rows[0]["spec_doc"], rows[0]["submittal_doc"]
        path = result_path(results_dir, spec_doc, sheet_doc)
        if not path.exists():
            skipped.append(f"{pair_id} (no file {path.name})")
            continue
        try:
            report = load_report(path)
        except (ValueError, json.JSONDecodeError) as e:
            skipped.append(f"{pair_id} (unreadable: {e})")
            continue
        findings = report.get("findings") or []
        blocked += int((report.get("counts") or {}).get("citations_blocked", 0) or 0)
        all_findings.update(f.get("verdict") for f in findings)
        want = rows[0]["submitted_model"]
        got = report.get("model_number") or ""
        if want and norm(want) != norm(got):
            model_warnings.append(f"{pair_id}: labels expect model '{want}', report says '{got or 'none'}'")

        for r in rows:
            f, method = match_finding(r, findings)
            got_v = f.get("verdict") if f else "not_found"
            conf = (f.get("gate") or {}).get("confidence") if f else None
            rows_out.append({
                "case_id": r["case_id"], "pair": pair_id, "parameter": r["parameter"],
                "edge_case": tags.get(r["case_id"], ""),
                "is_trap": r["is_trap"].lower() == "yes",
                "expected": r["expected_verdict"], "got": got_v,
                "correct": got_v == r["expected_verdict"],
                "safe_miss": r["expected_verdict"] == "deviates" and got_v == "needs_review",
                "confidence": conf, "match": method,
                "matched_req_id": (f.get("requirement") or {}).get("req_id", "") if f else "",
                "matched_quote": ((f.get("requirement") or {}).get("citation") or {}).get("quote", "") if f else "",
            })

    n = len(rows_out)
    correct = sum(r["correct"] for r in rows_out)
    per = {}
    for v in VERDICTS:
        tp = sum(r["expected"] == v and r["got"] == v for r in rows_out)
        exp = sum(r["expected"] == v for r in rows_out)
        pred = sum(r["got"] == v for r in rows_out)
        per[v] = {"expected": exp, "predicted": pred, "correct": tp,
                  "recall": tp / exp if exp else None, "precision": tp / pred if pred else None}
    false_alarms = [r for r in rows_out if r["got"] == "deviates" and r["expected"] != "deviates"]
    safe_misses = [r for r in rows_out if r["safe_miss"]]
    not_found = [r for r in rows_out if r["got"] == "not_found"]
    traps = [r for r in rows_out if r["is_trap"]]
    nr_labeled = sum(r["got"] == "needs_review" for r in rows_out)
    total_findings = sum(all_findings.values())

    calib = []
    with_conf = [r for r in rows_out if isinstance(r["confidence"], (int, float))]
    for lo, hi in BUCKETS:
        b = [r for r in with_conf if lo <= r["confidence"] < hi]
        calib.append({"bucket": f"{lo:.1f}-{min(hi, 1.0):.1f}", "rows": len(b),
                      "correct": sum(x["correct"] for x in b),
                      "avg_confidence": sum(x["confidence"] for x in b) / len(b) if b else None})

    # accuracy on answered rows: rows where S1 gave its own verdict (complies, deviates or missing), i.e. it
    # did not send the row to a person and did not miss the requirement. Shows what the Evidence Gate does.
    answered = [r for r in rows_out if r["got"] in ("complies", "deviates", "missing")]
    answered_ok = sum(r["correct"] for r in answered)
    marked_complies = sum(r["expected"] == "deviates" and r["got"] == "complies" for r in rows_out)

    if blind:
        # BLIND validation group (a held-out round moved to dev without being run): totals only.
        # No rows, no pair names, no details file, so the group stays a fair test of generalisation.
        line = "-" * 72
        print()
        print(line)
        print(f"BLIND group  |  {labels_name}  |  {datetime.now():%Y-%m-%d %H:%M}  |  totals only")
        print(line)
        if not n:
            print(f"No result files for the blind group (pairs skipped: {len(skipped)}).")
            return {}
        print(f"Pairs scored   : {len(pairs) - len(skipped)} of {len(pairs)}   |   label rows scored: {n}")
        print(f"ACCURACY                          {correct}/{n}  = {pct(correct, n)}")
        print(f"Accuracy on answered rows         {answered_ok}/{len(answered)}  = {pct(answered_ok, len(answered))}")
        print(f"needs_review rate, labeled rows   {nr_labeled}/{n} = {pct(nr_labeled, n)}"
              f"   (answer sheet {pct(per['needs_review']['expected'], n)})")
        print(f"Real deviations marked complies   {marked_complies}   |   false alarms {len(false_alarms)}")
        print(line)
        summary = {"labels": labels_name, "blind": True, "time": datetime.now().isoformat(timespec="seconds"),
                   "pairs_scored": len(pairs) - len(skipped), "pairs_total": len(pairs), "rows": n,
                   "correct": correct, "accuracy": correct / n,
                   "answered_rows": len(answered), "answered_correct": answered_ok,
                   "accuracy_answered": answered_ok / len(answered) if answered else None,
                   "needs_review_rate_labeled": nr_labeled / n,
                   "needs_review_rate_expected": per["needs_review"]["expected"] / n,
                   "deviations_marked_complies": marked_complies, "false_alarms": len(false_alarms)}
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        with open(summary_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)
        return summary

    # ---------------------------------------------------------------- printed report
    line = "-" * 72
    print(line)
    print(f"SpecCheck score  |  {labels_name}  |  {datetime.now():%Y-%m-%d %H:%M}")
    print(line)
    if not n:
        print("No test pair had a result file, so there is nothing to score.")
        for s in skipped:
            print(f"  skipped: {s}")
        print(f"Expected result files in: {results_dir}")
        return {}
    print(f"Pairs scored   : {len(pairs) - len(skipped)} of {len(pairs)}   |   label rows scored: {n}")
    for s in skipped:
        print(f"  skipped: {s}")
    for w in model_warnings:
        print(f"  WARNING model: {w}")
    print()
    print(f"ACCURACY                     {correct}/{n}  = {pct(correct, n)}")
    print(f"Accuracy on answered rows    {answered_ok}/{len(answered)}  = {pct(answered_ok, len(answered))}"
          f"   (rows S1 did not send to review and did find)")
    d = per["deviates"]
    print(f"Deviations caught (recall)   {d['correct']}/{d['expected']}  = {pct(d['correct'], d['expected'])}")
    print(f"False alarms (said deviates, was not)   {len(false_alarms)}")
    print(f"Safe misses (deviates -> needs_review)  {len(safe_misses)}")
    print(f"Requirements S1 did not find (not_found) {len(not_found)}")
    by_name = sum(r["match"] == "parameter" for r in rows_out)
    print(f"Rows matched by requirement name only    {by_name}   (check 'match' in the details file)")
    print(f"needs_review rate, labeled rows   {nr_labeled}/{n} = {pct(nr_labeled, n)}")
    print(f"needs_review rate, all findings   {all_findings['needs_review']}/{total_findings} = "
          f"{pct(all_findings['needs_review'], total_findings)}")
    print(f"Citations blocked by the Evidence Gate   {blocked}")
    print(f"Trap cases correct            {sum(t['correct'] for t in traps)}/{len(traps)}")
    print()
    # ---- the agreed cutoff, one line per rule (DATA_STOCK_PLAN / RUNBOOK); review rate added Dec 1:
    # S1 must not send far more rows to a human than the answer sheet says truly need one
    exp_nr = per["needs_review"]["expected"]
    dev_missed_as_complies = sum(r["expected"] == "deviates" and r["got"] == "complies" for r in rows_out)
    hi = [c for c in calib if c["bucket"].startswith("0.9")]
    hi_ok = (not hi or not hi[0]["rows"]) or hi[0]["correct"] / hi[0]["rows"] >= 0.90
    dev_exp, dev_ok_n = per["deviates"]["expected"], per["deviates"]["correct"]
    dev_ok = (dev_exp == 0) or (dev_ok_n >= dev_exp - 1 if dev_exp < 5 else dev_ok_n / dev_exp >= 0.70)
    review_ok = nr_labeled / n <= exp_nr / n + 0.10
    cutoff = [("accuracy >= 70%", correct / n >= 0.70, f"{pct(correct, n)}"),
              ("deviations caught >= 70% (under 5: miss at most 1)", dev_ok, f"{dev_ok_n}/{dev_exp}"),
              ("no real deviation marked complies", dev_missed_as_complies == 0, f"{dev_missed_as_complies} marked complies"),
              ("confidence 0.9+ right >= 90%", hi_ok,
               f"{hi[0]['correct']}/{hi[0]['rows']}" if hi and hi[0]["rows"] else "no rows"),
              ("review rate <= answer sheet + 10 points", review_ok,
               f"S1 {pct(nr_labeled, n)} vs answer sheet {pct(exp_nr, n)}")]
    print("CUTOFF CHECK")
    for name, ok, val in cutoff:
        print(f"  {'PASS' if ok else 'FAIL'}  {name:<52} {val}")
    print(f"  => {'ROUND PASSES (S1)' if all(ok for _, ok, _ in cutoff) else 'ROUND MISSES (S1)'}")
    print()
    print("Per verdict        expected  predicted  correct   recall  precision")
    for v in VERDICTS:
        p = per[v]
        print(f"  {v:<14} {p['expected']:>8} {p['predicted']:>10} {p['correct']:>8}   "
              f"{pct(p['correct'], p['expected'])}   {pct(p['correct'], p['predicted'])}")
    print()
    print("Calibration        rows  correct  share correct  avg confidence")
    for c in calib:
        avg = f"{c['avg_confidence']:.2f}" if c["avg_confidence"] is not None else " n/a"
        print(f"  {c['bucket']:<14} {c['rows']:>6} {c['correct']:>8}   {pct(c['correct'], c['rows'])}"
              f"          {avg}")
    if len(with_conf) < n:
        print(f"  ({n - len(with_conf)} rows have no confidence: not found by S1)")
    print()
    per_pair = defaultdict(lambda: [0, 0])
    for r in rows_out:
        per_pair[r["pair"]][0] += r["correct"]
        per_pair[r["pair"]][1] += 1
    print("Per pair: " + "   ".join(f"{p} {c}/{t}" for p, (c, t) in sorted(per_pair.items())))
    per_case = {}
    if tags:
        for r in rows_out:
            c = per_case.setdefault(r["edge_case"] or "(no tag)", {"rows": 0, "correct": 0, "false_alarms": 0,
                                                                   "safe_misses": 0, "not_found": 0})
            c["rows"] += 1
            c["correct"] += r["correct"]
            c["false_alarms"] += r["got"] == "deviates" and r["expected"] != "deviates"
            c["safe_misses"] += r["safe_miss"]
            c["not_found"] += r["got"] == "not_found"
        print()
        print("Per edge case (worst first)   rows  correct   share  false alarms  safe misses  not found")
        for name, c in sorted(per_case.items(), key=lambda kv: (kv[1]["correct"] / kv[1]["rows"], -kv[1]["rows"])):
            print(f"  {name:<26} {c['rows']:>6} {c['correct']:>8}  {pct(c['correct'], c['rows'])}"
                  f"  {c['false_alarms']:>12} {c['safe_misses']:>12} {c['not_found']:>10}")
        labeled = {tags.get(r["case_id"], "") for r in labels}
        no_rows = [v for v in vocab if v not in labeled]
        no_results = [v for v in vocab if v in labeled and v not in per_case]
        if no_results:
            print("  Label rows exist but no S1 result was scored for them: " + ", ".join(no_results))
        if no_rows:
            print("  No label rows yet (S1 is not tested on these): " + ", ".join(no_rows))
    wrong = [r for r in rows_out if not r["correct"]]
    if wrong:
        print()
        print("Wrong rows (expected -> got, how matched):")
        for r in wrong:
            tag = "  TRAP" if r["is_trap"] else ""
            tag += "  SAFE MISS" if r["safe_miss"] else ""
            case = f"  <{r['edge_case']}>" if r["edge_case"] else ""
            print(f"  {r['case_id']}  {r['expected']} -> {r['got']}  [{r['match']}]  {r['parameter']}{tag}{case}")
    print(line)
    print(f"Details: {details_path}")

    # ---------------------------------------------------------------- files
    details_path.parent.mkdir(parents=True, exist_ok=True)
    with open(details_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)
    summary = {
        "labels": labels_name, "time": datetime.now().isoformat(timespec="seconds"),
        "pairs_scored": len(pairs) - len(skipped), "pairs_total": len(pairs), "skipped": skipped,
        "rows": n, "correct": correct, "accuracy": correct / n,
        "answered_rows": len(answered), "answered_correct": answered_ok,
        "accuracy_answered": answered_ok / len(answered) if answered else None,
        "deviation_recall": per["deviates"]["recall"], "false_alarms": len(false_alarms),
        "safe_misses": len(safe_misses), "not_found": len(not_found),
        "needs_review_rate_labeled": nr_labeled / n,
        "needs_review_rate_expected": per["needs_review"]["expected"] / n,
        "cutoff": {name: ok for name, ok, _ in cutoff}, "cutoff_passed": all(ok for _, ok, _ in cutoff),
        "needs_review_rate_all_findings": all_findings["needs_review"] / total_findings if total_findings else None,
        "citations_blocked": blocked,
        "traps_correct": sum(t["correct"] for t in traps), "traps_total": len(traps),
        "per_verdict": per, "calibration": calib, "per_edge_case": per_case,
        "edge_cases_without_rows": [v for v in vocab if tags and v not in {tags.get(r["case_id"], "") for r in labels}],
        "edge_cases_without_results": [v for v in vocab if tags and v not in per_case
                                       and v in {tags.get(r["case_id"], "") for r in labels}],
    }
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary


# --------------------------------------------------------------------------- main

def main() -> None:
    try:  # never crash on a console that cannot print a character
        sys.stdout.reconfigure(errors="replace")
    except AttributeError:
        pass
    ap = argparse.ArgumentParser(description="Score SpecCheck S1 results against the label file.")
    ap.add_argument("--labels", default="eval/dev_labels.csv", help="label CSV (default: eval/dev_labels.csv)")
    ap.add_argument("--results", default="out", help="folder with *.compliance.json (default: out)")
    ap.add_argument("--pairs", default="", help="only these pairs, e.g. P01,P02")
    ap.add_argument("--run", action="store_true", help="run S1 for each pair first (uses the AI quota)")
    ap.add_argument("--tags", default="", help="edge-case tag CSV (default: <labels stem with _tags>.csv if present)")
    args = ap.parse_args()

    labels_path = Path(args.labels)
    if not labels_path.is_absolute():
        labels_path = ROOT / labels_path
    results_dir = Path(args.results)
    if not results_dir.is_absolute():
        results_dir = ROOT / results_dir

    labels = load_labels(labels_path)
    if args.pairs:
        wanted = {p.strip().upper() for p in args.pairs.split(",") if p.strip()}
        labels = [r for r in labels if r["case_id"][:3].upper() in wanted]
        if not labels:
            sys.exit(f"No label rows for pairs: {args.pairs}")

    if args.run:
        done = set()
        for r in labels:
            key = (r["spec_doc"], r["submittal_doc"])
            if key in done:
                continue
            done.add(key)
            out_file = result_path(results_dir, *key)
            print(f"Running S1: {key[0]} vs {key[1]} (model: {r['submitted_model'] or 'none'}) ...")
            try:
                run_s1(key[0], key[1], r["submitted_model"], out_file)
            except Exception as e:  # keep going with the other pairs
                print(f"  FAILED: {type(e).__name__}: {e}")
                if out_file.exists():
                    print(f"  NOTE: scoring the older result file {out_file.name} for this pair")

    if args.tags:
        tags_path = Path(args.tags) if Path(args.tags).is_absolute() else ROOT / args.tags
        if not tags_path.exists():
            sys.exit(f"Tag file not found: {tags_path}")
    else:
        tags_path = labels_path.with_name(labels_path.stem.replace("_labels", "_tags") + ".csv")
    tags = load_tags(tags_path)
    vocab = load_vocab(ROOT / "eval" / "edge_case_tags.csv")
    if tags:
        print(f"Edge-case tags: {tags_path.name} ({len(tags)} rows)")

    stem = labels_path.stem
    blind = labels_path.name.lower().startswith("blind_")   # eval/blind_labels.csv: totals only
    score(labels, results_dir, results_dir / f"score_details_{stem}.csv",
          results_dir / f"score_summary_{stem}.json", labels_path.name, tags, vocab, blind=blind)


if __name__ == "__main__":
    main()
