"""Build and machine-verify dev labels P16 (Southcentral Foundation VNPCC spec vs the
real Cummins DQFAC submittal for the same project). Every quote must be found on its
stated page by at least one extractor (pypdf, pdfplumber, pdftotext -raw)."""
import csv
import re
import subprocess
import sys
from pathlib import Path

import pdfplumber
from pypdf import PdfReader

SPECDIR, SUBDIR, OUT = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
SPEC = "spec_generator_us_scf_vnpcc.pdf"
SUB = "ds_generator_cummins_dqfac_scf_submittal.pdf"
MODEL = "DQFAC"

# (parameter, spec_page, spec_quote, product_page, product_quote, verdict, trap, tag, notes)
ROWS = [
    ("rated standby power (900 kW)", 2, "System Capacity: 900kW, 1,125 KVA, emergency/standby rated",
     5, "DQFAC, Commercial Diesel Generator Set, 900kW Standby 60Hz", "complies", "no", "stated_value",
     "Bill of material: 900 kW standby."),
    ("output voltage (480Y/277 V)", 5, "Rating: 900kW, 1,125 kVA, at 0.8 power factor, 480Y/277 volts, 60Hz at 1800 rpm.",
     5, "Voltage - 277/480, 3 Phase, Wye, 4 Wire", "complies", "no", "stated_value", "Voltage selected in the bill of material."),
    ("rated frequency (60 Hz)", 5, "Rating: 900kW, 1,125 kVA, at 0.8 power factor, 480Y/277 volts, 60Hz at 1800 rpm.",
     5, "900DQFAC, Diesel Genset, 60Hz, 900kW", "complies", "no", "stated_value", ""),
    ("engine speed (1800 rpm)", 4, "Engine Speed: 1800 rpm.", 13, "Rated speed, rpm 1800", "complies", "no", "stated_value", ""),
    ("UL 2200 listing", 2, "The engine generator assembly shall be listed in accordance with UL 2200.",
     5, "Listing - UL 2200", "complies", "no", "stated_value", "Listing selected in the bill of material."),
    ("manufacturer (Kohler basis of design; substitutions per Division 01)", 3, "Kohler (Basis of Design).",
     5, "DQFAC, Commercial Diesel Generator Set, 900kW Standby 60Hz", "needs_review", "yes", "named_other",
     "Cummins offered in place of the Kohler basis of design; the spec allows substitutions under Division 01, so the engineer must accept the substitution."),
    ("engine-generator controller (Kohler APM603)", 9, "Engine-Generator Control Panel: Shall be Kohler APM603",
     5, "PowerCommand 3.3 Controller, Paralleling Capable", "needs_review", "no", "named_other",
     "A different maker's controller; acceptance is part of the substitution review."),
    ("steady-state voltage regulation (within 0.25%)", 5, "Maintain steady-state voltage within 0.25 percent from no load to full load.",
     9, "Voltage regulation, no load to full load ± 0.5%", "deviates", "no", "stated_value", "±0.5% is wider than the 0.25% limit."),
    ("random frequency variation (max ±0.25%)", 5, "shall not exceed plus or minus 0.25%",
     9, "Random frequency variation ± 0.25%", "complies", "no", "stated_value", "Equal to the limit."),
    ("alternator temperature rise (max 130 °C standby)", 5, "Insulation and Temperature Rise: ANSI/NEMA MG 1, Class F, 130º C, standby.",
     5, "Alternator - 60Hz, Wye, BR, 125/105C - Standby/Prime", "complies", "no", "stated_value",
     "125 °C standby rise (bill of material), within 130 °C."),
    ("alternator insulation class (Class F)", 5, "Insulation and Temperature Rise: ANSI/NEMA MG 1, Class F, 130º C, standby.",
     9, "Class H on low and medium voltage, Class F on high voltage", "complies", "yes", "stated_value",
     "480 V is low voltage, so Class H applies, a higher class than the Class F asked for. Two classes are listed on the sheet."),
    ("PMG excitation", 5, "generator with brushless PMG excitation.", 9, "PMG (Permanent Magnet Generator)", "complies", "no", "stated_value",
     "Listed as the exciter type in the specifications table."),
    ("waveform distortion (THD max 5%, max 3% single harmonic)", 5, "with not more than 5% total harmonic distortion at full linear load",
     9, "< 5% no load to full linear load, < 3% for any single harmonic", "complies", "no", "stated_value", ""),
    ("start time (NFPA 110 Level 1, Type 10)", 5, "Start Time: Comply with NFPA 110, Level 1, Type 10 system requirements.",
     8, "NFPA 110 Level 1", "needs_review", "no", "detail_unstated", "Level 1 stated; Type 10 (10-second start) not stated."),
    ("radiator (unit-mounted per 2.02.I; 2.05.J mentions a remote radiator)", 4,
     "with radiator factory mounted on engine generator set mounting frame",
     5, "Engine Cooling - Radiator, Enhanced High Ambient Air Temperature, Ship Fitted", "needs_review", "yes", "conflict",
     "The spec contradicts itself: 2.02.I asks for a set-mounted radiator, 2.05.J (p.14) for a heater in a 'remote radiator'. The set-mounted radiator matches 2.02.I; the engineer must confirm."),
    ("engine coolant heater voltage (208 V AC)", 4, "and suitable for operation on 208 volts AC.",
     5, "Coolant Heater - 208/240/480 Volts AC, Below 40F Ambient Temperature", "complies", "no", "stated_value",
     "208 V is one of the configured voltages."),
    ("sub-base fuel tank capacity (2,330 usable gallons)", 8, "2,330 useable gallons capacity providing 36 hours of generator run time",
     85, "2,230 US usable gallon UL142, 20\" deep double wall fuel tank", "needs_review", "yes", "in_doc_conflict",
     "The submittal disagrees with itself: the Cummins sheet (p.85) says 2,230 US usable gallons, but the enclosure maker's drawing index (p.71) lists drawing 18-0393-4 as '2,330 USEABLE US GALLON UL 142 FUEL TANK' with revision 1 'FUEL TANK USEABLE VOLUME REVISED TO 2,330 USG' (Feb 6, 2025); the drawing pages have no text layer. Pages disagree -> needs_review (labelling rule). [Label fix 2026-12-02: was deviates, written from p.85 only.]"),
    ("sub-base tank UL 142 listing", 8, "The tank shall be UL 142 listed for both primary and secondary containment",
     85, "2,230 US usable gallon UL142, 20\" deep double wall fuel tank", "complies", "no", "stated_value", "UL142 double wall."),
    ("enclosure NEMA 3R walk-in", 6, "the rain test and accumulation of water under abnormal conditions for NEMA 3R enclosures",
     85, "Insulated, self-framing, Nema 3R weather protective walk-in", "complies", "no", "stated_value", ""),
    ("wall insulation (5 in mineral wool, R20)", 6, "Walls insulated with 5” mineral wool (R20)",
     85, "5\" (R=20) and 6” (R=24) thick mineral wool.", "complies", "no", "stated_value", ""),
    ("roof (shed type, sloped 2 in one direction)", 6, "The roof shallbe shed type and sloped 2” in one direction",
     85, "Roof has a 1\" peak to minimize ponding of water.", "deviates", "no", "stated_value",
     "A 1-inch peak, not a 2-inch single-direction shed slope. ('shallbe' is the source spelling.)"),
    ("enclosure paint (aliphatic urethane finish)", 6, "Finish coat two-part aliphatic urethane to 2.0 to 4.0 mils dft.",
     86, "The exterior is top coated with semi-gloss polysiloxane paint.", "deviates", "no", "stated_value",
     "Different finish system; also listed as an exception ('2.05.A Paint system is as above')."),
    ("lighting and service panel (225 A, 120/208 V, 3-phase)", 7, "225 amp, 120/208V, 3-phase, 4W lighting and service panel",
     86, "225 amp 120/208 three phase combination panel with main circuit", "complies", "no", "stated_value", ""),
    ("interior duplex receptacles (minimum three)", 7, "A minimum of three interior duplex receptacles",
     86, "Two interior duplex receptacles.", "needs_review", "no", "in_doc_conflict",
     "Two on p.86; the enclosure bill of material (p.72, picture page) lists 3. Pages disagree (Dec 5 label fix, was deviates)."),
    ("PLC-based ventilation control panel", 8, "One (1) PLC Based Ventilation Control Panel based on room temperature only.",
     86, "2.04.I.6 PLC ventilation panel not included.", "deviates", "no", "stated_value", "Listed as an exception to the specification."),
    ("enclosure unit heaters (two 4.8 kW)", 8, "Two (2) 4.8kW Electric Fan Forced unit heaters",
     86, "Two 4.5 KW fan forced heater with thermostats.", "deviates", "yes", "stated_value", "4.5 kW each, below 4.8 kW. Count matches, rating does not."),
    ("exhaust silencer grade (Hospital Plus)", 9, "One (1) Interior, Hospital Plus Grade, mild steel, rectangular silencer",
     86, "Supply and install a super critical muffler inside the enclosure", "needs_review", "no", "named_other",
     "Different grade name (super critical); whether it equals or exceeds 'Hospital Plus' needs the engineer."),
    ("batteries (Kohler AGM, no exceptions)", 9, "Absorbent glass mat (AGM), no exceptions.",
     5, "Engine Starting Battieries", "needs_review", "yes", "detail_unstated",
     "Batteries are listed but their type (AGM) is not stated. ('Battieries' is the source spelling.)"),
    ("battery charger rating (20 A)", 9, "Industrial 20A Battery Charger.",
     5, "Battery Charger-20Amp, 120/208/240VAC, 12/24V, 50/60Hz", "complies", "no", "stated_value",
     "20 A charger (Cummins, not the named Kohler part; covered by the substitution review)."),
    ("battery charger UL 1236", 9, "Battery charger shall comply with UL1236 for Category BBHH.",
     50, "C-UL listed to UL 1236 CSA standard", "complies", "no", "stated_value", ""),
    ("battery charger AC input range (105-264 V, 45-65 Hz)", 9,
     "Charger operates from any 45- to 65-Hz ac source with voltage ranging from 105- to 264-V rms.",
     51, "120, 208, 240 ±10%", "needs_review", "no", "derived",
     "Range must be worked out (about 108-264 V, 50/60 Hz +5%); it looks narrower than asked, which an engineer should confirm."),
    ("generator circuit breaker shunt trip", 9, "Include battery-voltage operated shunt trip",
     None, "", "needs_review", "yes", "picture_page",
     "24 VDC SHUNT TRIP is listed in the breaker outline accessory table (p.68, picture page) for every frame; fitted to this unit not stated (Dec 5 label fix, was missing)."),
    ("remote annunciator (flush-mounted, 20-light, brushed stainless)", 13,
     "Provide flush mounted 20-light LED type remote alarm annunciator",
     6, "Remote Annunciator-panel mount with enclosure (Shipped Loose)", "needs_review", "yes", "detail_unstated",
     "20 alarm points on the annunciator sheet (p.52), but the ordered version comes 'with enclosure' (surface style) and the finish is not stated."),
    ("load bank (Simplex MARS 900)", 14, "The load bank shall be Simplex MARS 900 and supplied by the generator supplier.",
     6, "Simplex 900kW Freestanding Outdoor Load Bank, UL listed (Shipped Loose)", "complies", "no", "stated_value",
     "Simplex 900 kW; MARS 700-1250 kW product sheet in Section 5."),
    ("warranty period (5 years or 1,500 hours)", 3, "five years or 1,500 hours from the date of generator commissioning, whichever occurs first",
     5, "Standby 5 Year 2500 Hour Parts+Labor+Travel", "complies", "no", "stated_value",
     "5 years, and 2,500 hours is more than 1,500."),
    ("warranty start (from commissioning)", 3, "five years or 1,500 hours from the date of generator commissioning, whichever occurs first",
     108, "18 months after factory ship date, whichever is sooner", "deviates", "yes", "stated_value",
     "Cummins' warranty can start 18 months after shipment even if not yet commissioned, so cover can end earlier than the spec allows."),
    ("warranty covers removal and reinstallation", 3, "Warranty shall include parts, labor, travel expenses and labor to remove/reinstall equipment.",
     108, "with Product removal and reinstallation", "needs_review", "no", "detail_unstated",
     "Owner pays removal/reinstallation costs for 'non-standard installations'; whether this site counts is not stated."),
    ("maintenance service (3 years, two semi-annual inspections)", 3,
     "Furnish service and maintenance of packaged engine generator system for three years",
     6, "Maintenance Service PM Contract: 3 Year, 2 Semi Annual Inspection/Test Run & PM Service", "complies", "no", "stated_value", ""),
    ("extra filters (two sets of fuel, oil and air)", 3, "Provide two additional sets of each fuel, oil, and air filter element",
     6, "2 Sets of Fuel, Oil and Air Filters", "complies", "no", "stated_value", ""),
]

