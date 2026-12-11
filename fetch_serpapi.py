"""Search Google (through SerpApi) for every company in the PDL list.

For each company in datasources/pdl/companies.csv (from fetch_pdl.py), two searches, in the company's
language (`hl`) and, for the web search, its Google country (`gl`), both from dbt/seeds/pdl_countries.csv:

    search   engine=google        q = "<name>" <country>   web results: website, social pages, emails
    maps     engine=google_maps   q = <name> <country>     Google Maps: phone, address, website

as GET https://serpapi.com/search. Each response is saved to datasources/serpapi/<pdl_id>/search.json
and maps.json, after it has been downloaded in full and parsed as JSON. Each search costs one SerpApi
search (a repeat of the same search within an hour is served from SerpApi's cache, free).

A company that already has both files is skipped, so a rerun only searches what is missing; pass
--older-than 90 to search again companies whose files are more than 90 days old, or --force for all.
--max-queries caps the searches one run can spend (default 50, the free plan's hourly limit). The run
carries on past a company whose search failed and exits 1 at the end if any did. A refused key, or
SerpApi's hourly or monthly limit, stops the run; run it again later and it picks up where it stopped.

--skip-loaded also counts as searched what is already in the database (raw.serpapi_results, read through
DATABASE_URL), for a machine without the earlier files, such as the GitHub Actions runner. --redact-logs
logs companies by PDL id only, without names or SerpApi's error text (GitHub Actions logs of a public
repository are public).

The API key is read from SERPAPI_API_KEY (environment or .env) and sent as the api_key query
parameter. It never appears in log or error messages, and is blanked out of a saved response if
SerpApi ever echoes it.

Usage:
    python fetch_serpapi.py
    python fetch_serpapi.py --older-than 90
    python fetch_serpapi.py --only <pdl_id>
    python fetch_serpapi.py --skip-loaded --redact-logs     # GitHub Actions
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import requests

import fetch_pdl

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
COUNTRIES = ROOT / "dbt" / "seeds" / "pdl_countries.csv"
URL = "https://serpapi.com/search"
ENDPOINTS = ("search", "maps")
ENGINES = {"search": "google", "maps": "google_maps"}
# A search Google has no results for comes back as HTTP 200 with this in `error`: a valid, empty answer.
NO_RESULTS = "hasn't returned any results"
# Google Maps answers some queries with this every time (seen for days on end), while the web search for
# the same company works. Saved like an empty result, so the company isn't searched again on every run
# (2 searches each time); --older-than tries it again later.
MAPS_FAILED = "Failed to retrieve maps results"
FOLDER = "serpapi"
USER_AGENT = "geip-fetch/1.0"
KEY_ENV = "SERPAPI_API_KEY"
MAX_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_QUERIES = 50  # the free plan allows 50 searches an hour

log = logging.getLogger("fetch_serpapi")


class FetchError(Exception):
    """A search that failed. The message never contains the API key."""


class AccountError(FetchError):
    """SerpApi refused the key, or the hourly or monthly limit is reached: every other search would fail too."""


@dataclass(frozen=True)
class Company:
    pdl_id: str
    name: str
    country: str  # PDL's lowercase English name, e.g. "united kingdom"
    gl: str
    hl: str

    def query(self, endpoint: str) -> dict:
        """SerpApi parameters, without the key. Google Maps ignores gl: the country is in q instead."""
        country = self.country.title()
        if endpoint == "search":
            return {"engine": "google", "q": f'"{self.name}" {country}', "gl": self.gl, "hl": self.hl}
        return {"engine": "google_maps", "type": "search", "q": f"{self.name} {country}", "hl": self.hl}


def load_countries(path: Path = COUNTRIES) -> dict[str, tuple[str, str]]:
    with path.open(newline="", encoding="utf-8") as f:
        return {r["pdl_country"]: (r["gl"], r["hl"]) for r in csv.DictReader(f)}


def to_search(sources: Path, countries: dict[str, tuple[str, str]]) -> list[Company]:
    """Every company in datasources/pdl/companies.csv. Raises FetchError."""
    path = sources / fetch_pdl.FOLDER / fetch_pdl.FILENAME
    if not path.exists():
        raise FetchError(f"{path} does not exist: run fetch_pdl.py first")
    try:
        rows = fetch_pdl.read_companies(path)
    except fetch_pdl.FetchError as exc:
        raise FetchError(str(exc)) from None
    out = []
    for r in rows:
        country = r["country"].lower()
        if country not in countries:
            raise FetchError(f"{r['id']}: country {r['country']!r} is not in {COUNTRIES.name}")
        out.append(Company(r["id"], r["name"], country, *countries[country]))
    return out


def loaded_in_db(conn) -> dict[str, float]:
    """pdl_id -> when its older endpoint was last saved (epoch seconds), for companies with every endpoint
    loaded in raw.serpapi_results."""
    rows = conn.execute(
        """select pdl_id, extract(epoch from min(saved)) from (
               select r.pdl_id, r.endpoint, max(f.modified_at) as saved
               from raw.serpapi_results r join raw.files f using (file_id)
               where f.status = 'loaded' group by r.pdl_id, r.endpoint) e
           group by pdl_id having count(*) = %s""", (len(ENDPOINTS),)).fetchall()
    return {pdl_id: float(saved) for pdl_id, saved in rows}


def brief(exc: Exception) -> str:
    """An error message cut before any detail that may quote a company: "HTTP 400 Bad Request: ..." -> "HTTP 400 Bad Request"."""
    return re.split(r"[:(]", str(exc), maxsplit=1)[0].strip() or type(exc).__name__


def is_fresh(folder: Path, older_than_days: float | None, now: float) -> bool:
    """True if every endpoint's file is there and (with older_than_days) young enough."""
    files = [folder / f"{e}.json" for e in ENDPOINTS]
    if not all(f.exists() for f in files):
        return False
    if older_than_days is None:
        return True
    return all(now - f.stat().st_mtime < older_than_days * 86400 for f in files)


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "<api_key>") if key else text


