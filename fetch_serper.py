"""Search Google (through Serper.dev) for the PDL companies whose LinkedIn page was checked and exists.

For each company marked `exists` in datasources/pdl/linkedin_checks.csv (see linkedin_checks.py),
two searches in the company's country (Google country `gl` and language `hl` from
dbt/seeds/pdl_countries.csv):

    POST https://google.serper.dev/search   q = "<name>" <country>   web results: website, social pages
    POST https://google.serper.dev/places   q = <name> <country>     Google Maps: phone, address, website

Each response is saved unchanged to datasources/serper/<pdl_id>/search.json and places.json, after
it has been downloaded in full and parsed as JSON. Each search costs one Serper credit.

A company that already has both files is skipped, so a rerun only searches what is missing; pass
--older-than 90 to search again companies whose files are more than 90 days old, or --force for all.
--max-queries caps the credits one run can spend (default 100). The run carries on past a company
whose search failed and exits 1 at the end if any did; a refused key or an empty account stops the run.

The API key is read from SERPER_API_KEY (environment or .env) and sent in the X-API-KEY header;
it never appears in log or error messages.

Usage:
    python fetch_serper.py
    python fetch_serper.py --older-than 90
    python fetch_serper.py --only <pdl_id>
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import requests

import linkedin_checks

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
COUNTRIES = ROOT / "dbt" / "seeds" / "pdl_countries.csv"
BASE_URL = "https://google.serper.dev"
ENDPOINTS = ("search", "places")
FOLDER = "serper"
USER_AGENT = "geip-fetch/1.0"
KEY_ENV = "SERPER_API_KEY"
MAX_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_QUERIES = 100

log = logging.getLogger("fetch_serper")


class FetchError(Exception):
    """A search that failed. The message never contains the API key."""


class AccountError(FetchError):
    """Serper refused the key (bad key, no credits left): every other search would fail too."""


@dataclass(frozen=True)
class Company:
    pdl_id: str
    name: str
    country: str  # PDL's lowercase English name, e.g. "united kingdom"
    gl: str
    hl: str

    def query(self, endpoint: str) -> dict:
        country = self.country.title()
        q = f'"{self.name}" {country}' if endpoint == "search" else f"{self.name} {country}"
        return {"q": q, "gl": self.gl, "hl": self.hl}


def load_countries(path: Path = COUNTRIES) -> dict[str, tuple[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return {r["pdl_country"]: (r["gl"], r["hl"]) for r in csv.DictReader(f)}


def to_search(sources: Path, countries: dict[str, tuple[str, str]]) -> list[Company]:
    """Companies whose LinkedIn check says the page exists. Raises FetchError."""
    path = sources / linkedin_checks.FOLDER / linkedin_checks.FILENAME
    if not path.exists():
        raise FetchError(f"{path} does not exist: run fetch_pdl.py (or linkedin_checks.py) and check the "
                         "companies' LinkedIn pages first")
    try:
        rows = linkedin_checks.read_csv(path)
        linkedin_checks.validate(rows, path)
    except linkedin_checks.ChecksError as exc:
        raise FetchError(str(exc)) from None
    out, skipped = [], {}
    for r in rows:
        page = r.get("linkedin_page", "").lower() or "not checked"
        if page != "exists":
            skipped[page] = skipped.get(page, 0) + 1
            continue
        country = r["country"].lower()
        if country not in countries:
            raise FetchError(f"{r['pdl_id']}: country {r['country']!r} is not in {COUNTRIES.name}")
        out.append(Company(r["pdl_id"], r["name"], country, *countries[country]))
    for page, n in sorted(skipped.items()):
        log.info("serper: skipping %d companies whose LinkedIn page is %s", n, page)
    return out


def is_fresh(folder: Path, older_than_days: float | None, now: float) -> bool:
    """True if every endpoint's file is there and (with older_than_days) young enough."""
    files = [folder / f"{e}.json" for e in ENDPOINTS]
    if not all(f.exists() for f in files):
        return False
    if older_than_days is None:
        return True
    return all(now - f.stat().st_mtime < older_than_days * 86400 for f in files)


