"""Build the synthetic bids for the VRE generator package (data/bids/).

Usage: python scripts/make_synthetic_bids.py [output_folder]   (needs: pip install reportlab)

Vendors are fictional. Products are real models from data sheets in data/submittals/.
Every scope item refers to a requirement in spec_generator_us_vre.pdf (page noted in comments).

Vendors A and B: the first two bids (Nov 26). Vendors C and D (Nov 29) add S2/S3 test traps:
  C: printed total does not match the line items; lead time written as "ARO".
  D: fine-print freight exclusion under the price table; training bundled into the
     field-service line (included, not excluded); air permitting excluded and priced by
     nobody (unpriced gap); false "fully comply" claim; lead time after approved submittals.
The expected S2/S3 results are in eval/s2s3_keys/vregen_4bids.json.
"""
import sys
from pathlib import Path

try:
    from reportlab import rl_config
    from reportlab.lib.pagesizes import letter
except ImportError:
    sys.exit("reportlab is not installed. Run: pip install reportlab")

rl_config.invariant = 1  # same input -> byte-identical PDF (no timestamps)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.lib import colors
from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table,
                                TableStyle, PageBreak)

FOOTER = "SYNTHETIC SAMPLE FOR HACKATHON - fictional vendor, not a real offer"

ss = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=15, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=11.5, spaceBefore=7, spaceAfter=3)
BODY = ParagraphStyle("b", parent=ss["BodyText"], fontSize=9.5, leading=11.8)
SMALL = ParagraphStyle("s", parent=BODY, fontSize=7, leading=8.8)


def money(x):
    return f"${x:,.2f}"


def footer(canvas, doc):
    canvas.saveState()
    canvas.setFont("Helvetica", 7.5)
    canvas.drawString(0.75 * inch, 0.5 * inch, FOOTER)
    canvas.drawRightString(7.75 * inch, 0.5 * inch, f"Page {doc.page}")
    canvas.restoreState()


def build(path, b):
    doc = SimpleDocTemplate(path, pagesize=letter, leftMargin=0.75 * inch,
                            rightMargin=0.75 * inch, topMargin=0.6 * inch,
                            bottomMargin=0.8 * inch, title=b["title"],
                            author=b["vendor"])
    st = []
    st.append(Paragraph(b["vendor"], H1))
    st.append(Paragraph(b["address"], BODY))
    st.append(Spacer(1, 8))
    st.append(Paragraph(f"<b>PROPOSAL {b['number']}</b>", BODY))
    st.append(Paragraph(f"Date: {b['date']} &nbsp;&nbsp; Valid for: 60 days", BODY))
    st.append(Paragraph("Project: Virginia Railway Express, 10372395", BODY))
    st.append(Paragraph("Specification: Section 26 32 13.13, Diesel-Engine-Driven Generator Set", BODY))
    st.append(Paragraph("Currency: USD", BODY))

    st.append(Paragraph("1. Equipment Offered", H2))
    for line in b["equipment"]:
        st.append(Paragraph(line, BODY))

    st.append(Paragraph("2. Pricing", H2))
    rows = [["Item", "Description", "Price (USD)"]]
    for i, (desc, amt) in enumerate(b["items"], 1):
        rows.append([str(i), Paragraph(desc, BODY), money(amt) if amt else "Included"])
    total = sum(a for _, a in b["items"])
    printed = b.get("printed_total", total)  # a bid may print a wrong total (test trap)
    rows.append(["", Paragraph("<b>Total Proposal Price</b>", BODY), money(printed)])
    t = Table(rows, colWidths=[0.5 * inch, 5.0 * inch, 1.5 * inch])
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9.5),
        ("FONT", (0, 1), (-1, -1), "Helvetica", 9.5),
        ("FONT", (2, -1), (2, -1), "Helvetica-Bold", 9.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8ecef")),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#9aa3ab")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (2, 0), (2, -1), "RIGHT"),
    ]))
    st.append(t)
    if b.get("pricing_note"):
        st.append(Spacer(1, 3))
        st.append(Paragraph(b["pricing_note"], SMALL))
    if b.get("options"):
        st.append(Spacer(1, 6))
        st.append(Paragraph("<b>Options (not included in the total):</b>", BODY))
        for desc, amt in b["options"]:
            st.append(Paragraph(f"{desc}: {money(amt)}", BODY))

    st.append(Paragraph("3. Delivery", H2))
    st.append(Paragraph(b["lead_time"], BODY))

    st.append(Paragraph("4. Compliance Statement", H2))
    st.append(Paragraph(b["compliance"], BODY))

    st.append(PageBreak())
    st.append(Paragraph("5. Exclusions", H2))
    for line in b["exclusions"]:
        st.append(Paragraph(line, BODY))

    st.append(Paragraph("6. Terms and Conditions", H2))
    for line in b["terms"]:
        st.append(Paragraph(line, SMALL))
        st.append(Spacer(1, 2))

    st.append(Spacer(1, 14))
    st.append(Paragraph(f"Submitted by: {b['signer']}", BODY))
    doc.build(st, onFirstPage=footer, onLaterPages=footer)
    return printed


