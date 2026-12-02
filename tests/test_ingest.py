"""Tests for ingest.py.

Parsing tests use a small fixture written to tmp_path. Database tests run only when
TEST_DATABASE_URL points at a disposable database (they drop and recreate the schemas).
"""

import os
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ingest  # noqa: E402
from dbt_runner import build  # noqa: E402

DATA_FILE = "API_TEST.IND_DS2_en_csv_v2_1.csv"

DATA_CSV = '''﻿"Data Source","World Development Indicators",

"Last Updated Date","2026-11-11",

"Country Name","Country Code","Indicator Name","Indicator Code","2019","2020","2021",
"Philippines","PHL","Test indicator (annual %)","TEST.IND","1.5","","2.5",
"Armenia","ARM","Test indicator (annual %)","TEST.IND","","","",
"World","WLD","Test indicator (annual %)","TEST.IND","3","4","5",
'''

COUNTRY_CSV = '''﻿"Country Code","Region","IncomeGroup","SpecialNotes","TableName",
"PHL","East Asia & Pacific","Lower middle income","","Philippines",
"ARM","Europe & Central Asia","Upper middle income","","Armenia",
"WLD","","","","World",
'''

INDICATOR_CSV = '''﻿"INDICATOR_CODE","INDICATOR_NAME","SOURCE_NOTE","SOURCE_ORGANIZATION",
"TEST.IND","Test indicator (annual %)","A note
spanning two lines.","Somebody",
'''


def write_fixture(root: Path, data: str = DATA_CSV) -> Path:
    folder = root / "test "  # trailing space, like the original GDP folder
    folder.mkdir(parents=True)
    (folder / DATA_FILE).write_text(data, encoding="utf-8")
    (folder / f"Metadata_Country_{DATA_FILE}").write_text(COUNTRY_CSV, encoding="utf-8")
    (folder / f"Metadata_Indicator_{DATA_FILE}").write_text(INDICATOR_CSV, encoding="utf-8")
    return root


@pytest.fixture
def source(tmp_path):
    [src] = ingest.discover(write_fixture(tmp_path / "datasources"))
    return src


def test_discover_reads_header(source):
    assert source.source_updated == date(2026, 11, 11)
    assert len(source.sha256) == 64


def test_discover_requires_metadata(tmp_path):
    root = write_fixture(tmp_path / "ds")
    next(root.glob("*/Metadata_Country_*")).unlink()
    with pytest.raises(FileNotFoundError):
        ingest.discover(root)


def test_observations_are_long_and_drop_blanks(source):
    obs = ingest.read_observations(source.data)
    assert list(obs.columns) == ["country_code", "country_name", "indicator_code", "year", "value"]
    # 9 cells in the fixture, 4 blank
    assert len(obs) == 5
    assert obs["value"].notna().all()
    phl = obs[obs.country_code == "PHL"].set_index("year")["value"].to_dict()
    assert phl == {2019: 1.5, 2021: 2.5}
    assert "ARM" not in set(obs.country_code)


def test_metadata_is_kept_as_in_the_files(source):
    countries = ingest.read_country_meta(source.country_meta).set_index("country_code")
    assert countries.loc["PHL", "table_name"] == "Philippines"
    assert countries.loc["PHL", "region"] == "East Asia & Pacific"
    assert countries.loc["WLD", "region"] is None  # blank stays blank; dbt decides it is an aggregate

    ind = ingest.read_indicator_meta(source.indicator_meta).iloc[0]
    assert ind.indicator_name == "Test indicator (annual %)"
    assert "two lines" in ind.source_note


# --------------------------------------------------------------------------- database

DB_URL = os.environ.get("TEST_DATABASE_URL")


SCHEMAS = "core, staging, dbt, raw"


@pytest.fixture
def conn():
    if not DB_URL:
        pytest.skip("set TEST_DATABASE_URL to run database tests")
    import psycopg

    with psycopg.connect(DB_URL) as c:
        c.execute(f"DROP SCHEMA IF EXISTS {SCHEMAS} CASCADE")
        ingest.init_db(c)
        yield c


RAW_TABLES = ("raw.files", "raw.observations", "raw.country_meta", "raw.indicator_meta")


def counts(conn, tables=RAW_TABLES):
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}


def drop_schemas(conn):
    conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMAS} CASCADE")
    conn.commit()


def load_fixture(conn, root, data=DATA_CSV):
    [src] = ingest.discover(write_fixture(root, data))
    return ingest.load(conn, ingest.parse(src))


def test_load_is_idempotent(conn, tmp_path):
    [src] = ingest.discover(write_fixture(tmp_path / "v1"))
    p = ingest.parse(src)
    assert ingest.load(conn, p) == "loaded"
    first = counts(conn)
    assert first == {"raw.files": 1, "raw.observations": 5, "raw.country_meta": 3, "raw.indicator_meta": 1}

    # Same file again: skipped, nothing changes.
    assert ingest.load(conn, p) == "skipped"
    assert counts(conn) == first

    # --force reloads it in place instead of duplicating rows.
    assert ingest.load(conn, p, force=True) == "loaded"
    assert counts(conn) == first
    assert conn.execute("SELECT status, rows_parsed, rows_loaded FROM raw.files").fetchone() == ("loaded", 5, 5)


def test_new_download_is_a_new_file_and_keeps_the_old_rows(conn, tmp_path):
    assert load_fixture(conn, tmp_path / "v1") == "loaded"
    assert load_fixture(conn, tmp_path / "v2", DATA_CSV.replace('"1.5"', '"1.7"')) == "loaded"
    c = counts(conn)
    assert (c["raw.files"], c["raw.observations"]) == (2, 10)


