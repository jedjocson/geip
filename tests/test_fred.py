"""Tests for fetch_fred.py and ingest_fred.py. No network: FRED responses are canned.

Database tests run only when TEST_DATABASE_URL points at a disposable database.
"""

import json
import sys
from datetime import date
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_fred  # noqa: E402
import ingest  # noqa: E402
import ingest_fred  # noqa: E402
from dbt_runner import build  # noqa: E402
from test_ingest import DB_URL, conn, load_fixture  # noqa: E402,F401  (conn is a fixture)

SERIES = "LRHUTTTTUSM156S"  # in dbt/seeds/fred_series.csv: USA, LRHUTTTT
KEY = "k" * 32


def series_response(stamp="2026-12-02", last_updated="2026-11-16 08:01:02-06", units="Percent"):
    return {
        "realtime_start": stamp, "realtime_end": stamp,
        "seriess": [{
            "id": SERIES, "realtime_start": stamp, "realtime_end": stamp,
            "title": "Monthly Unemployment Rate Total: 15 Years or over for United States",
            "frequency": "Monthly", "frequency_short": "M", "units": units,
            "seasonal_adjustment": "Seasonally Adjusted", "last_updated": last_updated, "notes": "OECD",
        }],
    }


def obs_response(values=("4.0", "4.1", "."), stamp="2026-12-02"):
    return {
        "realtime_start": stamp, "realtime_end": stamp, "count": len(values),
        "observations": [
            {"realtime_start": stamp, "realtime_end": stamp, "date": f"2025-{m:02d}-01", "value": v}
            for m, v in enumerate(values, start=1)
        ],
    }


@pytest.fixture
def served(monkeypatch):
    """Make fetch_fred.get_json answer from box['series'] / box['observations']."""
    box = {"series": series_response(), "observations": obs_response(), "calls": []}

    def fake_get_json(endpoint, params, key, **_):
        box["calls"].append((endpoint, params, key))
        return box["series" if endpoint == "series" else "observations"]

    monkeypatch.setattr(fetch_fred, "get_json", fake_get_json)
    monkeypatch.setenv("FRED_API_KEY", KEY)
    return box


# --------------------------------------------------------------------------- fetch


def test_seed_lists_ten_countries_three_indicators():
    ids = fetch_fred.load_series()
    assert len(ids) == len(set(ids)) == 30
    assert SERIES in ids


def test_fetch_saves_both_responses(served, tmp_path):
    assert fetch_fred.fetch(SERIES, tmp_path, KEY) is True
    saved = json.loads((tmp_path / f"{SERIES}.json").read_text())
    assert saved == {"series": served["series"], "observations": served["observations"]}
    assert [c[0] for c in served["calls"]] == ["series", "series/observations"]


def test_only_date_stamps_changed_keeps_the_file(served, tmp_path):
    fetch_fred.fetch(SERIES, tmp_path, KEY)
    before = (tmp_path / f"{SERIES}.json").read_bytes()
    served["series"] = series_response(stamp="2026-12-09")
    served["observations"] = obs_response(stamp="2026-12-09")
    assert fetch_fred.fetch(SERIES, tmp_path, KEY) is False
    assert (tmp_path / f"{SERIES}.json").read_bytes() == before

    served["observations"] = obs_response(("4.0", "4.2", "4.3"), stamp="2026-12-09")  # a revision
    assert fetch_fred.fetch(SERIES, tmp_path, KEY) is True


def test_wrong_series_in_response_is_rejected(served, tmp_path):
    served["series"]["seriess"][0]["id"] = "SOMETHINGELSE"
    with pytest.raises(fetch_fred.FredError):
        fetch_fred.fetch(SERIES, tmp_path, KEY)
    assert not (tmp_path / f"{SERIES}.json").exists()


def test_fetch_all_keeps_going_and_counts_failures(served, tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_fred, "load_series", lambda: [SERIES, "BAD"])
    real = fetch_fred.fetch

    def flaky(series_id, *a, **k):
        if series_id == "BAD":
            raise fetch_fred.FredError("400")
        return real(series_id, *a, **k)

    monkeypatch.setattr(fetch_fred, "fetch", flaky)
    assert fetch_fred.fetch_all(tmp_path) == 1
    assert (tmp_path / f"{SERIES}.json").exists()


def test_missing_key_fails_clearly(monkeypatch, tmp_path):
    monkeypatch.delenv("FRED_API_KEY", raising=False)
    with pytest.raises(fetch_fred.FredError, match="FRED_API_KEY"):
        fetch_fred.fetch_all(tmp_path)


def test_errors_never_contain_the_key(monkeypatch):
    class Session:
        def get(self, url, params, **_):
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}?api_key={params['api_key']}")

    monkeypatch.setattr(fetch_fred.time, "sleep", lambda s: None)
    with pytest.raises(fetch_fred.FredError) as exc:
        fetch_fred.get_json("series", {"series_id": SERIES}, KEY, attempts=2, session=Session())
    assert KEY not in str(exc.value)


# --------------------------------------------------------------------------- parse


def write_series(root: Path, payload=None) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    payload = payload or {"series": series_response(), "observations": obs_response()}
    (root / f"{SERIES}.json").write_text(json.dumps(payload))
    return root