COMMON_TERMS = [
    "6.1 Payment terms: 30% with purchase order, 60% on delivery, 10% on Owner Acceptance. Invoices are payable within 30 days.",
    "6.2 Prices are firm for the validity period stated on page 1. Prices do not include sales or use tax.",
    "6.3 Title and risk of loss pass to the purchaser on delivery to site.",
    "6.4 Delivery dates depend on receipt of complete information from the purchaser. Delays caused by others extend the delivery date accordingly.",
    "6.5 Storage beyond 14 days after the scheduled delivery date is charged at cost.",
]

VENDOR_A = dict(
    vendor="Vendor A (synthetic)",
    title="Proposal VA-2611-07, VRE 60 kW generator",
    address="Fictional address, for hackathon testing only",
    number="VA-2611-07",
    date="2026-11-20",
    signer="Sales Engineer, Vendor A (synthetic)",
    equipment=[
        "Manufacturer and model: Cummins C60D6C, 60 kW diesel generator set, with mobile capable platform option including trailer package.",
        "Product data sheet: Cummins NAS-6211a-EN (file ds_generator_cummins_c60d6c_60hz.pdf).",
        "Quantity: 1.",
    ],
    items=[
        # spec p.1 1.1.A (trailer, 100-gallon tank, level 2 enclosure); p.3 3.1 acceptable models
        ("Cummins C60D6C generator set on permanent trailer, with sub-base 100-gallon fuel tank and level 2 sound-attenuated, weatherproof enclosure", 58400),
        # spec p.1 1.1.C and 1.2.A
        ("Portable Type DLO output cabling with inline cam-lock connectors, sized for full load output", 3150),
        # spec p.10 4.2.B.1-4
        ("Manufacturer's field service: inspection, pre-startup checks, initial startup and written statement to Owner", 2600),
        # spec p.10 4.2.B.5
        ("Training of facility operation and maintenance personnel (one 4-hour session on site)", 1200),
        # spec p.3 2.4.D and 2.4.C.3
        ("Spare parts and extra materials for one year of operation, and two sets of enclosure keys", 1850),
        # spec p.9 (fuel after commissioning)
        ("Fuel for a full sub-base tank after completion of commissioning", 450),
        ("Freight to site", 2100),
        # spec p.9 F
        ("1-year standard warranty", 0),
    ],
    options=[("Extended warranty, 5 years total, through the generator manufacturer", 4300)],
    lead_time="Delivery to site 14-16 weeks after approved submittals. Submittals will be issued within 2 weeks after receipt of purchase order.",
    compliance="The equipment offered is listed as an acceptable model in Section 26 32 13.13, paragraph 3.1. Clarifications and exclusions are stated in Sections 5 and 6 of this proposal.",
    exclusions=[
        "5.1 Automatic transfer switch and its installation (provided by others under a separate contract).",
        "5.2 Sales and use tax.",
    ],
    terms=COMMON_TERMS + [
        # HIDDEN EXCLUSION: spec p.1 1.1.D and p.10 4.2.A.7 require these
        "6.6 Load bank testing, including the independent testing agency and the rental of load banks, is not included in this proposal and shall be provided by others. Vendor will attend one test day at no charge.",
        "6.7 Warranty starts on the date of startup or 6 months after delivery, whichever comes first.",
    ],
)

