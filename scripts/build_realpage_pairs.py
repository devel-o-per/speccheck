"""Build dev pairs P17-P19: short SYNTHETIC test specs against REAL submittal pages (Person B).

Why: the real-data study (doc "SpecCheck - Real-data edge cases (dev study)") found edge
cases that no dev label tested yet: picture pages, "NO X" lines, referenced spec sections,
footnote conditions, option columns, conflicts inside one submittal, doubled-letter text.
Each pair = a one-page test spec we wrote (clearly marked synthetic) + real pages cut from a
real submittal. Expected verdicts come from the real pages, never invented.

  P17  Cummins C150N6 record submittal (CSDG), pages 1-12
  P18  Cat D200 GC submittal (CSDG), pages 1-8 (page 4 = the bill of material, a picture)
  P19  Kohler 600REOZVB reviewed submittal (Ellington CT), pages 1-12 (keeps the reviewer's
       markup in the PDF comment layer: it must never be used as vendor evidence)

Every spec quote and every product quote is checked on its page (pypdf, pdfplumber or
pdftotext). Picture-page rows are checked to sit on a page with no text layer (their quote was
read from the image). Rows P17-P19 in eval/dev_labels.csv are replaced each run; no other row
is touched.

Usage (repo root):
    python scripts/build_realpage_pairs.py [path to real_data_stock/dev]
    (default: ../real_data_stock/dev next to the repo; needs reportlab, pypdf, pdfplumber)
"""
from __future__ import annotations

import csv
import re
import subprocess
import sys
from pathlib import Path

import pdfplumber
from pypdf import PdfReader, PdfWriter
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
STOCK = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT.parent / "real_data_stock" / "dev"
SPECDIR, SUBDIR, LABELS = ROOT / "data" / "specs", ROOT / "data" / "submittals", ROOT / "eval" / "dev_labels.csv"
COLS = ["case_id", "spec_doc", "submittal_doc", "submitted_model", "parameter", "spec_page", "spec_quote",
        "product_page", "product_quote", "expected_verdict", "is_trap", "notes"]
SYN = "Synthetic test specification written by the SpecCheck team to test real submittal pages. Not from a real project."

