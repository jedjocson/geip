"""GEIP dashboard: which countries should we target for client acquisition?

Reads the dbt marts in Supabase (read-only role, see migrations/003_dashboard_reader.sql) and
filters them in memory: the marts are a few hundred rows.

    streamlit run dashboard/app.py

Connection: DASHBOARD_DATABASE_URL from Streamlit secrets (.streamlit/secrets.toml locally, the
app's Secrets on Streamlit Community Cloud), else the environment, else DATABASE_URL in .env.
"""

from __future__ import annotations

import os
from pathlib import Path

import altair as alt
import pandas as pd
import psycopg
import streamlit as st

IMPORTS = "WTO.BAT_BV_M.SI"
# The same imports from one partner: us and the two competitors buyers compare us with. Name, color slot.
PARTNERS = {"PHL": ("Philippines", 0), "IND": ("India", 1), "VNM": ("Viet Nam", 2)}
FROM = {iso: f"{IMPORTS}.{iso}" for iso in PARTNERS}
SELLING = "ESTAT.I_IUSELL.IND_TOTAL.PC_IND"
ENGLISH = "EB.ENGLISH.TOTAL.PC_RESP"
ICT_GVA = "ESTAT.ISOC_BDE15AG.ICT"  # ICT sector share of gross value added: total ...
ICT_GVA_MANUF = "ESTAT.ISOC_BDE15AG.C_ICT"  # ... manufacturing ...
ICT_GVA_SERV = "ESTAT.ISOC_BDE15AG.G-U_ICT"  # ... and services (tooltips only)
AI = "ESTAT.ISOC_EB_AIN2.E_AI_TANY"  # enterprises (10+ employees) using at least one AI technology
AI_PURPOSE = "ESTAT.ISOC_EB_AIN2.E_AI_P1ANY"  # ... using AI for at least one business purpose ...
AI_OWN = "ESTAT.ISOC_EB_AIN2.E_AI_ADOWN"  # ... whose AI was developed by own employees ...
AI_CONSIDERED = "ESTAT.ISOC_EB_AIN2.E_AI_EC"  # ... that ever considered using AI (tooltips only)
LABOUR = "ESTAT.LC_LCI_LEV.D1_D4_MD5"  # hourly labour cost in information and communication, EUR ...
LABOUR_WAGES = "ESTAT.LC_LCI_LEV.D11"  # ... of which wages and salaries ...
LABOUR_NONWAGE = "ESTAT.LC_LCI_LEV.D12_D4_MD5"  # ... and non-wage costs, EUR ...
LABOUR_NONWAGE_SHARE = "ESTAT.LC_LCI_LEV.D2-D4_MD5_RAT"  # ... and their share, % (tooltips only)

# Working-hours overlap: must match the dbt vars home_timezone and workday_start/end_hour.
HOME_CITY = "Manila"
HOME_UTC_OFFSET = 8  # Asia/Manila, no daylight saving
WORKDAY = (9, 17)

HIGHLIGHT = "#257de0"  # categorical slot 1; every single-series mark uses it
# Categorical palette in fixed slot order (dataviz skill, light mode; passes the adjacent-pair checks for
# stacked bars). Each scoring indicator owns one slot, so its color never changes when others are hidden.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647",
          "#0b7285"]  # slot 9 (dark teal) added for "Buys from PH"; next to red in the stacked bar
# The theme is pinned to light in .streamlit/config.toml, so these are light-surface steps.
MUTED = "#c2c2c2"  # context lines
INK = "#191919"  # direct labels
RULE = "#9c9c9c"  # median rules

st.set_page_config(page_title="GEIP: where to look for clients", page_icon="🌍", layout="wide")


# --- data --------------------------------------------------------------------------------------

def database_url() -> str:
    try:
        if "DASHBOARD_DATABASE_URL" in st.secrets:
            return st.secrets["DASHBOARD_DATABASE_URL"]
    except FileNotFoundError:  # no secrets.toml at all
        pass
    if url := os.environ.get("DASHBOARD_DATABASE_URL") or os.environ.get("DATABASE_URL"):
        return url
    try:
        from dotenv import dotenv_values

        env = dotenv_values(Path(__file__).resolve().parents[1] / ".env")
        if url := env.get("DASHBOARD_DATABASE_URL") or env.get("DATABASE_URL"):
            return url
    except ImportError:
        pass
    st.error("No database configured: set DASHBOARD_DATABASE_URL in .streamlit/secrets.toml (see SETUP.md).")
    st.stop()


@st.cache_data(ttl=3600, show_spinner="Loading data…")
def load() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    with psycopg.connect(database_url(), connect_timeout=15) as conn:
        def frame(sql: str) -> pd.DataFrame:
            cur = conn.execute(sql)
            return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])

        long = frame("""
            select country_code, country_name, indicator_code, indicator_name, unit, frequency,
                   year, value, yoy_pct_change, updated_at
            from marts.mart_indicator_by_country_year
        """)
        latest = frame("""
            select country_code, indicator_code, year, value, yoy_pct_change, years_behind
            from marts.mart_indicator_latest
        """)
        try:
            with conn.transaction():
                overlap = frame("""
                    select country_code, timezone, utc_offset_winter_h, utc_offset_summer_h,
                           ph_overlap_winter_h, ph_overlap_summer_h
                    from marts.mart_country_timezone_overlap
                """)
        except psycopg.errors.UndefinedTable:  # built after the other marts; empty until the next run
            overlap = pd.DataFrame(columns=["country_code", "timezone", "utc_offset_winter_h", "utc_offset_summer_h",
                                            "ph_overlap_winter_h", "ph_overlap_summer_h"])
    long["value"] = long["value"].astype(float)
    latest["value"] = latest["value"].astype(float)
    for c in ("utc_offset_winter_h", "utc_offset_summer_h", "ph_overlap_winter_h", "ph_overlap_summer_h"):
        overlap[c] = overlap[c].astype(float)
    return long, latest, overlap


