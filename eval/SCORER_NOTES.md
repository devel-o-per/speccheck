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

## Pairing fix for sentences with two requirements (2026-12-01, before any held-out run)

Reported by Person A: in dev P17-11 and illustrative P20-13, S1's percent-rating finding was correctly
"deviates", but the label paired with the amps finding from the same breaker sentence ("complies").

- **P17-11** ("main circuit breaker (100% rated)"): the label's quote is exactly R12's quote ("...shall be
  100 percent rated."), while R11 only shares the opening words ("...shall be rated 225 A."). The matcher
  ranked by name similarity first, and the parenthesis in the label name is ignored, so R11 won.
  **Rule 1:** among same-page quote matches, a quote that contains the label's quote (or sits inside
  it) now beats one that only shares a stretch of words.
- **P20-13** ("main line circuit breaker 400 A, 100% rated"): both S1 findings quote the whole sentence,
  so no quote rule can choose. The row covered two requirements with different answers.
  **Label split** (same spec sentence, no new spec line, PDFs unchanged byte for byte): P2x-13 is now
  "main line circuit breaker (100% rated)" (verdicts unchanged: A deviates, B and C comply) and new rows
  P20-23 / P21-23 / P22-23 "main line circuit breaker rating (400 A)" (complies for all three vendors).
  Illustrative labels: 66 -> 69 rows (complies 55 -> 58; 57 after the P20-12 change below). Built by scripts/build_illustrative_package.py.
  **Rule 2:** among same-page quote matches, a requirement whose own value and unit appear in the label's
  name wins (value 100, unit % <-> "(100% rated)"). It applies only when the label name holds exactly
  one number with a unit, so combined rows such as "transfer switch 400 A, 480 V, service entrance rated"
  or "output 480/277 V, 3 phase, 4 wire, 60 Hz" keep their old pairing.

Checked on all saved results before changing the file (B's out/all16 + P17-P19, out/illustrative):
dev pairings changed on 3 of 208 rows, each to the sibling the label names: P08-03 (2500 kVA row instead
of 75 kVA; verdict unchanged), P17-11 (now the 100%-rated finding), P18-04 (5-gallon box capacity instead
of the fill location). Illustrative: no pairing changed before the split; after it P20-13 pairs with the
100%-rated finding. No other row moved.

## Illustrative P20-12 relabelled (2026-12-01): complies -> needs_review

Reason: consistency with the dev rule used for P15-16 (a fuel runtime worked out from the tank size, only just
above the 24 h minimum, is confirmed by a reviewer). P20-12: 360 gal / 14.2 gal/h = 25.4 h, only 6% above 24 h,
and 360 gal is not stated as usable capacity. The label had been written as "complies" without applying that
rule. P21-12 (Vendor B, larger margin) stays complies. Illustrative counts: complies 57, needs_review 3.


## Rule 3 and the KBS bid key (2026-12-01 evening, before held-out round 1)

- **Rule 3 (P17-11 on Person A's fresh3o):** rule 1 picked R12 ("...shall be 100 percent rated.", the label's
  exact sentence), but R12's name ("generator main circuit breaker rating percentage") scored 0.59 against the
  label name, just under the 0.6 bar, so the name override replaced it with R11 ("...shall be rated 225 A.",
  name 0.70). New rule: when the quote match carries the one value the label names (100 % for "(100% rated)"),
  the name override may only pick a finding that carries that value too. Checked on all saved results (208 dev rows,
  69 illustrative): pairing changes on 3 dev rows, each to the finding that quotes the label's exact sentence
  and value: P03-05 (93.5 %, verdict unchanged), P09-04 (6.25 %, verdict unchanged), P16-26 (two 4.8 kW unit
  heaters: now the rating finding, deviates as labelled). Illustrative: no change. A's P17-11 case (R11 vs R12,
  rebuilt from his message) now pairs with R12.
