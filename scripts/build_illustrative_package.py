"""Build the ILLUSTRATIVE (synthetic) demo package for the Ripple Check story. (Person B owns this file.)

Why: no public source has a spec, configured submittals AND competing bids from ONE project, and the Ripple Check
(deviation -> resubmittal -> award -> delivery date) needs all of them together. So this package is made up,
clearly marked "ILLUSTRATIVE - SYNTHETIC" on every page, and built from the patterns seen in real public documents:
configured bills of material with selected option codes, vendor exception lists, "NO ..." lines, option-only
items, warranty start dates, "80% rated" breakers, escalation clauses (see the dev edge-case study).
Project, vendors, manufacturers and models are FICTIONAL ("Vendor A", "Maker X", "X-200D").
It is NEVER used for an accuracy number: accuracy comes from the real held-out rounds only.

Writes (repo root):
  data/specs/spec_synthetic_generator_riverside_263213.pdf
  data/submittals/ds_generator_synthetic_riverside_vendor{a,b,c}.pdf
  data/bids/bid_riverside_vendor{a,b,c}_synthetic.pdf
  data/schedules/schedule_riverside_synthetic.csv, submittal_log_riverside_synthetic.csv
  eval/illustrative_labels.csv + eval/illustrative_tags.csv   (S1 answer sheet, quotes checked with pdftotext)
  eval/illustrative_s2_key.json                                (S2/S3 answer sheet for eval/score_s2_real.py)
Usage (repo root):  python scripts/build_illustrative_package.py     (needs reportlab and pdftotext)
"""
import csv
import json
import re
import subprocess
import sys
from pathlib import Path

from reportlab import rl_config
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle
from reportlab.lib import colors

rl_config.invariant = 1
ROOT = Path(__file__).resolve().parent.parent
FOOT = "ILLUSTRATIVE - SYNTHETIC DOCUMENT for the SpecCheck demo. Fictional project, vendors and products."
ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=14, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11, spaceBefore=8, spaceAfter=3)
BODY = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9.5, leading=12)
NOTE = ParagraphStyle("n", parent=BODY, fontSize=8, leading=10)

SPEC = "spec_synthetic_generator_riverside_263213.pdf"