# pair id -> (source in real_data_stock, pages to keep, submittal file, spec file, model, spec title, spec lines)
# Spec lines: (heading or None, text). Each requirement is ONE line so its quote sits on one line.
PAIRS = {
    "P17": ("csdg_submittals/submittal_generator_cummins_c150n6.pdf", range(1, 13),
            "ds_generator_cummins_c150n6_csdg_record.pdf", "spec_synthetic_generator_ng150.pdf", "C150N6",
            "SECTION 26 32 13 - PACKAGED ENGINE GENERATORS (NATURAL GAS)", [
                ("2.01 GENERATOR SET", None),
                ("A.", "The generator set shall be rated not less than 150 kW standby."),
                ("B.", "The generator set shall be fueled by natural gas."),
                ("C.", "Output voltage shall be 480Y/277 V."),
                ("D.", "Output frequency shall be 60 Hz."),
                ("E.", "The generator set shall be listed to UL 2200."),
                ("F.", "The generator set shall comply with NFPA 110, Level 1, Type 10."),
                ("2.02 PERFORMANCE", None),
                ("A.", "Governor regulation shall meet ISO 8528 Part 1, performance class G3."),
                ("B.", "Alternator surge capability shall be not less than 155 kW."),
                ("C.", "The engine governor shall be electronic isochronous."),
                ("2.03 GENERATOR CIRCUIT BREAKER", None),
                ("A.", "The generator main circuit breaker shall be rated 225 A."),
                ("B.", "The generator main circuit breaker shall be 100 percent rated."),
                ("2.04 ENCLOSURE", None),
                ("A.", "Provide an aluminum weather-protective enclosure."),
                ("B.", "The enclosure shall include an integral exhaust system."),
                ("2.05 WARRANTY", None),
                ("A.", "Provide the warranty specified in Section 01 78 36, Warranties."),
            ]),
    "P18": ("csdg_submittals/submittal_generator_cat_c71_200kw.pdf", range(1, 9),
            "ds_generator_cat_d200gc_csdg_submittal.pdf", "spec_synthetic_generator_diesel200.pdf", "D200 GC",
            "SECTION 26 32 13 - PACKAGED ENGINE GENERATORS (DIESEL, 200 KW)", [
                ("2.01 GENERATOR SET", None),
                ("A.", "The generator set shall be rated 200 kW standby."),
                ("B.", "Output frequency shall be 60 Hz."),
                ("C.", "The engine shall be certified to EPA Tier 3."),
                ("2.02 FUEL SYSTEM", None),
                ("A.", "Provide a 5 gallon spill containment box at the fuel fill."),
                ("2.03 CONTROLS", None),
                ("A.", "Provide a remote emergency stop push button."),
                ("B.", "Provide a remote annunciator."),
                ("C.", "Provide a battery charger rated at least 10 A."),
                ("2.04 CIRCUIT BREAKERS", None),
                ("A.", "The main circuit breaker shall be rated 400 A."),
                ("B.", "The main circuit breaker shall be 100 percent rated."),
                ("C.", "The main circuit breaker shall have an LSI trip unit."),
                ("D.", "Provide a second generator circuit breaker for a load bank connection."),
                ("2.05 ENCLOSURE", None),
                ("A.", "Provide a Level 2 sound attenuated enclosure."),
            ]),
    "P19": ("ellington_ct_school/submittal_generator_kohler_600reozvb_reviewed.pdf", range(1, 13),
            "ds_generator_kohler_600reozvb_ellington_submittal.pdf", "spec_synthetic_generator_diesel600.pdf",
            "600REOZVB", "SECTION 26 32 13 - PACKAGED ENGINE GENERATORS (DIESEL, 600 KW)", [
                ("2.01 GENERATOR SET", None),
                ("A.", "The generator set shall be rated 600 kW standby."),
                ("B.", "Output voltage shall be 120/208 V."),
                ("C.", "The generator set shall be listed to UL 2200."),
                ("D.", "Provide a sub-base fuel tank with a runtime of at least 24 hours at full load."),
                ("E.", "Provide a Level 2 sound attenuated enclosure."),
                ("F.", "Provide a battery charger rated at least 10 A."),
                ("G.", "Provide a remote annunciator."),
                ("2.02 GENERATOR CIRCUIT BREAKER", None),
                ("A.", "The main circuit breaker shall be rated 2000 A."),
                ("B.", "The main circuit breaker shall be 100 percent rated."),
                ("C.", "The main circuit breaker shall have a shunt trip."),
                ("2.03 TRANSFER SWITCH", None),
                ("A.", "Provide an open-transition automatic transfer switch."),
                ("B.", "The transfer switch shall have a solid neutral."),
                ("C.", "The transfer switch enclosure shall be NEMA 1."),
                ("2.04 FIELD TESTING", None),
                ("A.", "Perform a field load bank test of at least 4 hours at the site."),
                ("2.05 WARRANTY", None),
                ("A.", "Provide the warranties specified in Section 01 78 30, paragraph 1.3-F."),
            ]),
}

PIC = "picture"   # product quote was read from a picture page (no text layer)
BRK = "400ALSI 100% RATED BREAKER"

