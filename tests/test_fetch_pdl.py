"""Tests for fetch_pdl.py. No network: the Snowflake connection is faked."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_pdl  # noqa: E402

HEADER = ["ID", "NAME", "WEBSITE", "COUNTRY"]
ROWS = [("a1", "Computas AS", "computas.com", "norway"), ("b2", "Acme, Ltd", None, "united kingdom")]
SQL = "SELECT id, name, website, country FROM pdl.public.companies"


class FakeCursor:
    def __init__(self, rows=ROWS, error=None):
        self.rows, self.error, self.closed, self.sql = rows, error, False, None
        self.description = [(c,) for c in HEADER]

    def execute(self, sql):
        if self.error:
            raise self.error
        self.sql = sql

    def fetchmany(self, n):
        return self.rows[:n]

    def close(self):
        self.closed = True


class FakeConn:
    def __init__(self, cursor):
        self._cursor = cursor

    def cursor(self):
        return self._cursor


@pytest.fixture
def query(tmp_path):
    p = tmp_path / "q.sql"
    p.write_text(SQL)
    return p


def test_fetch_writes_csv_with_header_and_empty_nulls(tmp_path, query):
    cur = FakeCursor()
    path = fetch_pdl.fetch(tmp_path, query, conn=FakeConn(cur))
    assert path == tmp_path / "pdl" / "companies.csv"
    assert path.read_text() == (
        "ID,NAME,WEBSITE,COUNTRY\n"
        "a1,Computas AS,computas.com,norway\n"
        'b2,"Acme, Ltd",,united kingdom\n'
    )
    assert cur.sql == SQL and cur.closed


def test_failed_query_keeps_existing_file(tmp_path, query):
    existing = tmp_path / "pdl" / "companies.csv"
    existing.parent.mkdir()
    existing.write_text("old")
    with pytest.raises(fetch_pdl.FetchError, match="query failed: boom"):
        fetch_pdl.fetch(tmp_path, query, conn=FakeConn(FakeCursor(error=RuntimeError("boom"))))
    assert existing.read_text() == "old"


def test_empty_result_is_an_error(tmp_path, query):
    with pytest.raises(fetch_pdl.FetchError, match="no rows"):
        fetch_pdl.fetch(tmp_path, query, conn=FakeConn(FakeCursor(rows=[])))
    assert not (tmp_path / "pdl").exists()


def test_too_many_rows_is_an_error(tmp_path, query, monkeypatch):
    monkeypatch.setattr(fetch_pdl, "MAX_ROWS", 1)
    with pytest.raises(fetch_pdl.FetchError, match="more than 1 rows"):
        fetch_pdl.fetch(tmp_path, query, conn=FakeConn(FakeCursor()))


def test_placeholder_table_name_is_refused(tmp_path):
    q = tmp_path / "q.sql"
    q.write_text("SELECT * FROM <DATABASE>.<SCHEMA>.<TABLE>")
    with pytest.raises(fetch_pdl.FetchError, match="placeholder"):
        fetch_pdl.read_query(q)


BASE = {"SNOWFLAKE_ACCOUNT": "abc123.eu-central-1", "SNOWFLAKE_USER": "geip", "SNOWFLAKE_WAREHOUSE": "XS"}


def test_key_pair_auth_is_preferred():
    p = fetch_pdl.connection_params({**BASE, "SNOWFLAKE_PRIVATE_KEY_FILE": "/k.p8",
                                     "SNOWFLAKE_PRIVATE_KEY_PASSPHRASE": "pw", "SNOWFLAKE_PASSWORD": "x"})
    assert p["authenticator"] == "SNOWFLAKE_JWT"
    assert p["private_key_file"] == "/k.p8" and p["private_key_password"] == "pw"
    assert "password" not in p


def test_password_auth_and_optional_role():
    p = fetch_pdl.connection_params({**BASE, "SNOWFLAKE_PASSWORD": "x", "SNOWFLAKE_ROLE": "READER"})
    assert p["password"] == "x" and p["role"] == "READER" and "authenticator" not in p
    assert "database" not in p and "schema" not in p


def test_default_database_and_schema():
    p = fetch_pdl.connection_params({**BASE, "SNOWFLAKE_PASSWORD": "x",
                                     "SNOWFLAKE_DATABASE": "PDL", "SNOWFLAKE_SCHEMA": "PUBLIC"})
    assert p["database"] == "PDL" and p["schema"] == "PUBLIC"


def test_missing_settings_are_listed():
    with pytest.raises(fetch_pdl.FetchError) as exc:
        fetch_pdl.connection_params({"SNOWFLAKE_ACCOUNT": "a"})
    msg = str(exc.value)
    assert "SNOWFLAKE_USER" in msg and "SNOWFLAKE_WAREHOUSE" in msg and "SNOWFLAKE_PASSWORD" in msg
