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

- 41 new dev rows (208 total; first built as 29 rows, see the rebuild note below): short synthetic test specs against real submittal pages
  (Cummins C150N6 and Cat D200 GC from CSDG, Kohler 600REOZVB from Ellington CT), built and
  quote-checked by `scripts/build_realpage_pairs.py`. They give rows to the edge cases that
  had none: picture_page (6), negative_line, referenced_section (2), garbled_text, plus more
  footnote_condition, multi_model_table, list_count and in_doc_conflict rows.
- Rebuilt the same day, after one baseline S1 run and before any tuning: version 1 had spec lines
  holding several requirements (e.g. "225 A, 3-pole, ... 100 percent rated"). S1 splits such a line
  into several findings and the scorer pairs the label with one of them, so S1's correct 80% vs 100%
  deviation (R15) was scored against the 225 A finding. Rule now: ONE requirement per synthetic spec
  line. Verdicts still come only from the real pages. Baseline v1 results kept in out/old_p17_19/.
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

## S2 on real bids and the held-out runner (2026-11-30)

- `eval/score_s2_real.py` + `eval/s2_real_keys/austin_multitap.json`: S2 on 7 real City of Austin bids
  (IFB 2200 MLJ1026REBID, multi-tap transformer; files in data/bids/austin_multitap/, spec
  data/specs/spec_transformer_us_austin_multitap.pdf). Checks per bid: read, price, lead time in weeks,
  no invented price for the unreadable scan; plus the real awardee (PulseMAC). Keys may also ask for
  "incomplete" (NO BID lines flagged) and "must_mention" (e.g. freight added to the invoice).
- `scripts/run_heldout.py --set v3` / `--set v4 --s2`: the only way to run a held-out set. Stops unless
  .env has LLM_CACHE=0, records commit + md5s, keeps all details in the private folder and prints only
  the overall numbers that may be sent to Person A.
