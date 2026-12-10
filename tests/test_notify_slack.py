"""Tests for notify_slack.py: the wide-mart diff, the message, and when the snapshot is replaced.

Formatting tests need nothing. Database tests use the `conn` fixture from conftest.py and run
only when TEST_DATABASE_URL points at a disposable database.
"""

from collections import Counter

import pytest

import notify_slack
from conftest import DB_URL
from dbt_runner import build
from notify_slack import SNAPSHOT, Diff, Revision
from test_ingest_wto import default_rows, load_wto, rec

COL = "ict_services_imports_usd"


# --------------------------------------------------------------------------- formatting


def test_message_counts_per_indicator_and_lists_revisions(monkeypatch):
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    d = Diff(
        columns=[COL, "ict_labour_cost_eur_per_hour", "a_new_column"],
        new=Counter({"ict_labour_cost_eur_per_hour": 27, "a_new_column": 1}),
        revisions=[Revision("Philippines", COL, 2020, 1234e6, 1300e6)],
        removed_rows=Counter({2015: 30}),
        removed_cells=2,
    )
    text = notify_slack.message(d)
    assert "28 new values, 1 revised value" in text
    assert "• *ICT services imports (US$)*: 1 revised" in text
    assert "• *ICT labour cost (€/h)*: 27 new" in text
    assert "• *a_new_column*: 1 new" in text  # no label: column name
    assert "• Philippines · ICT services imports (US$) · 2020: 1,234,000,000 → 1,300,000,000 (+5.3%)" in text
    assert "No longer shown: 2015 (30 rows), 2 other values" in text
    assert text.endswith("<https://target-market-finder.streamlit.app|View the dashboard>"
                         " · <https://github.com/o/r/actions/runs/42|View the run>")


def test_message_truncates_revisions_and_escapes():
    revs = [Revision(f"A & B {i}", COL, 2020, 100, 100 + i) for i in range(1, 16)]
    text = notify_slack.message(Diff(columns=[COL], revisions=revs))
    assert "A &amp; B" in text and "A & B" not in text
    assert text.count("• A &amp; B") == 10
    assert "…and 5 more" in text
    assert "No longer shown" not in text


def test_numbers():
    assert notify_slack.fmt(0.5) == "0.5"
    assert notify_slack.fmt(12.0) == "12"
    assert notify_slack.fmt(None) == "–"
    assert notify_slack.pct(0, 5) == ""
    assert notify_slack.pct(200, 150) == " (-25.0%)"


# --------------------------------------------------------------------------- database


@pytest.fixture
def slack(monkeypatch):
    """Capture posts instead of sending them; run notify_slack.main against the test database."""
    posts = []
    monkeypatch.setenv("DATABASE_URL", DB_URL or "")
    monkeypatch.setenv("SLACK_WEBHOOK_URL", "https://hooks.slack.test/x")
    monkeypatch.setattr(notify_slack, "post", lambda url, text: posts.append(text))
    return posts


def snap(conn, sql):
    cur = conn.execute(sql)
    r = cur.fetchall() if cur.description else None
    conn.commit()
    return r


@pytest.fixture
def baseline(conn, tmp_path, slack):
    """The WTO default rows loaded, built, and a first run that took the snapshot."""
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0
    return tmp_path


def test_first_run_takes_snapshot_and_posts_nothing(conn, baseline, slack):
    assert slack == []
    assert snap(conn, f"SELECT year, {COL} FROM {SNAPSHOT} WHERE country_code = 'PHL' ORDER BY 1") == [
        (2020, 1234e6), (2021, 2000e6)]

    # Nothing changed: still nothing.
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0
    assert slack == []


def test_revision_is_reported_once(conn, baseline, slack):
    revised = default_rows()
    revised[0]["Value"] = 1300.0
    load_wto(conn, baseline / "v2", revised)
    build(conn, DB_URL)

    assert notify_slack.main([]) == 0
    assert len(slack) == 1
    assert "0 new values, 1 revised value" in slack[0]
    assert "• Philippines · ICT services imports (US$) · 2020: 1,234,000,000 → 1,300,000,000 (+5.3%)" in slack[0]

    assert notify_slack.main([]) == 0
    assert len(slack) == 1


