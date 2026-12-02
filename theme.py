"""SpecCheck app theme: pale sky-blue work area, steel-teal sidebar.

Usage in app.py (once, right after st.set_page_config):

    from theme import apply_theme, logo_html, pill_html, PALETTE, VERDICT
    apply_theme()
    st.sidebar.markdown(logo_html(), unsafe_allow_html=True)

Colours live in PALETTE / VERDICT / CHART so app.py and app_data.py can
read them instead of hard-coded hex values.
"""

from html import escape
from string import Template

# Core colours
PALETTE = {
    "page": "#EEF6FD",        # main area background
    "card": "#FFFFFF",        # award card, Ripple rows, chart boxes
    "card_alt": "#D8ECFB",    # info strip, selected rows, widget fills
    "border": "#C9DFF3",      # 1px card and table borders
    "ink": "#0B2545",         # titles, table text
    "body": "#1E3D63",        # paragraphs, secondary cells
    "muted": "#4A6585",       # captions, table headers, axis labels
    "accent": "#0B2545",      # active tab, winner outline
    "link": "#1F5FBF",        # links, source citations
    # Sidebar
    "side": "#3E7590",        # steel-teal sidebar
    "side_ink": "#F4F7FA",    # SpecCheck name, labels, stats
    "side_soft": "#D3E2EA",   # small sidebar labels
    "side_line": "#6A97AC",   # sidebar dividers and borders
    "side_field": "#35677F",  # sidebar inputs (select box)
    "side_button": "#0B2545", # Run live button and logo badge
    "side_button_ink": "#FFFFFF",
    "side_button_hover": "#16365F",
}

# Verdict and risk colours: solid pill, text on pill, soft tint, text on tint
VERDICT = {
    "complies": {"solid": "#23775D", "on": "#FFFFFF", "tint": "#DDF2EA", "on_tint": "#145C47"},
    "deviates": {"solid": "#C2364A", "on": "#FFFFFF", "tint": "#FBE3E6", "on_tint": "#8E1F31"},
    "needs_review": {"solid": "#F5D76E", "on": "#4A3A06", "tint": "#FDF5D6", "on_tint": "#6B5410"},
    "missing": {"solid": "#6AA9DE", "on": "#0B2545", "tint": "#E3EFFA", "on_tint": "#1E3D63"},
}

VERDICT_LABEL = {
    "complies": "Complies",
    "deviates": "Deviates",
    "needs_review": "Needs review",
    "missing": "Missing",
}

# Chart colours (delivery timeline and bid bars)
CHART = {
    "early": VERDICT["complies"]["solid"],   # low risk / on time
    "late": VERDICT["deviates"]["solid"],    # high risk / late
    "need_by": "#E3B341",                    # need-by line
    "po": PALETTE["muted"],                  # PO dashed line
    "quoted": "#6AA9DE",                     # quoted price bar
    "leveled_add": "#F5D76E",                # part added by leveling
}

# Old app colour -> new colour, for find-and-replace
OLD_TO_NEW = {
    "#F2F3F7": PALETTE["page"],                  # page background
    "#0e1a40": PALETTE["side"],                  # sidebar
    "#121d45": PALETTE["card"],                  # cards: text on them must become ink
    "#4fc1c6": VERDICT["complies"]["solid"],     # good / complies
    "#f7e463": VERDICT["needs_review"]["solid"], # needs review (need-by line: CHART["need_by"])
    "#ff8a76": VERDICT["deviates"]["solid"],     # deviation / high risk
    "#3b4fd8": PALETTE["accent"],                # actions
}

FONTS_URL = (
    "https://fonts.googleapis.com/css2?"
    "family=Plus+Jakarta+Sans:wght@500;700;800"
    "&family=Inter:wght@400;500;600"
    "&family=JetBrains+Mono:wght@400;500&display=swap"
)

