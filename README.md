# SpecCheck

Specialist procurement agents for Amber (Kaya AI Grand Challenge, Track 03).

## Setup (Day 1)
```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env             # then paste your Gemini API key
pytest -q                        # schema tests should pass
python scripts/day1_check.py data/specs/<spec>.pdf <page>
```
