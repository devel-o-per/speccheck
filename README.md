# SpecCheck

Procurement checks for electrical equipment purchases, built as specialist agents for Amber (Kaya AI Grand Challenge, Edition 2, Track 03: Vertical Agents, Students division).

Before awarding an equipment order, a procurement team has to answer three questions. Does each vendor's submitted product meet the specification? Are the bids comparable? Will the equipment arrive on time? Today an engineer answers them by reading hundreds of pages of specs, data sheets and bids. SpecCheck reads the same documents and answers each question with a citation (document, page and exact quote) for every finding. Anything it cannot confirm goes to a human review queue instead of being guessed.

| Agent | Question | Output |
| --- | --- | --- |
| S1: Spec and submittal compliance | Does the submitted product meet each requirement? | One verdict per requirement (complies, deviates, missing or needs review), with a confidence score and quotes from both documents |
| S2: Bid leveling | What does each bid really cost and include? | Leveled prices, lead times, exclusions, unpriced items and cost risks, each cited to the bid |
| S3: Delivery risk | Will the equipment arrive before it is needed? | Expected delivery as a date range against the schedule's need-by date |
| Coordinator | Which vendor should get the award, and why? | A recommendation plus the Ripple Check |

**Live demo:** [speccheck-kaya.streamlit.app](https://speccheck-kaya.streamlit.app). Saved results open instantly; "Run live" calls Claude Haiku 5.5 (about $0.02 per run) with a key stored in the host's settings, not in this repository.

**Ripple Check.** A deviation found by S1 is followed into the bid comparison and the delivery date. A cheaper bid with a non-compliant product needs a resubmittal, which adds weeks and may make the equipment late. The team sees what a "small" exception costs in money and days, with every step cited.

## Quick start (about 5 minutes, no API key needed)

Requires Python 3.12 or newer. The commands are for Windows; on macOS or Linux use `source venv/bin/activate` and `cp`.

```bat
git clone https://github.com/devel-o-per/speccheck.git
cd speccheck
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Then try it without a key:

| What | Command | What you should see |
| --- | --- | --- |
| Demo app | `python -m streamlit run app.py` | Saved package reviews (compliance, bids, delivery risk, Ripple Check, review queue) in the browser. If Streamlit asks for an email, press Enter. |
| Unit tests | `python -m pytest -q` | All tests pass |
| MCP server check | `python scripts\mcp_smoke_test.py` | Talks to the server over MCP, like Claude Desktop does, and lists the five tools and the documents |

To run the agents live (the app's "Run live" button, the MCP tools and the evaluation scripts), add a Claude API key to `.env`:

```
LLM_PROVIDER=anthropic
CLAUDE_API_KEY=<your key>
LLM_MODEL=claude-haiku-5-5
LLM_CACHE=1
```

The variable is `CLAUDE_API_KEY` (not `ANTHROPIC_API_KEY`). `.env` is git-ignored. `LLM_CACHE=1` reuses earlier answers, so repeating a run on the same documents is free.

## Using SpecCheck from Amber or Claude Desktop (MCP)

`mcp_server.py` exposes the agents as MCP tools:

| Tool | Inputs | What it does |
| --- | --- | --- |
| `check_submittal` | spec, submittal, optional model | S1 on one submittal |
| `level_bids` | spec, list of bids | S2 |
| `assess_delivery_risk` | spec, bids, schedule, optional submittal log | S3 |
| `review_package` | spec, submittals, bids, schedule, optional submittal log | S1 + S2 + S3, recommendation and Ripple Check |
| `list_documents` | none | Lists the documents in `data/` |

Documents can be given as full paths or as file names inside `data/`. Every call is written to an audit log.

To connect Claude Desktop, add this to its MCP config (Settings > Developer > Edit Config), with full paths on your machine:

```json
{
  "mcpServers": {
    "speccheck": {
      "command": "D:\\path\\to\\speccheck\\venv\\Scripts\\python.exe",
      "args": ["D:\\path\\to\\speccheck\\mcp_server.py"]
    }
  }
}
```

Restart Claude Desktop and ask, for example: "Use SpecCheck to list the documents, then review the Riverside illustrative package."

## How it works

1. **Reading.** Specs and submittals are read as PDF text. Picture and drawing pages are read with Claude vision (up to 40 pages per document). Pages that were not read are listed, and nothing is concluded "missing" from a page that was not read. Bids can be PDF, Excel (`.xlsx`) or a `.zip`; an unreadable bid is reported, never guessed.
2. **Extraction.** The AI lists the checkable requirements of the spec and the stated facts of the submittal, each with its page and quote.
3. **Judgement.** The AI matches requirements to facts. Code then compares numbers and units, handles minimum and maximum limits, and checks for negations ("not included"), options versus standard equipment, and pages that contradict each other.
4. **Evidence Gate.** Every quote is checked against the PDF text. Findings with an unverified quote, low confidence or a judgement call (equivalent products, calculated values, conditions in footnotes) go to the review queue, with the reason stated.
5. **Bids and delivery.** S2 levels the bids, S3 compares lead times with the schedule, and the coordinator combines them into the recommendation and the Ripple Check.

## Cost and response time

All agents use Claude Haiku 5.5 (`claude-haiku-5-5`): $0.10 per million input tokens and $0.50 per million output tokens for prompts under 100,000 tokens. Measured per MCP tool on the illustrative Riverside package, nothing reused, on a Windows laptop:

| MCP tool | Input | AI calls | Tokens (in / out) | Cost (USD) | Time |
| --- | --- | --- | --- | --- | --- |
| `check_submittal` | 1 spec + 1 data sheet | 5-6 | ~23k / ~10k | ~$0.007 | ~31 s |
| `level_bids` | 3 bids (compliance results reused) | 4 | ~12k / ~5k | ~$0.004 | ~18 s |
| `assess_delivery_risk` | 3 bids + schedule + submittal log | 4 | ~12k / ~5k | ~$0.004 | ~18 s |
| `review_package` | full package (S1 for 3 products, then S2, S3, coordinator) | 18 | ~67k / ~27k | ~$0.020 | ~88 s |

The sample documents are short. A real submittal of 100+ pages costs more: one real specification and submittal pair took 117 AI calls and about $0.24. Repeated calls on the same documents reuse saved answers and cost nothing. Package reports record their own model, calls, tokens, cost and time in `meta`.

## Results

SpecCheck was tested on documents it never saw during development: two real generator projects (real specifications with the vendors' real submittals, 47 labelled requirements) and nine real vendor bids from one public purchase. The test set was kept outside the repository and run once on the submitted version (tag `s1-r3c`).

| Measure | Result |
| --- | --- |
| S1 accuracy, all labelled requirements | 42.6% (20 of 47) |
| S1 accuracy on the requirements it decided itself (not sent to review) | 68.8% (11 of 16) |
| Real deviations marked "complies" | 0 |
| Real deviations flagged | 1 of 4 as "deviates"; the other 3 were sent to review, none was passed as compliant |
| False alarms | 1 |
| Share sent to human review | 43% (answer sheet: 30%) |
| S2 bid checks passed | 20 of 26 |

In practice, SpecCheck is safe but cautious on unfamiliar documents. It passed no real deviation as compliant and cites every finding, but it sends more items to review than a human engineer would, and it misses some requirements when reading the spec. Its accuracy is below our 70% target; the next steps below are aimed at that gap.

Notes: answers vary between runs because the model's output is not deterministic, so small test sets can move by several points. Two answer-sheet rows were corrected for consistency before the run; with the original sheet, S1 accuracy is 38.3%. The answer sheets and scoring scripts are in `eval/`, and every document is listed in [DATA_SOURCES.md](DATA_SOURCES.md).

## Known limits and next steps

| Limit | Next step |
| --- | --- |
| The judge compares an extracted list of facts, so it can confuse a catalog option with the ordered configuration, or a value for one component with another. | Page-based judging: the AI reads the submittal pages that mention each item and must quote the line it used. A prototype (`S1_JUDGE=pages`, off by default) was more accurate on a validation set but raised more false alarms, so it is not enabled yet. Next: combine it with the existing code safety checks. |
| A value can be matched to a different quantity with the same unit (for example a heater's kW compared with the generator's kW rating). | Check that the matched fact describes the same component as the requirement, using the page-based judge. |
| Requirements written as commands without "shall" ("Provide ..."), items in lettered lists and requirements in brackets are sometimes not extracted. | Read requirements by the spec's structure (sections, list items), not only by keywords. |
| A single model answer varies between runs. | Ask the model more than once and send disagreements to review. |
| Calculated values (for example run time from tank size and fuel rate) and equivalence calls go to review. | Simple, cited calculations done by code. |
| Some PDFs print words without spaces; family catalogs list many models on one page. | Better text repair and model-row selection. |
| Old binary Excel bids (`.xls`) are reported as unreadable. | Add an `.xls` reader. |
| When S1 splits a spec sentence into several checks, the scorer pairs an answer-sheet row with only one of them, which can under-count caught deviations. | Pair by value as well as by sentence (see `eval/SCORER_NOTES.md`). |
| The Ripple Check (bids, delivery, award) is shown on illustrative bids and schedules. We found no public package with real bids, a real schedule and real submittals for the same equipment; the real bids we have are in the held-out test set and cannot be shown. | Run it on a real procurement package from a project team (Procore submittal log and P6 schedule export). |
| The resubmittal delay after a deviation is an assumed range (6 to 12 weeks), labeled as an assumption in the app. | Learn it from the project's own submittal log history. |
| Tested on three equipment types (generators, transformers, switchgear) and on US and India spec styles. | Add equipment types one at a time, each with its own labelled test set. |
| The hosted demo runs saved results and live runs with our key; the MCP tools run locally (Claude Desktop) and need your own Claude API key. | Host the MCP server with its own key, so Amber can call it without a local install. |

## Evaluation (reproducing the numbers)

| What | Command |
| --- | --- |
| S1 on the development set | `python eval\score.py --run` |
| S1 on selected pairs | `python eval\score.py --run --pairs P13,P16` |
| S2 on real City of Austin bids | `python eval\score_s2_real.py` |
| S2 and S3 on the synthetic VRE bids | `python eval\score_s2s3.py` |

`eval/score.py` reports accuracy, deviations caught, real deviations marked compliant, false alarms, confidence calibration, results per edge case and the share sent to review. Answer sheets are written from the documents, never from SpecCheck output, and every quote in them is checked against its page. Files marked "synthetic" (in the file name and on every page) are used for demos and debugging only, never for accuracy.

## Data and rights

`data/` holds public specifications, submittals and bids, plus clearly marked synthetic files for the demo. The origin of every file is listed in [DATA_SOURCES.md](DATA_SOURCES.md). The public documents are included unchanged, without charge, only so that results can be reproduced and checked. Copyright remains with the original publishers and owners. If you hold the rights to a file and want it removed, please open an issue and we will replace it with a link.

## Repository layout

```
speccheck/        agents (S1, S2, S3, coordinator), PDF and Excel readers, citations, review queue, LLM client
schemas.py        shared data formats
mcp_server.py     MCP server
app.py            Streamlit demo app
samples/          saved results shown by the app (no API key needed)
data/             specs, submittals, bids, schedules
eval/             answer sheets and scoring scripts
scripts/          run, build and check scripts
tests/            unit tests (pytest)
```

## Team

- **Suraj Kumar** (Indian Institute of Technology Madras): agents (S1, S2, S3, coordinator), PDF reading, citations, LLM client.
- **Krishna Kumari** (Indian Institute of Technology Madras): data and evaluation, MCP server, demo app, documentation and pitch.
