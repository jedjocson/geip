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
HEADER = list(ingest_eurostat.columns("tin00098"))
ICT_HEADER = list(ingest_eurostat.columns("isoc_bde15ag"))
LCI_HEADER = list(ingest_eurostat.columns("lc_lci_lev"))
AI_HEADER = list(ingest_eurostat.columns("isoc_eb_ain2"))
NACE = "Statistical classification of economic activities in the European Community (NACE Rev. 2)"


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


def ict_rec(nace="ICT", label="Information and Communication Technology - total", geo="DK", year="2023",
            value="4.17", name="Denmark"):
    r = {h: "" for h in ICT_HEADER}
    r.update({
        "STRUCTURE": "dataflow",
        "STRUCTURE_ID": "ESTAT:ISOC_BDE15AG(1.0)",
        "STRUCTURE_NAME": "Percentage of the ICT sector in Gross value added",
        "freq": "A",
        "Time frequency": "Annual",
        "nace_r2": nace,
        NACE: label,
        "geo": geo,
        "Geopolitical entity (reporting)": name,
        "TIME_PERIOD": year,
        "OBS_VALUE": value,
    })
    return r


def ict_rows():
    return [
        ict_rec(),
        ict_rec(nace="C_ICT", label="ICT manufacturing", value="0.31"),
        ict_rec(nace="G-U_ICT", label="ICT services", value="3.86"),
        ict_rec(geo="IE", name="Ireland", value="30.9"),
    ]


def write_ict(root: Path, rows=None) -> Path:
    return write(root, ict_rows() if rows is None else rows, ICT_HEADER, dataset="isoc_bde15ag")


AI_LABELS = {
    "E_AI_TANY": "Enterprises using at least one of the AI technologies",
    "E_AI_ADOWN": "Enterprises' AI technologies were developed by own employees",
}


def ai_rec(indic="E_AI_TANY", geo="DK", year="2024", value="27.58", name="Denmark", size="GE10"):
    r = {h: "" for h in AI_HEADER}
    r.update({
        "STRUCTURE": "dataflow",
        "STRUCTURE_ID": "ESTAT:ISOC_EB_AIN2(1.0)",
        "STRUCTURE_NAME": "Artificial intelligence by NACE Rev. 2 activity",
        "freq": "A",
        "Time frequency": "Annual",
        "size_emp": size,
        "Size classes in number of persons employed": "10 persons employed or more",
        "nace_r2": "C10-S951_X_K",
        NACE: "All activities, without financial sector",
        "indic_is": indic,
        "Information society indicator": AI_LABELS[indic],
        "unit": "PC_ENT",
        "Unit of measure": "Percentage of enterprises",
        "geo": geo,
        "Geopolitical entity (reporting)": name,
        "TIME_PERIOD": year,
        "OBS_VALUE": value,
    })
    return r


def ai_rows():
    return [
        ai_rec(),
        ai_rec(year="2023", value="15.17"),
        ai_rec(indic="E_AI_ADOWN", value="6.60"),
        ai_rec(geo="PL", name="Poland", value="5.90"),
    ]


def write_ai(root: Path, rows=None) -> Path:
    return write(root, ai_rows() if rows is None else rows, AI_HEADER, dataset="isoc_eb_ain2")


LCI_LABELS = {
    "D1_D4_MD5": "Labour cost for LCI (compensation of employees plus taxes minus subsidies)",
    "D11": "Wages and salaries (total)",
    "D2-D4_MD5_RAT": "Share of non-wage costs (%)",
}


def lci_rec(lcstruct="D1_D4_MD5", geo="DK", year="2024", value="61.5", name="Denmark"):
    r = {h: "" for h in LCI_HEADER}
    r.update({
        "STRUCTURE": "dataflow",
        "STRUCTURE_ID": "ESTAT:LC_LCI_LEV(1.0)",
        "STRUCTURE_NAME": "Labour cost levels by NACE Rev. 2 activity",
        "freq": "A",
        "Time frequency": "Annual",
        "unit": "EUR",
        "Unit of measure": "Euro",
        "lcstruct": lcstruct,
        "Labour costs structure": LCI_LABELS[lcstruct],
        "nace_r2": "J",
        NACE: "Information and communication",
        "geo": geo,
        "Geopolitical entity (reporting)": name,
        "TIME_PERIOD": year,
        "OBS_VALUE": value,
    })
    return r


