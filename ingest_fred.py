"""Load FRED series from datasources/fred/ into PostgreSQL, as they are.

Each datasources/fred/<series_id>.json is one fetch_fred.py download: the FRED "series"
response (title, units, frequency, last update) and the "series/observations" response.
This script only fills raw tables: raw.files (one row per file, source 'fred'),
raw.fred_series (the series metadata) and raw.fred_observations (every value, one row per
date). dbt maps series to countries and indicators with dbt/seeds/fred_series.csv.

Every run first downloads the latest series (fetch_fred.py), unless --no-fetch. If a
download fails, the file already on disk for that series is used.

Usage:
    python ingest_fred.py                 # fetch, create the raw tables if missing, load
    python ingest_fred.py --no-fetch      # load the files already in datasources/fred/
    python ingest_fred.py --dry-run       # parse only, no database
    python ingest_fred.py --force         # reload files already ingested

Connection: DATABASE_URL, as for ingest.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

import ingest

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources" / "fred"
SOURCE = "fred"
RAW_TABLES = ("raw.fred_observations", "raw.fred_series")
MISSING = "."  # how FRED writes a missing value

log = logging.getLogger("ingest_fred")


@dataclass
class SourceFile:
    path: Path
    sha256: str
    source_updated: date | None  # the series' last_updated date


@dataclass
class Parsed:
    source: SourceFile
    series: dict  # series_id, title, units, frequency, seasonal_adjustment, last_updated, notes
    observations: pd.DataFrame  # series_id, obs_date, value (missing values dropped)


def discover(root: Path) -> list[SourceFile]:
    found = []
    for path in sorted(root.glob("*.json")):
        if path.name.startswith("."):  # fetch_fred.py's in-progress files
            continue
        payload = json.loads(path.read_bytes())
        found.append(SourceFile(path, hashlib.sha256(path.read_bytes()).hexdigest(), _last_updated(payload)))
    return found


def _last_updated(payload: dict) -> date | None:
    try:
        # e.g. "2026-11-04 07:50:03-06"
        return date.fromisoformat(payload["series"]["seriess"][0]["last_updated"][:10])
    except (KeyError, IndexError, TypeError, ValueError):
        return None


def parse(src: SourceFile) -> Parsed:
    payload = json.loads(src.path.read_bytes())
    seriess = payload["series"]["seriess"]
    if len(seriess) != 1:
        raise ValueError(f"{src.path.name}: expected one series, found {len(seriess)}")
    s = seriess[0]
    series_id = s["id"]
    if src.path.stem != series_id:
        raise ValueError(f"{src.path.name}: file holds series {series_id!r}")
    series = {
        "series_id": series_id,
        "title": s.get("title"),
        "units": s.get("units"),
        "frequency": s.get("frequency"),
        "seasonal_adjustment": s.get("seasonal_adjustment"),
        "last_updated": s.get("last_updated"),
        "notes": s.get("notes"),
    }

    rows = [o for o in payload["observations"]["observations"] if o["value"] != MISSING]
    obs = pd.DataFrame(
        {
            "series_id": series_id,
            "obs_date": [date.fromisoformat(o["date"]) for o in rows],
            "value": pd.to_numeric(pd.Series([o["value"] for o in rows], dtype=object), errors="raise").astype(float),
        }
    )
    if obs["obs_date"].duplicated().any():
        raise ValueError(f"{src.path.name}: duplicate dates")
    return Parsed(src, series, obs)


def load(conn, p: Parsed, force: bool = False) -> str:
    """Load one file's raw rows in a single transaction. Returns 'loaded' or 'skipped'."""
    src = p.source
    rel = str(src.path.relative_to(ROOT)) if src.path.is_relative_to(ROOT) else str(src.path)

    row = conn.execute("SELECT file_id, status FROM raw.files WHERE sha256 = %s", (src.sha256,)).fetchone()
    if row and row[1] == "loaded" and not force:
        log.info("%s: already loaded as file_id=%s, skipping", rel, row[0])
        return "skipped"
    try:
        with conn.transaction():
            file_id = ingest._register_file(conn, src, rel, row, SOURCE, RAW_TABLES)
            s = p.series
            conn.execute(
                """INSERT INTO raw.fred_series (file_id, series_id, title, units, frequency,
                                                seasonal_adjustment, last_updated, notes)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                (file_id, s["series_id"], s["title"], s["units"], s["frequency"],
                 s["seasonal_adjustment"], s["last_updated"], s["notes"]),
            )
            with conn.cursor().copy(
                "COPY raw.fred_observations (file_id, series_id, obs_date, value) FROM STDIN"
            ) as cp:
                for r in p.observations.itertuples(index=False):
                    cp.write_row((file_id, r.series_id, r.obs_date, r.value))

            loaded = conn.execute(
                "SELECT count(*) FROM raw.fred_observations WHERE file_id = %s", (file_id,)
            ).fetchone()[0]
            if loaded != len(p.observations):
                raise RuntimeError(f"reconciliation failed: parsed {len(p.observations)}, loaded {loaded}")
            conn.execute(
                """UPDATE raw.files SET status = 'loaded', rows_parsed = %s, rows_loaded = %s,
                          error = NULL, ingested_at = now() WHERE file_id = %s""",
                (len(p.observations), loaded, file_id),
            )
    except Exception as exc:
        ingest._mark_failed(conn, src, rel, exc, SOURCE)
        raise

    log.info("%s: file_id=%s loaded %d observations", rel, file_id, loaded)
    return "loaded"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--dry-run", action="store_true", help="parse only, no database")
    ap.add_argument("--force", action="store_true", help="reload files already ingested")
    ap.add_argument("--no-fetch", action="store_true",
                    help="skip downloading from FRED; use the files already in --sources")
    args = ap.parse_args(argv)

    import fetch_fred

    fetch_fred.load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not args.no_fetch and fetch_fred.fetch_all(args.sources):
        log.warning("some downloads failed; ingesting the files already on disk for those")

    sources = discover(args.sources) if args.sources.is_dir() else []
    if not sources:
        log.error("no *.json files under %s", args.sources)
        return 1

    parsed, failures = [], 0
    for src in sources:
        try:
            parsed.append(parse(src))
        except Exception:
            failures += 1
            log.exception("could not parse %s", src.path.name)

    if args.dry_run:
        for p in parsed:
            log.info("%s: %d observations, %s, updated=%s", p.series["series_id"], len(p.observations),
                     p.series["frequency"], p.source.source_updated)
        return 1 if failures else 0

    with ingest.connect() as conn:
        ingest.ensure_schema(conn)
        for p in parsed:
            try:
                load(conn, p, args.force)
            except Exception:
                failures += 1
                log.exception("failed to load %s", p.source.path.name)
    log.info("done: %d loaded or skipped, %d failed", len(sources) - failures, failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