def download(endpoint: str, body: dict, key: str, attempts: int = 4, timeout: float = 30,
             session: requests.Session | None = None) -> bytes:
    """POST one search, retrying connection errors, timeouts and 429/5xx with backoff."""
    session = session or requests.Session()
    url = f"{BASE_URL}/{endpoint}"
    headers = {"X-API-KEY": key, "Content-Type": "application/json", "User-Agent": USER_AGENT}
    for attempt in range(1, attempts + 1):
        try:
            with session.post(url, json=body, headers=headers, timeout=timeout, stream=True) as resp:
                if resp.status_code == 429 or resp.status_code >= 500:
                    err = f"HTTP {resp.status_code} {resp.reason}"
                elif resp.status_code in (401, 402, 403):
                    raise AccountError(f"HTTP {resp.status_code} {resp.reason}: {resp.text[:200]}")
                elif resp.status_code >= 400:  # bad query: won't fix itself
                    raise FetchError(f"HTTP {resp.status_code} {resp.reason}: {resp.text[:200]}")
                else:
                    return _read_capped(resp)
        except requests.exceptions.SSLError as exc:
            raise FetchError(f"SSL error: {type(exc).__name__}") from None
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
            err = type(exc).__name__
        if attempt == attempts:
            raise FetchError(err)
        wait = 2 ** attempt
        log.warning("%s: %s, retrying in %ds (%d/%d)", url, err, wait, attempt, attempts)
        time.sleep(wait)
    raise AssertionError("unreachable")


def _read_capped(resp: requests.Response) -> bytes:
    chunks, size = [], 0
    for chunk in resp.iter_content(chunk_size=64 * 1024):
        size += len(chunk)
        if size > MAX_BYTES:
            raise FetchError(f"response larger than {MAX_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def check(blob: bytes) -> dict:
    try:
        doc = json.loads(blob)
    except ValueError:
        raise FetchError(f"response is not JSON ({blob[:80]!r})") from None
    if not isinstance(doc, dict):
        raise FetchError(f"response is not a JSON object ({blob[:80]!r})")
    return doc


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sources: Path = DEFAULT_SOURCES, key: str | None = None, *, force: bool = False,
          older_than_days: float | None = None, max_queries: int = DEFAULT_MAX_QUERIES,
          only: set[str] | None = None, session: requests.Session | None = None) -> dict[str, int]:
    """Search the companies that need it. Returns counts: searched, fresh, failed, over_budget."""
    key = key or os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise FetchError(f"{KEY_ENV} is not set (see .env.example)")
    companies = to_search(sources, load_countries())
    if only:
        companies = [c for c in companies if c.pdl_id in only]
    session = session or requests.Session()
    now, spent = time.time(), 0
    counts = {"searched": 0, "fresh": 0, "failed": 0, "over_budget": 0}
    for c in companies:
        folder = sources / FOLDER / c.pdl_id
        if not force and is_fresh(folder, older_than_days, now):
            counts["fresh"] += 1
            continue
        if spent + len(ENDPOINTS) > max_queries:
            counts["over_budget"] += 1
            continue
        try:
            blobs = {}
            for endpoint in ENDPOINTS:  # both or neither, so a company's two files are from the same run
                spent += 1
                blobs[endpoint] = download(endpoint, c.query(endpoint), key, session=session)
                check(blobs[endpoint])
        except AccountError:
            log.error("serper: stopped after %d credits; files already saved are kept", spent)
            raise
        except FetchError as exc:
            log.error("serper: %s (%s): %s", c.pdl_id, c.name, exc)
            counts["failed"] += 1
            continue
        for endpoint, blob in blobs.items():
            write_atomic(folder / f"{endpoint}.json", blob)
        counts["searched"] += 1
        log.info("serper: %s (%s) saved", c.pdl_id, c.name)
    if counts["over_budget"]:
        log.warning("serper: %d companies not searched: --max-queries %d reached", counts["over_budget"], max_queries)
    log.info("serper: %d searched, %d already up to date, %d failed, %d credits used",
             counts["searched"], counts["fresh"], counts["failed"], spent)
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--force", action="store_true", help="search every company again")
    ap.add_argument("--older-than", type=float, metavar="DAYS",
                    help="search again companies whose results are older than DAYS days")
    ap.add_argument("--max-queries", type=int, default=DEFAULT_MAX_QUERIES,
                    help=f"most Serper credits to spend in this run (default {DEFAULT_MAX_QUERIES})")
    ap.add_argument("--only", action="append", metavar="PDL_ID", help="search only this company (repeatable)")
    args = ap.parse_args(argv)

    try:  # pick up SERPER_API_KEY from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        counts = fetch(args.sources, force=args.force, older_than_days=args.older_than,
                       max_queries=args.max_queries, only=set(args.only) if args.only else None)
    except FetchError as exc:
        log.error("serper: %s", exc)
        return 1
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
