# Scorer notes (eval/score.py)

**Not frozen yet.** Person B is still extending the evaluation for real-data edge cases. The scorer
is frozen just before the held-out v3/v4 run. Every change is written here with its reason, and a
change is never made to make an output score better.

## Edge-case report (2026-11-30)

- New: `eval/edge_case_tags.csv` (20 edge cases, from the real-data study) and `eval/dev_tags.csv`
  (one tag per dev row, built by `scripts/build_dev_tags.py`; dev_labels.csv is untouched,
  md5 d96fc249792a0568273d6fa72c1480dc). The report prints accuracy per edge case and lists
  edge cases with no label rows. Pairing and scoring are unchanged (P01-P15 still 114/128).
- P01-P16 on 2026-11-30 (A's round-4 files + our P16 run): 134/167. Worst: exception_list 0/2,
  list_count 0/2, makes_and_substitution 6/9 (3 false alarms), limit_direction 4/6 (1 false alarm).
  No rows yet: picture_page, negative_line, referenced_section.

## Dev pairs P17-P19 (2026-11-30)

- 29 new dev rows (196 total): short synthetic test specs against real submittal pages
  (Cummins C150N6 and Cat D200 GC from CSDG, Kohler 600REOZVB from Ellington CT), built and
  quote-checked by `scripts/build_realpage_pairs.py`. They give rows to the edge cases that
  had none: picture_page (6), negative_line, referenced_section (2), garbled_text, plus more
  footnote_condition, multi_model_table, list_count and in_doc_conflict rows.
- New edge-case tag garbled_text (Cat p.6 doubled letters). Report now separates "no label
  rows" from "label rows but no S1 result yet".

## Earlier change (2026-11-30)

- Kept: requirement-name similarity ignores word order ("voltage regulation steady state" =
  "steady-state voltage regulation"). Effect: P16-08 now pairs with R65 (the real deviation).
  The 128 rows of P01-P15 pair exactly as before (checked on Person A's round-4 JSONs).
- Tried and dropped: "a quote that covers the label's whole sentence is never overridden by a
  name match". It fixed P16-30, P16-33 and P16-35 but broke 6 dev pairings (P03-03, P05-02,
  P06-02, P11-02, P11-03, P12-01): in dev, one spec sentence often holds several requirements
  ("4 wire, 415 volt, 50 Hz, neutral grounded ...") and S1 quotes that sentence for each.

Check on Person A's round-4 dev results (out/r4_dev) and the P16 run:

| Scorer | P01-P15 (128 rows) | P16 (39 rows) |
|---|---|---|
| main before (e537c74) | 114/128 | 19/39 |
| with whole-sentence rule | 112/128 (6 wrong pairings) | 20/39 |
| **frozen (word order only)** | **114/128, same pairings** | **20/39** |

## Known pairing limits (read these rows by eye in score_details_*.csv)

- **P16-30** (battery charger UL 1236) pairs with R158 (the Kohler charger model sentence) instead of
  R159 (the UL 1236 sentence). It shows as a false alarm that S1 did not make on the UL 1236 line.
- **P16-33** (remote annunciator) pairs with R187 (finish) instead of R186 (the label's sentence).
- **P16-35** (warranty 5 years or 1,500 hours) pairs with R10; R11 quotes the same sentence and
  is where S1's real false alarm sits (1,500 vs 2,500 hours; rule A3 for Person A).
- **P05-02 / P06-02** (rated voltage 415 V) pair with R12 (transformer voltage ratio): S1 made no
  separate finding for the 415 V system voltage.
- A label whose spec sentence holds several requirements can pair with the wrong one of them.
  "Rows matched by requirement name only" in the report shows how many rows to check by eye.