def cagr(series: pd.DataFrame) -> float | None:
    """Average yearly growth between the first and last year present in `series` (year, value)."""
    s = series.dropna().sort_values("year")
    if len(s) < 2 or s["value"].iloc[0] <= 0:
        return None
    years = s["year"].iloc[-1] - s["year"].iloc[0]
    return (s["value"].iloc[-1] / s["value"].iloc[0]) ** (1 / years) - 1


# --- charts ------------------------------------------------------------------------------------

def trend_chart(df: pd.DataFrame, focus: str, y_title: str, y_format: str) -> alt.Chart:
    """All countries as thin muted lines; the focus country in the highlight color, labelled."""
    muted = MUTED
    base = alt.Chart(df).encode(
        x=alt.X("year:O", title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("y:Q", title=y_title, axis=alt.Axis(format=y_format, grid=True)),
        detail="country_name:N",
    )
    others = base.transform_filter(alt.datum.country_name != focus).mark_line(strokeWidth=1.5, color=muted)
    main = base.transform_filter(alt.datum.country_name == focus).mark_line(strokeWidth=2.5, color=HIGHLIGHT)
    hover = alt.selection_point(on="pointerover", nearest=True, fields=["year", "country_name"], empty=False)
    points = base.mark_circle(size=90, opacity=0).encode(
        tooltip=[
            alt.Tooltip("country_name:N", title="Country"),
            alt.Tooltip("year:O", title="Year"),
            alt.Tooltip("y:Q", title=y_title, format=y_format),
        ]
    ).add_params(hover)
    dot = base.mark_circle(size=70).encode(
        color=alt.condition(alt.datum.country_name == focus, alt.value(HIGHLIGHT), alt.value(muted))
    ).transform_filter(hover)
    end = df[df["country_name"] == focus].sort_values("year").tail(1)
    label = alt.Chart(end).mark_text(align="left", dx=6, fontWeight="bold", color=INK).encode(
        x="year:O", y="y:Q", text="country_name:N"
    )
    return (others + main + points + dot + label).properties(height=340)


def ranked_bars(df: pd.DataFrame, x: str, x_title: str, x_format: str, tooltip_extra: list) -> alt.Chart:
    return alt.Chart(df).mark_bar(color=HIGHLIGHT, cornerRadiusEnd=4, height={"band": 0.7}).encode(
        y=alt.Y("country_name:N", sort="-x", title=None),
        x=alt.X(f"{x}:Q", title=x_title, axis=alt.Axis(format=x_format)),
        tooltip=[alt.Tooltip("country_name:N", title="Country"),
                 alt.Tooltip(f"{x}:Q", title=x_title, format=",.1f"), *tooltip_extra],
    ).properties(height=34 * len(df) + 20)


# --- scoring -------------------------------------------------------------------------------------

# Indicators sales can weight: key (URL parameter w_<key>), label, shortlist column, default weight,
# tooltip format. Order = color slot. GVA share and labour cost cut both ways, so their direction is a
# switch (URL parameter hi_<key>); every other indicator is higher-is-better.
SCORED = [
    ("size", "Market size", "imports_bn", 3, ",.1f"),
    ("growth", "Growth", "growth_pa", 2, "+.1f"),
    ("selling", "Selling online", "selling_pct", 1, ".0f"),
    ("gva", "ICT share of GVA", "gva_pct", 0, ".1f"),
    ("ai", "AI adoption", "ai_pct", 1, ".0f"),
    ("labour", "ICT labour cost", "labour_eur", 1, ".1f"),
    ("english", "English speakers", "english_pct", 1, ".0f"),
    ("overlap", f"{HOME_CITY} overlap", "overlap_winter_h", 1, "g"),
    ("phl", "Buys from PH", "phl_share_pct", 1, ".2f"),
]
COLOR_OF = {label: SERIES[i] for i, (_, label, *_rest) in enumerate(SCORED)}
DIRECTED = {"gva": True, "labour": True}  # default: higher is better


def query_int(name: str, default: int) -> int:
    try:
        return min(5, max(0, int(st.query_params.get(name, default))))
    except ValueError:
        return default


def reset_priorities() -> None:
    for key, _, _, default, _ in SCORED:
        st.session_state[f"w_{key}"] = default
    for key, default in DIRECTED.items():
        st.session_state[f"hi_{key}"] = default


def score(short: pd.DataFrame, indicators: list, weights: dict, higher: dict) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Weighted score 0-100 per country and each indicator's contribution to it.

    Each indicator is turned into a rank among the countries shown (0 = lowest, 100 = highest, ties share
    the average), flipped where lower is better. A country missing an indicator is scored on the rest:
    weights are re-divided over what it has, and `coverage` says how much of the total weight that is.
    """
    parts, total = [], sum(weights[k] for k, *_ in indicators)
    for key, label, col, _, fmt in indicators:
        w = weights[key]
        if not w:
            continue
        v = pd.to_numeric(short[col], errors="coerce")
        n = v.notna().sum()
        r = (v.rank(method="average") - 1) / (n - 1) if n > 1 else v.notna().astype(float)
        if not higher.get(key, True):
            r = 1 - r
        parts.append(pd.DataFrame({"country_name": short["country_name"], "indicator": label, "weight": w,
                                   "rank_score": r * 100, "value": v, "fmt": fmt}))
    if not parts:
        return short.assign(score=None, coverage=None), pd.DataFrame()
    long_parts = pd.concat(parts).dropna(subset=["rank_score"])
    have = long_parts.groupby("country_name")["weight"].sum()
    long_parts["contribution"] = long_parts["rank_score"] * long_parts["weight"] / long_parts["country_name"].map(have)
    scored = short.assign(
        score=short["country_name"].map(long_parts.groupby("country_name")["contribution"].sum()),
        coverage=short["country_name"].map(have / total * 100).fillna(0),
    )
    return scored, long_parts


# --- page --------------------------------------------------------------------------------------

long, latest, overlap = load()
imports_all = long[long["indicator_code"] == IMPORTS]
names = imports_all.drop_duplicates("country_code").set_index("country_code")["country_name"].sort_values()
unit_of = long.drop_duplicates("indicator_code").set_index("indicator_code")[["unit", "frequency"]]
# Added after the other series: until the pipeline has loaded it, hide it rather than fail.
has_gva = ICT_GVA in unit_of.index
has_ai = AI in unit_of.index
has_labour = LABOUR in unit_of.index
has_overlap = not overlap.empty
has_partners = FROM["PHL"] in unit_of.index
overlap_of = overlap.set_index("country_code")

st.title("Which countries should we target for client acquisition?")
st.markdown(
    "Countries that already buy a lot of **telecommunications, computer and information services** from "
    "abroad have buyers used to foreign providers; fast growth means a market that is opening up. "
    "Treat the ranking as a shortlist to investigate, not a decision."
)

years = sorted(imports_all["year"].unique())
f1, f2, f3 = st.columns([3, 2, 1.4])
picked = f1.multiselect(
    "Countries", options=list(names.index), default=list(names.index), format_func=names.get,
)
y0, y1 = f2.select_slider("Period", options=years, value=(years[0], years[-1]))
focus = f3.selectbox(
    "Highlight in trends", options=[names[c] for c in picked] or list(names),
)
if not picked:
    st.info("Pick at least one country.")
    st.stop()
if y0 == y1:
    st.info("Pick a period of at least two years to see growth.")

available = {"gva": has_gva, "ai": has_ai, "labour": has_labour, "overlap": has_overlap, "phl": has_partners}
indicators = [i for i in SCORED if available.get(i[0], True)]
for key, _, _, default, _ in SCORED:  # first visit: start from the URL, else the defaults
    st.session_state.setdefault(f"w_{key}", query_int(f"w_{key}", default))
for key, default in DIRECTED.items():
    st.session_state.setdefault(f"hi_{key}", st.query_params.get(f"hi_{key}", str(int(default))) != "0")
with st.expander("Your priorities: weight the indicators that matter for this deal", expanded=True):
    st.caption("0 ignores an indicator, 5 makes it count five times as much as a 1. The score ranks the countries "
               "shown, so changing the country filter changes it too. The URL keeps your weights: copy it to share "
               "this view.")
    cols = st.columns(4)
    weights = {}
    for i, (key, label, *_rest) in enumerate(indicators):
        weights[key] = cols[i % 4].slider(label, 0, 5, key=f"w_{key}")
    d1, d2, d3 = st.columns([2, 2, 1])
    higher = {}
    if has_labour:
        higher["labour"] = d1.toggle("Higher labour cost is better", key="hi_labour",
                                     help="On: clients who can pay more and save most by outsourcing. "
                                          "Off: cheaper markets, but cheaper local competition too.")
    if has_gva:
        higher["gva"] = d2.toggle("Bigger ICT sector is better", key="hi_gva",
                                  help="On: tech-savvy buyers. Off: fewer strong local suppliers to compete with.")
    d3.button("Reset to defaults", on_click=reset_priorities)
for key in weights:
    st.query_params[f"w_{key}"] = str(weights[key])
for key, on in higher.items():
    st.query_params[f"hi_{key}"] = str(int(on))

in_scope = long[long["country_code"].isin(picked)]
in_period = in_scope[in_scope["year"].between(y0, y1)]

# Shortlist: one row per country, as of the end of the selected period.
rows = []
for code in picked:
    imp = in_period[(in_period["country_code"] == code) & (in_period["indicator_code"] == IMPORTS)]
    sell = in_period[(in_period["country_code"] == code) & (in_period["indicator_code"] == SELLING)]
    eng = in_scope[(in_scope["country_code"] == code) & (in_scope["indicator_code"] == ENGLISH)]
    gva = in_period[(in_period["country_code"] == code) & (in_period["indicator_code"] == ICT_GVA)]
    last_imp = imp.sort_values("year").tail(1)
    last_sell = sell.sort_values("year").tail(1)
    last_gva = gva.sort_values("year").tail(1)
    gva_year = int(last_gva["year"].iloc[0]) if len(last_gva) else None
    ai = in_period[(in_period["country_code"] == code) & (in_period["indicator_code"] == AI)]
    last_ai = ai.sort_values("year").tail(1)
    ai_year = int(last_ai["year"].iloc[0]) if len(last_ai) else None
    lab = in_period[(in_period["country_code"] == code) & (in_period["indicator_code"] == LABOUR)]
    last_lab = lab.sort_values("year").tail(1)
    lab_year = int(last_lab["year"].iloc[0]) if len(last_lab) else None

    def part(indicator: str, year: int | None) -> float | None:  # a related series in the same year as the headline
        v = in_period[(in_period["country_code"] == code) & (in_period["indicator_code"] == indicator)
                      & (in_period["year"] == year)]["value"]
        return v.iloc[0] if len(v) else None

    imp_year = int(last_imp["year"].iloc[0]) if len(last_imp) else None
    imp_total = last_imp["value"].iloc[0] if len(last_imp) else None
    from_ = {iso: part(FROM[iso], imp_year) for iso in PARTNERS}
    share = {iso: v / imp_total * 100 if v is not None and imp_total else None for iso, v in from_.items()}

    rows.append({
        "country_name": names[code],
        "imports_bn": last_imp["value"].iloc[0] / 1e9 if len(last_imp) else None,
        "imports_year": int(last_imp["year"].iloc[0]) if len(last_imp) else None,
        "growth_pa": cagr(imp[["year", "value"]]),
        "last_yoy": last_imp["yoy_pct_change"].iloc[0] if len(last_imp) else None,
        "selling_pct": last_sell["value"].iloc[0] if len(last_sell) else None,
        "selling_year": int(last_sell["year"].iloc[0]) if len(last_sell) else None,
        "gva_pct": last_gva["value"].iloc[0] if len(last_gva) else None,
        "gva_year": gva_year,
        "gva_manuf_pct": part(ICT_GVA_MANUF, gva_year),
        "gva_serv_pct": part(ICT_GVA_SERV, gva_year),
        "ai_pct": last_ai["value"].iloc[0] if len(last_ai) else None,
        "ai_year": ai_year,
        "ai_purpose_pct": part(AI_PURPOSE, ai_year),
        "ai_own_pct": part(AI_OWN, ai_year),
        "ai_considered_pct": part(AI_CONSIDERED, ai_year),
        "labour_eur": last_lab["value"].iloc[0] if len(last_lab) else None,
        "labour_year": lab_year,
        "labour_wages_eur": part(LABOUR_WAGES, lab_year),
        "labour_nonwage_eur": part(LABOUR_NONWAGE, lab_year),
        "labour_nonwage_pct": part(LABOUR_NONWAGE_SHARE, lab_year),
        "english_pct": eng["value"].iloc[0] if len(eng) else None,
        "overlap_winter_h": overlap_of["ph_overlap_winter_h"].get(code),
        "overlap_summer_h": overlap_of["ph_overlap_summer_h"].get(code),
        "years_behind": int(y1 - last_imp["year"].iloc[0]) if len(last_imp) else None,
        "phl_m": from_["PHL"] / 1e6 if from_["PHL"] is not None else None,
        **{f"{iso.lower()}_share_pct": share[iso] for iso in PARTNERS},
    })
short = pd.DataFrame(rows)
for c in ("growth_pa", "last_yoy"):  # fractions -> percent for display
    short[c] = pd.to_numeric(short[c]) * 100
short, contrib = score(short, indicators, weights, higher)
short = short.sort_values(["score", "imports_bn"], ascending=False, na_position="last")

top = short.dropna(subset=["imports_bn"]).head(1)
fastest = short.dropna(subset=["growth_pa"]).sort_values("growth_pa", ascending=False).head(1)
best = short.dropna(subset=["score"]).head(1)
k0, k1, k2, k3 = st.columns(4)
if len(best):
    k0.metric("Best match for your priorities", best["country_name"].iloc[0],
              f"score {best['score'].iloc[0]:.0f} of 100", delta_color="off", delta_arrow="off")
if len(top):
    k1.metric(f"Largest market, {int(top['imports_year'].iloc[0])}", top["country_name"].iloc[0],
              f"US$ {top['imports_bn'].iloc[0]:,.1f} bn of ICT services imports", delta_color="off", delta_arrow="off")
if len(fastest):
    k2.metric(f"Fastest growing, {y0}–{y1}", fastest["country_name"].iloc[0],
              f"{fastest['growth_pa'].iloc[0]:+.1f}% a year", delta_color="off", delta_arrow="off")
k3.metric("Countries compared", len(picked), f"{y0}–{y1}", delta_color="off", delta_arrow="off")

st.subheader("Shortlist")
st.caption(
    f"Latest values within {y0}–{y1}, best match for your priorities first. Growth is the average yearly change "
    "in ICT services imports between the first and last year in the period. Click a column header to sort."
)
missing = [name for name, has in (("ICT share of GVA (Eurostat isoc_bde15ag)", has_gva),
                                  ("ICT imports from the Philippines, India and Viet Nam (WTO BaTiS)", has_partners),
                                  ("AI adoption (Eurostat isoc_eb_ain2)", has_ai),
                                  ("ICT labour costs (Eurostat lc_lci_lev)", has_labour),
                                  (f"Working-hours overlap with {HOME_CITY}", has_overlap)) if not has]
if missing:
    st.caption(f"{' and '.join(missing)} {'isn' if len(missing) == 1 else 'aren'}'t loaded yet; "
               f"{'it appears' if len(missing) == 1 else 'they appear'} after the next pipeline run.")
shown = ["country_name", "score", "coverage", "imports_bn", "imports_year", "growth_pa", "last_yoy", "selling_pct", "selling_year",
         *(["gva_pct", "gva_year"] if has_gva else []), *(["ai_pct", "ai_year"] if has_ai else []),
         *(["labour_eur", "labour_year"] if has_labour else []), "english_pct",
         *(["overlap_winter_h", "overlap_summer_h"] if has_overlap else []),
         *(["phl_m", "phl_share_pct", "ind_share_pct"] if has_partners else []), "years_behind"]
st.dataframe(
    short[shown],
    hide_index=True,
    width="stretch",
    column_config={
        "country_name": st.column_config.TextColumn("Country"),
        "score": st.column_config.ProgressColumn("Score", format="%.0f", min_value=0, max_value=100,
                                                 help="Weighted average of each indicator's rank among the countries "
                                                      "shown (0 = lowest, 100 = highest), using your priorities"),
        "coverage": st.column_config.NumberColumn("Data for score", format="%.0f%%",
                                                  help="Share of your total weight this country has data for. "
                                                       "Below 100%, the score leaves the missing indicators out."),
        "imports_bn": st.column_config.NumberColumn("ICT imports (US$ bn)", format="%.1f",
                                                    help="Market size: imports of ICT services from the world, current US$"),
        "imports_year": st.column_config.NumberColumn("Year", format="%d"),
        "growth_pa": st.column_config.NumberColumn("Growth / yr", format="%+.1f%%",
                                                   help="Momentum: compound annual growth over the period"),
        "last_yoy": st.column_config.NumberColumn("Last YoY", format="%+.1f%%"),
        "selling_pct": st.column_config.ProgressColumn("Sell online (%)", format="%.0f%%", min_value=0, max_value=100,
                                                       help="Digital readiness: % of individuals who sold goods or services online (Eurostat)"),
        "selling_year": st.column_config.NumberColumn("Year ", format="%d"),
        "gva_pct": st.column_config.NumberColumn("ICT share of GVA (%)", format="%.1f%%",
                                                 help="ICT sector's share of the economy (gross value added, Eurostat). "
                                                      "High can mean tech-savvy buyers, but also strong local suppliers."),
        "gva_year": st.column_config.NumberColumn("Year  ", format="%d"),
        "ai_pct": st.column_config.ProgressColumn("Use AI (%)", format="%.0f%%", min_value=0, max_value=100,
                                                  help="% of enterprises with 10+ employees using at least one AI "
                                                       "technology (Eurostat). No data for Switzerland or the UK."),
        "ai_year": st.column_config.NumberColumn("Year   ", format="%d"),
        "labour_eur": st.column_config.NumberColumn("ICT labour cost (€/h)", format="€%.1f",
                                                    help="Average hourly labour cost in information and communication "
                                                         "(Eurostat). High: clients who can pay more, and who may save by "
                                                         "outsourcing. Low: cheaper local competition."),
        "labour_year": st.column_config.NumberColumn("Year    ", format="%d"),
        "english_pct": st.column_config.ProgressColumn("Speak English (%)", format="%.0f%%", min_value=0, max_value=100,
                                                       help="Special Eurobarometer 540 (2023); EU countries only"),
        "overlap_winter_h": st.column_config.NumberColumn(f"{HOME_CITY} overlap, winter (h)", format="%g",
                                                          help=f"Hours when both a {WORKDAY[0]}–{WORKDAY[1] - 12} {HOME_CITY} workday and a {WORKDAY[0]}–{WORKDAY[1] - 12} "
                                                           "local workday are running. Winter = European standard time. "
                                                           "0 h means the days only touch, not that they are far apart."),
        "overlap_summer_h": st.column_config.NumberColumn("summer (h)", format="%g",
                                                          help="The same in summer (European daylight-saving time); "
                                                               "the Philippines doesn't change its clocks."),
        "phl_m": st.column_config.NumberColumn("From PH (US$ m)", format="%,.0f",
                                               help="ICT services imported from the Philippines in the same year as "
                                                    "ICT imports (WTO BaTiS bilateral), current US$ millions"),
        "phl_share_pct": st.column_config.NumberColumn("PH share (%)", format="%.2f%%",
                                                       help="Imports from the Philippines as a % of all ICT services "
                                                            "imports: how used this market already is to Filipino providers"),
        "ind_share_pct": st.column_config.NumberColumn("India share (%)", format="%.1f%%",
                                                       help="The same for India, the biggest offshore competitor"),
        "years_behind": st.column_config.NumberColumn("Years behind", format="%d",
                                                      help="Freshness: end of period minus the latest year with data"),
    },
)

if len(contrib):
    st.subheader("What drives each score")
    st.caption("Each segment is one indicator's share of the score: its rank among the countries shown times its "
               "weight. Hover a segment for the underlying value.")
    order = list(short.dropna(subset=["score"])["country_name"])
    contrib = contrib[contrib["country_name"].isin(order)].copy()
    contrib["value_text"] = [format(v, f) if pd.notna(v) else "–" for v, f in zip(contrib["value"], contrib["fmt"])]
    used = [label for _, label, *_rest in indicators if label in set(contrib["indicator"])]
    colors = alt.Scale(domain=used, range=[COLOR_OF[u] for u in used])
    contrib["slot"] = contrib["indicator"].map({u: i for i, u in enumerate(used)})
    bars = alt.Chart(contrib).mark_bar(height={"band": 0.7}, stroke="white", strokeWidth=2).encode(
        y=alt.Y("country_name:N", sort=order, title=None),
        x=alt.X("contribution:Q", title="Score (0-100)", stack="zero", scale=alt.Scale(domain=[0, 100])),
        color=alt.Color("indicator:N", scale=colors, sort=used, title=None, legend=alt.Legend(orient="top")),
        order=alt.Order("slot:Q"),
        tooltip=[alt.Tooltip("country_name:N", title="Country"), alt.Tooltip("indicator:N", title="Indicator"),
                 alt.Tooltip("value_text:N", title="Value"),
                 alt.Tooltip("rank_score:Q", title="Rank among shown (0-100)", format=".0f"),
                 alt.Tooltip("weight:Q", title="Weight"),
                 alt.Tooltip("contribution:Q", title="Points of score", format=".1f")],
    )
    totals = alt.Chart(short.dropna(subset=["score"])).mark_text(align="left", dx=6, color=INK).encode(
        y=alt.Y("country_name:N", sort=order), x="score:Q", text=alt.Text("score:Q", format=".0f"))
    st.altair_chart((bars + totals).properties(height=34 * len(order) + 60), width="stretch")

st.subheader("Size against momentum")
st.caption("Top right: big markets that are still growing fast. The grey lines mark the medians of the countries shown.")
sc = short.dropna(subset=["imports_bn", "growth_pa"])
if len(sc):
    pts = alt.Chart(sc).mark_circle(size=120, color=HIGHLIGHT, opacity=0.9).encode(
        x=alt.X("imports_bn:Q", title="ICT services imports, latest (US$ bn, log scale)",
                scale=alt.Scale(type="log", nice=False, padding=20),
                axis=alt.Axis(values=[5, 10, 15, 20, 30, 40, 60, 80, 100], format=",.0f")),
        y=alt.Y("growth_pa:Q", title=f"Average growth per year, {y0}–{y1} (%)"),
        tooltip=[alt.Tooltip("country_name:N", title="Country"),
                 alt.Tooltip("score:Q", title="Score", format=".0f"),
                 alt.Tooltip("imports_bn:Q", title="US$ bn", format=",.1f"),
                 alt.Tooltip("growth_pa:Q", title="Growth / yr (%)", format="+.1f"),
                 alt.Tooltip("selling_pct:Q", title="Sell online (%)", format=".0f"),
                 *([alt.Tooltip("gva_pct:Q", title="ICT share of GVA (%)", format=".1f")] if has_gva else []),
                 *([alt.Tooltip("ai_pct:Q", title="Enterprises using AI (%)", format=".0f")] if has_ai else []),
                 *([alt.Tooltip("labour_eur:Q", title="ICT labour cost (€/h)", format=".1f")] if has_labour else []),
                 *([alt.Tooltip("overlap_winter_h:Q", title=f"{HOME_CITY} overlap, winter (h)", format="g")]
                   if has_overlap else [])],
    )
    labels = alt.Chart(sc).mark_text(align="left", dx=9, color=INK).encode(x="imports_bn:Q", y="growth_pa:Q", text="country_name:N")
    rule_color = RULE
    vrule = alt.Chart(pd.DataFrame({"x": [sc["imports_bn"].median()]})).mark_rule(color=rule_color).encode(x="x:Q")
    hrule = alt.Chart(pd.DataFrame({"y": [sc["growth_pa"].median()]})).mark_rule(color=rule_color).encode(y="y:Q")
    st.altair_chart((vrule + hrule + pts + labels).properties(height=420), width="stretch")

c1, c2 = st.columns(2)
with c1:
    st.subheader("Market size")
    st.caption(f"ICT services imports at each country's latest year up to {y1}, {unit_of.loc[IMPORTS, 'unit']}, "
               f"{unit_of.loc[IMPORTS, 'frequency']}.")
    d = short.dropna(subset=["imports_bn"])
    st.altair_chart(ranked_bars(d, "imports_bn", "US$ bn", ",.0f",
                                [alt.Tooltip("imports_year:O", title="Year")]), width="stretch")
with c2:
    st.subheader("Digital readiness")
    st.caption(f"Individuals who sold goods or services online, latest year up to {y1}, "
               f"{unit_of.loc[SELLING, 'unit']}, {unit_of.loc[SELLING, 'frequency']}.")
    d = short.dropna(subset=["selling_pct"])
    st.altair_chart(ranked_bars(d, "selling_pct", "% of individuals", ".0f",
                                [alt.Tooltip("selling_year:O", title="Year")]), width="stretch")

if has_gva:
    c3, c4 = st.columns(2)
    gva_unit = f"{unit_of.loc[ICT_GVA, 'unit']}, {unit_of.loc[ICT_GVA, 'frequency']}"
    ireland = ("Ireland's share is inflated by multinationals booking profits there; "
               "deselect it in Countries to compare the rest." if "IRL" in picked else "")
    with c3:
        st.subheader("ICT sector share")
        st.caption(f"ICT sector's share of gross value added, latest year up to {y1}, {gva_unit}. "
                   f"High can mean tech-savvy buyers, but also strong local suppliers. {ireland}")
        d = short.dropna(subset=["gva_pct"])
        st.altair_chart(ranked_bars(d, "gva_pct", "% of gross value added", ".0f", [
            alt.Tooltip("gva_manuf_pct:Q", title="of which manufacturing (%)", format=".2f"),
            alt.Tooltip("gva_serv_pct:Q", title="of which services (%)", format=".2f"),
            alt.Tooltip("gva_year:O", title="Year"),
        ]), width="stretch")
    with c4:
        st.subheader("ICT sector share over time")
        st.caption(f"Total ICT sector (manufacturing and services), {gva_unit}. {ireland}")
        gva = in_period[in_period["indicator_code"] == ICT_GVA][["country_name", "year", "value"]].copy()
        gva["y"] = gva["value"]
        if len(gva):
            st.altair_chart(trend_chart(gva, focus, "% of gross value added", ".0f"), width="stretch")

if has_ai:
    c5, c6 = st.columns(2)
    ai_unit = f"{unit_of.loc[AI, 'unit']}, {unit_of.loc[AI, 'frequency']}"
    no_ai_note = ("Eurostat has no AI figures for Switzerland or the UK."
                  if {"CHE", "GBR"} & set(picked) else "")
    with c5:
        st.subheader("AI adoption")
        st.caption(f"Enterprises with 10 or more employees using at least one AI technology, latest year up to "
                   f"{y1}, {ai_unit}. A sign of how ready companies are to adopt new digital tools. {no_ai_note}")
        d = short.dropna(subset=["ai_pct"])
        st.altair_chart(ranked_bars(d, "ai_pct", "% of enterprises", ".0f", [
            alt.Tooltip("ai_purpose_pct:Q", title="Use AI for a business purpose (%)", format=".1f"),
            alt.Tooltip("ai_own_pct:Q", title="AI built by own staff (%)", format=".1f"),
            alt.Tooltip("ai_considered_pct:Q", title="Ever considered AI (%)", format=".1f"),
            alt.Tooltip("ai_year:O", title="Year"),
        ]), width="stretch")
    with c6:
        st.subheader("AI adoption over time")
        st.caption(f"Enterprises using at least one AI technology, {ai_unit}. The survey skipped 2022, so the "
                   "line from 2021 to 2023 is drawn straight.")
        ai = in_period[in_period["indicator_code"] == AI][["country_name", "year", "value"]].copy()
        ai["y"] = ai["value"]
        if len(ai):
            st.altair_chart(trend_chart(ai, focus, "% of enterprises", ".0f"), width="stretch")

if has_labour:
    c7, c8 = st.columns(2)
    old = [n for c, n in (("CHE", "Switzerland"), ("GBR", "the UK")) if c in picked]
    old_note = (f"Eurostat's latest figures for {' and '.join(old)} are from 2016 or earlier; check the year."
                if old else "")
    with c7:
        st.subheader("ICT labour costs")
        st.caption(f"Average hourly labour cost in information and communication, latest year up to {y1}, euros "
                   f"per hour, annual. Not a ranking: high costs mean clients who can pay more and may save by "
                   f"outsourcing; low costs mean cheaper local competition. {old_note}")
        d = short.dropna(subset=["labour_eur"])
        st.altair_chart(ranked_bars(d, "labour_eur", "EUR per hour", ",.0f", [
            alt.Tooltip("labour_wages_eur:Q", title="of which wages and salaries (€/h)", format=".1f"),
            alt.Tooltip("labour_nonwage_eur:Q", title="of which non-wage costs (€/h)", format=".1f"),
            alt.Tooltip("labour_nonwage_pct:Q", title="Non-wage share (%)", format=".1f"),
            alt.Tooltip("labour_year:O", title="Year"),
        ]), width="stretch")
    with c8:
        st.subheader("ICT labour costs over time")
        st.caption("Euros per hour, not adjusted for inflation. Eurostat publishes 2008, 2012 and 2016, then every "
                   "year from 2020; gaps are drawn as straight lines.")
        lab = in_period[in_period["indicator_code"] == LABOUR][["country_name", "year", "value"]].copy()
        lab["y"] = lab["value"]
        if len(lab):
            st.altair_chart(trend_chart(lab, focus, "EUR per hour", ",.0f"), width="stretch")

if has_overlap:
    st.subheader(f"Working-hours overlap with {HOME_CITY}")
    season = st.segmented_control("Season", ["Winter", "Summer"], default="Winter", label_visibility="collapsed") or "Winter"
    key = season.lower()
    st.caption(f"Each country's {WORKDAY[0]}:00–{WORKDAY[1]}:00 local workday on the {HOME_CITY} clock "
               f"(UTC+{HOME_UTC_OFFSET}); the shaded band is a {WORKDAY[0]}:00–{WORKDAY[1]}:00 day in {HOME_CITY}. "
               f"{season} is European {'standard' if key == 'winter' else 'daylight-saving'} time. Europe's day "
               f"starts in {HOME_CITY}'s afternoon, so a standard {HOME_CITY} day shares only its last few hours.")
    ov = overlap_of.reindex(picked).dropna(subset=[f"utc_offset_{key}_h"]).reset_index()
    ov["country_name"] = ov["country_code"].map(names)
    # Local start on the home clock, kept within 06:00 today to 06:00 tomorrow (axis 6-30).
    ov["start"] = (WORKDAY[0] + HOME_UTC_OFFSET - ov[f"utc_offset_{key}_h"] - 6) % 24 + 6
    ov["end"] = (ov["start"] + WORKDAY[1] - WORKDAY[0]).clip(upper=30)
    ov["overlap"] = ov[f"ph_overlap_{key}_h"]
    ov["label"] = ov["overlap"].map(lambda h: f"{h:g} h overlap")
    ov = ov.sort_values(["overlap", "country_name"], ascending=[False, True])
    order = list(ov["country_name"])
    clock = "(datum.value % 24 < 10 ? '0' : '') + (datum.value % 24) + ':00'"
    x = alt.X("start:Q", title=f"{HOME_CITY} time", scale=alt.Scale(domain=[6, 30], nice=False),
              axis=alt.Axis(values=list(range(6, 31, 3)), labelExpr=clock, grid=True))
    home = alt.Chart(pd.DataFrame({"start": [WORKDAY[0]], "end": [WORKDAY[1]]})).mark_rect(
        color=HIGHLIGHT, opacity=0.12).encode(x=x, x2="end:Q")
    midnight = alt.Chart(pd.DataFrame({"start": [24]})).mark_rule(color=RULE, strokeDash=[4, 3]).encode(x=x)
    bars = alt.Chart(ov).mark_bar(color=HIGHLIGHT, cornerRadius=4, height={"band": 0.6}).encode(
        x=x, x2="end:Q", y=alt.Y("country_name:N", sort=order, title=None),
        tooltip=[alt.Tooltip("country_name:N", title="Country"), alt.Tooltip("timezone:N", title="Time zone"),
                 alt.Tooltip(f"utc_offset_{key}_h:Q", title="UTC offset (h)", format="+g"),
                 alt.Tooltip("overlap:Q", title=f"Overlap with {HOME_CITY} (h)", format="g")],
    )
    text = alt.Chart(ov).mark_text(align="left", dx=6, color=INK).encode(
        x="end:Q", y=alt.Y("country_name:N", sort=order), text="label:N")
    st.altair_chart((home + midnight + bars + text).properties(height=34 * len(ov) + 40), width="stretch")

if has_partners:
    st.subheader("Who already buys from our region")
    c9, c10 = st.columns(2)
    with c9:
        st.caption(f"ICT services imported from each partner as a % of all ICT services imports, at each country's "
                   f"latest year up to {y1}. A buyer used to Filipino providers is easier to sell to; a big India share "
                   f"means offshoring is normal there, and that India is who we compete with.")
        sh = short.melt(id_vars=["country_name", "imports_year"],
                        value_vars=[f"{iso.lower()}_share_pct" for iso in PARTNERS], var_name="partner", value_name="share")
        sh["partner"] = sh["partner"].str[:3].str.upper().map(lambda iso: PARTNERS[iso][0])
        sh = sh.dropna(subset=["share"])
        if len(sh):
            names_ = [n for n, _ in PARTNERS.values()]
            order = list(short.sort_values("phl_share_pct", ascending=False)["country_name"])
            st.altair_chart(alt.Chart(sh).mark_bar(cornerRadiusEnd=3, height={"band": 0.8}).encode(
                y=alt.Y("country_name:N", sort=order, title=None),
                yOffset=alt.YOffset("partner:N", sort=names_),
                x=alt.X("share:Q", title="% of ICT services imports", axis=alt.Axis(format=".0f")),
                color=alt.Color("partner:N", sort=names_, title=None, legend=alt.Legend(orient="top"),
                                scale=alt.Scale(domain=names_, range=[SERIES[i] for _, i in PARTNERS.values()])),
                tooltip=[alt.Tooltip("country_name:N", title="Country"), alt.Tooltip("partner:N", title="From"),
                         alt.Tooltip("share:Q", title="% of ICT imports", format=".2f"),
                         alt.Tooltip("imports_year:O", title="Year")],
            ).properties(height=60 * len(order) + 40), width="stretch")
    with c10:
        st.caption(f"ICT services imported from the Philippines, {unit_of.loc[FROM['PHL'], 'unit']} millions, annual. "
                   "Rising lines are markets where Filipino providers are winning work.")
        ph = in_period[in_period["indicator_code"] == FROM["PHL"]][["country_name", "year", "value"]].copy()
        ph["y"] = ph["value"] / 1e6
        if len(ph):
            st.altair_chart(trend_chart(ph, focus, "From the Philippines (US$ m)", ",.0f"), width="stretch")

st.subheader("Momentum")
indexed = st.toggle(f"Index to {y0} = 100 (compare growth rather than size)", value=True)
imp = in_period[in_period["indicator_code"] == IMPORTS][["country_name", "year", "value"]].copy()
if indexed:
    base = imp[imp["year"] == y0].set_index("country_name")["value"]
    imp["y"] = imp["value"] / imp["country_name"].map(base) * 100
    imp = imp.dropna(subset=["y"])
    st.altair_chart(trend_chart(imp, focus, f"ICT imports, {y0} = 100", ",.0f"), width="stretch")
else:
    imp["y"] = imp["value"] / 1e9
    st.altair_chart(trend_chart(imp, focus, "ICT imports (US$ bn)", ",.1f"), width="stretch")

st.subheader("Selling online over time")
sell = in_period[in_period["indicator_code"] == SELLING][["country_name", "year", "value"]].copy()
sell["y"] = sell["value"]
if len(sell):
    st.altair_chart(trend_chart(sell, focus, "% of individuals", ".0f"), width="stretch")
st.caption("Eurostat skips some years for some countries; gaps are drawn as straight lines between surveys.")

with st.expander("About the data"):
    loaded = long["updated_at"].dropna().max()
    st.markdown(f"""
- **ICT services imports**: WTO Balanced Trade in Services (BaTiS), indicator `BAT_BV_M`, category
  *telecommunications, computer and information services*, partner World. {unit_of.loc[IMPORTS, 'unit']}, annual.
  The same flow from the Philippines, India and Viet Nam (bilateral BaTiS) gives each partner's share; BaTiS
  balances what the importer and exporter report, so small flows are estimates.
- **Selling online**: Eurostat `tin00098`, individuals who used the internet to sell goods or services,
  % of all individuals, annual.
- **ICT share of GVA**: Eurostat `isoc_bde15ag`, percentage of the ICT sector in gross value added (the value
  an industry creates: its output minus what it buys from other businesses), annual. The ICT sector is ICT
  manufacturing plus ICT services (wholesale of ICT equipment, software publishing, telecoms, programming and
  consultancy, data processing and hosting, repair of computers). It measures where tech is produced, not
  bought. Ireland's share is inflated by multinationals booking profits there.
- **Use AI**: Eurostat `isoc_eb_ain2`, % of enterprises with 10 or more persons employed, in all activities except
  agriculture, mining and finance, that use at least one AI technology (text mining, speech recognition, text or
  image generation, image recognition, machine learning, automation, autonomous machines), annual from 2021,
  no 2022 survey. Tooltips add enterprises using AI for at least one business purpose, whose AI was built by their
  own staff, and that ever considered using AI. No data for Switzerland or the UK.
- **ICT labour cost**: Eurostat `lc_lci_lev`, average hourly labour cost (wages and salaries plus employers' social
  contributions and other non-wage costs, minus subsidies) in information and communication (NACE J), in euros,
  not adjusted for inflation. 2008, 2012 and 2016, then yearly from 2020; Switzerland and the UK stop at 2016 or
  earlier. Tooltips split it into wages and non-wage costs. Countries outside the euro area move with their
  exchange rate too.
- **Speak English**: Special Eurobarometer 540 (2023), % of respondents who speak English as mother tongue or
  another language. EU countries only, so Norway, Switzerland and the UK have no value.
- **Working-hours overlap**: hours when a 9:00–17:00 workday in {HOME_CITY} (UTC+{HOME_UTC_OFFSET}, no daylight
  saving) and a 9:00–17:00 workday in the country's capital run at the same time, on 15 January (winter) and
  15 July (summer). No lunch break; time zones from the IANA database via Postgres.
- **Score**: your weighted average of each indicator's rank among the countries shown (0 = lowest, 100 =
  highest). Ranks, not raw values, so one outlier such as Ireland's ICT share doesn't flatten everyone else. A
  country missing an indicator is scored on the ones it has; "Data for score" shows how much of the weight that is.
- **What the data doesn't say**: imports measure cross-border purchases only, not a country's whole ICT market,
  and nothing about competition, regulation or how easy a market is to sell into.
- Last refreshed: {loaded:%Y-%m-%d %H:%M} UTC. Refreshed weekly by the pipeline (GitHub Actions → dbt).
""" if pd.notna(loaded) else "No refresh timestamp available.")
    fresh = latest[latest["country_code"].isin(picked)].merge(
        names.rename("country_name"), left_on="country_code", right_index=True)
    fresh = fresh.pivot_table(index="country_name", columns="indicator_code", values="year", aggfunc="max")
    series = {IMPORTS: "ICT imports", SELLING: "Selling online", ICT_GVA: "ICT share of GVA", AI: "Use AI", LABOUR: "ICT labour cost",
              FROM["PHL"]: "From the Philippines", ENGLISH: "Speak English"}
    fresh = fresh.rename(columns=series)
    st.markdown("Latest year available per series:")
    st.dataframe(fresh[[c for c in series.values() if c in fresh]], width="stretch")
