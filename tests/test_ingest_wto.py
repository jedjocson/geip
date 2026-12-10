"""Tests for ingest_wto.py and the WTO dbt models.

Parsing tests need nothing. Database tests use the `conn` fixture from conftest.py and run
only when TEST_DATABASE_URL points at a disposable database.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_wto  # noqa: E402
import ingest_wto  # noqa: E402
from conftest import DB_URL, core  # noqa: E402
from dbt_runner import build, run_dbt  # noqa: E402

IND = "WTO.BAT_BV_M.SI"


def rec(reporter="608", year=2020, value=1234.0, partner="000", name="Philippines", **over):
    r = {
        "IndicatorCategoryCode": "SER_BATIS",
        "IndicatorCategory": "Balanced Trade in Services Dataset (BaTiS)",
        "IndicatorCode": "BAT_BV_M",
        "Indicator": "Services imports: balanced values",
        "ReportingEconomyCode": reporter,
        "ReportingEconomy": name,
        "PartnerEconomyCode": partner,
        "PartnerEconomy": "World" if partner == "000" else "Somewhere",
        "ProductOrSectorClassificationCode": "BOP6",
        "ProductOrSectorClassification": "Services - Extended Balance of Payments Classification (EBOPS 2010)",
        "ProductOrSectorCode": "SI",
        "ProductOrSector": "Telecommunications, computer, and information services",
        "PeriodCode": "A",
        "Period": "Annual",
        "FrequencyCode": "A",
        "Frequency": "Annual",
        "UnitCode": "USM",
        "Unit": "Million US dollar",
        "Year": year,
        "ValueFlagCode": None,
        "ValueFlag": None,
        "TextValue": None,
        "Value": value,
    }
    r.update(over)
    return r


def default_rows():
    return [
        rec(year=2020, value=1234.0),
        rec(year=2021, value=2000.0),
        rec(year=2021, value=5.0, partner="156"),  # not World: kept raw, not in core
        rec(year=2019, value=None, TextValue="c"),  # no numeric value: kept raw, not in core
    ]


def write(root: Path, rows=None, **dump_kw) -> Path:
    path = root / fetch_wto.FOLDER / fetch_wto.FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"Dataset": default_rows() if rows is None else rows}, **dump_kw))
    return path


# --------------------------------------------------------------------------- parsing


def test_parse_keeps_every_row_and_field(tmp_path):
    p = ingest_wto.parse(write(tmp_path))
    assert len(p.rows) == 4
    assert all(len(r) == len(ingest_wto.COLUMNS) for r in p.rows)
    assert len(p.sha256) == 64


def test_hash_ignores_formatting_and_order_but_not_values(tmp_path):
    a = ingest_wto.parse(write(tmp_path / "a")).sha256
    reformatted = [dict(reversed(list(r.items()))) for r in reversed(default_rows())]
    b = ingest_wto.parse(write(tmp_path / "b", reformatted, indent=2)).sha256
    changed = default_rows()
    changed[0]["Value"] = 1235.0
    c = ingest_wto.parse(write(tmp_path / "c", changed)).sha256
    assert a == b
    assert a != c


def test_int_and_float_values_hash_the_same(tmp_path):
    rows = default_rows()
    rows[0]["Value"] = 1234
    assert ingest_wto.parse(write(tmp_path / "a")).sha256 == ingest_wto.parse(write(tmp_path / "b", rows)).sha256


@pytest.mark.parametrize(
    "rows, match",
    [
        ([], "empty"),
        ([rec(), rec()], "duplicate"),
        ([{k: v for k, v in rec().items() if k != "Unit"}], "fields"),
        ([{**rec(), "NewField": 1}], "fields"),
        ([rec(ReportingEconomyCode=None)], "no ReportingEconomyCode"),
        ([rec(value="12")], "non-numeric"),
        ([rec(year="2020")], "non-integer"),
    ],
)
def test_parse_rejects_unexpected_data(tmp_path, rows, match):
    with pytest.raises(ValueError, match=match):
        ingest_wto.parse(write(tmp_path, rows))


def test_parse_rejects_non_json(tmp_path):
    path = write(tmp_path)
    path.write_text("<html>")
    with pytest.raises(ValueError, match="not JSON"):
        ingest_wto.parse(path)


@pytest.mark.parametrize("argv, fetched", [([], True), (["--no-fetch"], False)])
def test_main_fetches_unless_told_not_to(tmp_path, monkeypatch, argv, fetched):
    calls = []
    monkeypatch.setattr(fetch_wto, "fetch", lambda sources: calls.append(sources) or write(sources))
    write(tmp_path)
    assert ingest_wto.main([*argv, "--dry-run", "--sources", str(tmp_path)]) == 0
    assert calls == ([tmp_path] if fetched else [])


def test_main_uses_existing_file_when_fetch_fails(tmp_path, monkeypatch):
    def fail(sources):
        raise fetch_wto.FetchError("WTO_API_KEY is not set")

    monkeypatch.setattr(fetch_wto, "fetch", fail)
    write(tmp_path)
    assert ingest_wto.main(["--dry-run", "--sources", str(tmp_path)]) == 0


def test_main_fails_without_a_file(tmp_path):
    assert ingest_wto.main(["--no-fetch", "--dry-run", "--sources", str(tmp_path)]) == 1


# --------------------------------------------------------------------------- database


def load_wto(conn, root, rows=None, **kw):
    return ingest_wto.load(conn, ingest_wto.parse(write(root, rows)), **kw)


def files(conn):
    return conn.execute("SELECT source, status, rows_parsed, rows_loaded FROM raw.files ORDER BY file_id").fetchall()


def test_load_is_idempotent_and_ignores_reformatting(conn, tmp_path):
    assert load_wto(conn, tmp_path / "v1") == "loaded"
    assert load_wto(conn, tmp_path / "v1") == "skipped"
    reformatted = [dict(reversed(list(r.items()))) for r in default_rows()]
    assert load_wto(conn, tmp_path / "v2", reformatted) == "skipped"
    assert files(conn) == [("wto", "loaded", 4, 4)]

    assert load_wto(conn, tmp_path / "v1", force=True) == "loaded"
    assert files(conn) == [("wto", "loaded", 4, 4)]
    assert conn.execute("SELECT count(*) FROM raw.wto_observations").fetchone() == (4,)


def test_raw_rows_are_kept_as_sent(conn, tmp_path):
    load_wto(conn, tmp_path / "v1")
    assert conn.execute(
        """SELECT reporting_economy_code, partner_economy_code, year, value, text_value, unit
           FROM raw.wto_observations ORDER BY partner_economy_code, year"""
    ).fetchall() == [
        ("608", "000", 2019, None, "c", "Million US dollar"),
        ("608", "000", 2020, 1234.0, None, "Million US dollar"),
        ("608", "000", 2021, 2000.0, None, "Million US dollar"),
        ("608", "156", 2021, 5.0, None, "Million US dollar"),
    ]


def test_failed_load_is_recorded_and_rolled_back(conn, tmp_path, monkeypatch):
    p = ingest_wto.parse(write(tmp_path / "v1"))
    p.rows.append(p.rows[0])  # duplicate primary key: COPY fails
    with pytest.raises(Exception):
        ingest_wto.load(conn, p)
    assert files(conn) == [("wto", "failed", None, None)]
    assert conn.execute("SELECT count(*) FROM raw.wto_observations").fetchone() == (0,)


def test_main_creates_the_wto_table_in_an_existing_database(conn, tmp_path, monkeypatch):
    conn.execute("DROP TABLE raw.wto_observations")
    conn.commit()
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    write(tmp_path)
    assert ingest_wto.main(["--no-fetch", "--sources", str(tmp_path)]) == 0
    assert files(conn) == [("wto", "loaded", 4, 4)]


# --------------------------------------------------------------------------- dbt


def test_dbt_builds_core_and_marts(conn, tmp_path):
    load_wto(conn, tmp_path / "wto")
    build(conn, DB_URL)

    assert core(conn, f"SELECT country_code, year, value FROM core.observation WHERE indicator_code = '{IND}' ORDER BY 2") == [
        ("PHL", 2020, 1234e6), ("PHL", 2021, 2000e6)]
    assert core(conn, f"SELECT indicator_name, unit, frequency, source, source_org FROM core.indicator WHERE indicator_code = '{IND}'") == [
        ("Services imports: balanced values - Telecommunications, computer, and information services",
         "current US$", "annual", "wto", "World Trade Organization")]
    assert core(conn, "SELECT year, ict_services_imports_usd FROM marts.mart_country_year_wide WHERE country_code = 'PHL' ORDER BY 1") == [
        (2020, 1234e6), (2021, 2000e6)]
    # core.country also lists the Eurobarometer seed's EU countries, which are always loaded.
    assert core(conn, "SELECT country_code, country_name FROM core.country WHERE country_code = 'PHL'") == [
        ("PHL", "Philippines")]


def test_dbt_bilateral_partners_become_their_own_indicators(conn, tmp_path):
    load_wto(conn, tmp_path / "wto", [
        rec(reporter="276", name="Germany", year=2024, value=77228.0),
        rec(reporter="276", name="Germany", year=2024, value=140.0, partner="608", PartnerEconomy="Philippines"),
        rec(reporter="276", name="Germany", year=2024, value=4327.0, partner="356", PartnerEconomy="India"),
        rec(reporter="276", name="Germany", year=2024, value=9.0, partner="156", PartnerEconomy="China"),  # not in wto_partners
    ])
    build(conn, DB_URL)

    assert core(conn, "SELECT indicator_code, value FROM core.observation WHERE indicator_code LIKE 'WTO.%' ORDER BY 1") == [
        (IND, 77228e6), (f"{IND}.IND", 4327e6), (f"{IND}.PHL", 140e6)]
    assert core(conn, f"SELECT indicator_name FROM core.indicator WHERE indicator_code = '{IND}.PHL'") == [
        ("Services imports: balanced values - Telecommunications, computer, and information services - from Philippines",)]
    assert core(conn, """SELECT ict_services_imports_usd, ict_imports_from_phl_usd, ict_imports_from_ind_usd, ict_imports_from_vnm_usd
                         FROM marts.mart_country_year_wide WHERE country_code = 'DEU' AND year = 2024""") == [(77228e6, 140e6, 4327e6, None)]


def test_dbt_selection_vars(conn, tmp_path):
    load_wto(conn, tmp_path / "wto", [rec(year=2020), rec(year=2021), rec(reporter="840", name="United States of America", year=2021)])
    q = "SELECT country_code, year FROM core.observation ORDER BY 1, 2"

    build(conn, DB_URL, vars={"countries": ["USA"]})
    assert core(conn, q) == [("USA", 2021)]

    build(conn, DB_URL, vars={"start_year": 2021, "end_year": 2021})
    assert core(conn, q) == [("PHL", 2021), ("USA", 2021)]


def test_dbt_wto_revisions(conn, tmp_path):
    load_wto(conn, tmp_path / "v1")
    revised = default_rows()
    revised[0]["Value"] = 1300.0
    load_wto(conn, tmp_path / "v2", revised)
    build(conn, DB_URL)

    assert core(conn, f"SELECT year, value FROM core.observation WHERE indicator_code = '{IND}' ORDER BY 1") == [
        (2020, 1300e6), (2021, 2000e6)]
    assert core(conn, f"SELECT year, old_value, new_value FROM core.observation_history WHERE indicator_code = '{IND}'") == [
        (2020, 1234e6, 1300e6)]  # 2021 is in both downloads but unchanged: no history row


def test_dbt_fails_on_unmapped_wto_country(conn, tmp_path):
    load_wto(conn, tmp_path / "wto", [rec(reporter="999", name="Nowhere")])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert "assert_wto_countries_mapped" in r.stdout


def test_dbt_fails_on_non_million_usd_units(conn, tmp_path):
    load_wto(conn, tmp_path / "wto", [rec(UnitCode="USD", Unit="US dollar")])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert "assert_wto_units_are_usm" in r.stdout