def lci_rows():
    return [
        lci_rec(),
        lci_rec(lcstruct="D11", value="54.5"),
        lci_rec(lcstruct="D2-D4_MD5_RAT", value="11.2"),
        lci_rec(geo="PL", name="Poland", value="26.3"),
    ]


def write_lci(root: Path, rows=None) -> Path:
    return write(root, lci_rows() if rows is None else rows, LCI_HEADER, dataset="lc_lci_lev")


def write(root: Path, rows=None, header=None, dataset="tin00098") -> Path:
    path = root / fetch_eurostat.FOLDER / fetch_eurostat.DATASETS[dataset].filename
    path.parent.mkdir(parents=True, exist_ok=True)
    header = header or HEADER
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        for r in default_rows() if rows is None else rows:
            w.writerow([r.get(h, "") for h in header])
    return path


# --------------------------------------------------------------------------- parsing


def parse(path, dataset="tin00098"):
    return ingest_eurostat.parse(path, dataset)


def test_parse_keeps_every_row_and_field(tmp_path):
    p = parse(write(tmp_path))
    assert len(p.rows) == 4
    assert all(len(r) == len(HEADER) == len(p.columns) for r in p.rows)
    assert len(p.sha256) == 64


def test_parse_ict_gva(tmp_path):
    p = parse(write_ict(tmp_path), "isoc_bde15ag")
    assert len(p.rows) == 4
    assert "nace_r2" in p.columns and "indic_is" not in p.columns
    with pytest.raises(ValueError, match="duplicate"):
        parse(write_ict(tmp_path, [ict_rec(), ict_rec()]), "isoc_bde15ag")


def test_parse_ai(tmp_path):
    p = parse(write_ai(tmp_path), "isoc_eb_ain2")
    assert len(p.rows) == 4
    assert {"size_emp", "nace_r2", "indic_is", "unit"} <= set(p.columns) and "ind_type" not in p.columns
    with pytest.raises(ValueError, match="duplicate"):
        parse(write_ai(tmp_path, [ai_rec(), ai_rec()]), "isoc_eb_ain2")
    assert len(parse(write_ai(tmp_path, [ai_rec(), ai_rec(size="GE250")]), "isoc_eb_ain2").rows) == 2


def test_parse_labour_costs(tmp_path):
    p = parse(write_lci(tmp_path), "lc_lci_lev")
    assert len(p.rows) == 4
    assert {"lcstruct", "nace_r2", "unit"} <= set(p.columns) and "indic_is" not in p.columns
    with pytest.raises(ValueError, match="duplicate"):
        parse(write_lci(tmp_path, [lci_rec(), lci_rec()]), "lc_lci_lev")


def test_parse_rejects_another_datasets_file(tmp_path):
    with pytest.raises(ValueError, match="header"):
        parse(write_ict(tmp_path), "tin00098")


def test_hash_ignores_row_column_order_and_number_format_but_not_values(tmp_path):
    a = parse(write(tmp_path / "a")).sha256
    b = parse(write(tmp_path / "b", list(reversed(default_rows())), header=HEADER[::-1])).sha256
    reformatted = default_rows()
    reformatted[0]["OBS_VALUE"] = "30.340"
    c = parse(write(tmp_path / "c", reformatted)).sha256
    changed = default_rows()
    changed[0]["OBS_VALUE"] = "30.35"
    d = parse(write(tmp_path / "d", changed)).sha256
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
        parse(write(tmp_path, rows, header))


def test_parse_rejects_short_lines(tmp_path):
    path = write(tmp_path)
    path.write_text(path.read_text() + "dataflow,ESTAT:TIN00098(1.0)\n")
    with pytest.raises(ValueError, match="fields"):
        parse(path)


