"""Post to Slack what the last refresh changed in the dashboard's wide mart, if anything.

Runs after `dbt build` (.github/workflows/refresh.yml). It compares marts.mart_country_year_wide, cell
by cell, with notify.mart_country_year_wide_snapshot, the copy taken the last time it ran. Rows match on
country_code and year; every column except country_code, country_name and year is an indicator.

  - new:     a cell with a value that was empty, or whose row or column wasn't in the snapshot
  - revised: a cell whose value differs from the snapshot's (exact comparison)
  - removed: a cell or row the snapshot had and the mart doesn't, e.g. the oldest year leaving the
             10-year window. Reported as one line of counts; removals alone send no message.
A column that is gone from the mart is ignored.

The snapshot is replaced after Slack accepted the message, or when there was nothing to post. A failed
post keeps it, so the next run reports the same changes. The first run (no snapshot yet) only takes the
snapshot. dbt drops and recreates the marts schema, so the snapshot lives in its own notify schema.
The workflow skips this step on backfill runs (start_year set), leaving the snapshot as it was.

Usage:
    python notify_slack.py             # post if something changed (needs SLACK_WEBHOOK_URL)
    python notify_slack.py --dry-run   # print the message; post nothing, keep the snapshot as it is

Environment: DATABASE_URL (as for the ingest scripts) and SLACK_WEBHOOK_URL, a Slack incoming
webhook. Without SLACK_WEBHOOK_URL the message is printed instead, as with --dry-run.
The message links to the dashboard (DASHBOARD_URL) and, when GITHUB_SERVER_URL, GITHUB_REPOSITORY and
GITHUB_RUN_ID are set (GitHub Actions sets them), to the run.
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from collections import Counter
from dataclasses import dataclass, field

from ingest_wto import ROOT, connect, init_db

log = logging.getLogger("notify_slack")

MART = "marts.mart_country_year_wide"
SNAPSHOT = "notify.mart_country_year_wide_snapshot"
KEY = ("country_code", "year")
NOT_INDICATORS = {"country_code", "country_name", "year"}
MAX_LINES = 10  # revisions listed; the rest is summarised as "and N more"
DASHBOARD_URL = "https://target-market-finder.streamlit.app"

# Labels for the mart's columns. A column missing here is shown by its name.
LABELS = {
    "ict_services_imports_usd": "ICT services imports (US$)",
    "ict_imports_from_phl_usd": "ICT imports from the Philippines (US$)",
    "ict_imports_from_ind_usd": "ICT imports from India (US$)",
    "ict_imports_from_vnm_usd": "ICT imports from Viet Nam (US$)",
    "individuals_selling_online_pct": "Individuals selling online (%)",
    "ict_sector_gva_pct": "ICT sector share of value added (%)",
    "enterprises_using_ai_pct": "Enterprises using AI (%)",
    "ict_labour_cost_eur_per_hour": "ICT labour cost (€/h)",
    "english_speakers_pct": "English speakers (%)",
}


@dataclass
class Revision:
    country: str
    column: str
    year: int
    old: float
    new: float


@dataclass
class Diff:
    columns: list[str] = field(default_factory=list)  # the mart's indicator columns, in order
    new: Counter = field(default_factory=Counter)  # column -> new cells
    revisions: list[Revision] = field(default_factory=list)  # biggest relative change first
    removed_rows: Counter = field(default_factory=Counter)  # year -> rows gone
    removed_cells: int = 0  # cells emptied in rows still there

    def __bool__(self) -> bool:  # worth a message
        return bool(self.new or self.revisions)


# --------------------------------------------------------------------------- database


def columns(conn, table: str) -> list[str]:
    schema, name = table.split(".")
    return [r[0] for r in conn.execute(
        """SELECT column_name FROM information_schema.columns
           WHERE table_schema = %s AND table_name = %s ORDER BY ordinal_position""",
        (schema, name),
    ).fetchall()]


def rows(conn, table: str, cols: list[str]) -> dict[tuple, dict]:
    """Rows keyed by (country_code, year), each a dict of the given columns."""
    sel = ", ".join(f'"{c}"' for c in cols)
    out = {}
    for r in conn.execute(f"SELECT {sel} FROM {table}").fetchall():
        d = dict(zip(cols, r))
        out[tuple(d[k] for k in KEY)] = d
    return out


def snapshot_exists(conn) -> bool:
    return conn.execute("SELECT to_regclass(%s)", (SNAPSHOT,)).fetchone()[0] is not None


def save_snapshot(conn) -> None:
    with conn.transaction():
        conn.execute("CREATE SCHEMA IF NOT EXISTS notify")
        conn.execute(f"DROP TABLE IF EXISTS {SNAPSHOT}")
        conn.execute(f"CREATE TABLE {SNAPSHOT} AS SELECT * FROM {MART}")


def find_diff(conn) -> Diff:
    mart_cols = columns(conn, MART)
    snap_cols = set(columns(conn, SNAPSHOT))
    indicators = [c for c in mart_cols if c not in NOT_INDICATORS]

    now = rows(conn, MART, mart_cols)
    before = rows(conn, SNAPSHOT, [c for c in mart_cols if c in snap_cols])

    diff = Diff(columns=indicators)
    for key, row in now.items():
        old_row = before.get(key, {})
        for c in indicators:
            new, old = row[c], old_row.get(c)  # a column or row the snapshot lacks counts as empty
            if new is not None and old is None:
                diff.new[c] += 1
            elif new is not None and new != old:
                diff.revisions.append(Revision(row["country_name"], c, key[1], old, new))
            elif new is None and old is not None:
                diff.removed_cells += 1
    for key, old_row in before.items():
        if key not in now and any(old_row.get(c) is not None for c in indicators):
            diff.removed_rows[key[1]] += 1

    # Biggest relative change first; a revision from 0 counts as biggest.
    diff.revisions.sort(key=lambda r: (
        -(abs(r.new - r.old) / abs(r.old)) if r.old else float("-inf"),
        diff.columns.index(r.column), r.country, r.year,
    ))
    return diff


# --------------------------------------------------------------------------- message


def esc(s: str) -> str:
    """Escape the three characters Slack treats as markup in message text."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def label(column: str) -> str:
    return esc(LABELS.get(column, column))


