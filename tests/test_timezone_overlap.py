"""Tests for the working-hours overlap mart (mart_country_timezone_overlap).

Built from dbt seeds only (country_timezones plus the Eurobarometer countries that populate
core.country without any download), so these tests only need dbt. They use the `conn` fixture
from conftest.py and run only when TEST_DATABASE_URL points at a disposable database.
"""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conftest import DB_URL, core  # noqa: E402
from dbt_runner import build  # noqa: E402

MART = "marts.mart_country_timezone_overlap"


def overlap(conn, code):
    return core(conn, f"SELECT utc_offset_winter_h, utc_offset_summer_h, ph_overlap_winter_h, ph_overlap_summer_h "
                      f"FROM {MART} WHERE country_code = '{code}'")


def test_overlap_with_a_9_to_5_manila_workday(conn):
    build(conn, DB_URL)

    d = Decimal
    # Manila 9-17 is 01:00-09:00 UTC all year.
    assert overlap(conn, "DEU") == [(d(1), d(2), d(1), d(2))]   # CET 08-16 UTC, CEST 07-15 UTC
    assert overlap(conn, "IRL") == [(d(0), d(1), d(0), d(1))]   # GMT 09-17 UTC: touches, no overlap
    assert overlap(conn, "GRC") == [(d(2), d(3), d(2), d(3))]   # EET / EEST
    # One row per country in core.country: none is missing a time zone.
    assert core(conn, f"SELECT count(*) FROM {MART}") == core(conn, "SELECT count(*) FROM core.country")


def test_overlap_follows_the_home_timezone_var(conn):
    # Tokyo 9-17 (UTC+9) is 00:00-08:00 UTC; Germany's 9-5 in winter starts at 08:00 UTC.
    build(conn, DB_URL, vars={"home_timezone": "Asia/Tokyo"})
    assert core(conn, f"SELECT ph_overlap_winter_h, ph_overlap_summer_h FROM {MART} WHERE country_code = 'DEU'") == [
        (Decimal(0), Decimal(1))]