@pytest.mark.parametrize("argv, fetched", [([], True), (["--no-fetch"], False)])
def test_main_fetches_unless_told_not_to(tmp_path, monkeypatch, argv, fetched):
    calls = []
    monkeypatch.setattr(fetch_eurostat, "fetch", lambda sources, ds: calls.append((sources, ds.code)))
    write(tmp_path)
    write_ict(tmp_path)
    write_ai(tmp_path)
    write_lci(tmp_path)
    assert ingest_eurostat.main([*argv, "--dry-run", "--sources", str(tmp_path)]) == 0
    assert calls == ([(tmp_path, d) for d in ("tin00098", "isoc_bde15ag", "isoc_eb_ain2", "lc_lci_lev")]
                     if fetched else [])


def test_main_uses_existing_file_when_fetch_fails(tmp_path, monkeypatch):
    def fail(sources, ds):
        raise fetch_eurostat.FetchError("HTTP 503")

    monkeypatch.setattr(fetch_eurostat, "fetch", fail)
    write(tmp_path)
    assert ingest_eurostat.main(["--dry-run", "--dataset", "tin00098", "--sources", str(tmp_path)]) == 0


def test_main_fails_without_a_file(tmp_path):
    assert ingest_eurostat.main(["--no-fetch", "--dry-run", "--sources", str(tmp_path)]) == 1
    write(tmp_path)  # one dataset there, the other missing: still a failure
    assert ingest_eurostat.main(["--no-fetch", "--dry-run", "--sources", str(tmp_path)]) == 1


# --------------------------------------------------------------------------- database


def load_es(conn, root, rows=None, **kw):
    return ingest_eurostat.load(conn, parse(write(root, rows)), **kw)


def load_ict(conn, root, rows=None, **kw):
    return ingest_eurostat.load(conn, parse(write_ict(root, rows), "isoc_bde15ag"), **kw)


def load_ai(conn, root, rows=None, **kw):
    return ingest_eurostat.load(conn, parse(write_ai(root, rows), "isoc_eb_ain2"), **kw)


def load_lci(conn, root, rows=None, **kw):
    return ingest_eurostat.load(conn, parse(write_lci(root, rows), "lc_lci_lev"), **kw)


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
    p = parse(write(tmp_path / "v1"))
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
    write_ict(tmp_path)
    write_ai(tmp_path)
    write_lci(tmp_path)
    assert ingest_eurostat.main(["--no-fetch", "--sources", str(tmp_path)]) == 0
    assert files(conn) == [("eurostat", "loaded", 4, 4)] * 4


def test_both_datasets_share_the_raw_table(conn, tmp_path):
    load_es(conn, tmp_path / "tin")
    assert load_ict(conn, tmp_path / "ict") == "loaded"
    p = parse(write_ict(tmp_path / "dup"), "isoc_bde15ag")
    p.rows.append(p.rows[0])  # same series twice in one download: rejected by the unique index
    with pytest.raises(Exception):
        ingest_eurostat.load(conn, p, force=True)
    assert conn.execute(
        """SELECT structure_id, nace_r2, indic_is, count(*) FROM raw.eurostat_observations
           GROUP BY 1, 2, 3 ORDER BY 1, 2"""
    ).fetchall() == [
        ("ESTAT:ISOC_BDE15AG(1.0)", "C_ICT", None, 1),
        ("ESTAT:ISOC_BDE15AG(1.0)", "G-U_ICT", None, 1),
        ("ESTAT:ISOC_BDE15AG(1.0)", "ICT", None, 2),
        ("ESTAT:TIN00098(1.0)", None, "I_IUSELL", 4),
    ]


def test_schema_upgrades_a_tin00098_only_table(conn, tmp_path):
    conn.execute("DROP TABLE raw.eurostat_observations")
    conn.execute("""CREATE TABLE raw.eurostat_observations (
        file_id integer NOT NULL REFERENCES raw.files(file_id) ON DELETE CASCADE,
        structure text, structure_id text NOT NULL, structure_name text, freq text NOT NULL, freq_label text,
        indic_is text NOT NULL, indic_is_label text, unit text NOT NULL, unit_label text,
        ind_type text NOT NULL, ind_type_label text, geo text NOT NULL, geo_label text,
        time_period text NOT NULL, time_period_label text, obs_value double precision, obs_value_label text,
        obs_flag text, obs_flag_label text, conf_status text, conf_status_label text,
        PRIMARY KEY (file_id, structure_id, freq, indic_is, unit, ind_type, geo, time_period))""")
    load_es(conn, tmp_path / "tin")
    conn.commit()
    ingest_eurostat.ensure_columns(conn)
    ingest_wto.init_db(conn)  # and again: no-op
    assert load_ict(conn, tmp_path / "ict") == "loaded"
    assert load_es(conn, tmp_path / "tin") == "skipped"  # hash of the tin00098 file unchanged
    assert load_ai(conn, tmp_path / "ai") == "loaded"
    assert conn.execute("SELECT count(*) FROM raw.eurostat_observations").fetchone() == (12,)


