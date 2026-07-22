"""SiteVue AI brand theme for the Streamlit shell.

Single source of truth for brand tokens on the Python side (the editor
frontend has its own copy in `frontend/src/theme.ts` — keep in sync).
Colors and type ramp come from the SiteVue Brand Kit v1.0 (June 2026):
gold #FDAF07 accent on black #111111 / charcoal #262626 surfaces,
Inter Tight for display, Inter for body.

`.streamlit/config.toml` sets the base widget colors; `inject()` layers
the brand typography and chrome on top (config.toml can't load custom
fonts on Streamlit 1.35).
"""
from __future__ import annotations

import streamlit as st

# Brand tokens — SiteVue Brand Kit v1.0
GOLD = "#FDAF07"
BLACK = "#111111"
CHARCOAL = "#262626"
WHITE = "#FFFFFF"
GRAY_MID = "#9A9A9A"
SKY = "#5A96F0"  # app/data contexts only
OFF_WHITE = "#F2F1EF"

_CSS = f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&family=Inter+Tight:wght@700;800;900&display=swap');

/* ---- type ------------------------------------------------------------ */
html, body, .stApp, .stApp p, .stApp li, .stApp label,
.stApp input, .stApp textarea, .stApp select, .stApp button {{
    font-family: 'Inter', -apple-system, sans-serif;
}}
.stApp h1, .stApp h2, .stApp h3 {{
    font-family: 'Inter Tight', 'Inter', sans-serif;
    font-weight: 800;
    letter-spacing: -0.01em;
}}
.stApp code, .stApp pre, .stApp kbd {{
    font-family: ui-monospace, 'SF Mono', Menlo, monospace;
}}

/* ---- branded header ---------------------------------------------------- */
.sv-overline {{
    font-family: 'Inter', sans-serif;
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.22em;
    text-transform: uppercase;
    color: {GOLD};
    margin-bottom: 0.35rem;
}}
.sv-title {{
    font-family: 'Inter Tight', sans-serif;
    font-weight: 900;
    font-size: 2.6rem;
    line-height: 1.05;
    color: {WHITE};
    margin: 0;
}}
.sv-rule {{
    width: 64px;
    height: 4px;
    background: {GOLD};
    margin: 0.8rem 0 0.7rem;
}}
.sv-sub {{
    font-size: 0.95rem;
    color: {GRAY_MID};
    margin: 0 0 0.25rem;
    max-width: 60ch;
}}

/* ---- tabs: uppercase labels, gold active indicator --------------------- */
.stTabs [data-baseweb="tab-list"] {{
    gap: 0.25rem;
    border-bottom: 1px solid {CHARCOAL};
}}
.stTabs [data-baseweb="tab"] {{
    font-family: 'Inter', sans-serif;
    font-size: 0.78rem;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    color: {GRAY_MID};
    padding: 0.55rem 1rem;
    background: transparent;
}}
.stTabs [data-baseweb="tab"][aria-selected="true"] {{
    color: {GOLD};
}}
.stTabs [data-baseweb="tab-highlight"] {{
    background-color: {GOLD};
    height: 3px;
}}
.stTabs [data-baseweb="tab-border"] {{
    background-color: {CHARCOAL};
}}

/* ---- buttons: gold CTA primary, charcoal secondary --------------------- */
.stButton > button[kind="primary"],
.stDownloadButton > button[kind="primary"],
.stFormSubmitButton > button {{
    background: {GOLD};
    color: {BLACK};
    border: none;
    border-radius: 4px;
    font-weight: 700;
}}
.stButton > button[kind="primary"]:hover,
.stDownloadButton > button[kind="primary"]:hover,
.stFormSubmitButton > button:hover {{
    background: #E69E00;
    color: {BLACK};
}}
.stButton > button[kind="secondary"],
.stDownloadButton > button[kind="secondary"] {{
    background: {CHARCOAL};
    color: {WHITE};
    border: 1px solid #3a3a3a;
    border-radius: 4px;
    font-weight: 600;
}}
.stButton > button[kind="secondary"]:hover,
.stDownloadButton > button[kind="secondary"]:hover {{
    border-color: {GOLD};
    color: {GOLD};
}}

/* ---- metrics: Inter Tight numerals in gold ----------------------------- */
[data-testid="stMetricValue"] {{
    font-family: 'Inter Tight', sans-serif;
    font-weight: 800;
    color: {GOLD};
}}
[data-testid="stMetricLabel"] {{
    font-size: 0.72rem;
    font-weight: 700;
    letter-spacing: 0.1em;
    text-transform: uppercase;
    color: {GRAY_MID};
}}

/* ---- surfaces ----------------------------------------------------------- */
[data-testid="stExpander"] {{
    background: {CHARCOAL};
    border: 1px solid #333;
    border-radius: 6px;
}}
[data-testid="stFileUploaderDropzone"] {{
    background: {CHARCOAL};
    border: 1px dashed #4a4a4a;
}}
.stApp hr {{
    border-color: {CHARCOAL};
}}
</style>
"""


def inject() -> None:
    """Apply the brand stylesheet. Call once per page, after set_page_config."""
    st.markdown(_CSS, unsafe_allow_html=True)


def header(title: str, subtitle: str, overline: str = "SITEVUE AI PLATFORM") -> None:
    """Branded page header: gold overline, display title, gold rule, subtitle."""
    st.markdown(
        f"""
        <div class="sv-header">
          <div class="sv-overline">{overline}</div>
          <h1 class="sv-title">{title}</h1>
          <div class="sv-rule"></div>
          <p class="sv-sub">{subtitle}</p>
        </div>
        """,
        unsafe_allow_html=True,
    )