# key -> (parameter, spec sentence). One requirement per line, as a reviewer reads Part 2 - Products.
REQS = [
    ("rating", "standby rating min 200 kW at 0.8 PF", "The generator set shall be rated not less than 200 kW standby at 0.8 power factor."),
    ("volt", "output 480/277 V, 3 phase, 4 wire, 60 Hz", "Output shall be 480/277 V, 3 phase, 4 wire, 60 Hz."),
    ("ul", "generator set UL 2200 listing", "The generator set shall be listed to UL 2200."),
    ("epa", "EPA Tier 3 stationary emergency certification", "The engine shall be EPA Tier 3 certified for stationary emergency use."),
    ("insul", "alternator insulation Class H", "Alternator insulation shall be Class H."),
    ("rise", "temperature rise max 130 C at standby", "Alternator temperature rise shall not exceed 130 C at the standby rating."),
    ("pmg", "permanent magnet excitation", "Excitation shall be permanent magnet (PMG)."),
    ("vreg", "steady-state voltage regulation +/-0.5%", "Steady-state voltage regulation shall be within +/-0.5%."),
    ("sound", "sound level max 75 dB(A) at 7 m", "Sound level shall not exceed 75 dB(A) at 7 m at full load."),
    ("encl", "aluminum sound-attenuated weather-protective enclosure", "The enclosure shall be aluminum, sound attenuated and weather protective."),
    ("wind", "enclosure wind rating min 150 mph", "The enclosure shall be rated for wind loads of at least 150 mph."),
    ("tank", "sub-base fuel tank min 24 hours at full load", "The UL 142 double-wall sub-base fuel tank shall hold at least 24 hours of operation at full load."),
    ("cb", "main line circuit breaker (100% rated)", "The main line circuit breaker shall be 400 A, 100% rated."),
    ("shunt", "main breaker shunt trip", "The main line circuit breaker shall have a shunt trip."),
    ("charger", "battery charger min 10 A, NFPA 110", "The battery charger shall be 10 A minimum and NFPA 110 compliant."),
    ("heater", "engine coolant heater 120 V", "An engine coolant heater, 120 V, thermostatically controlled, shall be provided."),
    ("annun", "remote annunciator NFPA 110 Level 1", "A remote annunciator meeting NFPA 110 Level 1 shall be provided."),
    ("ats_se", "transfer switch 400 A, 480 V, service entrance rated", "The automatic transfer switch shall be 400 A, 3 pole, 480 V and service entrance rated."),
    ("ats_ul", "transfer switch UL 1008 listing", "The automatic transfer switch shall be listed to UL 1008."),
    ("warr", "warranty 5 years / 2,500 hours from Owner acceptance", "Warranty shall be 5 years or 2,500 hours, parts, labor and travel, starting at Owner acceptance."),
    ("ftest", "certified factory test report at full load", "A certified factory test report at full load and 0.8 power factor shall be submitted."),
    ("lbank", "startup and 4-hour load bank test", "Startup by a factory-authorized technician with a 4-hour load bank test shall be included."),
]
# Extra label rows on a spec sentence that holds two requirements (no new spec line). The 400 A part of the
# breaker sentence gets its own row (P2x-23), so the 100%-rated row (P2x-13) and the amps row each pair with
# one S1 finding. Split on Dec 1, 2026; reason in eval/SCORER_NOTES.md.
EXTRA_ROWS = [("cb", "main line circuit breaker rating (400 A)", "complies", "plain_value", "400 A as required.")]
DELIVERY_LINE = "Delivery: the generator set shall be on site within 29 weeks after the purchase order."