ALLOWED = {"not_stated": {"missing"}, "stated_value": {"complies", "deviates"}, "option_only": {"needs_review"},
           "conflict": {"needs_review"}, "derived": {"needs_review"}, "detail_unstated": {"needs_review"},
           "named_other": {"needs_review"}}


def norm(s):
    s = s.replace("’", "'").replace("“", '"').replace("”", '"').replace("º", "°")
    return re.sub(r"\s+", " ", s).strip().lower()


_c = {}


def pages(path):
    if path not in _c:
        a = [norm(p.extract_text() or "") for p in PdfReader(str(path)).pages]
        with pdfplumber.open(str(path)) as pdf:
            b = [norm(p.extract_text() or "") for p in pdf.pages]
        c = [norm(subprocess.run(["pdftotext", "-f", str(i), "-l", str(i), "-raw", str(path), "-"],
                                 capture_output=True, text=True).stdout) for i in range(1, len(a) + 1)]
        _c[path] = (a, b, c)
    return _c[path]


def found(path, page, q):
    q = norm(q)
    return [n for n, p in zip(("pypdf", "pdfplumber", "pdftotext"), pages(path)) if q in p[page - 1]]


out, bad = [], []
for i, (param, sp, sq, pp, pq, v, trap, tag, notes) in enumerate(ROWS, 1):
    cid = f"P16-{i:02d}"
    fs = found(SPECDIR / SPEC, sp, sq)
    fp = found(SUBDIR / SUB, pp, pq) if pp else ["-"]
    if not fs:
        bad.append(f"{cid}: spec quote not on p.{sp}: {sq!r}")
    if not fp:
        bad.append(f"{cid}: product quote not on p.{pp}: {pq!r}")
    if v not in ALLOWED[tag]:
        bad.append(f"{cid}: tag {tag} does not allow {v}")
    if (v == "missing") != (pq == ""):
        bad.append(f"{cid}: missing rows need an empty quote, others need one")
    print(f"{cid} {v:12s} spec{fs} product{fp}")
    out.append({"case_id": cid, "spec_doc": SPEC, "submittal_doc": SUB, "submitted_model": MODEL,
                "parameter": param, "spec_page": sp, "spec_quote": sq, "product_page": pp or "",
                "product_quote": pq, "expected_verdict": v, "is_trap": trap, "notes": notes})
if bad:
    print("CHECK FAILED:\n" + "\n".join(bad))
    sys.exit(1)
with open(OUT, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=list(out[0]), lineterminator="\r\n")
    w.writeheader()
    w.writerows(out)
print(f"OK: {len(out)} rows -> {OUT}")