def test_parse_drops_missing_values(tmp_path):
    [src] = ingest_fred.discover(write_series(tmp_path))
    assert src.source_updated == date(2026, 11, 16)
    p = ingest_fred.parse(src)
    assert p.series["frequency"] == "Monthly"
    assert p.observations.to_dict("list") == {
        "series_id": [SERIES, SERIES], "obs_date": [date(2025, 1, 1), date(2025, 2, 1)], "value": [4.0, 4.1],
    }


def test_parse_rejects_file_named_for_another_series(tmp_path):
    write_series(tmp_path)
    (tmp_path / f"{SERIES}.json").rename(tmp_path / "OTHER.json")
    [src] = ingest_fred.discover(tmp_path)
    with pytest.raises(ValueError, match="OTHER.json"):
        ingest_fred.parse(src)


# --------------------------------------------------------------------------- database


FRED_TABLES = ("raw.files", "raw.fred_series", "raw.fred_observations")


def counts(conn):
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in FRED_TABLES}


def load_series(conn, root, payload=None):
    [src] = ingest_fred.discover(write_series(root, payload))
    return ingest_fred.load(conn, ingest_fred.parse(src))


def test_load_is_idempotent(conn, tmp_path):
    [src] = ingest_fred.discover(write_series(tmp_path))
    p = ingest_fred.parse(src)
    assert ingest_fred.load(conn, p) == "loaded"
    first = counts(conn)
    assert first == {"raw.files": 1, "raw.fred_series": 1, "raw.fred_observations": 2}
    assert ingest_fred.load(conn, p) == "skipped"
    assert ingest_fred.load(conn, p, force=True) == "loaded"
    assert counts(conn) == first
    assert conn.execute("SELECT source, status, rows_loaded FROM raw.files").fetchone() == ("fred", "loaded", 2)


def test_failed_load_is_recorded_as_fred(conn, tmp_path, monkeypatch):
    [src] = ingest_fred.discover(write_series(tmp_path))
    p = ingest_fred.parse(src)
    p.observations.loc[1, "obs_date"] = p.observations.loc[0, "obs_date"]  # duplicate key
    with pytest.raises(Exception):
        ingest_fred.load(conn, p)
    assert counts(conn)["raw.fred_observations"] == 0
    assert conn.execute("SELECT source, status FROM raw.files").fetchone() == ("fred", "failed")


# A World Bank fixture for USA in 2025, so the FRED series has a country to join to.
WB_USA = '''﻿"Data Source","World Development Indicators",

"Last Updated Date","2026-11-11",

"Country Name","Country Code","Indicator Name","Indicator Code","2024","2025",
"United States","USA","Unemployment (% of total labor force)","SL.UEM.TOTL.ZS","4.0","4.1",
'''


def test_dbt_builds_monthly_next_to_annual(conn, tmp_path, monkeypatch):
    import test_ingest

    monkeypatch.setattr(test_ingest, "COUNTRY_CSV", test_ingest.COUNTRY_CSV.replace(
        '"WLD"', '"USA","North America","High income","","United States",\n"WLD"'))
    monkeypatch.setattr(test_ingest, "INDICATOR_CSV", test_ingest.INDICATOR_CSV.replace(
        '"TEST.IND","Test indicator (annual %)"', '"SL.UEM.TOTL.ZS","Unemployment (% of total labor force)"'))
    load_fixture(conn, tmp_path / "wb", WB_USA)
    load_series(conn, tmp_path / "v1")
    build(conn, DB_URL)

    rows = conn.execute(
        """SELECT indicator_code, frequency, period_label, value, source
           FROM marts.mart_indicator_by_period WHERE country_code = 'USA' ORDER BY period_date, indicator_code"""
    ).fetchall()
    assert rows == [
        ("SL.UEM.TOTL.ZS", "annual", "2024", 4.0, "worldbank"),
        ("LRHUTTTT", "monthly", "2025-01", 4.0, "fred"),
        ("SL.UEM.TOTL.ZS", "annual", "2025", 4.1, "worldbank"),
        ("LRHUTTTT", "monthly", "2025-02", 4.1, "fred"),
    ]
    assert conn.execute(
        "SELECT unit, frequency, source FROM core.indicator WHERE indicator_code = 'LRHUTTTT'"
    ).fetchone() == ("% of labor force", "monthly", "fred")
    # The annual mart stays annual-only, one row per year.
    assert conn.execute(
        "SELECT count(*) FROM marts.mart_indicator_by_country_year WHERE country_code = 'USA'"
    ).fetchone()[0] == 2

    # A newer FRED file revises February: the old value moves to observation_history.
    payload = {"series": series_response(last_updated="2026-12-01 08:00:00-06"),
               "observations": obs_response(("4.0", "4.3"))}
    load_series(conn, tmp_path / "v2", payload)
    build(conn, DB_URL)
    assert conn.execute(
        "SELECT period_date, old_value, new_value FROM core.observation_history"
    ).fetchall() == [(date(2025, 2, 1), 4.1, 4.3)]
    assert conn.execute(
        "SELECT period_change FROM marts.mart_indicator_by_period WHERE period_label = '2025-02'"
    ).fetchone()[0] == pytest.approx(0.3)