- **KBS bid (eval/s2_real_keys/austin_multitap.json):** the key said "unreadable" (no text layer, OCR failed).
  Read by eye from the page images on Dec 1: the scan is upside down; p.1 is the City price form with a
  handwritten unit price, extended price and subtotal of $149,900 and "238 days" in the delivery field
  (238 / 7 = 34 weeks); p.2 has company name "KBS". The same file attaches a supplier quotation (p.3) showing
  $144,000.00 with "Freight Terms: FCA Factory". The key now expects $149,900 (the offered price on the
  City's form, also on the City bid tabulation) and 34 weeks. Changed from the documents, not from S2 output.

## Label decisions after v3 moved to dev (2026-12-02, questions from Person A)

All four changes apply the written labelling rule (Nov 28: (1) not mentioned -> missing; (2) not one clear
value, i.e. only an option, pages disagree, key detail unstated ... -> needs_review). Each was checked on the
document, not on S1 output. Dev counts now: complies 139, deviates 37, missing 41, needs_review 62.

- **P16-17** deviates -> needs_review (tag in_doc_conflict). The label used only p.85 (Cummins: "2,230 US usable
  gallon"). The same submittal's enclosure drawings say otherwise: drawing index p.71 lists 18-0393-4 as
  "2,330 USEABLE US GALLON UL 142 FUEL TANK", revision 1 "FUEL TANK USEABLE VOLUME REVISED TO 2,330 USG"
  (Feb 6, 2025), checked on the rendered page (no text layer). Pages disagree -> needs_review.
- **P24-16** missing -> needs_review (detail_unstated): the nameplate is shown; the maximum short-circuit current
  line is not.
- **P25-02** missing -> needs_review (detail_unstated): the core is shown ("CUT STACK CORE"); the steel grade is not.
- **P25-09** missing -> needs_review (option_only): HV fusing appears only as an optional feature.
- **Choice lists (no change, policy confirmed):** a standard-feature line that lists alternatives including the
  required one ("55, 65 or 75 C", "Mineral Oil or FR3", "Loop or Radial feed", "Up to 35 kV Delta or Wye")
  -> complies, as in dev P05-02 ("up to 600 VAC"), P15-02 ("480V & 600V") and P16-16 ("208/240/480 Volts").
  Anything marked optional / available / extra cost / in an "Available" column -> needs_review (P11-10, P12-08).

## Rules 4 and 5 (2026-12-02, before held-out round 2; P23-05, P24-01, P25-04 from Person A's batch-3 replay)

- **Rule 4:** a quote too short for the normal overlap test (under 8 letters and digits) still counts as evidence
  when it sits inside the label's sentence and the finding carries the one value the label names.
  P23-05 "HV BIL (95 kV)": R7 quotes "(95kv BIL)" with 95 kV, so it now beats R6 (the whole HV sentence, 12,470 V).
- **Rule 5:** when the matched finding quotes the label's sentence word for word and its own numbers are the ones the
  label names, the name override may only choose a finding that also quotes that sentence.
  P24-01 / P25-04 "high voltage (12470 GrdY/7200 V)": R3 quotes "12470 GRD Y/7200 VOLTS" (value text 12470 / 7200),
  so the taps sentence (R12) can no longer replace it. A table row of numbers quoted by a sibling column does not
  qualify (checked: P24-15, P25-10, P11-03 keep their pairing).
- Checked on every saved result set in out/ (533 row checks, 9 folders) plus out/for_b (A's P23-P25 files):
  pairings change on 6 dev rows, 0 illustrative rows. The 3 named rows above, plus the 3 "known pairing limits"
  listed earlier in this file, which now pair as those notes said they should: P16-30 -> R159 (the UL 1236
  sentence), P16-33 -> R186 (the label's sentence), P16-35 -> R11 (where S1's real 1,500 vs 2,500 h false alarm
  sits). Dev correct rows on those saved results: 205 -> 207.
