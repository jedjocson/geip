"""Database connection shared by the dashboard's pages."""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st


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