_CHECK_SVG = (
    '<svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">'
    '<path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="$side_button_ink" '
    'stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

_CSS = Template("""
@import url('$fonts_url');

/* Fonts */
.stApp, .stApp p, .stApp li, .stApp label, .stApp td, .stApp th, .stApp input {
  font-family: 'Inter', Arial, sans-serif;
}
.stApp h1, .stApp h2, .stApp h3, .stApp h4 {
  font-family: 'Plus Jakarta Sans', Arial, sans-serif;
  color: $ink;
  letter-spacing: -0.01em;
}
.stApp h1 { font-weight: 800; }
.stApp h2, .stApp h3, .stApp h4 { font-weight: 700; }
.stApp code, .sc-mono { font-family: 'JetBrains Mono', monospace; }

/* Page */
.stApp { background-color: $page; }

/* Sidebar: steel-teal with a drafting grid */
section[data-testid="stSidebar"] {
  background-color: $side;
  background-image:
    linear-gradient(rgba(255,255,255,.20) 1.5px, transparent 1.5px),
    linear-gradient(90deg, rgba(255,255,255,.20) 1.5px, transparent 1.5px),
    linear-gradient(rgba(255,255,255,.09) 1px, transparent 1px),
    linear-gradient(90deg, rgba(255,255,255,.09) 1px, transparent 1px);
  background-size: 90px 90px, 90px 90px, 18px 18px, 18px 18px;
}
section[data-testid="stSidebar"] hr { border-color: $side_line; }

/* Sidebar buttons (Run live popover and normal buttons): navy, white text */
section[data-testid="stSidebar"] [data-testid="stPopover"] button,
section[data-testid="stSidebar"] .stButton > button {
  background-color: $side_button !important;
  border: 1px solid $side_button !important;
  color: $side_button_ink !important;
  font-weight: 600;
  border-radius: 8px;
}
section[data-testid="stSidebar"] [data-testid="stPopover"] button p,
section[data-testid="stSidebar"] .stButton > button p {
  color: $side_button_ink !important;
}
section[data-testid="stSidebar"] [data-testid="stPopover"] button:hover,
section[data-testid="stSidebar"] .stButton > button:hover {
  background-color: $side_button_hover !important;
  border-color: $side_button_hover !important;
}

/* Logo */
.sc-logo { display: flex; align-items: center; gap: 8px; margin: 0 0 12px; }
.sc-logo-badge {
  width: 28px; height: 28px; border-radius: 7px;
  background: $side_button; display: grid; place-items: center;
}
.sc-logo-name {
  font: 700 18px 'Plus Jakarta Sans', Arial, sans-serif;
  color: $side_ink;
}

/* Sidebar stats (use with sc-stat in your own HTML) */
.sc-stat { border-top: 1px solid $side_line; padding-top: 8px; margin-top: 8px; }
.sc-stat-label { font-size: 12px; color: $side_soft; margin: 0; }
.sc-stat-value { font-size: 16px; font-weight: 600; color: $side_ink; margin: 0; }

/* Tabs */
.stTabs [data-baseweb="tab-list"] { gap: 20px; border-bottom: 1px solid $border; }
.stTabs [data-baseweb="tab"] p { color: $muted; font-weight: 500; }
.stTabs [aria-selected="true"] p { color: $ink; font-weight: 600; }
.stTabs [data-baseweb="tab-highlight"] { background-color: $accent; }

/* Cards and strips for hand-built HTML */
.sc-card {
  background: $card; border: 1px solid $border; border-radius: 8px;
  padding: 14px 16px; color: $ink;
}
.sc-card-win { border: 2px solid $accent; }
.sc-strip {
  background: $card_alt; color: $ink; border-radius: 8px;
  padding: 8px 12px; display: flex; gap: 18px; flex-wrap: wrap;
}
.sc-banner {
  background: $review_tint; color: $review_on_tint; border-radius: 8px;
  padding: 8px 12px; font-weight: 500;
}
.sc-label { font-size: 12px; color: $muted; margin: 0; }
.sc-muted { color: $muted; }
.sc-body { color: $body; }
.stApp a, .sc-link { color: $link; }

/* Verdict pills (solid) and tints (evidence panels, review groups) */
.sc-pill {
  display: inline-block; font-weight: 600; font-size: 12px;
  padding: 2px 10px; border-radius: 999px; white-space: nowrap;
}
.sc-pill-complies { background: $complies_solid; color: $complies_on; }
.sc-pill-deviates { background: $deviates_solid; color: $deviates_on; }
.sc-pill-needs_review { background: $review_solid; color: $review_on; }
.sc-pill-missing { background: $missing_solid; color: $missing_on; }
.sc-tint-complies { background: $complies_tint; color: $complies_on_tint; }
.sc-tint-deviates { background: $deviates_tint; color: $deviates_on_tint; }
.sc-tint-needs_review { background: $review_tint; color: $review_on_tint; }
.sc-tint-missing { background: $missing_tint; color: $missing_on_tint; }
.sc-tint-complies, .sc-tint-deviates, .sc-tint-needs_review, .sc-tint-missing {
  border-radius: 8px; padding: 10px 12px;
}
""")


def _values():
    v = dict(PALETTE)
    v["fonts_url"] = FONTS_URL
    for key, prefix in (("complies", "complies"), ("deviates", "deviates"),
                        ("needs_review", "review"), ("missing", "missing")):
        c = VERDICT[key]
        v[prefix + "_solid"] = c["solid"]
        v[prefix + "_on"] = c["on"]
        v[prefix + "_tint"] = c["tint"]
        v[prefix + "_on_tint"] = c["on_tint"]
    return v


def theme_css():
    """Return the full theme stylesheet as a string."""
    return _CSS.substitute(_values())


def apply_theme():
    """Inject the theme stylesheet into the running Streamlit page."""
    import streamlit as st
    st.markdown("<style>" + theme_css() + "</style>", unsafe_allow_html=True)


def logo_html(name="SpecCheck"):
    """Navy badge with a white check, and the name in light text."""
    check = Template(_CHECK_SVG).substitute(PALETTE)
    return (
        '<div class="sc-logo"><span class="sc-logo-badge">' + check + "</span>"
        '<span class="sc-logo-name">' + escape(name) + "</span></div>"
    )


def pill_html(verdict, label=None):
    """Solid verdict pill. verdict: complies / deviates / needs_review / missing."""
    if verdict not in VERDICT:
        verdict = "needs_review"
    text = label if label is not None else VERDICT_LABEL[verdict]
    return '<span class="sc-pill sc-pill-' + verdict + '">' + escape(str(text)) + "</span>"


def stat_html(label, value):
    """One sidebar stat block (label above, value below)."""
    return (
        '<div class="sc-stat"><p class="sc-stat-label">' + escape(str(label)) + "</p>"
        '<p class="sc-stat-value">' + escape(str(value)) + "</p></div>"
    )
