"""Scrape each lead's website (through Firecrawl) for a phone number, a generic email and social pages.

Reads the websites dbt found from the SerpApi results (marts.mart_leads.found_website, so run it after
fetch_serpapi.py, ingest_leads.py and dbt), and for each one scrapes, as markdown plus the page's links:

    home      the website as found
    contact   one contact page linked from it, if there is one on the same site: contact, kontakt,
              impressum, contatti, ... (German and Austrian sites must list a phone and email there)

as POST https://api.firecrawl.dev/v2/scrape, one Firecrawl credit per page (so at most two a company).
Both answers are saved together in datasources/firecrawl/<pdl_id>.json, with the website they are for:

    {"website": "<found_website>", "pages": [{"page": "home", "url": ..., "response": {...}}, ...]}

The contact details are picked out of the pages by dbt (stg_firecrawl_contact), not here. A site that
answers with an error page (404, 403, ...), or whose domain doesn't exist any more (Firecrawl's
SCRAPE_DNS_RESOLUTION_ERROR), is saved too: dbt reports it as the website's status.

A company whose file is there and is for its current website is skipped, so a rerun only scrapes what
is missing or whose website changed; pass --older-than 90 to scrape again files more than 90 days old,
or --force for all. --max-pages caps the credits one run can spend (default 200; the free plan has
1,000 a month). Requests are spaced --interval seconds apart (default 6.5: the free plan allows 10 a
minute), and a 429 is waited out and retried. The run carries on past a site that failed and exits 1
at the end if any did. A refused key or running out of credits stops the run; run it again later and
it picks up where it stopped.

The saved files on disk and, with --skip-loaded, the scrapes already in the database
(raw.firecrawl_results) both count, so it also works on a machine without the earlier files, such as the
GitHub Actions runner. --redact-logs logs companies by PDL id only, without names, URLs or Firecrawl's
error text (GitHub Actions logs of a public repository are public).

The API key is read from FIRECRAWL_API_KEY (environment or .env) and sent as a Bearer token. It never
appears in log or error messages. The database is read through DATABASE_URL, as for ingest_wto.py.

Usage:
    python fetch_firecrawl.py
    python fetch_firecrawl.py --older-than 90
    python fetch_firecrawl.py --only <pdl_id>
    python fetch_firecrawl.py --skip-loaded --redact-logs     # GitHub Actions
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
URL = "https://api.firecrawl.dev/v2/scrape"
FOLDER = "firecrawl"
USER_AGENT = "geip-fetch/1.0"
KEY_ENV = "FIRECRAWL_API_KEY"
MAX_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_PAGES = 200
DEFAULT_INTERVAL = 6.5  # seconds between requests: the free plan allows 10 scrapes a minute
PAGES = ("home", "contact")
# Unsuccessful answers that are a finding about the site, not a failure to retry: saved like a page.
SITE_GONE = {"SCRAPE_DNS_RESOLUTION_ERROR"}

# Contact pages, best first, matched against a link's path (lowercased). Same site only.
CONTACT_PATHS = [
    r"contact|kontakt|contatt|contacto|yhteys|nous-contacter|contactez|get-in-touch",
    r"impressum|imprint|mentions-legales|legal-notice|colophon|note-legali",
    r"about|uber-uns|ueber-uns|om-oss|om-os|chi-siamo|a-propos|qui-sommes-nous|o-nas|o-firmie",
]
SKIP_EXTENSIONS = re.compile(r"\.(pdf|jpe?g|png|gif|svg|webp|zip|docx?|xlsx?)$", re.I)

log = logging.getLogger("fetch_firecrawl")


class FetchError(Exception):
    """A scrape that failed. The message never contains the API key."""


class AccountError(FetchError):
    """Firecrawl refused the key, or the credits are used up: every other scrape would fail too."""


@dataclass(frozen=True)
class Site:
    pdl_id: str
    name: str
    website: str


def to_scrape(conn) -> list[Site]:
    """Every lead with a website found on Google, from marts.mart_leads."""
    try:
        rows = conn.execute(
            """select pdl_id, company_name, found_website from marts.mart_leads
               where found_website is not null order by pdl_id""").fetchall()
    except Exception as exc:
        raise FetchError(f"can't read marts.mart_leads ({type(exc).__name__}): run fetch_serpapi.py, "
                         "ingest_leads.py and dbt build --select +mart_leads first") from None
    return [Site(*r) for r in rows]


def loaded_in_db(conn) -> dict[str, tuple[str, float]]:
    """pdl_id -> (website, when saved as epoch seconds) of its newest scrape loaded in raw.firecrawl_results."""
    rows = conn.execute(
        """select distinct on (r.pdl_id) r.pdl_id, r.website, extract(epoch from f.modified_at)
           from raw.firecrawl_results r join raw.files f using (file_id)
           where f.status = 'loaded' order by r.pdl_id, f.modified_at desc, r.file_id desc""").fetchall()
    return {pdl_id: (website, float(saved)) for pdl_id, website, saved in rows}


def brief(exc: Exception) -> str:
    """An error message cut before any detail that may quote a site: "HTTP 408: {...}" -> "HTTP 408"."""
    return re.split(r"[:(]", str(exc), maxsplit=1)[0].strip() or type(exc).__name__


def host(url: str) -> str:
    h = (urlsplit(url if "://" in url else f"https://{url}").hostname or "").lower()
    return h.removeprefix("www.")


def contact_page(home_url: str, response: dict) -> str | None:
    """The best contact page linked from the home page, on the same site, or None."""
    data = response.get("data") or {}
    links = [l for l in (data.get("links") or []) if isinstance(l, str)]
    base = (data.get("metadata") or {}).get("url") or home_url  # where the home page redirected to
    seen = {home_url.rstrip("/"), base.rstrip("/")}
    for pattern in CONTACT_PATHS:
        for link in links:
            url = urljoin(base, link.strip()).split("#")[0]
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or host(url) not in (host(base), host(home_url)):
                continue
            if SKIP_EXTENSIONS.search(parts.path) or url.rstrip("/") in seen:
                continue
            if re.search(pattern, parts.path.lower()):
                return url
    return None


def is_fresh(path: Path, website: str, older_than_days: float | None, now: float) -> bool:
    """True if the saved file is for this website and (with older_than_days) young enough."""
    if not path.exists():
        return False
    try:
        if json.loads(path.read_bytes()).get("website") != website:
            return False
    except (ValueError, AttributeError):
        return False
    return older_than_days is None or now - path.stat().st_mtime < older_than_days * 86400


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "<api_key>") if key else text


class Client:
    """POSTs scrapes, spaced `interval` seconds apart, counting the credits spent."""

    def __init__(self, key: str, session: requests.Session | None = None, interval: float = DEFAULT_INTERVAL,
                 attempts: int = 4, timeout: float = 90, redact: bool = False):
        self.key, self.session, self.interval, self.redact = key, session or requests.Session(), interval, redact
        self.attempts, self.timeout = attempts, timeout
        self.spent, self._last = 0, 0.0

    def _wait(self) -> None:
        delay = self._last + self.interval - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        self._last = time.monotonic()

    def scrape(self, url: str) -> dict:
        """One page as markdown plus links. Retries 429, 5xx and connection errors. Raises FetchError."""
        body = {"url": url, "formats": ["markdown", "links"], "onlyMainContent": False}
        headers = {"Authorization": f"Bearer {self.key}", "User-Agent": USER_AGENT}
        for attempt in range(1, self.attempts + 1):
            self._wait()
            wait = 2 ** attempt
            try:
                with self.session.post(URL, json=body, headers=headers, timeout=self.timeout, stream=True) as resp:
                    detail = f"HTTP {resp.status_code}: {_scrub(resp.text[:200], self.key)}"
                    if resp.status_code == 429:  # too many a minute: wait it out
                        err = detail
                        wait = max(wait, _retry_after(resp), 60)
                    elif resp.status_code >= 500:
                        err = detail
                    elif resp.status_code in (401, 402):  # bad key, or out of credits
                        raise AccountError(detail)
                    elif resp.status_code >= 400:  # this page can't be scraped (bad URL, timed out, ...)
                        raise FetchError(detail)
                    else:
                        doc = _parse(_read_capped(resp).replace(self.key.encode(), b"<api_key>"))
                        self.spent += 1
                        return doc
            except requests.exceptions.SSLError as exc:
                raise FetchError(f"SSL error: {type(exc).__name__}") from None
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
                err = type(exc).__name__
            if attempt == self.attempts:
                raise FetchError(err)
            log.warning("firecrawl: %s: %s, retrying in %ds (%d/%d)", "page" if self.redact else url,
                        err.split(":")[0] if self.redact else err, wait, attempt, self.attempts)
            time.sleep(wait)
        raise AssertionError("unreachable")


def _retry_after(resp) -> int:
    try:
        return int(resp.headers.get("Retry-After", 0))
    except (TypeError, ValueError, AttributeError):
        return 0


def _read_capped(resp) -> bytes:
    chunks, size = [], 0
    for chunk in resp.iter_content(chunk_size=64 * 1024):
        size += len(chunk)
        if size > MAX_BYTES:
            raise FetchError(f"response larger than {MAX_BYTES} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _parse(blob: bytes) -> dict:
    """The answer as a dict: a page (success true), or a site that doesn't exist (SITE_GONE)."""
    try:
        doc = json.loads(blob)
    except ValueError:
        raise FetchError(f"response is not JSON ({blob[:80]!r})") from None
    if not isinstance(doc, dict):
        raise FetchError(f"unexpected response ({blob[:120]!r})")
    if doc.get("success") is False and doc.get("code") in SITE_GONE:
        return doc
    if doc.get("success") is not True or not isinstance(doc.get("data"), dict):
        code = doc.get("code")
        raise FetchError(f"unexpected response{f' {code}' if isinstance(code, str) else ''} ({blob[:120]!r})")
    return doc


