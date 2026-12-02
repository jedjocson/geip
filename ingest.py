"""Load World Bank bulk CSV downloads from datasources/ into PostgreSQL, as they are.

Each datasources/<folder>/ holds three files from a World Bank "Download CSV":
    API_<indicator>_DS2_en_csv_v2_<n>.csv                  wide data, one column per year
    Metadata_Country_API_<indicator>_...csv                country code, region, income group
    Metadata_Indicator_API_<indicator>_...csv              indicator name and definition

This script only fills the raw schema: raw.files, raw.observations (every value, one row per
year), raw.country_meta and raw.indicator_meta. Cleaning, units, the country/year selection and
revision history are built from those tables by the dbt project in dbt/.

Every run first downloads the latest CSVs into --sources (fetch.py), unless --no-fetch.
If a download fails, the files already on disk for that indicator are used.

Usage:
    python ingest.py                           # fetch, create the raw tables if missing, load
    python ingest.py --no-fetch                # load the files already in datasources/
    python ingest.py --init-db                 # re-apply schema.sql even if the tables exist
    python ingest.py --dry-run                 # parse only, no database
    python ingest.py --force                   # reload files already ingested

Connection comes from DATABASE_URL, set in the environment or in .env (default postgresql://postgres@localhost:5432/geip);
the password can come from PGPASSWORD or ~/.pgpass.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import re
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
SCHEMA_FILE = ROOT / "schema.sql"
SOURCE = "worldbank"
RAW_TABLES = ("raw.observations", "raw.country_meta", "raw.indicator_meta")  # rows keyed by file_id

log = logging.getLogger("ingest")


# --------------------------------------------------------------------------- parsing


@dataclass
class SourceFile:
    """One World Bank download: the data file plus its two metadata files."""

    data: Path
    country_meta: Path
    indicator_meta: Path
    sha256: str
    source_updated: date | None


@dataclass
class Parsed:
    source: SourceFile
    observations: pd.DataFrame  # every non-null value: country_code, country_name, indicator_code, year, value
    countries: pd.DataFrame  # country_code, table_name, region, income_group, special_notes
    indicators: pd.DataFrame  # indicator_code, indicator_name, source_note, source_org


def discover(root: Path) -> list[SourceFile]:
    """Find every API_*.csv under root (folder names don't matter, e.g. 'GDP ')."""
    found = []
    for data in sorted(root.glob("*/API_*.csv")):
        folder = data.parent
        if folder.name.startswith("."):  # fetch.py's in-progress/backup folders
            continue
        stem = data.name  # Metadata files are named Metadata_<kind>_<data file name>
        country_meta = folder / f"Metadata_Country_{stem}"
        indicator_meta = folder / f"Metadata_Indicator_{stem}"
        missing = [p.name for p in (country_meta, indicator_meta) if not p.exists()]
        if missing:
            raise FileNotFoundError(f"{folder}: missing {', '.join(missing)}")
        found.append(
            SourceFile(
                data=data,
                country_meta=country_meta,
                indicator_meta=indicator_meta,
                sha256=hashlib.sha256(data.read_bytes()).hexdigest(),
                source_updated=read_last_updated(data),
            )
        )
    return found


def read_last_updated(path: Path) -> date | None:
    """Read the 'Last Updated Date' line from the 4-line preamble of a data file."""
    with path.open(encoding="utf-8-sig") as f:
        for _, line in zip(range(4), f):
            if line.startswith('"Last Updated Date"'):
                return date.fromisoformat(re.findall(r'"([^"]*)"', line)[1])
    return None


def read_observations(path: Path) -> pd.DataFrame:
    """Turn the wide data file (one column per year) into one row per value."""
    # index_col=False: data rows end with a trailing comma; if the header doesn't, pandas
    # would otherwise take the first column as the index and shift every column left.
    df = pd.read_csv(path, skiprows=4, encoding="utf-8-sig", dtype=str, index_col=False)
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]  # trailing comma on every row
    id_cols = ["Country Name", "Country Code", "Indicator Name", "Indicator Code"]
    year_cols = [c for c in df.columns if c not in id_cols]
    bad = [c for c in year_cols if not c.isdigit()]
    if bad:
        raise ValueError(f"{path.name}: unexpected non-year columns {bad}")

    long = df.melt(id_vars=id_cols, value_vars=year_cols, var_name="year", value_name="value")
    long = long.dropna(subset=["value"])
    long["value"] = pd.to_numeric(long["value"], errors="raise").astype(float)
    long["year"] = long["year"].astype(int)
    long = long.rename(
        columns={
            "Country Code": "country_code",
            "Country Name": "country_name",
            "Indicator Code": "indicator_code",
        }
    )[["country_code", "country_name", "indicator_code", "year", "value"]]
    return long.reset_index(drop=True)