def test_failed_load_is_recorded_and_rolled_back(conn, tmp_path, monkeypatch):
    [src] = ingest.discover(write_fixture(tmp_path / "v1"))
    p = ingest.parse(src)
    monkeypatch.setattr(ingest, "_copy_meta", lambda *a: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        ingest.load(conn, p)
    assert counts(conn)["raw.observations"] == 0
    assert conn.execute("SELECT status, error FROM raw.files").fetchone() == ("failed", "RuntimeError: boom")


def test_ensure_schema_creates_missing_tables(conn):
    drop_schemas(conn)
    assert len(ingest.missing_tables(conn)) == 4
    ingest.ensure_schema(conn)
    assert ingest.missing_tables(conn) == []

    # A single missing table is recreated without touching the others' data.
    conn.execute("INSERT INTO raw.files (source, path, sha256) VALUES ('t', 'p', repeat('a', 64))")
    conn.execute("DROP TABLE raw.indicator_meta")
    conn.commit()
    assert ingest.missing_tables(conn) == ["raw.indicator_meta"]
    ingest.ensure_schema(conn)
    assert ingest.missing_tables(conn) == []
    assert conn.execute("SELECT count(*) FROM raw.files").fetchone()[0] == 1


def test_main_creates_schema_without_init_db(conn, tmp_path, monkeypatch):
    drop_schemas(conn)
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    sources = write_fixture(tmp_path / "ds")
    assert ingest.main(["--no-fetch", "--sources", str(sources)]) == 0
    assert counts(conn)["raw.observations"] == 5


@pytest.mark.parametrize("argv, fetched", [([], True), (["--no-fetch"], False)])
def test_main_fetches_before_ingesting(tmp_path, monkeypatch, argv, fetched):
    import fetch

    calls = []

    def fake_fetch_all(sources):
        calls.append(sources)
        write_fixture(sources)  # the download is what puts the files there
        return 0

    monkeypatch.setattr(fetch, "fetch_all", fake_fetch_all)
    sources = tmp_path / "ds"
    if not fetched:
        write_fixture(sources)
    assert ingest.main([*argv, "--dry-run", "--sources", str(sources)]) == 0
    assert calls == ([sources] if fetched else [])


def test_main_uses_existing_files_when_fetch_fails(tmp_path, monkeypatch):
    import fetch

    monkeypatch.setattr(fetch, "fetch_all", lambda sources: 4)
    sources = write_fixture(tmp_path / "ds")
    assert ingest.main(["--dry-run", "--sources", str(sources)]) == 0


# --------------------------------------------------------------------------- ingest + dbt


def core(conn, sql):
    return conn.execute(sql).fetchall()


def test_dbt_builds_core_from_raw(conn, tmp_path):
    load_fixture(conn, tmp_path / "v1")
    build(conn, DB_URL)  # models and every dbt test

    # Default selection: every non-aggregate country (World is excluded), last 10 years.
    assert core(conn, "SELECT country_code, year, value FROM core.observation ORDER BY 1, 2") == [
        ("PHL", 2019, 1.5), ("PHL", 2021, 2.5)]
    assert core(conn, "SELECT country_code, is_aggregate FROM core.country ORDER BY 1") == [
        ("ARM", False), ("PHL", False), ("WLD", True)]
    assert core(conn, "SELECT unit, frequency FROM core.indicator") == [("annual %", "annual")]


def test_dbt_selection_vars(conn, tmp_path):
    load_fixture(conn, tmp_path / "v1")
    q = "SELECT country_code, year FROM core.observation ORDER BY 1, 2"

    build(conn, DB_URL, vars={"countries": ["WLD"]})
    assert core(conn, q) == [("WLD", 2019), ("WLD", 2020), ("WLD", 2021)]

    build(conn, DB_URL, vars={"countries": ["WLD", "PHL"], "start_year": 2020, "end_year": 2021})
    assert core(conn, q) == [("PHL", 2021), ("WLD", 2020), ("WLD", 2021)]


def test_dbt_keeps_revisions_and_current_value(conn, tmp_path):
    load_fixture(conn, tmp_path / "v1")
    load_fixture(conn, tmp_path / "v2", DATA_CSV.replace('"1.5"', '"1.7"').replace("2026-11-11", "2026-12-01"))
    build(conn, DB_URL)

    assert core(conn, "SELECT value FROM core.observation WHERE country_code = 'PHL' AND year = 2019") == [(1.7,)]
    assert core(conn, "SELECT old_value, new_value FROM core.observation_history") == [(1.5, 1.7)]
    assert core(conn, "SELECT count(*) FROM core.observation") == [(2,)]  # no duplicate for the revised key


def test_dbt_incremental_download_adds_rows(conn, tmp_path):
    new = '''﻿"Data Source","World Development Indicators",

"Last Updated Date","2027-11-11",

"Country Name","Country Code","Indicator Name","Indicator Code","2022"
"Philippines","PHL","Test indicator (annual %)","TEST.IND","3.5",
"Armenia","ARM","Test indicator (annual %)","TEST.IND","",
"World","WLD","Test indicator (annual %)","TEST.IND","6",
'''
    load_fixture(conn, tmp_path / "v1")
    load_fixture(conn, tmp_path / "v2", new)
    build(conn, DB_URL, vars={"countries": ["PHL", "WLD"]})

    assert core(conn, "SELECT count(*) FROM core.observation") == [(7,)]  # 5 old + PHL and WLD for 2022
    assert core(conn, "SELECT value FROM core.observation WHERE country_code = 'PHL' AND year = 2022") == [(3.5,)]
    assert core(conn, "SELECT count(*) FROM core.observation_history") == [(0,)]  # new rows, no revisions
