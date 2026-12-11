"""Run pdl_companies.sql in Snowflake and save the result to datasources/pdl/companies.csv.

The query reads People Data Labs' free company dataset (a Snowflake Marketplace listing) and keeps IT
companies in the dashboard's 10 countries. The CSV has a header row (the query's column names, as
Snowflake returns them) and one row per company; NULLs are written as empty fields. The file is replaced
only after the whole result has been fetched and checked, so a failed run leaves the previous file
untouched.

Connection settings come from the environment (or .env):

    SNOWFLAKE_ACCOUNT           account identifier, e.g. abc12345.eu-central-1 or myorg-myaccount
    SNOWFLAKE_USER
    SNOWFLAKE_WAREHOUSE         warehouse that runs the query (it costs credits; XSMALL is plenty)
    SNOWFLAKE_PRIVATE_KEY_FILE  path to the user's private key (.p8), for key-pair authentication
    SNOWFLAKE_PRIVATE_KEY_PASSPHRASE   optional, if the key is encrypted
    SNOWFLAKE_PASSWORD          instead of the key; Snowflake is phasing out password-only sign-in
    SNOWFLAKE_ROLE              optional
    SNOWFLAKE_DATABASE          optional: default database, for a query that names its table without one
    SNOWFLAKE_SCHEMA            optional: default schema, likewise

Usage:
    python fetch_pdl.py
    python fetch_pdl.py --query other.sql
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
DEFAULT_QUERY = ROOT / "pdl_companies.sql"
FOLDER = "pdl"
FILENAME = "companies.csv"
MAX_ROWS = 200_000  # a sanity cap: the shortlist query should return a few thousand rows at most
QUERY_TAG = "geip-fetch-pdl"
# Columns fetch_serpapi.py and ingest_leads.py read from the CSV (lowercase; pdl_companies.sql must return them).
COLUMNS = ["id", "name", "website", "linkedin_url", "industry", "size", "founded", "country"]

log = logging.getLogger("fetch_pdl")


class FetchError(Exception):
    """The query failed, returned nothing, or is not ready to run."""


def read_query(path: Path) -> str:
    try:
        sql = path.read_text()
    except OSError as exc:
        raise FetchError(f"cannot read {path}: {exc}") from None
    if "<DATABASE>" in sql or "<SCHEMA>" in sql or "<TABLE>" in sql:
        raise FetchError(f"{path} still has the <DATABASE>.<SCHEMA>.<TABLE> placeholder: fill in the PDL table name")
    return sql


def connection_params(env: dict[str, str] | None = None) -> dict:
    """snowflake.connector.connect() arguments from SNOWFLAKE_* variables. Raises FetchError if any are missing."""
    env = os.environ if env is None else env
    missing = [k for k in ("SNOWFLAKE_ACCOUNT", "SNOWFLAKE_USER", "SNOWFLAKE_WAREHOUSE") if not env.get(k)]
    if not env.get("SNOWFLAKE_PRIVATE_KEY_FILE") and not env.get("SNOWFLAKE_PASSWORD"):
        missing.append("SNOWFLAKE_PRIVATE_KEY_FILE or SNOWFLAKE_PASSWORD")
    if missing:
        raise FetchError(f"missing settings: {', '.join(missing)} (see .env.example)")
    params = {
        "account": env["SNOWFLAKE_ACCOUNT"],
        "user": env["SNOWFLAKE_USER"],
        "warehouse": env["SNOWFLAKE_WAREHOUSE"],
        "query_tag": QUERY_TAG,
        "login_timeout": 60,
    }
    for key in ("role", "database", "schema"):
        if env.get(f"SNOWFLAKE_{key.upper()}"):
            params[key] = env[f"SNOWFLAKE_{key.upper()}"]
    if env.get("SNOWFLAKE_PRIVATE_KEY_FILE"):
        params["authenticator"] = "SNOWFLAKE_JWT"
        params["private_key_file"] = env["SNOWFLAKE_PRIVATE_KEY_FILE"]
        if env.get("SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"):
            params["private_key_password"] = env["SNOWFLAKE_PRIVATE_KEY_PASSPHRASE"]
    else:
        params["password"] = env["SNOWFLAKE_PASSWORD"]
    return params


def connect(params: dict):
    try:
        import snowflake.connector
    except ImportError:
        raise FetchError("snowflake-connector-python is not installed: pip install -r requirements.txt") from None
    try:
        return snowflake.connector.connect(**params)
    except snowflake.connector.errors.Error as exc:
        raise FetchError(f"cannot connect to Snowflake: {exc}") from None


def run_query(conn, sql: str) -> tuple[list[str], list[tuple]]:
    """Execute sql and return (column names, rows). Raises FetchError."""
    cur = conn.cursor()
    try:
        cur.execute(sql)
        header = [d[0] for d in cur.description]
        rows = cur.fetchmany(MAX_ROWS + 1)
    except Exception as exc:  # snowflake.connector.errors.Error, kept import-free for the tests
        raise FetchError(f"query failed: {exc}") from None
    finally:
        cur.close()
    if len(rows) > MAX_ROWS:
        raise FetchError(f"query returned more than {MAX_ROWS} rows: check its filters")
    if not rows:
        raise FetchError("query returned no rows: check the filters and the column values")
    return header, rows


def to_csv(header: list[str], rows: list[tuple]) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(["" if v is None else v for v in row] for row in rows)
    return buf.getvalue().encode("utf-8")


def read_companies(path: Path) -> list[dict[str, str]]:
    """The rows of a companies.csv this script saved, with lowercase column names (Snowflake's are
    uppercase). Raises FetchError if it can't be read or lacks a column the lead scripts need."""
    try:
        with path.open(newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            rows = [{k.strip().lower(): (v or "").strip() for k, v in r.items()} for r in reader]
            header = [h.strip().lower() for h in reader.fieldnames or []]
    except (OSError, UnicodeDecodeError) as exc:
        raise FetchError(f"cannot read {path}: {exc}") from None
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise FetchError(f"{path}: missing columns {missing} (see pdl_companies.sql)")
    return rows


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sources: Path, query: Path, conn=None) -> Path:
    """Run the query and save <sources>/pdl/companies.csv. Raises FetchError."""
    sql = read_query(query)
    own = conn is None
    if own:
        conn = connect(connection_params())
    try:
        log.info("pdl: running %s", query.name)
        header, rows = run_query(conn, sql)
    finally:
        if own:
            conn.close()
    blob = to_csv(header, rows)
    path = sources / FOLDER / FILENAME
    write_atomic(path, blob)
    log.info("pdl: saved %s (%d rows, %d bytes)", path, len(rows), len(blob))
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--query", type=Path, default=DEFAULT_QUERY)
    args = ap.parse_args(argv)

    load_dotenv(ROOT / ".env", override=False)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        fetch(args.sources, args.query)
    except FetchError as exc:
        log.error("pdl: fetch failed, keeping existing file: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
