"""Tests for ingest_eurostat.py and the Eurostat dbt models.

Parsing tests need nothing. Database tests use the `conn` fixture from conftest.py and run
only when TEST_DATABASE_URL points at a disposable database.
"""

import csv
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_eurostat  # noqa: E402
import ingest_eurostat  # noqa: E402
import ingest_wto  # noqa: E402
from conftest import DB_URL, core  # noqa: E402
from dbt_runner import build, run_dbt  # noqa: E402
from test_ingest_wto import rec as wto_rec  # noqa: E402
from test_ingest_wto import write as write_wto  # noqa: E402

IND = "ESTAT.I_IUSELL.IND_TOTAL.PC_IND"
HEADER = list(ingest_eurostat.COLUMNS)


def rec(geo="DK", year="2020", value="30.34", name="Denmark", **over):
    r = {
        "STRUCTURE": "dataflow",
        "STRUCTURE_ID": "ESTAT:TIN00098(1.0)",
        "STRUCTURE_NAME": "Individuals using the internet for selling goods or services",
        "freq": "A",
        "Time frequency": "Annual",
        "indic_is": "I_IUSELL",
        "Information society indicator": "Internet use: selling goods or services",
        "unit": "PC_IND",
        "Unit of measure": "Percentage of individuals",
        "ind_type": "IND_TOTAL",
        "Individual type": "All individuals",
        "geo": geo,
        "Geopolitical entity (reporting)": name,
        "TIME_PERIOD": year,
        "Time": "",
        "OBS_VALUE": value,
        "Observation value": "",
        "OBS_FLAG": "",
        "Observation status (Flag) V2 structure": "",
        "CONF_STATUS": "",
        "Confidentiality status (flag)": "",
    }
    r.update(over)
    return r


def default_rows():
    return [
        rec(year="2020", value="30.34"),
        rec(year="2021", value="32.10", **{"OBS_FLAG": "b", "Observation status (Flag) V2 structure": "break in time series"}),
        rec(year="2022", value="", **{"OBS_FLAG": "u"}),  # no value: kept raw, not in core
        rec(geo="UK", name="United Kingdom", year="2020", value="22.42"),
    ]


def write(root: Path, rows=None, header=None) -> Path:
    path = root / fetch_eurostat.FOLDER / fetch_eurostat.FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    header = header or HEADER
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in default_rows() if rows is None else rows:
            w.writerow([r.get(h, "") for h in header])
    return path


# --------------------------------------------------------------------------- parsing


def test_parse_keeps_every_row_and_field(tmp_path):
    p = ingest_eurostat.parse(write(tmp_path))
    assert len(p.rows) == 4
    assert all(len(r) == len(ingest_eurostat.COLUMNS) for r in p.rows)
    assert len(p.sha256) == 64


def test_hash_ignores_row_column_order_and_number_format_but_not_values(tmp_path):
    a = ingest_eurostat.parse(write(tmp_path / "a")).sha256
    b = ingest_eurostat.parse(write(tmp_path / "b", list(reversed(default_rows())), header=HEADER[::-1])).sha256
    reformatted = default_rows()
    reformatted[0]["OBS_VALUE"] = "30.340"
    c = ingest_eurostat.parse(write(tmp_path / "c", reformatted)).sha256
    changed = default_rows()
    changed[0]["OBS_VALUE"] = "30.35"
    d = ingest_eurostat.parse(write(tmp_path / "d", changed)).sha256
    assert a == b == c
    assert a != d


@pytest.mark.parametrize(
    "rows, header, match",
    [
        ([], None, "no data rows"),
        ([rec(), rec()], None, "duplicate"),
        ([rec()], HEADER[:-1], "header"),
        ([rec()], [*HEADER, "NEW"], "header"),
        ([rec(geo="")], None, "no geo"),
        ([rec(value="n/a")], None, "non-numeric"),
    ],
)
def test_parse_rejects_unexpected_data(tmp_path, rows, header, match):
    with pytest.raises(ValueError, match=match):
        ingest_eurostat.parse(write(tmp_path, rows, header))


def test_parse_rejects_short_lines(tmp_path):
    path = write(tmp_path)
    path.write_text(path.read_text() + "dataflow,ESTAT:TIN00098(1.0)\n")
    with pytest.raises(ValueError, match="fields"):
        ingest_eurostat.parse(path)


@pytest.mark.parametrize("argv, fetched", [([], True), (["--no-fetch"], False)])
def test_main_fetches_unless_told_not_to(tmp_path, monkeypatch, argv, fetched):
    calls = []
    monkeypatch.setattr(fetch_eurostat, "fetch", lambda sources: calls.append(sources) or write(sources))
    write(tmp_path)
    assert ingest_eurostat.main([*argv, "--dry-run", "--sources", str(tmp_path)]) == 0
    assert calls == ([tmp_path] if fetched else [])


def test_main_uses_existing_file_when_fetch_fails(tmp_path, monkeypatch):
    def fail(sources):
        raise fetch_eurostat.FetchError("HTTP 503")

    monkeypatch.setattr(fetch_eurostat, "fetch", fail)
    write(tmp_path)
    assert ingest_eurostat.main(["--dry-run", "--sources", str(tmp_path)]) == 0


def test_main_fails_without_a_file(tmp_path):
    assert ingest_eurostat.main(["--no-fetch", "--dry-run", "--sources", str(tmp_path)]) == 1


