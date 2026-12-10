"""Tests for notify_slack.py: what counts as a change, the message, and when downloads are marked reported.

Formatting tests need nothing. Database tests use the `conn` fixture from conftest.py and run
only when TEST_DATABASE_URL points at a disposable database.
"""

import pytest

import notify_slack
from conftest import DB_URL
from dbt_runner import build
from test_ingest_wto import default_rows, load_wto, rec

IND_NAME = "Services imports: balanced values - Telecommunications, computer, and information services"


# --------------------------------------------------------------------------- formatting


def test_message_lists_new_and_revised_values(monkeypatch):
    monkeypatch.setenv("GITHUB_SERVER_URL", "https://github.com")
    monkeypatch.setenv("GITHUB_REPOSITORY", "o/r")
    monkeypatch.setenv("GITHUB_RUN_ID", "42")
    c = notify_slack.Changes(
        files=[(2, "wto", "datasources/wto/BAT_BV_M.json")],
        new_values=[("A & B", 2024, 3), ("C", 2024, 1)],
        revisions=[notify_slack.Revision("Philippines", "X", "current US$", 2020, 1234e6, 1300e6)],
    )
    text = notify_slack.message(c)
    assert "4 new value(s), 1 revised" in text
    assert "• A &amp; B, 2024: 3 countries" in text
    assert "• C, 2024: 1 country" in text
    assert "• Philippines · X · 2020: 1,234,000,000 → 1,300,000,000 current US$ (+5.3%)" in text
    assert text.endswith("<https://target-market-finder.streamlit.app|View the dashboard>"
                         " · <https://github.com/o/r/actions/runs/42|View the run>")


def test_message_truncates_long_lists():
    c = notify_slack.Changes(files=[(1, "wto", "f")], new_values=[(f"I{i}", 2024, 1) for i in range(15)])
    text = notify_slack.message(c)
    assert "• I9, 2024" in text and "• I10, 2024" not in text
    assert "…and 5 more" in text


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


def unreported(conn):
    r = conn.execute("SELECT count(*) FROM raw.files WHERE notified_at IS NULL").fetchone()[0]
    conn.rollback()
    return r


def test_first_download_is_all_new_then_quiet(conn, tmp_path, slack):
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)

    assert notify_slack.main([]) == 0
    assert len(slack) == 1
    assert f"• {IND_NAME}, 2020: 1 country" in slack[0]
    assert unreported(conn) == 0

    # Same data again: the ingest skips it, so there is nothing to report.
    assert load_wto(conn, tmp_path / "v1") == "skipped"
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0
    assert len(slack) == 1


def test_revision_is_reported(conn, tmp_path, slack):
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)
    notify_slack.main([])

    revised = default_rows()
    revised[0]["Value"] = 1300.0
    load_wto(conn, tmp_path / "v2", revised)
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0

    assert len(slack) == 2
    assert "0 new value(s), 1 revised" in slack[1]
    assert "• Philippines · " in slack[1] and "· 2020: 1,234,000,000 → 1,300,000,000" in slack[1]


def test_change_outside_core_is_marked_without_a_message(conn, tmp_path, slack):
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)
    notify_slack.main([])

    # Only the non-World partner row changes: a new download, but core is the same.
    rows = default_rows()
    rows[2] = rec(year=2021, value=6.0, partner="156")
    assert load_wto(conn, tmp_path / "v2", rows) == "loaded"
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0
    assert len(slack) == 1
    assert unreported(conn) == 0


def test_failed_post_is_retried_next_run(conn, tmp_path, slack, monkeypatch):
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)

    def down(url, text):
        raise RuntimeError("Slack answered 500")

    monkeypatch.setattr(notify_slack, "post", down)
    with pytest.raises(RuntimeError):
        notify_slack.main([])
    assert unreported(conn) == 1

    monkeypatch.setattr(notify_slack, "post", lambda url, text: slack.append(text))
    assert notify_slack.main([]) == 0
    assert len(slack) == 1 and unreported(conn) == 0


def test_without_webhook_prints_and_marks_nothing(conn, tmp_path, slack, monkeypatch, capsys):
    monkeypatch.delenv("SLACK_WEBHOOK_URL")
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)
    assert notify_slack.main([]) == 0
    assert "*New values*" in capsys.readouterr().out
    assert slack == [] and unreported(conn) == 1


def test_existing_downloads_count_as_reported_when_the_column_is_added(conn, tmp_path):
    load_wto(conn, tmp_path / "v1")
    conn.execute("ALTER TABLE raw.files DROP COLUMN notified_at")
    conn.commit()
    notify_slack.init_db(conn)
    assert unreported(conn) == 0


def test_webhook_with_quotes_is_accepted_and_without_scheme_is_refused(conn, tmp_path, slack, monkeypatch):
    load_wto(conn, tmp_path / "v1")
    build(conn, DB_URL)

    monkeypatch.setenv("SLACK_WEBHOOK_URL", "hooks.slack.com/services/x")
    assert notify_slack.main([]) == 1
    assert slack == [] and unreported(conn) == 1

    monkeypatch.setenv("SLACK_WEBHOOK_URL", ' "https://hooks.slack.com/services/x"\n')
    assert notify_slack.main([]) == 0
    assert len(slack) == 1 and unreported(conn) == 0