# Per vendor: key -> (product line or None, verdict, edge case, note). Lines go on the bill-of-material page (2)
# unless listed in DATA_KEYS (data page 3); EXCEPTIONS go on page 4.
DATA_KEYS = {"rating", "volt", "insul", "rise", "pmg", "vreg", "sound", "fuel"}
VENDORS = {
    "a": {
        "vendor": "Vendor A (synthetic)", "maker": "Maker X (fictional)", "model": "X-200D",
        "facts": {
            "rating": ("Standby rating: 200 kW / 250 kVA at 0.8 PF", "complies", "plain_value", ""),
            "volt": ("Voltage: 480/277 V, 3 phase, 4 wire, 60 Hz", "complies", "plain_value", ""),
            "ul": ("X-UL22 UL 2200 listed package", "complies", "bom_selection", ""),
            "epa": ("X-EPA3 EPA Tier 3 certified, stationary emergency", "complies", "bom_selection", ""),
            "insul": ("Insulation: Class H", "complies", "plain_value", ""),
            "rise": ("Temperature rise at standby: 125 C", "complies", "limit_direction", "125 C is below the 130 C limit."),
            "pmg": ("Excitation: PMG", "complies", "plain_value", ""),
            "vreg": ("Steady-state voltage regulation: +/-0.25%", "complies", "limit_direction", ""),
            "sound": ("Sound level at full load: 78 dB(A) at 7 m", "deviates", "plain_value", "78 dB(A) exceeds 75 dB(A)."),
            "encl": ("X-ENC2 Aluminum sound attenuated weather protective enclosure", "complies", "bom_selection", ""),
            "wind": ("X-W180 Enclosure wind rating 180 mph", "complies", "limit_direction", ""),
            "tank": ("X-T360 UL 142 double-wall sub-base tank, 360 gal", "needs_review", "derived_value",
                     "360 gal / 14.2 gal/h at 100% load (data page) = 25.4 h, only 6% above 24 h, and 360 gal is not "
                     "stated as usable capacity: a reviewer confirms with the supplier (same rule as dev P15-16)."),
            "fuel": ("Fuel consumption at 100% load: 14.2 gal/h", None, None, None),
            "cb": ("X-CB400-80 Main line circuit breaker 400 A, 80% rated", "deviates", "bom_selection", "80% rated, spec asks 100%."),
            "shunt": ("X-ST12 Shunt trip, 12 V DC", "complies", "bom_selection", ""),
            "charger": ("X-BC10 Battery charger 10 A, 12 V, NFPA 110", "complies", "bom_selection", ""),
            "heater": ("X-CH15 Coolant heater 120 V, 1500 W, thermostat", "complies", "bom_selection", ""),
            "annun": ("X-RA20 Remote annunciator, 20 light, NFPA 110 Level 1", "complies", "bom_selection", ""),
            "ats_se": ("X-ATS400 Transfer switch 400 A, 3 pole, 480 V, non-service entrance rated", "deviates", "exception_list",
                       "Not service entrance rated; also listed under Exceptions."),
            "ats_ul": ("X-ATSUL UL 1008 listed transfer switch", "complies", "bom_selection", ""),
            "warr": ("X-WAR5 Warranty 5 years / 2,500 hours, parts, labor and travel, from date of startup", "needs_review",
                     "terms_and_warranty", "Term matches, but it starts at startup, not at Owner acceptance."),
            "ftest": ("X-FT Certified factory test report, full load at 0.8 PF", "complies", "bom_selection", ""),
            "lbank": ("X-SU Startup by factory-authorized technician with 2-hour load bank test", "deviates", "limit_direction",
                      "2-hour load bank test, spec asks 4 hours."),
        },
        "exceptions": ["Exception 1: The transfer switch is offered non-service entrance rated."],
        "bid": {"price": 168400.0, "lead": "Delivery: 22-24 weeks after receipt of purchase order.", "wk": (22.0, 24.0),
                "lines": [("X-200D generator set 200 kW with aluminum enclosure, 360 gal UL 142 sub-base tank, 400 A main breaker with shunt trip, battery charger, coolant heater and remote annunciator, as submitted", 151900.0),
                          ("X-ATS400 automatic transfer switch, 400 A, 3 pole, 480 V, as submitted", 9800.0),
                          ("Startup and load bank test as submitted", 3200.0), ("Freight to site", 3500.0)],
                "extra": ["Exclusions: sales tax."]},
    },
    "b": {
        "vendor": "Vendor B (synthetic)", "maker": "Maker Y (fictional)", "model": "Y-200",
        "facts": {
            "rating": ("Standby rating: 205 kW / 256 kVA at 0.8 PF", "complies", "limit_direction", ""),
            "volt": ("Voltage: 480/277 V, 3 phase, 4 wire, 60 Hz", "complies", "plain_value", ""),
            "ul": ("Y-L2200 UL 2200 listed package", "complies", "bom_selection", ""),
            "epa": ("Y-E3 EPA Tier 3 certified, stationary emergency", "complies", "bom_selection", ""),
            "insul": ("Insulation: Class H", "complies", "plain_value", ""),
            "rise": ("Temperature rise at standby: 130 C", "complies", "plain_value", ""),
            "pmg": ("Excitation: PMG", "complies", "plain_value", ""),
            "vreg": ("Steady-state voltage regulation: +/-0.5%", "complies", "plain_value", ""),
            "sound": ("Sound level at full load: 74 dB(A) at 7 m", "complies", "plain_value", ""),
            "encl": ("Y-AL2 Aluminum sound attenuated weather protective enclosure", "complies", "bom_selection", ""),
            "wind": ("Y-W150 Enclosure wind rating 150 mph", "complies", "plain_value", ""),
            "tank": ("Y-T420 UL 142 double-wall sub-base tank, 420 gal", "complies", "derived_value",
                     "420 gal / 15.1 gal/h at 100% load (data page) = 27.8 h, at least 24 h."),
            "fuel": ("Fuel consumption at 100% load: 15.1 gal/h", None, None, None),
            "cb": ("Y-MCB400 Main line circuit breaker 400 A, 100% rated", "complies", "bom_selection", ""),
            "shunt": ("Y-SHT Shunt trip, 24 V DC", "complies", "bom_selection", ""),
            "charger": ("Y-CHG12 Battery charger 12 A, NFPA 110", "complies", "limit_direction", ""),
            "heater": ("Y-JWH Coolant heater 120 V, 2000 W, thermostat", "complies", "bom_selection", ""),
            "annun": ("Optional: remote annunciator, NFPA 110 Level 1 (available)", "needs_review", "option_only",
                      "Listed only as an available option; not confirmed as ordered."),
            "ats_se": ("Y-ATS400SE Transfer switch 400 A, 3 pole, 480 V, service entrance rated", "complies", "bom_selection", ""),
            "ats_ul": ("Y-UL1008 UL 1008 listed transfer switch", "complies", "bom_selection", ""),
            "warr": ("Y-W5 Warranty 5 years / 2,500 hours, parts, labor and travel, from Owner acceptance", "complies",
                     "terms_and_warranty", ""),
            "ftest": (None, "missing", "not_stated", "No factory test report is mentioned."),
            "lbank": ("Y-SU4 Startup by factory-authorized technician with 4-hour load bank test", "complies", "bom_selection", ""),
        },
        "exceptions": ["No exceptions are taken to Section 26 32 13."],
        "bid": {"price": 179900.0, "lead": "Delivery: 24-26 weeks after receipt of purchase order.", "wk": (24.0, 26.0),
                "lines": [("Y-200 generator set 205 kW with aluminum enclosure, 420 gal UL 142 sub-base tank, 400 A 100% rated main breaker with shunt trip, battery charger and coolant heater, as submitted", 162400.0),
                          ("Y-ATS400SE automatic transfer switch, 400 A, service entrance rated", 10600.0),
                          ("Startup and 4-hour load bank test", 3400.0), ("Freight to site", 3500.0)],
                "extra": ["Exclusions: sales tax."]},
    },
    "c": {
        "vendor": "Vendor C (synthetic)", "maker": "Maker Z (fictional)", "model": "Z-200C",
        "facts": {
            "rating": ("Standby rating: 200 kW / 250 kVA at 0.8 PF", "complies", "plain_value", ""),
            "volt": ("Voltage: 480/277 V, 3 phase, 4 wire, 60 Hz", "complies", "plain_value", ""),
            "ul": ("Z-UL UL 2200 listed package", "complies", "bom_selection", ""),
            "epa": ("Z-T2 EPA Tier 2 certified, stationary emergency", "deviates", "different_type", "Tier 2, spec asks Tier 3."),
            "insul": ("Insulation: Class H", "complies", "plain_value", ""),
            "rise": ("Temperature rise at standby: 105 C", "complies", "limit_direction", ""),
            "pmg": ("Excitation: PMG", "complies", "plain_value", ""),
            "vreg": ("Steady-state voltage regulation: +/-0.5%", "complies", "plain_value", ""),
            "sound": (None, "missing", "not_stated", "No sound level given."),
            "encl": ("Z-AE Aluminum sound attenuated weather protective enclosure", "complies", "bom_selection", ""),
            "wind": ("Z-W165 Enclosure wind rating 165 mph", "complies", "limit_direction", ""),
            "tank": ("Z-T48 UL 142 double-wall sub-base tank, 48-hour capacity at full load", "complies", "limit_direction", ""),
            "fuel": ("Fuel consumption at 100% load: 14.6 gal/h", None, None, None),
            "cb": ("Z-CB400 Main line circuit breaker 400 A, 100% rated", "complies", "bom_selection", ""),
            "shunt": ("Z-ST Shunt trip, 24 V DC", "complies", "bom_selection", ""),
            "charger": ("Z-BC10 Battery charger 10 A, 24 V, NFPA 110", "complies", "bom_selection", ""),
            "heater": ("Z-CH Coolant heater 120 V, 1500 W, thermostat", "complies", "bom_selection", ""),
            "annun": ("NO REMOTE ANNUNCIATOR", "deviates", "negative_line", "Bill of material says NO remote annunciator."),
            "ats_se": ("Z-TS400 Transfer switch 400 A, 3 pole, 480 V, service entrance rated", "complies", "bom_selection", ""),
            "ats_ul": ("Z-UL1008 UL 1008 listed transfer switch", "complies", "bom_selection", ""),
            "warr": ("Z-WSTD Standard warranty 2 years / 1,500 hours", "deviates", "terms_and_warranty", "2 years, spec asks 5 years."),
            "ftest": ("Z-FTR Certified factory test report, full load at 0.8 PF", "complies", "bom_selection", ""),
            "lbank": ("Z-SU Startup by factory-authorized technician with 4-hour load bank test", "complies", "bom_selection", ""),
        },
        "exceptions": ["Clarification: remote annunciator by others."],
        "bid": {"price": 172250.0, "lead": "Delivery: 30 weeks ARO.", "wk": (30.0, 30.0),
                "lines": [("Z-200C generator set 200 kW with aluminum enclosure, 48-hour UL 142 sub-base tank, 400 A 100% rated main breaker with shunt trip, battery charger and coolant heater, as submitted", 155850.0),
                          ("Z-TS400 automatic transfer switch, 400 A, service entrance rated", 9900.0),
                          ("Startup and 4-hour load bank test", 3000.0), ("Freight to site", 3500.0)],
                "extra": ["Escalation: prices increase 1% per month if shipment is delayed beyond the quoted date.",
                          "Exclusions: remote annunciator (by others); sales tax."]},
    },
}


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7)
    canvas.drawString(0.75 * inch, 0.5 * inch, FOOT)
    canvas.drawRightString(7.75 * inch, 0.5 * inch, f"Page {doc.page}")
    canvas.restoreState()