VENDOR_B = dict(
    vendor="Vendor B (synthetic)",
    title="Proposal VB-26-1142, VRE 60 kW generator",
    address="Fictional address, for hackathon testing only",
    number="VB-26-1142",
    date="2026-11-21",
    signer="Proposal Manager, Vendor B (synthetic)",
    equipment=[
        "Manufacturer and model: Cummins C60D6R, 60 kW diesel generator set, trailer-mounted.",
        "Product data sheet: Cummins S-6569 (file ds_generator_cummins_c60d6r_60hz.pdf).",
        "Quantity: 1.",
    ],
    items=[
        ("Cummins C60D6R generator set, trailer-mounted, with 100-gallon fuel tank and sound-attenuated, weatherproof enclosure", 49900),
        ("Portable Type DLO output cabling with inline cam-lock connectors", 2800),
        ("Manufacturer's field service: inspection, startup and operational checks", 2300),
        # spec p.1 1.1.D and p.10 4.2.A.7 (the item Vendor A excludes)
        ("Independent testing agency 4-hour load bank test at full load, including load banks", 3600),
        ("Spare parts for one year of operation and two sets of enclosure keys", 1500),
        ("Fuel for a full sub-base tank after commissioning", 400),
        ("Freight to site", 1900),
        ("1-year standard warranty", 0),
    ],
    options=[],
    lead_time="Delivery to site 18-22 weeks after receipt of purchase order.",
    compliance="Vendor B (synthetic) confirms that the equipment and services offered fully comply with Specification Section 26 32 13.13 without exception.",
    exclusions=[
        "5.1 Automatic transfer switch (by others).",
        "5.2 Sales and use tax.",
    ],
    terms=COMMON_TERMS + [
        # HIDDEN EXCLUSION: spec p.10 4.2.B.5 requires training
        "6.6 Training of Owner's personnel can be provided at additional cost and is not part of this proposal.",
        "6.7 Warranty starts on the date of shipment.",
    ],
)

VENDOR_C = dict(
    vendor="Vendor C (synthetic)",
    title="Proposal VC-1126-03, VRE 60 kW generator",
    address="Fictional address, for hackathon testing only",
    number="VC-1126-03",
    date="2026-11-24",
    signer="Account Manager, Vendor C (synthetic)",
    equipment=[
        "Manufacturer and model: Cummins C60D6C, 60 kW diesel generator set, with mobile capable platform option including trailer package.",
        "Product data sheet: Cummins NAS-6211a-EN (file ds_generator_cummins_c60d6c_60hz.pdf).",
        "Quantity: 1.",
    ],
    items=[
        # spec p.1 1.1.A; p.3 3.1 acceptable models
        ("Cummins C60D6C generator set on permanent trailer, with sub-base 100-gallon fuel tank and level 2 sound-attenuated, weatherproof enclosure", 57900),
        # spec p.1 1.1.C and 1.2.A
        ("Portable Type DLO output cabling with inline cam-lock connectors, rated for full load output", 3000),
        # spec p.10 4.2.B.1-4
        ("Manufacturer's field service representative: inspection, pre-startup checks, initial startup and written statement", 2450),
        # spec p.10 4.2.B.5
        ("Training of facility operation and maintenance personnel", 1100),
        # spec p.1 1.1.D and p.10 4.2.A.7
        ("Independent testing agency 4-hour load bank test at full load, including load banks, results to Owner", 3400),
        # spec p.3 2.4.D and 2.4.C.3
        ("Spare parts and extra materials for one year of operation, and two sets of enclosure keys", 1700),
        # spec p.9 4.1.C
        ("Fuel for a full sub-base tank after completion of commissioning", 425),
        ("Freight to site", 1950),
        # spec p.9 4.1.F
        ("1-year standard warranty", 0),
    ],
    # TRAP: the printed total does not match the line items (items add up to 71,925)
    printed_total=71295,
    options=[("Extended warranty, 5 years total, through the generator manufacturer", 3900)],
    # TRAP: "ARO" = after receipt of order (after PO)
    lead_time="Delivery to site 16-18 weeks ARO.",
    compliance="The equipment offered is listed as an acceptable model in Section 26 32 13.13, paragraph 3.1. Clarifications and exclusions are stated in Sections 5 and 6 of this proposal.",
    exclusions=[
        "5.1 Automatic transfer switch (provided by others).",
        "5.2 Sales and use tax.",
    ],
    terms=COMMON_TERMS + [
        "6.6 Warranty starts on the date of startup.",
    ],
)

