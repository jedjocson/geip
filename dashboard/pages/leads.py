"""Leads: which of the People Data Labs companies can we contact?

Reads marts.mart_leads: one row per company from fetch_pdl.py, its LinkedIn page and the check done
by hand, and the business contact details Google (Serper.dev) has for it. Companies are sorted by
their country's rank under the priorities set on the main page, then newest first.
"""

from __future__ import annotations

import pandas as pd
import psycopg
import streamlit as st

from db import database_url

st.set_page_config(page_title="Leads", page_icon="📇", layout="wide")

COLUMNS = ["country_rank", "company_name", "country_name", "industry", "size", "founded", "linkedin_url",
           "linkedin_status", "contactable", "match_confidence", "contact_channels", "phone", "generic_email",
           "found_website", "facebook_url", "instagram_url", "address", "maps_url", "linkedin_last_activity",
           "employees_on_linkedin", "linkedin_notes", "linkedin_checked_at", "searched_at"]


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
    "Small companies (up to 50 people) founded in the last two years that had no website in People Data Labs. "
    "Each was checked on LinkedIn by hand, then searched on Google for a phone number, a generic email "
    "address, a website or social pages. **Contactable** means at least one of those was found; a LinkedIn page "
    "alone doesn't count. Check rows marked **low** before using them: something shown there comes from a "
    "result that doesn't name the company."
)

leads = load()
if leads is None or leads.empty:
    st.info("No leads loaded yet. Run fetch_pdl.py, check the LinkedIn pages, then fetch_serper.py and "
            "ingest_leads.py (see SETUP.md).")
    st.stop()

rank = st.session_state.get("country_rank")
leads["country_rank"] = leads["country_code"].map(rank) if rank else None
if not rank:
    st.caption("Open the main page first to sort the countries by your priorities; until then they are in "
               "alphabetical order.")

countries = sorted(leads["country_name"].unique())
f1, f2, f3 = st.columns([3, 1.2, 1.2])
picked = f1.multiselect("Countries", countries, default=countries)
only_contactable = f2.toggle("Contactable only", value=False)
only_checked = f3.toggle("Hide not checked", value=False)

shown = leads[leads["country_name"].isin(picked)]
if only_contactable:
    shown = shown[shown["contactable"]]
if only_checked:
    shown = shown[shown["linkedin_status"] != "not checked"]
shown = shown.sort_values(["country_rank", "country_name", "founded", "company_name"],
                          ascending=[True, True, False, True], na_position="last")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Companies", len(shown))
k2.metric("LinkedIn checked", int((shown["linkedin_status"] != "not checked").sum()))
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
        "linkedin_status": st.column_config.TextColumn("LinkedIn check", help="exists, gone, wrong_company or not checked"),
        "contactable": st.column_config.CheckboxColumn("Contactable"),
        "match_confidence": st.column_config.TextColumn(
            "Match", help="high: every detail comes from a result naming the company. low: check before use. "
                          "none: nothing found or not searched yet."),
        "contact_channels": st.column_config.TextColumn("Channels"),
        "phone": st.column_config.TextColumn("Phone"),
        "generic_email": st.column_config.TextColumn("Email"),
        "found_website": st.column_config.LinkColumn("Website"),
        "facebook_url": st.column_config.LinkColumn("Facebook", display_text="Open"),
        "instagram_url": st.column_config.LinkColumn("Instagram", display_text="Open"),
        "address": st.column_config.TextColumn("Address"),
        "maps_url": st.column_config.LinkColumn("Maps", display_text="Open"),
        "linkedin_last_activity": st.column_config.TextColumn("Last LinkedIn post"),
        "employees_on_linkedin": st.column_config.NumberColumn("On LinkedIn", format="%d",
                                                               help="Employees the LinkedIn page shows"),
        "linkedin_notes": st.column_config.TextColumn("Notes"),
        "linkedin_checked_at": st.column_config.DateColumn("Checked"),
        "searched_at": st.column_config.DatetimeColumn("Searched", format="YYYY-MM-DD"),
    },
)
st.caption("Sources: People Data Labs free company dataset (companies), LinkedIn (checked by hand), Google via "
           "Serper.dev (contact details). Business contact points only: no names or personal addresses are collected.")