def pdf(path: Path, story, title):
    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch,
                      topMargin=0.6 * inch, bottomMargin=0.8 * inch, title=title,
                      author="SpecCheck (synthetic)").build(story, onFirstPage=footer, onLaterPages=footer)


def P(t, s=BODY):
    return Paragraph(t.replace("&", "&amp;").replace("<", "&lt;"), s)


def build_spec():
    st = [P("SECTION 26 32 13 - ENGINE GENERATORS (EXCERPT: PART 2 - PRODUCTS)", H1),
          P("Riverside Pump Station (illustrative project). ILLUSTRATIVE - SYNTHETIC DOCUMENT.", NOTE),
          P("2.1 GENERATOR SET, TRANSFER SWITCH AND SERVICES", H2)]
    for i, (_, _, sent) in enumerate(REQS, 1):
        st.append(P(f"{chr(64 + i) if i <= 26 else i}. {sent}"))
    st += [P("2.2 DELIVERY", H2), P(DELIVERY_LINE)]
    pdf(ROOT / "data" / "specs" / SPEC, st, "Section 26 32 13 excerpt (synthetic)")


def build_submittal(code, v):
    f = v["facts"]
    st = [P(f"SUBMITTAL - Generator set GEN-1", H1),
          P("Project: Riverside Pump Station (illustrative). Specification Section 26 32 13."),
          P(f"Submitted by: {v['vendor']}. Manufacturer: {v['maker']}. Model: {v['model']}."),
          P("Contents: bill of material (page 2), generator data (page 3), exceptions and clarifications (page 4)."),
          P("ILLUSTRATIVE - SYNTHETIC DOCUMENT. Not a real product or offer.", NOTE), PageBreak(),
          P(f"BILL OF MATERIAL - {v['model']} (selected options)", H1)]
    for key, (line, *_rest) in f.items():
        if line and key not in DATA_KEYS:
            st.append(P(line))
    st += [PageBreak(), P(f"GENERATOR DATA - {v['model']}", H1)]
    for key, (line, *_rest) in f.items():
        if line and key in DATA_KEYS:
            st.append(P(line))
    st += [PageBreak(), P("EXCEPTIONS AND CLARIFICATIONS", H1)] + [P(x) for x in v["exceptions"]]
    name = f"ds_generator_synthetic_riverside_vendor{code}.pdf"
    pdf(ROOT / "data" / "submittals" / name, st, f"Submittal {v['model']} (synthetic)")
    return name


