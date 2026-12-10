"""Post to Slack what the last refresh changed, if anything.

Runs after `dbt build` (.github/workflows/refresh.yml). A download changes something when it is in
raw.files as loaded but not yet reported (notified_at is NULL). Unchanged downloads are skipped by the
ingest scripts and never get a row, so a run that found nothing new posts nothing.

For the unreported downloads it counts, within what core covers (selected countries and years):
  - new values: a country / indicator / year published for the first time
  - revisions:  a value an earlier download had published, now different (core.observation_history)
A new download with neither (e.g. it only changed values outside the selection) is marked reported
without a message.

Downloads are marked reported only after Slack accepted the message, so a failed post is retried by
the next run. A failed dbt build skips this step; the next successful run reports them.

Usage:
    python notify_slack.py             # post if something changed (needs SLACK_WEBHOOK_URL)
    python notify_slack.py --dry-run   # print the message, post nothing, mark nothing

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
from dataclasses import dataclass, field

from ingest_wto import ROOT, connect, init_db

log = logging.getLogger("notify_slack")

MAX_LINES = 10  # per section; the rest is summarised as "and N more"
DASHBOARD_URL = "https://target-market-finder.streamlit.app"


@dataclass
class Revision:
    country: str
    indicator: str
    unit: str
    year: int
    old: float
    new: float


@dataclass
class Changes:
    files: list[tuple[int, str, str]] = field(default_factory=list)  # file_id, source, path
    new_values: list[tuple[str, int, int]] = field(default_factory=list)  # indicator, year, countries
    revisions: list[Revision] = field(default_factory=list)

    @property
    def new_count(self) -> int:
        return sum(n for _, _, n in self.new_values)

    def __bool__(self) -> bool:
        return bool(self.new_values or self.revisions)


def find_changes(conn) -> Changes:
    files = conn.execute(
        """SELECT file_id, source, path FROM raw.files
           WHERE status = 'loaded' AND notified_at IS NULL ORDER BY file_id"""
    ).fetchall()
    ids = [f[0] for f in files]
    if not ids:
        return Changes()

    new_values = conn.execute(
        """SELECT coalesce(i.indicator_name, v.indicator_code), v.year, count(*)
           FROM staging.stg_observation_version v
           JOIN core.observation o USING (country_code, indicator_code, year)
           LEFT JOIN core.indicator i USING (indicator_code)
           WHERE v.file_id = ANY(%s) AND v.version = 1
           GROUP BY 1, 2 ORDER BY 3 DESC, 1, 2""",
        (ids,),
    ).fetchall()

    revisions = [Revision(*r) for r in conn.execute(
        """SELECT coalesce(c.country_name, h.country_code), coalesce(i.indicator_name, h.indicator_code),
                  coalesce(i.unit, ''), h.year, h.old_value, h.new_value
           FROM core.observation_history h
           LEFT JOIN core.country c USING (country_code)
           LEFT JOIN core.indicator i USING (indicator_code)
           WHERE h.new_file_id = ANY(%s)
           -- biggest relative change first; a revision from or to 0 counts as biggest
           ORDER BY abs(h.new_value - h.old_value) / nullif(abs(h.old_value), 0) DESC NULLS FIRST,
                    2, 1, 4""",
        (ids,),
    ).fetchall()]

    return Changes(files, new_values, revisions)


def mark_notified(conn, changes: Changes) -> None:
    conn.execute(
        "UPDATE raw.files SET notified_at = now() WHERE file_id = ANY(%s)",
        ([f[0] for f in changes.files],),
    )
    conn.commit()


def esc(s: str) -> str:
    """Escape the three characters Slack treats as markup in message text."""
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def fmt(x: float | None) -> str:
    if x is None:
        return "–"
    return f"{x:,.0f}" if abs(x) >= 100 else f"{x:,.2f}".rstrip("0").rstrip(".")


def pct(old: float | None, new: float | None) -> str:
    if old in (None, 0) or new is None:
        return ""
    return f" ({(new - old) / abs(old):+.1%})"


def more(n: int) -> list[str]:
    return [f"…and {n} more"] if n > 0 else []


def message(changes: Changes) -> str:
    lines = ["*Target Market Finder: the weekly refresh brought new data*"]
    lines.append(
        f"{changes.new_count:,} new value(s), {len(changes.revisions):,} revised, "
        f"from {len(changes.files)} new download(s): "
        + ", ".join(f"{src} `{esc(os.path.basename(path))}`" for _, src, path in changes.files)
    )

    if changes.new_values:
        lines += ["", "*New values*"]
        lines += [f"• {esc(ind)}, {year}: {n} countr{'y' if n == 1 else 'ies'}"
                  for ind, year, n in changes.new_values[:MAX_LINES]]
        lines += more(len(changes.new_values) - MAX_LINES)

    if changes.revisions:
        lines += ["", "*Revised values* (biggest change first)"]
        lines += [
            f"• {esc(r.country)} · {esc(r.indicator)} · {r.year}: {fmt(r.old)} → {fmt(r.new)}"
            f"{' ' + esc(r.unit) if r.unit and r.unit != 'unknown' else ''}{pct(r.old, r.new)}"
            for r in changes.revisions[:MAX_LINES]
        ]
        lines += more(len(changes.revisions) - MAX_LINES)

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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true", help="print the message; post and mark nothing")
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
        init_db(conn)  # idempotent; adds raw.files.notified_at to databases that predate it
        changes = find_changes(conn)
        conn.rollback()

        if not changes.files:
            log.info("no new downloads since the last notification: nothing to post")
            return 0
        if not changes:
            log.info("%d new download(s), but nothing changed in core: nothing to post", len(changes.files))
            if not dry_run:
                mark_notified(conn, changes)
            return 0

        text = message(changes)
        if dry_run:
            print(text)
            return 0
        post(webhook, text)
        mark_notified(conn, changes)
        log.info("posted to Slack: %d new value(s), %d revision(s)", changes.new_count, len(changes.revisions))
    return 0


if __name__ == "__main__":
    sys.exit(main())
