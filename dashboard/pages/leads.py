"""Leads: which of the People Data Labs companies can we contact?

Reads marts.mart_leads: one row per company from fetch_pdl.py, its LinkedIn page, and the business
contact details Google (SerpApi) and its own
website (Firecrawl) have for it. Companies are sorted by their country's rank under the
priorities set on the main page, then newest first.
"""

from __future__ import annotations

import pandas as pd
import psycopg
import streamlit as st

from db import database_url

st.set_page_config(page_title="Leads", page_icon="📇", layout="wide")

COLUMNS = ["country_rank", "company_name", "country_name", "industry", "size", "founded", "linkedin_url",
           "contactable", "match_confidence", "contact_channels", "phone", "generic_email",
           "found_website", "website_status", "facebook_url", "instagram_url", "address", "maps_url", "searched_at"]


@st.cache_data(ttl=3600, show_spinner="Loading leads…")
def load() -> pd.DataFrame | None:
    with psycopg.connect(database_url(), connect_timeout=15) as conn:
        try:
            cur = conn.execute("select * from marts.mart_leads")
        except psycopg.errors.UndefinedTable:
            return None
        return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])


st.title("Which companies can we contact?")
st.markdown(
    "Small companies (up to 50 people) founded in the last two years that had no website in People Data Labs, "
    "each searched on Google for a phone number, a generic email address, a website or social pages, "
    "and each website found checked for a phone number and email address. "
    "**Contactable** means at least one of those was found; a LinkedIn page alone doesn't count. Check rows marked **low** before using them: something shown there comes from a "
    "result that doesn't name the company."
)

leads = load()
if leads is None or leads.empty:
    st.info("No leads loaded yet. Run fetch_pdl.py, fetch_serpapi.py, ingest_leads.py and fetch_firecrawl.py (see SETUP.md).")
    st.stop()

rank = st.session_state.get("country_rank")
leads["country_rank"] = leads["country_code"].map(rank) if rank else None
if not rank:
    st.caption("Open the main page first to sort the countries by your priorities; until then they are in "
               "alphabetical order.")

countries = sorted(leads["country_name"].unique())
f1, f2 = st.columns([3, 1.2])
picked = f1.multiselect("Countries", countries, default=countries)
only_contactable = f2.toggle("Contactable only", value=False)

shown = leads[leads["country_name"].isin(picked)]
if only_contactable:
    shown = shown[shown["contactable"]]
shown = shown.sort_values(["country_rank", "country_name", "founded", "company_name"],
                          ascending=[True, True, False, True], na_position="last")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Companies", len(shown))
k2.metric("Searched on Google", int(shown["searched_at"].notna().sum()))
k3.metric("Contactable", int(shown["contactable"].sum()))
k4.metric("To review (low)", int((shown["match_confidence"] == "low").sum()))

st.dataframe(
    shown[COLUMNS],
    hide_index=True,
    width="stretch",
    column_config={
        "country_rank": st.column_config.NumberColumn("Rank", format="%d",
                                                      help="The country's rank under the priorities on the main page"),
        "company_name": st.column_config.TextColumn("Company"),
        "country_name": st.column_config.TextColumn("Country"),
        "industry": st.column_config.TextColumn("Industry"),
        "size": st.column_config.TextColumn("Employees"),
        "founded": st.column_config.NumberColumn("Founded", format="%d"),
        "linkedin_url": st.column_config.LinkColumn("LinkedIn", display_text="Open"),
        "contactable": st.column_config.CheckboxColumn("Contactable"),
        "match_confidence": st.column_config.TextColumn(
            "Match", help="high: every detail comes from a result naming the company. low: check before use. "
                          "none: nothing found or not searched yet."),
        "contact_channels": st.column_config.TextColumn("Channels"),
        "phone": st.column_config.TextColumn("Phone"),
        "generic_email": st.column_config.TextColumn("Email"),
        "found_website": st.column_config.LinkColumn("Website"),
        "website_status": st.column_config.NumberColumn(
            "Site", format="%d", help="HTTP status of the website when it was last checked: 200 = up, "
                                      "404/410 = gone. Empty: not checked yet."),
        "facebook_url": st.column_config.LinkColumn("Facebook", display_text="Open"),
        "instagram_url": st.column_config.LinkColumn("Instagram", display_text="Open"),
        "address": st.column_config.TextColumn("Address"),
        "maps_url": st.column_config.LinkColumn("Maps", display_text="Open"),
        "searched_at": st.column_config.DatetimeColumn("Searched", format="YYYY-MM-DD"),
    },
)
st.caption("Sources: People Data Labs free company dataset (companies), LinkedIn links from PDL, Google via "
           "SerpApi and the companies' own websites via Firecrawl (contact details). Business contact points only: no names or personal addresses are collected.")
