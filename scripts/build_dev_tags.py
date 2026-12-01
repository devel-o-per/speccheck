"""Build eval/dev_tags.csv: one edge-case tag per dev label row (Person B).

The tag says WHICH REAL-WORLD SITUATION a row tests, so the score report can show
accuracy per edge case, not only one total. Tags never change a label or a verdict;
eval/dev_labels.csv is not touched.

The tag list and what each tag means live in eval/edge_case_tags.csv (the scorer reads it,
so tags with no rows yet are shown as gaps). Doc refs (S1-x) point to the doc
"SpecCheck - Real-data edge cases (dev study)".

Rules used to pick the ONE main tag per row (the first that fits):
  exception_list > list_count > makes_and_substitution > limit_direction > footnote_condition
  > in_doc_conflict > option_only > bom_selection > multi_model_table > different_type
  > equivalence_judgment > derived_value > unit_or_format > detail_unstated
  > terms_and_warranty > not_stated > plain_value

Usage (repo root):  python scripts/build_dev_tags.py
"""
from __future__ import annotations

import csv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LABELS = ROOT / "eval" / "dev_labels.csv"
VOCAB = ROOT / "eval" / "edge_case_tags.csv"
OUT = ROOT / "eval" / "dev_tags.csv"

# Rows that are not plain_value / not_stated. Everything else is decided by the default below.
TAGS = {
    # P01-P02 VRE (catalog sheets)
    "P01-02": "multi_model_table", "P01-03": "makes_and_substitution", "P01-04": "footnote_condition",
    "P01-05": "equivalence_judgment",
    "P02-02": "multi_model_table", "P02-03": "makes_and_substitution",
    # P03-P06 AIIMS / IITK
    "P03-03": "multi_model_table", "P03-06": "in_doc_conflict", "P03-07": "derived_value",
    "P03-08": "multi_model_table",
    "P04-01": "different_type", "P04-04": "equivalence_judgment", "P04-05": "derived_value",
    "P05-03": "equivalence_judgment", "P05-04": "unit_or_format",
    "P06-03": "equivalence_judgment",
    # P07-P10 transformers
    "P07-01": "different_type", "P07-04": "detail_unstated", "P07-06": "unit_or_format",
    "P08-03": "multi_model_table",
    "P09-01": "different_type", "P09-02": "multi_model_table", "P09-03": "makes_and_substitution",
    "P09-04": "multi_model_table",
    "P10-03": "unit_or_format", "P10-04": "detail_unstated",
    # P11-P12 former held-out v1
    "P11-03": "multi_model_table", "P11-05": "unit_or_format", "P11-09": "option_only",
    "P11-10": "option_only", "P11-12": "detail_unstated",
    "P12-06": "multi_model_table", "P12-08": "option_only", "P12-09": "detail_unstated",
    "P12-10": "option_only",
    # P13-P15 former held-out v2 (P13 is a real configured submittal)
    "P13-01": "bom_selection", "P13-02": "bom_selection", "P13-04": "makes_and_substitution",
    "P13-07": "in_doc_conflict", "P13-08": "bom_selection", "P13-09": "limit_direction",
    "P13-10": "in_doc_conflict", "P13-13": "unit_or_format", "P13-15": "terms_and_warranty",
    "P13-16": "footnote_condition", "P13-17": "bom_selection", "P13-18": "limit_direction",
    "P14-01": "multi_model_table", "P14-04": "makes_and_substitution", "P14-06": "in_doc_conflict",
    "P14-07": "option_only", "P14-08": "limit_direction", "P14-09": "in_doc_conflict",
    "P14-14": "option_only", "P14-15": "option_only", "P14-17": "option_only",
    "P15-04": "makes_and_substitution", "P15-07": "detail_unstated", "P15-08": "footnote_condition",
    "P15-09": "multi_model_table", "P15-10": "different_type", "P15-16": "derived_value",
    "P15-18": "detail_unstated",
    # P16 real SCF spec vs real Cummins DQFAC submittal
    "P16-01": "bom_selection", "P16-02": "bom_selection", "P16-05": "bom_selection",
    "P16-06": "makes_and_substitution", "P16-07": "makes_and_substitution",
    "P16-10": "limit_direction", "P16-11": "limit_direction", "P16-14": "detail_unstated",
    "P16-15": "in_doc_conflict", "P16-21": "different_type", "P16-22": "exception_list",
    "P16-24": "list_count", "P16-25": "exception_list", "P16-26": "list_count",
    "P16-27": "equivalence_judgment", "P16-28": "detail_unstated",
    "P16-29": "makes_and_substitution", "P16-31": "derived_value", "P16-33": "detail_unstated",
    "P16-35": "limit_direction", "P16-36": "terms_and_warranty", "P16-37": "terms_and_warranty",
    "P16-38": "terms_and_warranty",
    # P17-P19 synthetic test specs vs real submittal pages (scripts/build_realpage_pairs.py)
    "P17-03": "bom_selection", "P17-05": "bom_selection", "P17-06": "bom_selection",
    "P17-07": "footnote_condition", "P17-08": "multi_model_table", "P17-09": "bom_selection",
    "P17-10": "bom_selection", "P17-11": "bom_selection", "P17-12": "bom_selection", "P17-13": "bom_selection",
    "P17-14": "referenced_section",
    "P18-01": "in_doc_conflict", "P18-03": "garbled_text", "P18-04": "picture_page", "P18-05": "picture_page",
    "P18-06": "picture_page", "P18-07": "picture_page", "P18-08": "picture_page", "P18-09": "picture_page",
    "P18-10": "picture_page", "P18-11": "negative_line", "P18-12": "picture_page",
    "P19-03": "bom_selection", "P19-05": "bom_selection", "P19-06": "bom_selection", "P19-07": "bom_selection",
    "P19-08": "list_count", "P19-09": "list_count", "P19-10": "list_count", "P19-14": "list_count",
    "P19-15": "referenced_section",
}


def main() -> None:
    vocab = {r["tag"] for r in csv.DictReader(open(VOCAB, encoding="utf-8-sig"))}
    labels = list(csv.DictReader(open(LABELS, encoding="utf-8-sig")))
    ids = {r["case_id"] for r in labels}
    unknown_rows = sorted(set(TAGS) - ids)
    if unknown_rows:
        raise SystemExit(f"TAGS names rows that are not in the labels: {unknown_rows}")
    rows = []
    for r in labels:
        tag = TAGS.get(r["case_id"]) or ("not_stated" if r["expected_verdict"] == "missing" else "plain_value")
        if tag not in vocab:
            raise SystemExit(f"{r['case_id']}: tag '{tag}' is not in {VOCAB.name}")
        rows.append({"case_id": r["case_id"], "edge_case": tag})
    with open(OUT, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["case_id", "edge_case"], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} rows to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