def download(params: dict, key: str, attempts: int = 4, timeout: float = 60,
             session: requests.Session | None = None) -> bytes:
    """GET one search, retrying connection errors, timeouts and 5xx with backoff.

    Errors are raised without the request URL, which carries the key.
    """
    session = session or requests.Session()
    query = {**params, "api_key": key, "output": "json"}
    for attempt in range(1, attempts + 1):
        try:
            with session.get(URL, params=query, headers={"User-Agent": USER_AGENT},
                             timeout=timeout, stream=True) as resp:
                if resp.status_code >= 500:
                    err = f"HTTP {resp.status_code} {resp.reason}"
                elif resp.status_code in (401, 403, 429):  # bad key, or out of searches for the hour or month
                    raise AccountError(f"HTTP {resp.status_code} {resp.reason}: {_scrub(resp.text[:200], key)}")
                elif resp.status_code >= 400:  # bad query: won't fix itself
                    raise FetchError(f"HTTP {resp.status_code} {resp.reason}: {_scrub(resp.text[:200], key)}")
                else:
                    return _read_capped(resp).replace(key.encode(), b"<api_key>")
        except requests.exceptions.SSLError as exc:
            raise FetchError(f"SSL error: {type(exc).__name__}") from None
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
            err = type(exc).__name__  # str(exc) can include the URL, and so the key
        if attempt == attempts:
            raise FetchError(err)
        wait = 2 ** attempt
        log.warning("%s: %s, retrying in %ds (%d/%d)", URL, err, wait, attempt, attempts)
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