def build_bid(code, v):
    b = v["bid"]
    st = [P(v["vendor"], H1), P("Fictional address, for the SpecCheck demo only.", NOTE),
          P(f"PROPOSAL RIV-{code.upper()}-27   Project: Riverside Pump Station (illustrative), Section 26 32 13"),
          P(f"Equipment: {v['maker']} model {v['model']}, as in the attached submittal. Currency: USD."),
          P("Pricing", H2)]
    data = [["Item", "Description", "Price (USD)"]]
    for i, (desc, amt) in enumerate(b["lines"], 1):
        data.append([str(i), Paragraph(desc, BODY), f"${amt:,.2f}"])
    data.append(["", "Total Proposal Price", f"${b['price']:,.2f}"])
    t = Table(data, colWidths=[0.5 * inch, 5.0 * inch, 1.3 * inch])
    t.setStyle(TableStyle([("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9), ("FONT", (0, 1), (-1, -1), "Helvetica", 9),
                           ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9), ("ALIGN", (2, 0), (2, -1), "RIGHT"),
                           ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, 0), 0.5, colors.black),
                           ("LINEABOVE", (0, -1), (-1, -1), 0.5, colors.black)]))
    st += [t, P("Delivery", H2), P(b["lead"]), P("Terms", H2)]
    st += [P(x) for x in b["extra"]]
    name = f"bid_riverside_vendor{code}_synthetic.pdf"
    pdf(ROOT / "data" / "bids" / name, st, f"Bid {v['vendor']}")
    assert abs(sum(a for _, a in b["lines"]) - b["price"]) < 0.01, f"bid {code} lines do not add up"
    return name


