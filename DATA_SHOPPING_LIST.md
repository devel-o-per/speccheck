# Data shopping list (Person B, Day 1)

Goal by tonight: real, public, text-based PDFs in `data/`, each logged in `DATA_SOURCES.md`.

**Rules**
- Text-based PDFs only (you can select/copy text). Skip scanned images.
- Download from the official publisher's site. Save the URL and download date.
- Never edit a real document. Never invent a model number.
- File names: `<type>_<equipment>_<region>_<short>.pdf`, e.g. `spec_generator_us_ufgs.pdf`, `sub_generator_us_<maker>-<model>.pdf`

## 1. Specs (US style)
- Source: public US government guide specifications, e.g. **UFGS on wbdg.org**, Division 26 (electrical).
- Find the sections for: **diesel generator sets**, **transformers**, **switchgear / switchboards**.
- Confirm the exact section numbers yourself when downloading. Target: 1 per equipment type (3 total).

## 2. Specs (Indian style)
- Source: public Indian government specifications, e.g. **CPWD General Specifications for Electrical Works** (cpwd.gov.in), parts covering **substations / transformers / switchgear** and **DG sets**.
- Confirm exact documents and parts yourself. Target: 1 per equipment type where available.

## 3. Submittals (real product data sheets)
- Source: manufacturers' official product pages (technical data sheet / spec sheet PDFs).
- Per equipment type, get **4 to 5 data sheets from different manufacturers**, mixing:
  - products that should roughly match our specs,
  - at least one 60 Hz / US-market product and one 50 Hz / IEC-market product (for the 480 V vs 415 V demo case),
  - at least one oddly formatted sheet (dense tables, two columns) to toughen the agent.
- Target: 12 to 15 data sheets total.

## 4. Held-out set (do not open while building)
- Put 1 extra spec + 3 extra data sheets in `data/heldout/`. Nobody tunes on these. Used once on Day 6.

## 5. Log every file in DATA_SOURCES.md
| File | Type | Equipment | Region | Publisher | URL | Downloaded |
| --- | --- | --- | --- | --- | --- | --- |