def read_country_meta(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    df = df.loc[:, ~df.columns.str.startswith("Unnamed")]
    out = pd.DataFrame(
        {
            "country_code": df["Country Code"].str.strip(),
            "table_name": df["TableName"],
            "region": df["Region"],
            "income_group": df["IncomeGroup"],
            "special_notes": df["SpecialNotes"],
        }
    )
    return out.astype(object).where(out.notna(), None)


def read_indicator_meta(path: Path) -> pd.DataFrame:
    df = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    out = pd.DataFrame(
        {
            "indicator_code": df["INDICATOR_CODE"].str.strip(),
            "indicator_name": df["INDICATOR_NAME"],
            "source_note": df["SOURCE_NOTE"],
            "source_org": df["SOURCE_ORGANIZATION"],
        }
    )
    return out.astype(object).where(out.notna(), None)


def parse(src: SourceFile) -> Parsed:
    obs = read_observations(src.data)
    countries = read_country_meta(src.country_meta)
    indicators = read_indicator_meta(src.indicator_meta)
    return Parsed(src, obs, countries, indicators)


# --------------------------------------------------------------------------- loading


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
    """Create the raw/core schemas and tables if any are missing (schema.sql is idempotent)."""
    missing = missing_tables(conn)
    if missing:
        log.info("database is missing %s; creating schema", ", ".join(missing))
        init_db(conn)


def load(conn, p: Parsed, force: bool = False) -> str:
    """Load one file's raw rows in a single transaction. Returns 'loaded' or 'skipped'."""
    src = p.source
    rel = str(src.data.relative_to(ROOT)) if src.data.is_relative_to(ROOT) else str(src.data)

    row = conn.execute(
        "SELECT file_id, status FROM raw.files WHERE sha256 = %s", (src.sha256,)
    ).fetchone()
    if row and row[1] == "loaded" and not force:
        log.info("%s: already loaded as file_id=%s, skipping", rel, row[0])
        return "skipped"
    try:
        with conn.transaction():
            file_id = _register_file(conn, src, rel, row)
            _copy_raw(conn, file_id, p.observations)
            _copy_meta(conn, file_id, p)

            # Reconcile: every parsed row must now be in raw.observations.
            loaded = conn.execute(
                "SELECT count(*) FROM raw.observations WHERE file_id = %s", (file_id,)
            ).fetchone()[0]
            if loaded != len(p.observations):
                raise RuntimeError(f"reconciliation failed: parsed {len(p.observations)}, loaded {loaded}")

            conn.execute(
                """UPDATE raw.files SET status = 'loaded', rows_parsed = %s, rows_loaded = %s,
                          error = NULL, ingested_at = now() WHERE file_id = %s""",
                (len(p.observations), loaded, file_id),
            )
    except Exception as exc:
        _mark_failed(conn, src, rel, exc)
        raise

    log.info("%s: file_id=%s loaded %d observations, %d countries, %d indicators",
             rel, file_id, loaded, len(p.countries), len(p.indicators))
    return "loaded"


def _register_file(conn, src, rel: str, existing, source: str = SOURCE, tables=RAW_TABLES) -> int:
    """Return the file_id for src: a new raw.files row, or the existing one emptied for a reload."""
    if existing:
        file_id = existing[0]
        for table in tables:
            conn.execute(f"DELETE FROM {table} WHERE file_id = %s", (file_id,))
        conn.execute(
            "UPDATE raw.files SET status = 'pending', path = %s WHERE file_id = %s", (rel, file_id)
        )
        return file_id
    return conn.execute(
        """INSERT INTO raw.files (source, path, sha256, source_updated)
           VALUES (%s, %s, %s, %s) RETURNING file_id""",
        (source, rel, src.sha256, src.source_updated),
    ).fetchone()[0]


def _copy_raw(conn, file_id: int, obs: pd.DataFrame) -> None:
    with conn.cursor().copy(
        "COPY raw.observations (file_id, country_code, country_name, indicator_code, year, value) FROM STDIN"
    ) as cp:
        for r in obs.itertuples(index=False):
            cp.write_row((file_id, r.country_code, r.country_name, r.indicator_code, r.year, r.value))


def _copy_meta(conn, file_id: int, p: Parsed) -> None:
    with conn.cursor().copy(
        "COPY raw.country_meta (file_id, country_code, table_name, region, income_group, special_notes) FROM STDIN"
    ) as cp:
        for r in p.countries.itertuples(index=False):
            cp.write_row((file_id, r.country_code, r.table_name, r.region, r.income_group, r.special_notes))
    with conn.cursor().copy(
        "COPY raw.indicator_meta (file_id, indicator_code, indicator_name, source_note, source_org) FROM STDIN"
    ) as cp:
        for r in p.indicators.itertuples(index=False):
            cp.write_row((file_id, r.indicator_code, r.indicator_name, r.source_note, r.source_org))


def _mark_failed(conn, src, rel: str, exc: Exception, source: str = SOURCE) -> None:
    try:
        with conn.transaction():
            conn.execute(
                """INSERT INTO raw.files (source, path, sha256, source_updated, status, error)
                   VALUES (%s, %s, %s, %s, 'failed', %s)
                   ON CONFLICT (sha256) DO UPDATE SET status = 'failed', error = EXCLUDED.error""",
                (source, rel, src.sha256, src.source_updated, f"{type(exc).__name__}: {exc}"),
            )
    except Exception:  # don't hide the original error
        log.exception("could not record failure for %s", rel)


# --------------------------------------------------------------------------- CLI


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--init-db", action="store_true", help="re-apply schema.sql (missing tables are created automatically)")
    ap.add_argument("--dry-run", action="store_true", help="parse only, no database")
    ap.add_argument("--force", action="store_true", help="reload files already ingested")
    ap.add_argument("--no-fetch", action="store_true",
                    help="skip downloading fresh World Bank CSVs; use the files already in --sources")
    args = ap.parse_args(argv)

    try:  # pick up DATABASE_URL etc. from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    if not args.no_fetch:
        import fetch

        if fetch.fetch_all(args.sources):
            log.warning("some downloads failed; ingesting the files already on disk for those")

    sources = discover(args.sources)
    if not sources:
        log.error("no API_*.csv files under %s", args.sources)
        return 1

    parsed = [parse(src) for src in sources]
    log.info("%d files", len(parsed))

    if args.dry_run:
        for p in parsed:
            log.info("%s: %d observations, %d countries, %d indicators, updated=%s",
                     p.source.data.parent.name.strip(), len(p.observations), len(p.countries),
                     len(p.indicators), p.source.source_updated)
        return 0

    failures = 0
    with connect() as conn:
        if args.init_db:
            init_db(conn)
        else:
            ensure_schema(conn)
        for p in parsed:
            try:
                load(conn, p, args.force)
            except Exception:
                failures += 1
                log.exception("failed to load %s", p.source.data.name)
    log.info("done: %d loaded or skipped, %d failed", len(parsed) - failures, failures)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
