"""Load the Eurostat download (datasources/eurostat/tin00098.csv, from fetch_eurostat.py) into PostgreSQL, as is.

Fills raw.files (one row per distinct download, source 'eurostat') and raw.eurostat_observations
(every row of the SDMX-CSV, every column: dimension codes and their English labels, the value,
its flags). Mapping Eurostat geo codes to ISO3, units and the selection into core are done by
the dbt project in dbt/.

A download counts as new only if its data changed: the sha256 in raw.files is taken over the
parsed rows in a fixed order, so a response that differs only in row order or number formatting
is skipped instead of becoming a new version of every value.

Every run first downloads the latest data (fetch_eurostat.py), unless --no-fetch. If the
download fails, the file already on disk is used.

Usage:
    python ingest_eurostat.py                 # fetch, create the raw tables if missing, load
    python ingest_eurostat.py --no-fetch      # load the file already in datasources/eurostat/
    python ingest_eurostat.py --dry-run       # parse only, no database
    python ingest_eurostat.py --force         # reload a download already ingested

Connection comes from DATABASE_URL, as for ingest_wto.py.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import fetch_eurostat
from ingest_wto import connect, ensure_schema

ROOT = Path(__file__).resolve().parent
SOURCE = "eurostat"

# SDMX-CSV 2.0 header (lang=en, labels=name) -> raw.eurostat_observations column, in table order.
COLUMNS = {
    "STRUCTURE": "structure",
    "STRUCTURE_ID": "structure_id",
    "STRUCTURE_NAME": "structure_name",
    "freq": "freq",
    "Time frequency": "freq_label",
    "indic_is": "indic_is",
    "Information society indicator": "indic_is_label",
    "unit": "unit",
    "Unit of measure": "unit_label",
    "ind_type": "ind_type",
    "Individual type": "ind_type_label",
    "geo": "geo",
    "Geopolitical entity (reporting)": "geo_label",
    "TIME_PERIOD": "time_period",
    "Time": "time_period_label",
    "OBS_VALUE": "obs_value",
    "Observation value": "obs_value_label",
    "OBS_FLAG": "obs_flag",
    "Observation status (Flag) V2 structure": "obs_flag_label",
    "CONF_STATUS": "conf_status",
    "Confidentiality status (flag)": "conf_status_label",
}
KEY = ("STRUCTURE_ID", "freq", "indic_is", "unit", "ind_type", "geo", "TIME_PERIOD")

log = logging.getLogger("ingest_eurostat")


@dataclass
class Parsed:
    path: Path
    sha256: str
    rows: list[tuple]  # one tuple per CSV row, values in COLUMNS order; '' becomes None


def parse(path: Path) -> Parsed:
    """Read and check the CSV; raise ValueError if it is not what fetch_eurostat.py saves."""
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            records = list(reader)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f"{path}: not CSV") from exc
    if header is None or sorted(header) != sorted(COLUMNS):
        raise ValueError(f"{path}: header is {header}, expected {list(COLUMNS)}")

    rows, seen = [], set()
    for i, values in enumerate(records, start=2):  # line numbers, header is line 1
        if not values:
            continue
        if len(values) != len(header):
            raise ValueError(f"{path}: line {i} has {len(values)} fields, expected {len(header)}")
        rec = {h: (v if v != "" else None) for h, v in zip(header, values)}
        for k in KEY:
            if rec[k] is None:
                raise ValueError(f"{path}: line {i} has no {k}")
        if rec["OBS_VALUE"] is not None:
            try:
                rec["OBS_VALUE"] = float(rec["OBS_VALUE"])
            except ValueError:
                raise ValueError(f"{path}: line {i} has non-numeric OBS_VALUE {rec['OBS_VALUE']!r}") from None
        key = tuple(rec[k] for k in KEY)
        if key in seen:
            raise ValueError(f"{path}: duplicate row for {dict(zip(KEY, key))}")
        seen.add(key)
        rows.append(tuple(rec[c] for c in COLUMNS))

    if not rows:
        raise ValueError(f"{path}: no data rows")
    rows.sort(key=lambda r: json.dumps(r))
    canonical = json.dumps(rows, separators=(",", ":"), ensure_ascii=False)
    return Parsed(path, hashlib.sha256(canonical.encode()).hexdigest(), rows)


# --------------------------------------------------------------------------- database


def load(conn, p: Parsed, force: bool = False) -> str:
    """Load one download in a single transaction. Returns 'loaded' or 'skipped'."""
    rel = str(p.path.relative_to(ROOT)) if p.path.is_relative_to(ROOT) else str(p.path)

    row = conn.execute("SELECT file_id, status FROM raw.files WHERE sha256 = %s", (p.sha256,)).fetchone()
    if row and row[1] == "loaded" and not force:
        log.info("%s: unchanged since file_id=%s, skipping", rel, row[0])
        return "skipped"
    try:
        with conn.transaction():
            if row:
                file_id = row[0]
                conn.execute("DELETE FROM raw.eurostat_observations WHERE file_id = %s", (file_id,))
                conn.execute("UPDATE raw.files SET status = 'pending', path = %s WHERE file_id = %s", (rel, file_id))
            else:
                file_id = conn.execute(
                    "INSERT INTO raw.files (source, path, sha256) VALUES (%s, %s, %s) RETURNING file_id",
                    (SOURCE, rel, p.sha256),
                ).fetchone()[0]

            cols = ", ".join(COLUMNS.values())
            with conn.cursor().copy(f"COPY raw.eurostat_observations (file_id, {cols}) FROM STDIN") as cp:
                for r in p.rows:
                    cp.write_row((file_id, *r))

            loaded = conn.execute(
                "SELECT count(*) FROM raw.eurostat_observations WHERE file_id = %s", (file_id,)
            ).fetchone()[0]
            if loaded != len(p.rows):
                raise RuntimeError(f"reconciliation failed: parsed {len(p.rows)}, loaded {loaded}")
            conn.execute(
                """UPDATE raw.files SET status = 'loaded', rows_parsed = %s, rows_loaded = %s,
                          error = NULL, ingested_at = now() WHERE file_id = %s""",
                (len(p.rows), loaded, file_id),
            )
    except Exception as exc:
        _mark_failed(conn, p, rel, exc)
        raise

    log.info("%s: file_id=%s loaded %d rows", rel, file_id, loaded)
    return "loaded"


def _mark_failed(conn, p: Parsed, rel: str, exc: Exception) -> None:
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO raw.files (source, path, sha256, status, error)
                   VALUES (%s, %s, %s, 'failed', %s)
                   ON CONFLICT (sha256) DO UPDATE SET status = 'failed', error = EXCLUDED.error""",
                (SOURCE, rel, p.sha256, f"{type(exc).__name__}: {exc}"),
            )
    except Exception:  # don't hide the original error
        log.exception("could not record failure for %s", rel)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=fetch_eurostat.DEFAULT_SOURCES)
    ap.add_argument("--dry-run", action="store_true", help="parse only, no database")
    ap.add_argument("--force", action="store_true", help="reload a download already ingested")
    ap.add_argument("--no-fetch", action="store_true",
                    help="skip downloading fresh Eurostat data; use the file already in --sources")
    args = ap.parse_args(argv)

    try:  # pick up DATABASE_URL from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not args.no_fetch:
        try:
            fetch_eurostat.fetch(args.sources)
        except fetch_eurostat.FetchError as exc:
            log.warning("Eurostat download failed, ingesting the file already on disk: %s", exc)

    path = args.sources / fetch_eurostat.FOLDER / fetch_eurostat.FILENAME
    if not path.exists():
        log.error("%s does not exist; run fetch_eurostat.py first", path)
        return 1

    p = parse(path)
    log.info("%s: %d rows, sha256 %s", path, len(p.rows), p.sha256[:12])
    if args.dry_run:
        return 0

    with connect() as conn:
        ensure_schema(conn)
        try:
            load(conn, p, args.force)
        except Exception:
            log.exception("failed to load %s", path)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
