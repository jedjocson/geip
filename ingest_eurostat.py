"""Load the Eurostat downloads (datasources/eurostat/<dataset>.csv, from fetch_eurostat.py) into PostgreSQL, as is.

Fills raw.files (one row per distinct download of each dataset, source 'eurostat') and
raw.eurostat_observations (every row of the SDMX-CSV, every column: dimension codes and their
English labels, the value, its flags). Datasets have different dimensions; columns a dataset
doesn't have are NULL. Mapping Eurostat geo codes to ISO3, units and the selection into core are
done by the dbt project in dbt/.

A download counts as new only if its data changed: the sha256 in raw.files is taken over the
parsed rows in a fixed order, so a response that differs only in row order or number formatting
is skipped instead of becoming a new version of every value.

Every run first downloads the latest data (fetch_eurostat.py), unless --no-fetch. If a
download fails, the file already on disk is used.

Usage:
    python ingest_eurostat.py                 # fetch, create the raw tables if missing, load
    python ingest_eurostat.py --no-fetch      # load the files already in datasources/eurostat/
    python ingest_eurostat.py --dry-run       # parse only, no database
    python ingest_eurostat.py --force         # reload downloads already ingested
    python ingest_eurostat.py --dataset tin00098   # only this dataset (repeatable)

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
from ingest_wto import connect, ensure_schema, init_db

ROOT = Path(__file__).resolve().parent
SOURCE = "eurostat"

# SDMX-CSV 2.0 header (lang=en, labels=name) -> raw.eurostat_observations column. Every dataset has
# COMMON; DIMENSIONS are the columns only some datasets have, keyed by dataset.
COMMON = {
    "STRUCTURE": "structure",
    "STRUCTURE_ID": "structure_id",
    "STRUCTURE_NAME": "structure_name",
    "freq": "freq",
    "Time frequency": "freq_label",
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
DIMENSIONS = {
    "tin00098": {
        "indic_is": "indic_is",
        "Information society indicator": "indic_is_label",
        "unit": "unit",
        "Unit of measure": "unit_label",
        "ind_type": "ind_type",
        "Individual type": "ind_type_label",
    },
    "isoc_bde15ag": {
        "nace_r2": "nace_r2",
        "Statistical classification of economic activities in the European Community (NACE Rev. 2)": "nace_r2_label",
    },
    "isoc_eb_ain2": {
        "size_emp": "size_emp",
        "Size classes in number of persons employed": "size_emp_label",
        "nace_r2": "nace_r2",
        "Statistical classification of economic activities in the European Community (NACE Rev. 2)": "nace_r2_label",
        "indic_is": "indic_is",
        "Information society indicator": "indic_is_label",
        "unit": "unit",
        "Unit of measure": "unit_label",
    },
    "lc_lci_lev": {
        "unit": "unit",
        "Unit of measure": "unit_label",
        "lcstruct": "lcstruct",
        "Labour costs structure": "lcstruct_label",
        "nace_r2": "nace_r2",
        "Statistical classification of economic activities in the European Community (NACE Rev. 2)": "nace_r2_label",
    },
}
# raw.eurostat_observations columns in table order (file_id aside).
TABLE_ORDER = (
    "structure", "structure_id", "structure_name", "freq", "freq_label",
    "indic_is", "indic_is_label", "unit", "unit_label", "ind_type", "ind_type_label",
    "size_emp", "size_emp_label", "lcstruct", "lcstruct_label", "nace_r2", "nace_r2_label",
    "geo", "geo_label", "time_period", "time_period_label", "obs_value", "obs_value_label",
    "obs_flag", "obs_flag_label", "conf_status", "conf_status_label",
)
assert set(DIMENSIONS) == set(fetch_eurostat.DATASETS)


def columns(dataset: str) -> dict[str, str]:
    """CSV header -> table column for one dataset, in table order."""
    cols = {**COMMON, **DIMENSIONS[dataset]}
    return dict(sorted(cols.items(), key=lambda kv: TABLE_ORDER.index(kv[1])))


log = logging.getLogger("ingest_eurostat")


@dataclass
class Parsed:
    path: Path
    sha256: str
    columns: list[str]  # table columns this dataset fills, in table order
    rows: list[tuple]   # one tuple per CSV row, values in `columns` order; '' becomes None


def parse(path: Path, dataset: str) -> Parsed:
    """Read and check one dataset's CSV; raise ValueError if it is not what fetch_eurostat.py saves.

    The hash covers only the dataset's own columns, so it doesn't change when columns for other
    datasets are added to the table.
    """
    cols = columns(dataset)
    ds = fetch_eurostat.DATASETS[dataset]
    key_cols = ("STRUCTURE_ID", "freq", *ds.dimensions, "geo", "TIME_PERIOD")
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            header = next(reader, None)
            records = list(reader)
    except (UnicodeDecodeError, csv.Error) as exc:
        raise ValueError(f"{path}: not CSV") from exc
    if header is None or sorted(header) != sorted(cols):
        raise ValueError(f"{path}: header is {header}, expected {list(cols)}")

    rows, seen = [], set()
    for i, values in enumerate(records, start=2):  # line numbers, header is line 1
        if not values:
            continue
        if len(values) != len(header):
            raise ValueError(f"{path}: line {i} has {len(values)} fields, expected {len(header)}")
        rec = {h: (v if v != "" else None) for h, v in zip(header, values)}
        for k in key_cols:
            if rec[k] is None:
                raise ValueError(f"{path}: line {i} has no {k}")
        if rec["OBS_VALUE"] is not None:
            try:
                rec["OBS_VALUE"] = float(rec["OBS_VALUE"])
            except ValueError:
                raise ValueError(f"{path}: line {i} has non-numeric OBS_VALUE {rec['OBS_VALUE']!r}") from None
        key = tuple(rec[k] for k in key_cols)
        if key in seen:
            raise ValueError(f"{path}: duplicate row for {dict(zip(key_cols, key))}")
        seen.add(key)
        rows.append(tuple(rec[c] for c in cols))

    if not rows:
        raise ValueError(f"{path}: no data rows")
    rows.sort(key=lambda r: json.dumps(r))
    canonical = json.dumps(rows, separators=(",", ":"), ensure_ascii=False)
    return Parsed(path, hashlib.sha256(canonical.encode()).hexdigest(), list(cols.values()), rows)


# --------------------------------------------------------------------------- database


def ensure_columns(conn) -> None:
    """Apply schema.sql if raw.eurostat_observations predates a column (e.g. lcstruct for lc_lci_lev).

    ensure_schema only notices missing tables; schema.sql upgrades an existing table in place.
    """
    have = {r[0] for r in conn.execute(
        """SELECT column_name FROM information_schema.columns
           WHERE table_schema = 'raw' AND table_name = 'eurostat_observations'"""
    ).fetchall()}
    conn.rollback()  # end the read-only transaction psycopg opened
    missing = [c for c in TABLE_ORDER if c not in have]
    if missing:
        log.info("raw.eurostat_observations is missing %s; upgrading schema", ", ".join(missing))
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
                conn.execute("DELETE FROM raw.eurostat_observations WHERE file_id = %s", (file_id,))
                conn.execute("UPDATE raw.files SET status = 'pending', path = %s WHERE file_id = %s", (rel, file_id))
            else:
                file_id = conn.execute(
                    "INSERT INTO raw.files (source, path, sha256) VALUES (%s, %s, %s) RETURNING file_id",
                    (SOURCE, rel, p.sha256),
                ).fetchone()[0]

            cols = ", ".join(p.columns)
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
    ap.add_argument("--dataset", choices=fetch_eurostat.DATASETS, action="append",
                    help="dataset to load (repeatable); default: all")
    ap.add_argument("--dry-run", action="store_true", help="parse only, no database")
    ap.add_argument("--force", action="store_true", help="reload downloads already ingested")
    ap.add_argument("--no-fetch", action="store_true",
                    help="skip downloading fresh Eurostat data; use the files already in --sources")
    args = ap.parse_args(argv)

    try:  # pick up DATABASE_URL from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    # Parse everything before touching the database; one bad or missing dataset doesn't stop the rest.
    parsed, failed = [], 0
    for code in args.dataset or fetch_eurostat.DATASETS:
        ds = fetch_eurostat.DATASETS[code]
        if not args.no_fetch:
            try:
                fetch_eurostat.fetch(args.sources, ds)
            except fetch_eurostat.FetchError as exc:
                log.warning("Eurostat %s download failed, ingesting the file already on disk: %s", code, exc)

        path = args.sources / fetch_eurostat.FOLDER / ds.filename
        if not path.exists():
            log.error("%s does not exist; run fetch_eurostat.py first", path)
            failed += 1
            continue
        try:
            p = parse(path, code)
        except ValueError:
            log.exception("could not parse %s", path)
            failed += 1
            continue
        log.info("%s: %d rows, sha256 %s", path, len(p.rows), p.sha256[:12])
        parsed.append(p)

    if parsed and not args.dry_run:
        with connect() as conn:
            ensure_schema(conn)
            ensure_columns(conn)
            for p in parsed:
                try:
                    load(conn, p, args.force)
                except Exception:
                    log.exception("failed to load %s", p.path)
                    failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