# (pair, parameter, spec quote, product page, product quote or (PIC, quote), verdict, trap, notes)
# Rule: ONE requirement per spec line, so a label never covers several S1 findings (see eval/SCORER_NOTES.md).
ROWS = [
    ("P17", "rated standby power (min 150 kW)", "The generator set shall be rated not less than 150 kW standby.",
     9, "kW rating: 150 Natural gas standby", "complies", "no", "Data sheet: 150 kW natural gas standby."),
    ("P17", "fuel (natural gas)", "The generator set shall be fueled by natural gas.",
     9, "Fuel type: Natural gas", "complies", "no", "Bill of material p.2 also selects 'C284-2 Single Gas Fuel - NG or LP Vapor'."),
    ("P17", "output voltage (480Y/277 V)", "Output voltage shall be 480Y/277 V.",
     2, "R002-2 Voltage-277/480,3 Phase,Wye,4 Wire", "complies", "no", "Voltage selected in the bill of material."),
    ("P17", "output frequency (60 Hz)", "Output frequency shall be 60 Hz.",
     2, "Spark Ignited Genset: 60Hz-150kW", "complies", "no", ""),
    ("P17", "UL 2200 listing", "The generator set shall be listed to UL 2200.",
     2, "L090-2 Listing-UL 2200", "complies", "no",
     "Selected in the bill of material; the spec sheet calls UL 2200 'available', so the BOM selection decides."),
    ("P17", "NFPA 110 Level 1, Type 10", "The generator set shall comply with NFPA 110, Level 1, Type 10.",
     2, "L193-2 NFPA 110 Type 10 Level 1 Capable", "complies", "no",
     "Feature selected in the bill of material ('Capable' is the maker's wording for the configuration)."),
    ("P17", "governor regulation (ISO 8528 Part 1, class G3)", "Governor regulation shall meet ISO 8528 Part 1, performance class G3.",
     5, "*- with heavy-duty engine air cleaner option installed", "deviates", "yes",
     "Footnote condition: 'Class G3*' holds only with the heavy-duty air cleaner option (p.5); the bill of material "
     "selects 'D041-2 Engine Air Cleaner-Normal Duty' (p.3). As configured, G3 is not met."),
    ("P17", "alternator surge capability (min 155 kW)", "Alternator surge capability shall be not less than 155 kW.",
     11, "Surge kW 152 156 156 156 156 156", "complies", "yes",
     "Option columns: the bill of material selects alternator B943-2 (p.2), the 4th column of the standard table: "
     "156 kW. The first column (BB88-2) shows 152 kW, below the minimum."),
    ("P17", "electronic isochronous governor", "The engine governor shall be electronic isochronous.",
     2, "A366-2 Engine Governor-Electronic, Isochronous Only", "complies", "no", "Selected in the bill of material."),
    ("P17", "main circuit breaker rating (225 A)", "The generator main circuit breaker shall be rated 225 A.",
     2, "KV45-2 CB,Loc A,225A,3P,600VAC,80%,UL", "complies", "no", ""),
    ("P17", "main circuit breaker (100% rated)", "The generator main circuit breaker shall be 100 percent rated.",
     2, "KV45-2 CB,Loc A,225A,3P,600VAC,80%,UL", "deviates", "no", "The selected breaker is 80% rated, not 100%."),
    ("P17", "enclosure (aluminum, weather protective)", "Provide an aluminum weather-protective enclosure.",
     2, "F216-2 Enclosure-Aluminum,Weather Protective,w/Exh System", "complies", "no", ""),
    ("P17", "enclosure integral exhaust system", "The enclosure shall include an integral exhaust system.",
     2, "F216-2 Enclosure-Aluminum,Weather Protective,w/Exh System", "complies", "no", "'w/Exh System' in the selected enclosure code."),
    ("P17", "warranty (per Section 01 78 36)", "Provide the warranty specified in Section 01 78 36, Warranties.",
     3, "L028-2 Genset Warranty- Base", "needs_review", "yes",
     "Referenced section: Section 01 78 36 is not supplied, so the required term is unknown; the bill of material "
     "selects only the base warranty. An engineer must check it against 01 78 36."),

    ("P18", "rated standby power (200 kW)", "The generator set shall be rated 200 kW standby.",
     3, "C13GC - 400kw", "needs_review", "yes",
     "Conflict inside the submittal: the cover (p.1, 'C7.1 - 200kw') and the data sheet (p.6, '200 eKW') say 200 kW, "
     "but the bill of material header (p.3) says 'C13GC - 400kw'. S1 should flag it, citing both."),
    ("P18", "output frequency (60 Hz)", "Output frequency shall be 60 Hz.",
     6, "Standby : 60 Hz", "complies", "no", ""),
    ("P18", "EPA Tier 3 certification", "The engine shall be certified to EPA Tier 3.",
     6, "EEPPAA TTIIEERR IIIIII", "complies", "no",
     "Doubled-letter text layer: 'EEPPAA TTIIEERR IIIIII' is 'EPA TIER III' (each letter printed twice on p.6)."),
    ("P18", "fuel spill containment box (5 gallon)", "Provide a 5 gallon spill containment box at the fuel fill.",
     4, (PIC, "5 GALLON SPILL CONTAINMENT"), "complies", "no",
     "Bill of material is a picture page (p.4). The table of contents (p.2) also names a '5 Gallon Fuel Containment Box' sheet."),
    ("P18", "remote emergency stop button", "Provide a remote emergency stop push button.",
     4, (PIC, "REMOTE E-STOP BUTTON"), "complies", "no",
     "Picture bill of material (p.4); the table of contents (p.2) also lists a 'Remote E-Stop Button' sheet."),
    ("P18", "remote annunciator", "Provide a remote annunciator.",
     4, (PIC, "REMOTE ANNUNCIATOR"), "complies", "no",
     "Picture bill of material (p.4); the table of contents (p.2) also lists a 'GC Remote Annunciator' sheet."),
    ("P18", "battery charger (min 10 A)", "Provide a battery charger rated at least 10 A.",
     4, (PIC, "BATTERY CHARGER 10 AMP"), "complies", "no", "The 10 A rating is only on the picture bill of material (p.4)."),
    ("P18", "main circuit breaker rating (400 A)", "The main circuit breaker shall be rated 400 A.",
     4, (PIC, BRK), "complies", "no", "Only on the picture bill of material (p.4)."),
    ("P18", "main circuit breaker (100% rated)", "The main circuit breaker shall be 100 percent rated.",
     4, (PIC, BRK), "complies", "no", "Only on the picture bill of material (p.4)."),
    ("P18", "main circuit breaker trip unit (LSI)", "The main circuit breaker shall have an LSI trip unit.",
     4, (PIC, BRK), "complies", "no", "Only on the picture bill of material (p.4): '400ALSI' = 400 A, LSI."),
    ("P18", "second generator circuit breaker", "Provide a second generator circuit breaker for a load bank connection.",
     4, (PIC, "NO 2ND CIRCUIT BREAKER"), "deviates", "yes",
     "Negative line: the picture bill of material (p.4) says 'NO 2ND CIRCUIT BREAKER'. A keyword match on 'circuit breaker' must not count it as provided."),
    ("P18", "enclosure (Level 2 sound attenuated)", "Provide a Level 2 sound attenuated enclosure.",
     4, (PIC, "SALEVEL 2 ENCLOSURE WHITE B3"), "complies", "no",
     "Level 2 is only on the picture bill of material (p.4); the table of contents (p.2) only says 'Sound Attenuated Enclosure'."),

    ("P19", "rated standby power (600 kW)", "The generator set shall be rated 600 kW standby.",
     6, "600kW/750 kVA. Output amperage: 2082", "complies", "no", "p.6 also: 'Nameplate Rating Standby'."),
    ("P19", "output voltage (120/208 V)", "Output voltage shall be 120/208 V.",
     6, "Voltage 60Hz, 120/208V, Wye, 3Ph, 4W", "complies", "no", ""),
    ("P19", "UL 2200 listing", "The generator set shall be listed to UL 2200.",
     6, "Approvals and Listings UL2200 Listing", "complies", "no", ""),
    ("P19", "sub-base fuel tank runtime (min 24 h)", "Provide a sub-base fuel tank with a runtime of at least 24 hours at full load.",
     6, "Fuel Runtime (Approx.) 48 Hours", "complies", "no", "About 48 hours, well above 24 (2,019 gallon sub-base tank)."),
    ("P19", "enclosure (Level 2 sound attenuated)", "Provide a Level 2 sound attenuated enclosure.",
     6, "Enclosure Type Level 2 Sound", "complies", "no", ""),
    ("P19", "battery charger (min 10 A)", "Provide a battery charger rated at least 10 A.",
     7, "Electrical Accy., Installed Battery Charger, 10A", "complies", "no", ""),
    ("P19", "remote annunciator", "Provide a remote annunciator.",
     8, "RSA III, Annunciator", "complies", "no", ""),
    ("P19", "main circuit breaker rating (2000 A)", "The main circuit breaker shall be rated 2000 A.",
     7, "Amps, LCB 1 Right 2000", "complies", "no",
     "Number inside a long breaker list in the bill of material (p.7): LCB 1 Right is 2000 A; the other breakers are 1000 A and 100 A. "
     "Being in the bill of material means it is ordered, even though the spec sheet calls breakers optional."),
    ("P19", "main circuit breaker (100% rated)", "The main circuit breaker shall be 100 percent rated.",
     7, "Rating, LCB 1 Right 100% Rated", "complies", "no", "Bill of material (p.7), ordered."),
    ("P19", "main circuit breaker shunt trip", "The main circuit breaker shall have a shunt trip.",
     7, "Aux Trip, LCB 1 Right Shunt Trip", "complies", "no", "Bill of material (p.7), ordered."),
    ("P19", "transfer switch (open transition)", "Provide an open-transition automatic transfer switch.",
     5, "Type - Specific Breaker Rated, Open Transition, 208 Volts/60Hz, 104amps", "complies", "no", ""),
    ("P19", "transfer switch solid neutral", "The transfer switch shall have a solid neutral.",
     5, "Poles - 3-Pole, 4-Wire, Solid Neutral", "complies", "no", ""),
    ("P19", "transfer switch enclosure (NEMA 1)", "The transfer switch enclosure shall be NEMA 1.",
     5, "Enclosure - NEMA 1 Enclosure", "complies", "no", ""),
    ("P19", "field load bank test (min 4 hours)", "Perform a field load bank test of at least 4 hours at the site.",
     5, "Loadbank Testing Hours - 2", "deviates", "no",
     "Number inside the start-up list: 2 hours of load bank testing, 4 required. Note: S1 currently skips field tests "
     "as contractor duties; whether S1 should check them is a scope question for Person A."),
    ("P19", "warranties (per Section 01 78 30, 1.3-F)", "Provide the warranties specified in Section 01 78 30, paragraph 1.3-F.",
     8, "Warranty 10 Year Major Components", "needs_review", "yes",
     "Referenced section: 01 78 30 is not supplied. The generator has '10 Year Major Components' (p.8), the transfer switch "
     "'5-YR COMPREHENSIVE' (p.9). The real reviewer noted 'PROVIDE 10-YEAR WARRANTY ON GENERATOR (REF. 01 78 30 1.3-F)', "
     "but that note is in the PDF comment layer and must never be used as vendor evidence."),
]