def check(blob: bytes, endpoint: str = "search") -> dict:
    try:
        doc = json.loads(blob)
    except ValueError:
        raise FetchError(f"response is not JSON ({blob[:80]!r})") from None
    if not isinstance(doc, dict):
        raise FetchError(f"response is not a JSON object ({blob[:80]!r})")
    error = doc.get("error")
    if endpoint == "maps" and error and MAPS_FAILED in str(error):
        log.warning("serpapi: Google Maps has no results for this query (%s); saved as empty", MAPS_FAILED)
        return doc
    if error and NO_RESULTS not in str(error):
        raise FetchError(f"SerpApi error: {str(error)[:200]}")
    return doc


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sources: Path = DEFAULT_SOURCES, key: str | None = None, *, force: bool = False,
          older_than_days: float | None = None, max_queries: int = DEFAULT_MAX_QUERIES,
          only: set[str] | None = None, session: requests.Session | None = None,
          loaded: dict[str, float] | None = None, redact: bool = False) -> dict[str, int]:
    """Search the companies that need it. Returns counts: searched, fresh, failed, over_budget.

    loaded: pdl_id -> when it was last searched, from the database (loaded_in_db); counts as searched
    like the files on disk. redact: log PDL ids only.
    """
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
        in_db = loaded is not None and c.pdl_id in loaded and (
            older_than_days is None or now - loaded[c.pdl_id] < older_than_days * 86400)
        who = c.pdl_id if redact else f"{c.pdl_id} ({c.name})"
        if not force and (in_db or is_fresh(folder, older_than_days, now)):
            counts["fresh"] += 1
            continue
        if spent + len(ENDPOINTS) > max_queries:
            counts["over_budget"] += 1
            continue
        try:
            blobs = {}
            for endpoint in ENDPOINTS:  # both or neither, so a company's two files are from the same run
                spent += 1
                blobs[endpoint] = download(c.query(endpoint), key, session=session)
                check(blobs[endpoint], endpoint)
        except AccountError:
            log.error("serpapi: stopped after %d searches; companies already saved are kept, and the next run "
                      "carries on from there", spent)
            raise
        except FetchError as exc:
            log.error("serpapi: %s: %s", who, brief(exc) if redact else exc)
            counts["failed"] += 1
            continue
        for endpoint, blob in blobs.items():
            write_atomic(folder / f"{endpoint}.json", blob)
        counts["searched"] += 1
        log.info("serpapi: %s saved", who)
    if counts["over_budget"]:
        log.warning("serpapi: %d companies not searched: --max-queries %d reached", counts["over_budget"], max_queries)
    log.info("serpapi: %d searched, %d already up to date, %d failed, %d searches used",
             counts["searched"], counts["fresh"], counts["failed"], spent)
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--force", action="store_true", help="search every company again")
    ap.add_argument("--older-than", type=float, metavar="DAYS",
                    help="search again companies whose results are older than DAYS days")
    ap.add_argument("--max-queries", type=int, default=DEFAULT_MAX_QUERIES,
                    help=f"most SerpApi searches to spend in this run (default {DEFAULT_MAX_QUERIES})")
    ap.add_argument("--only", action="append", metavar="PDL_ID", help="search only this company (repeatable)")
    ap.add_argument("--skip-loaded", action="store_true",
                    help="also skip companies already searched according to the database (DATABASE_URL)")
    ap.add_argument("--redact-logs", action="store_true", help="log PDL ids only: no names or error details")
    args = ap.parse_args(argv)

    try:  # pick up SERPAPI_API_KEY from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        loaded = None
        if args.skip_loaded:
            import ingest_wto

            with ingest_wto.connect() as conn:
                loaded = loaded_in_db(conn)
            log.info("serpapi: %d companies already searched according to the database", len(loaded))
        counts = fetch(args.sources, force=args.force, older_than_days=args.older_than,
                       max_queries=args.max_queries, only=set(args.only) if args.only else None,
                       loaded=loaded, redact=args.redact_logs)
    except FetchError as exc:
        log.error("serpapi: %s", brief(exc) if args.redact_logs else exc)
        return 1
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
