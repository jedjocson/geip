"""Tests for the Eurobarometer English-speakers seed and its dbt models.

The data is a dbt seed (dbt/seeds/eurobarometer_english_2023.csv), not a download, so these
tests only need dbt. They use the `conn` fixture from conftest.py and run only when
TEST_DATABASE_URL points at a disposable database.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from conftest import DB_URL, core  # noqa: E402
from dbt_runner import build  # noqa: E402

TOTAL = "EB.ENGLISH.TOTAL.PC_RESP"


def test_dbt_builds_eurobarometer_without_any_download(conn):
    build(conn, DB_URL)

    assert core(conn, "SELECT indicator_code, count(*) FROM core.observation WHERE indicator_code LIKE 'EB.%' GROUP BY 1 ORDER BY 1") == [
        ("EB.ENGLISH.FOREIGN.PC_RESP", 27), ("EB.ENGLISH.MOTHER_TONGUE.PC_RESP", 27), (TOTAL, 27)]
    assert core(conn, f"SELECT indicator_name, unit, frequency, source FROM core.indicator WHERE indicator_code = '{TOTAL}'") == [
        ("Speaks English - mother tongue or other language", "% of respondents", "annual", "eurobarometer")]
    # Seed rows have no download behind them.
    assert core(conn, f"SELECT year, value, file_id, updated_at FROM core.observation WHERE country_code = 'IRL' AND indicator_code = '{TOTAL}'") == [
        (2023, 97, None, None)]
    # Eurostat geo EL maps to Greece's ISO3 code.
    assert core(conn, "SELECT country_name FROM core.country WHERE country_code = 'GRC'") == [("Greece",)]
    assert core(conn, "SELECT english_speakers_pct FROM marts.mart_country_year_wide WHERE country_code = 'ROU' AND year = 2023") == [
        (27,)]
    assert core(conn, "SELECT count(*) FROM core.observation_history WHERE indicator_code LIKE 'EB.%'") == [(0,)]