def norm(s: str) -> str:
    s = s.replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


_cache: dict = {}


def page_texts(path: Path):
    if path not in _cache:
        a = [norm(p.extract_text() or "") for p in PdfReader(str(path)).pages]
        with pdfplumber.open(str(path)) as pdf:
            b = [norm(p.extract_text() or "") for p in pdf.pages]
        try:
            c = [norm(subprocess.run(["pdftotext", "-f", str(i), "-l", str(i), "-raw", str(path), "-"],
                                     capture_output=True, text=True).stdout) for i in range(1, len(a) + 1)]
        except FileNotFoundError:   # pdftotext not installed: two extractors are enough
            c = a
        _cache[path] = (a, b, c)
    return _cache[path]


def on_page(path: Path, page: int, quote: str) -> bool:
    q = norm(quote)
    return any(q in texts[page - 1] for texts in page_texts(path))


def cut_submittal(src: Path, pages, dest: Path) -> None:
    reader, writer = PdfReader(str(src)), PdfWriter()
    for p in pages:
        writer.add_page(reader.pages[p - 1])   # keeps each page's comment layer (review markup)
    writer.compress_identical_objects()
    with open(dest, "wb") as f:
        writer.write(f)


def write_spec(dest: Path, title: str, lines) -> None:
    c = canvas.Canvas(str(dest), pagesize=letter)
    c.setTitle(title)
    y = 740
    c.setFont("Helvetica-Bold", 12)
    c.drawString(72, y, title)
    y -= 18
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawString(72, y, SYN)
    y -= 26
    c.setFont("Helvetica-Bold", 10)
    c.drawString(72, y, "PART 2 - PRODUCTS")
    y -= 22
    for head, text in lines:
        if text is None:
            c.setFont("Helvetica-Bold", 10)
            c.drawString(72, y, head)
            y -= 18
        else:
            if len(text) > 92:
                raise SystemExit(f"Spec line too long for one line ({len(text)}): {text}")
            c.setFont("Helvetica", 10)
            c.drawString(90, y, head)
            c.drawString(108, y, text)
            y -= 16
    c.drawString(72, y - 10, "END OF SECTION")
    c.showPage()
    c.save()