# --------------------------------------------------------------------------- database


def load_es(conn, root, rows=None, **kw):
    return ingest_eurostat.load(conn, ingest_eurostat.parse(write(root, rows)), **kw)


def files(conn):
    return conn.execute("SELECT source, status, rows_parsed, rows_loaded FROM raw.files ORDER BY file_id").fetchall()


def test_load_is_idempotent(conn, tmp_path):
    assert load_es(conn, tmp_path / "v1") == "loaded"
    assert load_es(conn, tmp_path / "v1") == "skipped"
    assert files(conn) == [("eurostat", "loaded", 4, 4)]

    assert load_es(conn, tmp_path / "v1", force=True) == "loaded"
    assert files(conn) == [("eurostat", "loaded", 4, 4)]
    assert conn.execute("SELECT count(*) FROM raw.eurostat_observations").fetchone() == (4,)


def test_raw_rows_are_kept_as_sent(conn, tmp_path):
    load_es(conn, tmp_path / "v1")
    assert conn.execute(
        """SELECT geo, time_period, obs_value, obs_flag, obs_flag_label, unit_label
           FROM raw.eurostat_observations ORDER BY geo, time_period"""
    ).fetchall() == [
        ("DK", "2020", 30.34, None, None, "Percentage of individuals"),
        ("DK", "2021", 32.10, "b", "break in time series", "Percentage of individuals"),
        ("DK", "2022", None, "u", None, "Percentage of individuals"),
        ("UK", "2020", 22.42, None, None, "Percentage of individuals"),
    ]


def test_failed_load_is_recorded_and_rolled_back(conn, tmp_path):
    p = ingest_eurostat.parse(write(tmp_path / "v1"))
    p.rows.append(p.rows[0])  # duplicate primary key: COPY fails
    with pytest.raises(Exception):
        ingest_eurostat.load(conn, p)
    assert files(conn) == [("eurostat", "failed", None, None)]
    assert conn.execute("SELECT count(*) FROM raw.eurostat_observations").fetchone() == (0,)


def test_main_creates_the_eurostat_table_in_an_existing_database(conn, tmp_path, monkeypatch):
    conn.execute("DROP TABLE raw.eurostat_observations")
    conn.commit()
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    write(tmp_path)
    assert ingest_eurostat.main(["--no-fetch", "--sources", str(tmp_path)]) == 0
    assert files(conn) == [("eurostat", "loaded", 4, 4)]


# --------------------------------------------------------------------------- dbt


def test_dbt_builds_core_and_marts_with_both_sources(conn, tmp_path):
    load_es(conn, tmp_path / "eurostat")
    ingest_wto.load(conn, ingest_wto.parse(write_wto(tmp_path / "wto", [
        wto_rec(reporter="208", name="Denmark", year=2020, value=5000.0)])))
    build(conn, DB_URL)

    assert core(conn, f"SELECT country_code, year, value FROM core.observation WHERE indicator_code = '{IND}' ORDER BY 1, 2") == [
        ("DNK", 2020, 30.34), ("DNK", 2021, 32.10), ("GBR", 2020, 22.42)]
    assert core(conn, f"SELECT indicator_name, unit, frequency, source, source_org FROM core.indicator WHERE indicator_code = '{IND}'") == [
        ("Internet use: selling goods or services - All individuals (Percentage of individuals)",
         "% of individuals", "annual", "eurostat", "Eurostat")]
    # core.country and the wide mart also hold the Eurobarometer seed, which is always loaded.
    assert core(conn, "SELECT country_code, country_name FROM core.country WHERE country_code IN ('DNK', 'GBR') ORDER BY 1") == [
        ("DNK", "Denmark"), ("GBR", "United Kingdom")]
    assert core(conn, """SELECT country_code, year, ict_services_imports_usd, individuals_selling_online_pct
                         FROM marts.mart_country_year_wide
                         WHERE ict_services_imports_usd IS NOT NULL OR individuals_selling_online_pct IS NOT NULL
                         ORDER BY 1, 2""") == [
        ("DNK", 2020, 5000e6, 30.34), ("DNK", 2021, None, 32.10), ("GBR", 2020, None, 22.42)]


def test_dbt_eurostat_revisions(conn, tmp_path):
    load_es(conn, tmp_path / "v1")
    revised = default_rows()
    revised[0]["OBS_VALUE"] = "31.00"
    load_es(conn, tmp_path / "v2", revised)
    build(conn, DB_URL)

    assert core(conn, f"SELECT year, value FROM core.observation WHERE country_code = 'DNK' AND indicator_code = '{IND}' ORDER BY 1") == [
        (2020, 31.0), (2021, 32.10)]
    assert core(conn, f"SELECT country_code, year, old_value, new_value FROM core.observation_history WHERE indicator_code = '{IND}'") == [
        ("DNK", 2020, 30.34, 31.0)]


def test_dbt_fails_on_unmapped_eurostat_geo(conn, tmp_path):
    load_es(conn, tmp_path / "eurostat", [rec(geo="EU27_2020", name="European Union - 27 countries (from 2020)")])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert "assert_eurostat_countries_mapped" in r.stdout


def test_dbt_fails_on_percentage_out_of_range(conn, tmp_path):
    load_es(conn, tmp_path / "eurostat", [rec(value="130")])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert "assert_eurostat_percentages_in_range" in r.stdout