def page_status(response: dict) -> int | None:
    status = ((response.get("data") or {}).get("metadata") or {}).get("statusCode")
    return status if isinstance(status, int) else None


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sites: list[Site], sources: Path = DEFAULT_SOURCES, key: str | None = None, *, force: bool = False,
          older_than_days: float | None = None, max_pages: int = DEFAULT_MAX_PAGES, only: set[str] | None = None,
          interval: float = DEFAULT_INTERVAL, session: requests.Session | None = None,
          loaded: dict[str, tuple[str, float]] | None = None, redact: bool = False) -> dict[str, int]:
    """Scrape the sites that need it. Returns counts: scraped, fresh, failed, over_budget.

    loaded: pdl_id -> (website, when) of the scrapes in the database (loaded_in_db); they count like the
    files on disk. redact: log PDL ids only.
    """
    key = key or os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise FetchError(f"{KEY_ENV} is not set (see .env.example)")
    if only:
        sites = [s for s in sites if s.pdl_id in only]
    client = Client(key, session, interval, redact=redact)
    now = time.time()
    counts = {"scraped": 0, "fresh": 0, "failed": 0, "over_budget": 0}
    for s in sites:
        path = sources / FOLDER / f"{s.pdl_id}.json"
        db = (loaded or {}).get(s.pdl_id)
        in_db = db is not None and db[0] == s.website and (
            older_than_days is None or now - db[1] < older_than_days * 86400)
        who = s.pdl_id if redact else f"{s.pdl_id} ({s.name}, {s.website})"
        if not force and (in_db or is_fresh(path, s.website, older_than_days, now)):
            counts["fresh"] += 1
            continue
        if client.spent + len(PAGES) > max_pages:
            counts["over_budget"] += 1
            continue
        try:  # both pages or neither, so the file is from one run
            home = client.scrape(s.website)
            pages = [{"page": "home", "url": s.website, "response": home}]
            status = page_status(home)
            contact = contact_page(s.website, home) if status is None or status < 400 else None
            if contact:
                pages.append({"page": "contact", "url": contact, "response": client.scrape(contact)})
        except AccountError:
            log.error("firecrawl: stopped after %d pages; sites already saved are kept, and the next run "
                      "carries on from there", client.spent)
            raise
        except FetchError as exc:
            log.error("firecrawl: %s: %s", who, brief(exc) if redact else exc)
            counts["failed"] += 1
            continue
        doc = {"website": s.website, "pages": pages}
        write_atomic(path, json.dumps(doc, ensure_ascii=False).encode())
        counts["scraped"] += 1
        log.info("firecrawl: %s saved: %s", who, ", ".join(p["page"] if redact else p["url"] for p in pages))
    if counts["over_budget"]:
        log.warning("firecrawl: %d sites not scraped: --max-pages %d reached", counts["over_budget"], max_pages)
    log.info("firecrawl: %d scraped, %d already up to date, %d failed, %d credits used",
             counts["scraped"], counts["fresh"], counts["failed"], client.spent)
    return counts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--force", action="store_true", help="scrape every site again")
    ap.add_argument("--older-than", type=float, metavar="DAYS", help="scrape again sites saved more than DAYS ago")
    ap.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES,
                    help=f"most Firecrawl credits (pages) to spend in this run (default {DEFAULT_MAX_PAGES})")
    ap.add_argument("--interval", type=float, default=DEFAULT_INTERVAL,
                    help=f"seconds between requests (default {DEFAULT_INTERVAL})")
    ap.add_argument("--only", action="append", metavar="PDL_ID", help="scrape only this company (repeatable)")
    ap.add_argument("--skip-loaded", action="store_true",
                    help="also skip sites already scraped according to the database")
    ap.add_argument("--redact-logs", action="store_true", help="log PDL ids only: no names, URLs or error details")
    args = ap.parse_args(argv)

    try:  # pick up FIRECRAWL_API_KEY and DATABASE_URL from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    import ingest_wto

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        with ingest_wto.connect() as conn:
            sites = to_scrape(conn)
            loaded = loaded_in_db(conn) if args.skip_loaded else None
        counts = fetch(sites, args.sources, force=args.force, older_than_days=args.older_than,
                       max_pages=args.max_pages, only=set(args.only) if args.only else None,
                       interval=args.interval, loaded=loaded, redact=args.redact_logs)
    except FetchError as exc:
        log.error("firecrawl: %s", brief(exc) if args.redact_logs else exc)
        return 1
    return 1 if counts["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