def test_schema_upgrades_a_table_without_size_emp(conn, tmp_path):
    # The isoc_bde15ag-era table: no size_emp columns, and a unique index that doesn't cover size_emp.
    conn.execute("ALTER TABLE raw.eurostat_observations DROP COLUMN size_emp, DROP COLUMN size_emp_label")
    conn.execute("""CREATE UNIQUE INDEX eurostat_observations_key ON raw.eurostat_observations (
        file_id, structure_id, freq, coalesce(indic_is, ''), coalesce(unit, ''), coalesce(ind_type, ''),
        coalesce(nace_r2, ''), geo, time_period)""")
    load_ict(conn, tmp_path / "ict")
    conn.commit()
    ingest_eurostat.ensure_columns(conn)
    assert load_ict(conn, tmp_path / "ict") == "skipped"  # hash of the isoc_bde15ag file unchanged
    assert load_ai(conn, tmp_path / "ai", [ai_rec(), ai_rec(size="GE250")]) == "loaded"
    assert conn.execute(
        "SELECT count(*) FROM pg_indexes WHERE schemaname = 'raw' AND indexname = 'eurostat_observations_key'"
    ).fetchone() == (0,)


def test_schema_upgrades_a_table_without_lcstruct(conn, tmp_path):
    # The isoc_eb_ain2-era table: no lcstruct columns, and a unique index that doesn't cover lcstruct.
    conn.execute("DROP INDEX raw.eurostat_observations_dims_key")
    conn.execute("ALTER TABLE raw.eurostat_observations DROP COLUMN lcstruct, DROP COLUMN lcstruct_label")
    conn.execute("""CREATE UNIQUE INDEX eurostat_observations_series_key ON raw.eurostat_observations (
        file_id, structure_id, freq, coalesce(indic_is, ''), coalesce(unit, ''), coalesce(ind_type, ''),
        coalesce(size_emp, ''), coalesce(nace_r2, ''), geo, time_period)""")
    load_ai(conn, tmp_path / "ai")
    conn.commit()
    ingest_eurostat.ensure_columns(conn)
    assert load_ai(conn, tmp_path / "ai") == "skipped"  # hash of the isoc_eb_ain2 file unchanged
    assert load_lci(conn, tmp_path / "lci") == "loaded"  # same unit and nace_r2, told apart by lcstruct
    assert conn.execute(
        """SELECT indexname FROM pg_indexes WHERE schemaname = 'raw' AND tablename = 'eurostat_observations'
           AND indexdef LIKE 'CREATE UNIQUE%'"""
    ).fetchall() == [("eurostat_observations_dims_key",)]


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


def test_dbt_builds_ict_gva(conn, tmp_path):
    load_es(conn, tmp_path / "tin")
    load_ict(conn, tmp_path / "ict")
    build(conn, DB_URL)

    assert core(conn, """SELECT indicator_code, indicator_name, unit FROM core.indicator
                         WHERE indicator_code LIKE 'ESTAT.ISOC_BDE15AG.%' ORDER BY 1""") == [
        ("ESTAT.ISOC_BDE15AG.C_ICT", "Percentage of the ICT sector in Gross value added - ICT manufacturing", "% of gross value added"),
        ("ESTAT.ISOC_BDE15AG.G-U_ICT", "Percentage of the ICT sector in Gross value added - ICT services", "% of gross value added"),
        ("ESTAT.ISOC_BDE15AG.ICT", "Percentage of the ICT sector in Gross value added - Information and Communication Technology - total",
         "% of gross value added"),
    ]
    assert core(conn, "SELECT country_code, year, value FROM core.observation WHERE indicator_code = 'ESTAT.ISOC_BDE15AG.ICT' ORDER BY 1") == [
        ("DNK", 2023, 4.17), ("IRL", 2023, 30.9)]
    assert core(conn, """SELECT country_code, ict_sector_gva_pct FROM marts.mart_country_year_wide
                         WHERE ict_sector_gva_pct IS NOT NULL ORDER BY 1""") == [("DNK", 4.17), ("IRL", 30.9)]