def test_new_year_is_reported(conn, baseline, slack):
    load_wto(conn, baseline / "v2", default_rows() + [rec(year=2022, value=2500.0)])
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0
    assert len(slack) == 1
    assert "• *ICT services imports (US$)*: 1 new" in slack[0]


def test_removals_alone_post_nothing_and_are_absorbed(conn, baseline, slack):
    snap(conn, f"INSERT INTO {SNAPSHOT} (country_code, country_name, year, {COL}) VALUES ('PHL', 'Philippines', 2010, 1)")
    assert notify_slack.main([]) == 0
    assert slack == []
    assert snap(conn, f"SELECT count(*) FROM {SNAPSHOT} WHERE year = 2010") == [(0,)]


def test_removals_are_listed_alongside_changes(conn, baseline, slack):
    snap(conn, f"INSERT INTO {SNAPSHOT} (country_code, country_name, year, {COL}) VALUES ('PHL', 'Philippines', 2010, 1)")
    snap(conn, f"DELETE FROM {SNAPSHOT} WHERE country_code = 'PHL' AND year = 2021")
    assert notify_slack.main([]) == 0
    assert "• *ICT services imports (US$)*: 1 new" in slack[0]
    assert "No longer shown: 2010 (1 row)" in slack[0]


def test_column_missing_from_snapshot_counts_as_new(conn, baseline, slack):
    snap(conn, f"ALTER TABLE {SNAPSHOT} DROP COLUMN {COL}")
    assert notify_slack.main([]) == 0
    assert "• *ICT services imports (US$)*: 2 new" in slack[0]


def test_failed_post_keeps_snapshot(conn, baseline, slack, monkeypatch):
    snap(conn, f"DELETE FROM {SNAPSHOT} WHERE country_code = 'PHL' AND year = 2021")

    def down(url, text):
        raise RuntimeError("Slack answered 500")

    monkeypatch.setattr(notify_slack, "post", down)
    with pytest.raises(RuntimeError):
        notify_slack.main([])
    assert snap(conn, f"SELECT count(*) FROM {SNAPSHOT} WHERE country_code = 'PHL'") == [(1,)]

    monkeypatch.setattr(notify_slack, "post", lambda url, text: slack.append(text))
    assert notify_slack.main([]) == 0
    assert len(slack) == 1
    assert snap(conn, f"SELECT count(*) FROM {SNAPSHOT} WHERE country_code = 'PHL'") == [(2,)]


def test_dry_run_changes_nothing(conn, tmp_path, slack, capsys):
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)
    assert notify_slack.main(["--dry-run"]) == 0
    assert snap(conn, f"SELECT to_regclass('{SNAPSHOT}')") == [(None,)]

    notify_slack.main([])
    snap(conn, f"DELETE FROM {SNAPSHOT} WHERE country_code = 'PHL' AND year = 2021")
    assert notify_slack.main(["--dry-run"]) == 0
    assert "1 new value" in capsys.readouterr().out
    assert slack == []
    assert snap(conn, f"SELECT count(*) FROM {SNAPSHOT} WHERE country_code = 'PHL'") == [(1,)]


def test_webhook_with_quotes_is_accepted_and_without_scheme_is_refused(conn, baseline, slack, monkeypatch):
    snap(conn, f"DELETE FROM {SNAPSHOT} WHERE country_code = 'PHL' AND year = 2021")

    monkeypatch.setenv("SLACK_WEBHOOK_URL", "hooks.slack.com/services/x")
    assert notify_slack.main([]) == 1
    assert slack == []

    monkeypatch.setenv("SLACK_WEBHOOK_URL", ' "https://hooks.slack.com/services/x"\n')
    assert notify_slack.main([]) == 0
    assert len(slack) == 1


def test_schema_drops_the_old_notified_at_column(conn):
    snap(conn, "ALTER TABLE raw.files ADD COLUMN notified_at timestamptz")
    notify_slack.init_db(conn)
    assert snap(conn, "SELECT count(*) FROM information_schema.columns "
                      "WHERE table_schema = 'raw' AND table_name = 'files' AND column_name = 'notified_at'") == [(0,)]
