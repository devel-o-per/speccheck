# SpecCheck

Specialist procurement agents for **Amber**, built for the Kaya AI Grand Challenge (Edition 2, Track 03: Vertical Agents, Students division).

SpecCheck reads the documents of an equipment purchase (the specification, the vendors' submittals and the bids) and answers three questions a procurement team asks before an award:

| Agent | Question | Output |
| --- | --- | --- |
| **S1 – Spec & Submittal Compliance** | Does the submitted product meet each spec requirement? | One verdict per requirement: complies, deviates, missing or needs review, with a confidence score and cited quotes from both documents |
| **S2 – Bid Leveling** | Are the bids comparable, and what is each one really offering? | Leveled prices, lead times, exclusions, escalation and conflicts, each cited to the bid |
| **S3 – Delivery Risk** | Will the equipment arrive in time? | Expected delivery against the schedule's need-by date, as a range when the bid is vague |
| **Coordinator** | What should we award, and why? | A package review: recommendation plus the **Ripple Check** |

**Ripple Check:** a deviation found by S1 is followed into the award decision (S2) and the delivery date (S3), so the team sees what a "small" exception costs in money and days, with every step cited.

**What it reads:** specs and submittals as PDF, including picture and drawing pages (read with Claude vision, up to 40 pages per document; any page not read is listed in the result, and no finding is concluded "missing" from a page that was not read). In a drawing package covering several products, only the submitted model's pages are used. Bids can be PDF, Excel (`.xlsx`) or a `.zip` of bids; one unreadable bid never stops the others, it is reported as "could not read". Old `.xls` files are reported as unreadable.

**Evidence Gate:** every finding must carry a citation (document, page and exact quote) that is checked against the PDF text before it is shown. Findings that fail the check, have low confidence or need an engineer's judgment go to a human review queue instead of being presented as answers. Assumptions are labelled and shown as ranges.

## MCP tools (for Amber)

`mcp_server.py` exposes the agents as MCP tools:

| Tool | Inputs | What it does |
| --- | --- | --- |
| `check_submittal` | spec, submittal, optional model | Runs S1 on one submittal |
| `level_bids` | spec, list of bids | Runs S2 |
| `assess_delivery_risk` | spec, bids, schedule, optional submittal log | Runs S3 |
| `review_package` | spec, submittals, bids, schedule, optional log | Runs the coordinator: S1 + S2 + S3, recommendation and Ripple Check |
| `list_documents` | – | Lists the documents in `data/` |

Document paths can be given as full paths or as file names inside `data/`.

### Connecting to Claude Desktop (or any MCP client)

Add SpecCheck to the client's MCP config (Claude Desktop: Settings → Developer → Edit Config), using full paths on your machine:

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

Restart the client, then ask for example: "Use SpecCheck to list the documents, then review the Riverside illustrative package."

## Setup (Windows)

Python 3.12 or newer (tested on 3.14). If `python` is not found, use `py -3.14 -m venv venv` in the first line.

```bat
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Then open `.env` and set:

```
LLM_PROVIDER=anthropic
CLAUDE_API_KEY=<your key>
LLM_MODEL=claude-haiku-5-5
LLM_CACHE=1
```

Notes:

- The key variable is `CLAUDE_API_KEY`. `.env` is git-ignored; never commit it.
- `LLM_PROVIDER` can also be `gemini` or `nvidia` with their own keys (see `.env.example`).
- `LLM_CACHE=1` reuses earlier AI answers so repeated runs are free. Set `LLM_CACHE=0` for held-out runs.

On macOS or Linux, use `source venv/bin/activate` and `cp` instead of `copy`. After pulling new changes, run `pip install -r requirements.txt` again.

**What works without an API key:** the unit tests and the demo app with its saved samples.
**What needs `CLAUDE_API_KEY`:** "Run live" in the app, the agents themselves (`eval\score.py --run`, `scripts\run_illustrative_package.py`) and the MCP tools that run S1, S2 or S3.

## Running

| What | Command |
| --- | --- |
| Unit tests | `venv\Scripts\python.exe -m pytest -q` |
| Demo app (Streamlit) | `venv\Scripts\python.exe -m streamlit run app.py` (if it asks for an email on first run, just press Enter) |
| MCP server | `venv\Scripts\python.exe mcp_server.py` |
| MCP check (free) | `venv\Scripts\python.exe scripts\mcp_smoke_test.py` |
| MCP check (runs all agents) | `venv\Scripts\python.exe scripts\mcp_smoke_test.py --full` |
| Illustrative demo package | `venv\Scripts\python.exe scripts\run_illustrative_package.py` |

Runs that use the AI cost a few cents each. Results are written to `out/` (git-ignored).

### Model, cost and time per run

All published numbers use **Claude Haiku 5.5** (`claude-haiku-5-5`) at $0.10 per million input tokens and $0.50 per million output tokens (prompts under 100,000 tokens). Package reports (`review_package`) record their model, AI calls, tokens, cost and time in `meta`; a run that reuses saved answers shows 0 calls and $0.

| Run | AI calls | Tokens (in / out) | Cost | Time |
| --- | --- | --- | --- | --- |
| Full package review (S1 on 3 submittals + S2 on 3 bids + S3 + coordinator), Riverside illustrative, nothing reused (two measured runs, Dec 2) | 17–21 | 54,451–69,469 / 26,409–34,776 | $0.019–$0.024 | 85–109 s |
| Package step only (S2 + S3 + coordinator, S1 reused), Riverside illustrative, 3 bids | 4 | 11,810 / 5,054 | $0.0037 | 19.5 s |
| Package step only, VRE, 4 bids | 5 | 28,017 / 9,164 | $0.0074 | 38.5 s |
| S1 check, VRE generator spec vs Cummins C60D6C data sheet (145 findings), no cache | 18 | 121,565 / 49,319 | $0.037 | 81 s (4 calls in parallel) |

## Evaluation

| What | Command |
| --- | --- |
| S1 on the dev set (run, then score) | `venv\Scripts\python.exe eval\score.py --run` |
| S1 on some pairs only | `venv\Scripts\python.exe eval\score.py --run --pairs P13,P16` |
| S2 + S3 on the synthetic VRE bids | `venv\Scripts\python.exe eval\score_s2s3.py` |
| S2 on real City of Austin bids | `venv\Scripts\python.exe eval\score_s2_real.py` |
| Held-out round (once per round) | `venv\Scripts\python.exe scripts\run_heldout.py --set <round> --s2` |

`eval/score.py` reports accuracy, deviations caught, confidence calibration, results per edge-case tag and a **cutoff check**. A round passes S1 only if:

- accuracy is at least 70%;
- at least 70% of real deviations are caught (with fewer than 5 deviations, at most 1 missed);
- no real deviation is marked "complies";
- answers given with confidence 0.9 or higher are right at least 90% of the time;
- the share sent to human review is at most 10 points above the answer sheet's share.

S2 must reach at least 95% of its checks and S3 100%.

### Honesty rules

- Labels are written from the documents, never from SpecCheck output, and every quote is checked against its page.
- Held-out sets are kept outside this repository and run **once**. A round that misses the target moves into the dev set and is not used for the reported score again.
- Only held-out results are reported as accuracy. Synthetic data (marked "synthetic" in file names and on every page) is used for demos and bug-finding only.

See [DATA_SOURCES.md](DATA_SOURCES.md) for every document, its origin and how the labels were made.

## Repository layout

```
speccheck/        agents: S1, S2, S3, coordinator, PDF reader, citations, review queue, LLM client
schemas.py        shared data formats (frozen)
mcp_server.py     MCP server for Amber
app.py            Streamlit demo app
data/             specs, submittals, bids, schedules (public documents + labelled synthetic files)
eval/             answer sheets, edge-case tags, scoring scripts
scripts/          build, run and check scripts
tests/            unit tests (pytest)
out/              run results (git-ignored)
```

## Team

- **Person A** – AI core: S1/S2/S3 logic, coordinator, PDF reading, citations, units, LLM client.
- **Person B** – data, evaluation, MCP server, demo app, docs and pitch.