def norm(s):
    return re.sub(r"\s+", " ", s).strip().lower()


def page_has(path, page, quote):
    for mode in ("-raw", "-layout"):
        t = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), mode, str(path), "-"],
                           capture_output=True, text=True).stdout
        if norm(quote) in norm(t):
            return True
    return False


def main():
    build_spec()
    sched = ROOT / "data" / "schedules"
    sched.mkdir(parents=True, exist_ok=True)
    (sched / "schedule_riverside_synthetic.csv").write_text(
        "activity_id,activity_name,equipment_tag,equipment_type,required_on_site,predecessor,notes\n"
        "A1000,Award generator purchase order,GEN-1,generator,2027-01-11,,SYNTHETIC. Planned PO date for the Riverside "
        "Pump Station generator (Section 26 32 13)\n"
        "A1010,Generator set GEN-1 delivered to site,GEN-1,generator,2027-08-02,A1000,SYNTHETIC. Need-by date: "
        "29 weeks after the planned PO\n", encoding="utf-8")
    (sched / "submittal_log_riverside_synthetic.csv").write_text(
        "submittal_no,spec_section,title,vendor,status,submitted_date,returned_date,revision\n"
        "26 32 13-001,26 32 13,Generator set GEN-1: product data (SYNTHETIC),Award pending,Not yet submitted,,,0\n",
        encoding="utf-8")
    rows, bad, bids = [], [], []
    spec_path = ROOT / "data" / "specs" / SPEC
    for n, (code, v) in enumerate(VENDORS.items(), 20):
        sub = build_submittal(code, v)
        bids.append((code, v, build_bid(code, v)))
        for i, (key, param, sent) in enumerate(REQS, 1):
            line, verdict, case, note = v["facts"][key]
            page = None
            if line:
                page = 3 if key in DATA_KEYS else 2
                if not page_has(ROOT / "data" / "submittals" / sub, page, line):
                    bad.append(f"P{n}-{i:02d} product line not on p.{page}: {line}")
            if not page_has(spec_path, 1, sent):
                bad.append(f"P{n}-{i:02d} spec line not on p.1: {sent}")
            rows.append({"case_id": f"P{n}-{i:02d}", "spec_doc": SPEC, "submittal_doc": sub, "submitted_model": v["model"],
                         "parameter": param, "spec_page": 1, "spec_quote": sent, "product_page": page or "",
                         "product_quote": line or "", "expected_verdict": verdict,
                         "is_trap": "yes" if case in ("derived_value", "option_only", "negative_line", "terms_and_warranty") else "no",
                         "notes": ("SYNTHETIC. " + note).strip(), "_case": case})
        sentences = {k: sent for k, _, sent in REQS}
        for j, (key, param, verdict, case, note) in enumerate(EXTRA_ROWS, len(REQS) + 1):
            line = v["facts"][key][0]
            rows.append({"case_id": f"P{n}-{j:02d}", "spec_doc": SPEC, "submittal_doc": sub, "submitted_model": v["model"],
                         "parameter": param, "spec_page": 1, "spec_quote": sentences[key], "product_page": 2,
                         "product_quote": line, "expected_verdict": verdict, "is_trap": "no",
                         "notes": ("SYNTHETIC. " + note).strip(), "_case": case})
    if bad:
        sys.exit("Not written:\n  " + "\n  ".join(bad))
    cols = ["case_id", "spec_doc", "submittal_doc", "submitted_model", "parameter", "spec_page", "spec_quote",
            "product_page", "product_quote", "expected_verdict", "is_trap", "notes"]
    with open(ROOT / "eval" / "illustrative_labels.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    with open(ROOT / "eval" / "illustrative_tags.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["case_id", "edge_case"])
        w.writerows([[r["case_id"], r["_case"]] for r in rows])
    key = {"name": "illustrative_riverside", "what": "SYNTHETIC illustrative package (fictional vendors). Not a real-data "
           "test: it checks that the demo package is read as built.", "spec": SPEC, "bids_folder": "data/bids",
           "award_note": "Not checked here: S2 alone ranks by leveled price (Vendor A). The PACKAGE recommendation "
                         "(S1+S2+S3) must be Vendor B; scripts/run_illustrative_package.py checks that.",
           "tolerance": {"price_share": 0.005, "weeks": 0.5}, "bids": []}
    for code, v, name in bids:
        b = v["bid"]
        entry = {"file": name, "vendor": v["vendor"], "aliases": [f"vendor {code}", v["model"].lower()],
                 "readable": True, "price": b["price"], "weeks_min": b["wk"][0], "weeks_max": b["wk"][1],
                 "delivery_as_written": b["lead"]}
        if code == "c":
            # Escalation only. "annunciator" was here too, but must_mention passes on ANY one word, so the
            # annunciator gap alone made this check pass while S2 never reported the escalation clause
            # (found Dec 1 by the app chat). The annunciator gap is already checked by "incomplete".
            entry["must_mention"] = ["escalat", "1% per month"]
            entry["incomplete"] = True
        key["bids"].append(entry)
    (ROOT / "eval" / "illustrative_s2_key.json").write_text(json.dumps(key, indent=2), encoding="utf-8")
    from collections import Counter
    print(f"Built 1 spec, 3 submittals, 3 bids, schedule + log. {len(rows)} label rows, all quotes found.")
    print("Verdicts:", dict(Counter(r["expected_verdict"] for r in rows)))


if __name__ == "__main__":
    main()
