"""Load the lead files into PostgreSQL, as they are on disk.

    datasources/pdl/companies.csv              -> raw.pdl_companies     (source pdl, from fetch_pdl.py)
    datasources/pdl/linkedin_checks.csv        -> raw.linkedin_checks   (source linkedin_checks, filled in by hand)
    datasources/serpapi/<pdl_id>/<endpoint>.json -> raw.serpapi_results   (source serpapi, from fetch_serpapi.py)

Every file is one raw.files row. A file counts as a new version when its content or its modification
time changed since it was last loaded; the newest version (latest modified_at) is the current one, so
undoing an edit in the checklist and saving it again takes effect. Running it twice loads nothing the
second time. Matching companies with their SerpApi results, and the contact details, are built by dbt
(marts.mart_leads).

Run it after fetch_pdl.py, after editing linkedin_checks.csv and after fetch_serpapi.py. It doesn't
fetch anything itself. Missing files are skipped.

Usage:
    python ingest_leads.py
    python ingest_leads.py --dry-run     # parse only, no database
    python ingest_leads.py --force       # reload files already loaded

Connection comes from DATABASE_URL, set in the environment or in .env, as for ingest_wto.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import fetch_serpapi
import ingest_wto
import linkedin_checks

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"

PDL_COLUMNS = ["id", "name", "website", "linkedin_url", "industry", "size", "founded", "country"]

log = logging.getLogger("ingest_leads")


@dataclass
class Parsed:
    source: str
    path: Path
    table: str
    columns: list[str]
    rows: list[tuple]
    modified_at: datetime
    sha256: str


def _version(source: str, path: Path, content: bytes) -> tuple[datetime, str]:
    """(modification time, sha256 over source, file name, modification time and content)."""
    mtime_ns = path.stat().st_mtime_ns
    h = hashlib.sha256(f"{source}\0{path.name}\0{path.parent.name}\0{mtime_ns}\0".encode())
    h.update(content)
    return datetime.fromtimestamp(mtime_ns / 1e9, tz=timezone.utc), h.hexdigest()


def _blank_to_none(v: str):
    return v if v != "" else None


def parse_companies(path: Path) -> Parsed:
    try:
        rows = linkedin_checks.read_csv(path)
    except linkedin_checks.ChecksError as exc:
        raise ValueError(str(exc)) from None
    if not rows:
        raise ValueError(f"{path}: no companies")
    missing = [c for c in PDL_COLUMNS if c not in rows[0]]
    if missing:
        raise ValueError(f"{path}: missing columns {missing}")
    seen, out = set(), []
    for i, r in enumerate(rows, start=2):
        if not r["id"]:
            raise ValueError(f"{path}: line {i} has no id")
        if r["id"] in seen:
            raise ValueError(f"{path}: id {r['id']} appears twice")
        seen.add(r["id"])
        out.append(tuple(_blank_to_none(r[c]) for c in PDL_COLUMNS))
    return Parsed("pdl", path, "raw.pdl_companies", PDL_COLUMNS, out, *_version("pdl", path, path.read_bytes()))


def parse_checks(path: Path) -> Parsed:
    try:
        rows = linkedin_checks.read_csv(path)
        linkedin_checks.validate(rows, path)
    except linkedin_checks.ChecksError as exc:
        raise ValueError(str(exc)) from None
    out = []
    for r in rows:
        vals = {c: _blank_to_none(r.get(c, "")) for c in linkedin_checks.COLUMNS}
        if vals["linkedin_page"]:
            vals["linkedin_page"] = vals["linkedin_page"].lower()
        if vals["employees_on_linkedin"]:
            vals["employees_on_linkedin"] = int(vals["employees_on_linkedin"])
        out.append(tuple(vals.values()))
    return Parsed("linkedin_checks", path, "raw.linkedin_checks", linkedin_checks.COLUMNS, out,
                  *_version("linkedin_checks", path, path.read_bytes()))


def parse_serpapi(path: Path) -> Parsed:
    from psycopg.types.json import Jsonb

    endpoint = path.stem
    if endpoint not in fetch_serpapi.ENDPOINTS:
        raise ValueError(f"{path}: not a SerpApi endpoint file ({', '.join(fetch_serpapi.ENDPOINTS)})")
    content = path.read_bytes()
    try:
        doc = json.loads(content)
    except ValueError:
        raise ValueError(f"{path}: not JSON") from None
    if not isinstance(doc, dict):
        raise ValueError(f"{path}: not a JSON object")
    row = (path.parent.name, endpoint, Jsonb(doc))
    return Parsed("serpapi", path, "raw.serpapi_results", ["pdl_id", "endpoint", "response"], [row],
                  *_version("serpapi", path, content))


def discover(sources: Path) -> list[Parsed]:
    """Parse every lead file present. Raises ValueError on the first bad one."""
    found = []
    pdl = sources / linkedin_checks.FOLDER
    if (pdl / linkedin_checks.COMPANIES).exists():
        found.append(parse_companies(pdl / linkedin_checks.COMPANIES))
    if (pdl / linkedin_checks.FILENAME).exists():
        found.append(parse_checks(pdl / linkedin_checks.FILENAME))
    for path in sorted((sources / fetch_serpapi.FOLDER).glob("*/*.json")):
        found.append(parse_serpapi(path))
    return found


# --------------------------------------------------------------------------- database


def load(conn, p: Parsed, force: bool = False) -> str:
    """Load one file version in a single transaction. Returns 'loaded' or 'skipped'."""
    rel = str(p.path.relative_to(ROOT)) if p.path.is_relative_to(ROOT) else str(p.path)
    row = conn.execute("SELECT file_id, status FROM raw.files WHERE sha256 = %s", (p.sha256,)).fetchone()
    if row and row[1] == "loaded" and not force:
        log.debug("%s: unchanged since file_id=%s, skipping", rel, row[0])
        return "skipped"
    try:
        with conn.transaction():
            if row:
                file_id = row[0]
                conn.execute(f"DELETE FROM {p.table} WHERE file_id = %s", (file_id,))
                conn.execute("UPDATE raw.files SET status = 'pending', path = %s, modified_at = %s WHERE file_id = %s",
                             (rel, p.modified_at, file_id))
            else:
                file_id = conn.execute(
                    """INSERT INTO raw.files (source, path, sha256, modified_at)
                       VALUES (%s, %s, %s, %s) RETURNING file_id""",
                    (p.source, rel, p.sha256, p.modified_at),
                ).fetchone()[0]
            with conn.cursor().copy(f"COPY {p.table} (file_id, {', '.join(p.columns)}) FROM STDIN") as cp:
                for r in p.rows:
                    cp.write_row((file_id, *r))
            loaded = conn.execute(f"SELECT count(*) FROM {p.table} WHERE file_id = %s", (file_id,)).fetchone()[0]
            if loaded != len(p.rows):
                raise RuntimeError(f"reconciliation failed: parsed {len(p.rows)}, loaded {loaded}")
            conn.execute(
                """UPDATE raw.files SET status = 'loaded', rows_parsed = %s, rows_loaded = %s,
                          error = NULL, ingested_at = now() WHERE file_id = %s""",
                (len(p.rows), loaded, file_id),
            )
    except Exception as exc:
        try:
            with conn.transaction():
                conn.execute(
                    """INSERT INTO raw.files (source, path, sha256, modified_at, status, error)
                       VALUES (%s, %s, %s, %s, 'failed', %s)
                       ON CONFLICT (sha256) DO UPDATE SET status = 'failed', error = EXCLUDED.error""",
                    (p.source, rel, p.sha256, p.modified_at, f"{type(exc).__name__}: {exc}"),
                )
        except Exception:  # don't hide the original error
            log.exception("could not record failure for %s", rel)
        raise
    log.info("%s: file_id=%s loaded %d rows", rel, file_id, loaded)
    return "loaded"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--dry-run", action="store_true", help="parse only, no database")
    ap.add_argument("--force", action="store_true", help="reload files already loaded")
    args = ap.parse_args(argv)

    try:  # pick up DATABASE_URL from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    try:
        files = discover(args.sources)
    except ValueError as exc:
        log.error("nothing loaded: %s", exc)
        return 1
    if not files:
        log.error("no lead files in %s: run fetch_pdl.py first", args.sources)
        return 1
    log.info("%d lead files parsed", len(files))
    if args.dry_run:
        return 0

    counts = {"loaded": 0, "skipped": 0, "failed": 0}
    with ingest_wto.connect() as conn:
        ingest_wto.ensure_schema(conn)
        for p in files:
            try:
                counts[load(conn, p, args.force)] += 1
            except Exception:
                log.exception("failed to load %s", p.path)
                counts["failed"] += 1
    log.info("%(loaded)d files loaded, %(skipped)d unchanged, %(failed)d failed", counts)
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