def fmt(x: float | None) -> str:
    if x is None:
        return "–"
    return f"{x:,.0f}" if abs(x) >= 100 else f"{x:,.2f}".rstrip("0").rstrip(".")


def pct(old: float | None, new: float | None) -> str:
    if old in (None, 0) or new is None:
        return ""
    return f" ({(new - old) / abs(old):+.1%})"


def plural(n: int, word: str) -> str:
    return f"{n:,} {word}{'' if n == 1 else 's'}"


def message(diff: Diff) -> str:
    revised = Counter(r.column for r in diff.revisions)
    lines = [
        "*Target Market Finder: the weekly refresh changed the data*",
        f"{plural(sum(diff.new.values()), 'new value')}, {plural(len(diff.revisions), 'revised value')}",
        "",
    ]
    for c in diff.columns:
        parts = ([f"{diff.new[c]:,} new"] if diff.new[c] else []) + ([f"{revised[c]:,} revised"] if revised[c] else [])
        if parts:
            lines.append(f"• *{label(c)}*: {', '.join(parts)}")

    if diff.revisions:
        lines += ["", "*Biggest revisions*"]
        lines += [
            f"• {esc(r.country)} · {label(r.column)} · {r.year}: {fmt(r.old)} → {fmt(r.new)}{pct(r.old, r.new)}"
            for r in diff.revisions[:MAX_LINES]
        ]
        if len(diff.revisions) > MAX_LINES:
            lines.append(f"…and {len(diff.revisions) - MAX_LINES:,} more")

    removed = [f"{year} ({plural(n, 'row')})" for year, n in sorted(diff.removed_rows.items())]
    if diff.removed_cells:
        removed.append(plural(diff.removed_cells, "other value"))
    if removed:
        lines += ["", f"No longer shown: {', '.join(removed)}"]

    links = [f"<{DASHBOARD_URL}|View the dashboard>"]
    server, repo, run = (os.environ.get(v) for v in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    if server and repo and run:
        links.append(f"<{server}/{repo}/actions/runs/{run}|View the run>")
    lines += ["", " · ".join(links)]
    return "\n".join(lines)


def post(webhook: str, text: str) -> None:
    import requests

    r = requests.post(webhook, json={"text": text}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"Slack answered {r.status_code}: {r.text[:200]}")


# --------------------------------------------------------------------------- main


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the message; post nothing, keep the snapshot")
    args = ap.parse_args(argv)

    try:  # DATABASE_URL and SLACK_WEBHOOK_URL from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    webhook = os.environ.get("SLACK_WEBHOOK_URL", "").strip().strip("\"'").strip()  # pasted quotes
    if webhook and not webhook.startswith("https://"):
        # Don't log the value: it is a secret.
        log.error("SLACK_WEBHOOK_URL must be the whole webhook URL, starting with https://hooks.slack.com/ "
                  "(see SETUP.md, part 3)")
        return 1
    dry_run = args.dry_run or not webhook
    if not webhook and not args.dry_run:
        log.warning("SLACK_WEBHOOK_URL is not set: printing the message instead of posting it")

    with connect() as conn:
        init_db(conn)  # idempotent; drops raw.files.notified_at, which earlier versions of this script used

        if not snapshot_exists(conn):
            conn.rollback()
            if dry_run:
                log.info("no snapshot of %s yet: the first real run will take one and post nothing", MART)
            else:
                save_snapshot(conn)
                log.info("first run: took a snapshot of %s, nothing to compare with", MART)
            return 0

        diff = find_diff(conn)
        conn.rollback()

        if not diff:
            log.info("no new or revised values in %s: nothing to post", MART)
            if not dry_run:
                save_snapshot(conn)  # takes in removals, so they aren't counted again
            return 0

        text = message(diff)
        if dry_run:
            print(text)
            return 0
        post(webhook, text)
        save_snapshot(conn)
        log.info("posted to Slack: %d new value(s), %d revision(s)", sum(diff.new.values()), len(diff.revisions))
    return 0


if __name__ == "__main__":
    sys.exit(main())