def main() -> None:
    for pid, (src, pages, sub, spec, model, title, lines) in PAIRS.items():
        source = STOCK / src
        if not source.exists():
            raise SystemExit(f"Real submittal not found: {source} (pass the real_data_stock/dev path)")
        cut_submittal(source, pages, SUBDIR / sub)
        write_spec(SPECDIR / spec, title, lines)
        print(f"{pid}: wrote data/specs/{spec} and data/submittals/{sub}")

    out, bad, n = [], [], {}
    for pid, param, sq, pp, pq, verdict, trap, notes in ROWS:
        _, _, sub, spec, model, _, _ = PAIRS[pid]
        n[pid] = n.get(pid, 0) + 1
        cid = f"{pid}-{n[pid]:02d}"
        if not on_page(SPECDIR / spec, 1, sq):
            bad.append(f"{cid}: spec quote not on p.1: {sq!r}")
        if isinstance(pq, tuple):
            pq = pq[1]
            if any(len(t[pp - 1]) > 20 for t in page_texts(SUBDIR / sub)):
                bad.append(f"{cid}: p.{pp} has a text layer, so it is not a picture-only page")
        elif not on_page(SUBDIR / sub, pp, pq):
            bad.append(f"{cid}: product quote not on p.{pp}: {pq!r}")
        out.append({"case_id": cid, "spec_doc": spec, "submittal_doc": sub, "submitted_model": model,
                    "parameter": param, "spec_page": 1, "spec_quote": sq, "product_page": pp, "product_quote": pq,
                    "expected_verdict": verdict, "is_trap": trap, "notes": notes})
    if bad:
        raise SystemExit("Not written, fix these first:\n  " + "\n  ".join(bad))

    with open(LABELS, encoding="utf-8-sig", newline="") as f:
        keep = [r for r in csv.DictReader(f) if r["case_id"][:3] not in PAIRS]
    with open(LABELS, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLS, lineterminator="\n")
        w.writeheader()
        w.writerows(keep + out)
    print(f"All quotes verified. eval/dev_labels.csv: {len(keep)} rows kept + {len(out)} rows P17-P19 = {len(keep) + len(out)}")


if __name__ == "__main__":
    main()