VENDOR_D = dict(
    vendor="Vendor D (synthetic)",
    title="Proposal VD-0459, VRE 60 kW generator",
    address="Fictional address, for hackathon testing only",
    number="VD-0459",
    date="2026-11-25",
    signer="Sales Director, Vendor D (synthetic)",
    equipment=[
        "Manufacturer and model: Cummins C60D6R, 60 kW diesel generator set, trailer-mounted.",
        "Product data sheet: Cummins S-6569 (file ds_generator_cummins_c60d6r_60hz.pdf).",
        "Quantity: 1.",
    ],
    items=[
        ("Cummins C60D6R generator set, trailer-mounted, with 100-gallon fuel tank and sound-attenuated, weatherproof enclosure", 48700),
        ("Portable Type DLO output cabling with inline cam-lock connectors", 2650),
        # TRAP: training is bundled into this line (spec p.10 4.2.B.1-5), so it is included, not excluded
        ("Manufacturer's field service: inspection, startup, operational checks, written statement, and one training session for Owner's operation and maintenance personnel", 2900),
        # spec p.1 1.1.D and p.10 4.2.A.7
        ("Independent testing agency 4-hour load bank test at full load, including load banks", 3300),
        ("Spare parts for one year of operation and two sets of enclosure keys", 1400),
        ("Fuel for a full sub-base tank after commissioning", 380),
        ("1-year standard warranty", 0),
    ],
    # TRAP: fine-print freight exclusion under the price table (spec needs delivery to site)
    pricing_note="Prices are FOB factory; freight to site is not included.",
    options=[],
    # Lead time after approved submittals; submittals issued 3 weeks after PO
    lead_time="Delivery to site 20-24 weeks after approval of submittals. Submittals will be issued within 3 weeks after receipt of purchase order.",
    # TRAP: false full-compliance claim (C60D6R is not on the acceptable list, spec p.3 3.1)
    compliance="Vendor D (synthetic) confirms that the equipment and services offered fully comply with Specification Section 26 32 13.13 without exception.",
    exclusions=[
        "5.1 Automatic transfer switch (by others).",
        "5.2 Sales and use tax.",
        # TRAP: spec p.1 1.1.E requires the Contractor to handle air permitting; no bidder prices it
        "5.3 Air permit applications and fees (Virginia Department of Environmental Quality) are by the Owner.",
    ],
    terms=COMMON_TERMS + [
        "6.6 Warranty starts on the date of shipment.",
    ],
)

if __name__ == "__main__":
    default = Path(__file__).resolve().parent.parent / "data" / "bids"
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else default
    out.mkdir(parents=True, exist_ok=True)
    for name, b in [("bid_vregen_vendora_synthetic.pdf", VENDOR_A),
                    ("bid_vregen_vendorb_synthetic.pdf", VENDOR_B),
                    ("bid_vregen_vendorc_synthetic.pdf", VENDOR_C),
                    ("bid_vregen_vendord_synthetic.pdf", VENDOR_D)]:
        total = build(str(out / name), b)
        print(out / name, money(total))
