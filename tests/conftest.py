"""Shared test setup.

Loads the project's .env into os.environ before tests run. Variables already set in the shell
take precedence over the file. ${VAR} references (e.g. TEST_DATABASE_URL built from
GEIP_DB_PASSWORD) are expanded by python-dotenv.

Database tests use the `conn` fixture. They run only when TEST_DATABASE_URL points at a
disposable database: the fixture drops and recreates the schemas.
"""
import os
import sys
from pathlib import Path

import pytest
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env", override=False)
sys.path.insert(0, str(ROOT))

DB_URL = os.environ.get("TEST_DATABASE_URL")
SCHEMAS = "notify, marts, core, staging, dbt, raw"


@pytest.fixture
def conn():
    if not DB_URL:
        pytest.skip("set TEST_DATABASE_URL to run database tests")
    import psycopg

    import ingest_wto

    with psycopg.connect(DB_URL) as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMAS} CASCADE")
        ingest_wto.init_db(c)
        yield c


def core(conn, sql):
    return conn.execute(sql).fetchall()
