"""Load the WTO download (datasources/wto/BAT_BV_M.json, from fetch_wto.py) into PostgreSQL, as is.

Fills raw.files (one row per distinct download, source 'wto') and raw.wto_observations
(every row of the JSON's Dataset, every field). Mapping WTO's numeric economy codes to ISO3,
units and the selection into core are done by the dbt project in dbt/.

A download counts as new only if its data changed: the sha256 in raw.files is taken over the
parsed rows in a fixed order, so a response that differs only in key order or whitespace is
skipped instead of becoming a new version of every value.

Every run first downloads the latest data (fetch_wto.py, needs WTO_API_KEY), unless --no-fetch.
If the download fails, the file already on disk is used.

Usage:
    python ingest_wto.py                 # fetch, create the raw tables if missing, load
    python ingest_wto.py --no-fetch      # load the file already in datasources/wto/
    python ingest_wto.py --dry-run       # parse only, no database
    python ingest_wto.py --force         # reload a download already ingested

Connection comes from DATABASE_URL, set in the environment or in .env (default
postgresql://postgres@localhost:5432/geip); the password can come from PGPASSWORD or ~/.pgpass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import fetch_wto

ROOT = Path(__file__).resolve().parent
SCHEMA_FILE = ROOT / "schema.sql"
SOURCE = "wto"

# JSON field -> raw.wto_observations column, in table order.
COLUMNS = {
    "IndicatorCategoryCode": "indicator_category_code",
    "IndicatorCategory": "indicator_category",
    "IndicatorCode": "indicator_code",
    "Indicator": "indicator",
    "ReportingEconomyCode": "reporting_economy_code",
    "ReportingEconomy": "reporting_economy",
    "PartnerEconomyCode": "partner_economy_code",
    "PartnerEconomy": "partner_economy",
    "ProductOrSectorClassificationCode": "product_classification_code",
    "ProductOrSectorClassification": "product_classification",
    "ProductOrSectorCode": "product_code",
    "ProductOrSector": "product",
    "PeriodCode": "period_code",
    "Period": "period",
    "FrequencyCode": "frequency_code",
    "Frequency": "frequency",
    "UnitCode": "unit_code",
    "Unit": "unit",
    "Year": "year",
    "ValueFlagCode": "value_flag_code",
    "ValueFlag": "value_flag",
    "TextValue": "text_value",
    "Value": "value",
}
KEY = ("IndicatorCode", "ReportingEconomyCode", "PartnerEconomyCode", "ProductOrSectorCode", "PeriodCode", "Year")

log = logging.getLogger("ingest_wto")


@dataclass
class Parsed:
    path: Path
    sha256: str
    rows: list[tuple]  # one tuple per JSON row, values in COLUMNS order


def parse(path: Path) -> Parsed:
    """Read and check the JSON; raise ValueError if it is not what fetch_wto.py saves."""
    try:
        doc = json.loads(path.read_bytes())
    except ValueError as exc:
        raise ValueError(f"{path}: not JSON") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("Dataset"), list):
        raise ValueError(f"{path}: no 'Dataset' list")

    rows, seen = [], set()
    for i, rec in enumerate(doc["Dataset"]):
        if not isinstance(rec, dict) or set(rec) != set(COLUMNS):
            got = sorted(rec) if isinstance(rec, dict) else type(rec).__name__
            raise ValueError(f"{path}: row {i} has fields {got}, expected {sorted(COLUMNS)}")
        for k in KEY:
            if rec[k] is None:
                raise ValueError(f"{path}: row {i} has no {k}")
        if not isinstance(rec["Year"], int) or isinstance(rec["Year"], bool):
            raise ValueError(f"{path}: row {i} has non-integer Year {rec['Year']!r}")
        v = rec["Value"]
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))):
            raise ValueError(f"{path}: row {i} has non-numeric Value {v!r}")
        key = tuple(rec[k] for k in KEY)
        if key in seen:
            raise ValueError(f"{path}: duplicate row for {dict(zip(KEY, key))}")
        seen.add(key)
        rows.append(tuple(float(v) if k == "Value" and v is not None else rec[k] for k in COLUMNS))

    if not rows:
        raise ValueError(f"{path}: 'Dataset' is empty")
    rows.sort(key=lambda r: json.dumps(r))
    canonical = json.dumps(rows, separators=(",", ":"), ensure_ascii=False)
    return Parsed(path, hashlib.sha256(canonical.encode()).hexdigest(), rows)


# --------------------------------------------------------------------------- database


def connect():
    import psycopg  # imported here so --dry-run works without the driver

    url = os.environ.get("DATABASE_URL", "postgresql://postgres@localhost:5432/geip")
    return psycopg.connect(url)


def init_db(conn) -> None:
    conn.execute(SCHEMA_FILE.read_text())
    conn.commit()
    log.info("schema applied from %s", SCHEMA_FILE.name)


def missing_tables(conn) -> list[str]:
    """Tables declared in schema.sql that don't exist in the database yet."""
    tables = re.findall(r"CREATE TABLE IF NOT EXISTS\s+([\w.]+)", SCHEMA_FILE.read_text(), re.I)
    missing = [t for t in tables if conn.execute("SELECT to_regclass(%s)", (t,)).fetchone()[0] is None]
    conn.rollback()  # end the read-only transaction psycopg opened
    return missing


def ensure_schema(conn) -> None:
    """Create the raw schema and tables if any are missing (schema.sql is idempotent)."""
    missing = missing_tables(conn)
    if missing:
        log.info("database is missing %s; creating schema", ", ".join(missing))
        init_db(conn)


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
                conn.execute("DELETE FROM raw.wto_observations WHERE file_id = %s", (file_id,))
                conn.execute("UPDATE raw.files SET status = 'pending', path = %s WHERE file_id = %s", (rel, file_id))
            else:
                file_id = conn.execute(
                    "INSERT INTO raw.files (source, path, sha256) VALUES (%s, %s, %s) RETURNING file_id",
                    (SOURCE, rel, p.sha256),
                ).fetchone()[0]

            cols = ", ".join(COLUMNS.values())
            with conn.cursor().copy(f"COPY raw.wto_observations (file_id, {cols}) FROM STDIN") as cp:
                for r in p.rows:
                    cp.write_row((file_id, *r))

            loaded = conn.execute(
                "SELECT count(*) FROM raw.wto_observations WHERE file_id = %s", (file_id,)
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
    ap.add_argument("--sources", type=Path, default=fetch_wto.DEFAULT_SOURCES)
    ap.add_argument("--dry-run", action="store_true", help="parse only, no database")
    ap.add_argument("--force", action="store_true", help="reload a download already ingested")
    ap.add_argument("--no-fetch", action="store_true",
                    help="skip downloading fresh WTO data; use the file already in --sources")
    args = ap.parse_args(argv)

    try:  # pick up DATABASE_URL and WTO_API_KEY from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not args.no_fetch:
        try:
            fetch_wto.fetch(args.sources)
        except fetch_wto.FetchError as exc:
            log.warning("WTO download failed, ingesting the file already on disk: %s", exc)

    path = args.sources / fetch_wto.FOLDER / fetch_wto.FILENAME
    if not path.exists():
        log.error("%s does not exist; run fetch_wto.py first", path)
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