def test_dbt_builds_ai(conn, tmp_path):
    load_ai(conn, tmp_path / "ai")
    build(conn, DB_URL)

    assert core(conn, """SELECT indicator_code, indicator_name, unit FROM core.indicator
                         WHERE indicator_code LIKE 'ESTAT.ISOC_EB_AIN2.%' ORDER BY 1""") == [
        ("ESTAT.ISOC_EB_AIN2.E_AI_ADOWN", "Enterprises' AI technologies were developed by own employees - "
         "10 persons employed or more, All activities, without financial sector (Percentage of enterprises)", "% of enterprises"),
        ("ESTAT.ISOC_EB_AIN2.E_AI_TANY", "Enterprises using at least one of the AI technologies - "
         "10 persons employed or more, All activities, without financial sector (Percentage of enterprises)", "% of enterprises"),
    ]
    assert core(conn, """SELECT country_code, year, enterprises_using_ai_pct FROM marts.mart_country_year_wide
                         WHERE enterprises_using_ai_pct IS NOT NULL ORDER BY 1, 2""") == [
        ("DNK", 2023, 15.17), ("DNK", 2024, 27.58), ("POL", 2024, 5.90)]


def test_dbt_builds_labour_costs(conn, tmp_path):
    load_lci(conn, tmp_path / "lci")
    build(conn, DB_URL)

    assert core(conn, """SELECT indicator_code, indicator_name, unit FROM core.indicator
                         WHERE indicator_code LIKE 'ESTAT.LC_LCI_LEV.%' ORDER BY 1""") == [
        ("ESTAT.LC_LCI_LEV.D11", "Labour cost levels by NACE Rev. 2 activity - Wages and salaries (total), "
         "Information and communication", "EUR per hour"),
        ("ESTAT.LC_LCI_LEV.D1_D4_MD5", "Labour cost levels by NACE Rev. 2 activity - Labour cost for LCI "
         "(compensation of employees plus taxes minus subsidies), Information and communication", "EUR per hour"),
        ("ESTAT.LC_LCI_LEV.D2-D4_MD5_RAT", "Labour cost levels by NACE Rev. 2 activity - Share of non-wage costs (%), "
         "Information and communication", "% of labour costs"),
    ]
    assert core(conn, """SELECT country_code, ict_labour_cost_eur_per_hour FROM marts.mart_country_year_wide
                         WHERE ict_labour_cost_eur_per_hour IS NOT NULL ORDER BY 1""") == [("DNK", 61.5), ("POL", 26.3)]


@pytest.mark.parametrize("rec, check", [
    (lci_rec(value="250"), "assert_eurostat_labour_costs_in_range"),
    (lci_rec(lcstruct="D2-D4_MD5_RAT", value="120"), "assert_eurostat_percentages_in_range"),
])
def test_dbt_fails_on_labour_costs_out_of_range(conn, tmp_path, rec, check):
    load_lci(conn, tmp_path / "lci", [rec])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert check in r.stdout


def test_dbt_fails_on_ai_out_of_range(conn, tmp_path):
    load_ai(conn, tmp_path / "ai", [ai_rec(value="101")])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert "assert_eurostat_percentages_in_range" in r.stdout


def test_dbt_fails_on_ict_gva_out_of_range(conn, tmp_path):
    load_ict(conn, tmp_path / "ict", [ict_rec(value="130")])
    conn.commit()
    r = run_dbt(DB_URL, "build")
    assert r.returncode != 0
    assert "assert_eurostat_percentages_in_range" in r.stdout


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
