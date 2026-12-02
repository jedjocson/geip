"""Download FRED series into datasources/fred/, ready for ingest_fred.py.

The series list is dbt/seeds/fred_series.csv (series_id, country_code, indicator_code), so the
same file decides what is downloaded and how dbt maps it to countries and indicators.

For each series this calls two FRED API endpoints:

    https://api.stlouisfed.org/fred/series?series_id=<id>               title, units, frequency
    https://api.stlouisfed.org/fred/series/observations?series_id=<id>  every value

and saves both responses, unchanged, as datasources/fred/<id>.json:

    {"series": <series response>, "observations": <observations response>}

FRED stamps every response with today's date (realtime_start / realtime_end), so a file is
rewritten only when something other than those stamps changed. An unchanged series keeps
its file and its sha256, and ingest_fred.py skips it.

Needs FRED_API_KEY (free: https://fredaccount.stlouisfed.org/apikeys), set in the
environment or in .env.

Usage:
    python fetch_fred.py                       # every series in the seed
    python fetch_fred.py IRLTLT01USM156N       # only these series
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources" / "fred"
SERIES_FILE = ROOT / "dbt" / "seeds" / "fred_series.csv"
API = "https://api.stlouisfed.org/fred/"
USER_AGENT = "geip-fetch/1.0"
MAX_BYTES = 20 * 1024 * 1024  # a monthly series since 1950 is ~100 KB

log = logging.getLogger("fetch_fred")


class FredError(RuntimeError):
    """A FRED request failed. The message never contains the API key."""


def load_series(path: Path = SERIES_FILE) -> list[str]:
    with path.open(newline="") as f:
        return [row["series_id"].strip() for row in csv.DictReader(f) if row["series_id"].strip()]


def api_key() -> str:
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        raise FredError("FRED_API_KEY is not set (see .env.example)")
    return key


def get_json(endpoint: str, params: dict, key: str, attempts: int = 4, timeout: float = 60,
             session: requests.Session | None = None) -> dict:
    """GET a FRED endpoint as JSON, retrying connection errors, timeouts, 429 and 5xx."""
    session = session or requests.Session()
    query = {**params, "api_key": key, "file_type": "json"}
    url = API + endpoint
    for attempt in range(1, attempts + 1):
        try:
            resp = session.get(url, params=query, headers={"User-Agent": USER_AGENT}, timeout=timeout)
            if resp.status_code == 429 or resp.status_code >= 500:
                err = f"{resp.status_code} {resp.reason}"
            elif resp.status_code >= 400:  # bad series id, bad key: retrying won't help
                raise FredError(f"{endpoint} {params}: {resp.status_code} {_error_message(resp)}")
            else:
                if len(resp.content) > MAX_BYTES:
                    raise FredError(f"{endpoint} {params}: response larger than {MAX_BYTES} bytes")
                return resp.json()
        except (requests.ConnectionError, requests.Timeout) as exc:
            # requests puts the full URL, api_key included, into these messages.
            err = type(exc).__name__
        if attempt == attempts:
            raise FredError(f"{endpoint} {params}: {err}")
        wait = 2 ** attempt
        log.warning("%s %s: %s, retrying in %ds (%d/%d)", endpoint, params, err, wait, attempt, attempts)
        time.sleep(wait)
    raise AssertionError("unreachable")


def _error_message(resp: requests.Response) -> str:
    try:
        return str(resp.json().get("error_message", resp.reason))
    except ValueError:
        return resp.reason


def _without_stamps(obj):
    """obj minus every realtime_start / realtime_end, which FRED sets to today's date."""
    if isinstance(obj, dict):
        return {k: _without_stamps(v) for k, v in obj.items() if k not in ("realtime_start", "realtime_end")}
    if isinstance(obj, list):
        return [_without_stamps(v) for v in obj]
    return obj


def validate(series_id: str, payload: dict) -> None:
    seriess = payload["series"].get("seriess") or []
    if len(seriess) != 1 or seriess[0].get("id") != series_id:
        raise FredError(f"{series_id}: series response describes {[s.get('id') for s in seriess]}")
    obs = payload["observations"].get("observations")
    if not isinstance(obs, list) or not obs:
        raise FredError(f"{series_id}: no observations in response")


def save(path: Path, payload: dict) -> bool:
    """Write payload to path unless only the date stamps differ. Returns True if written."""
    if path.exists():
        try:
            if _without_stamps(json.loads(path.read_text())) == _without_stamps(payload):
                return False
        except ValueError:
            pass  # unreadable old file: replace it
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_text(json.dumps(payload, indent=1) + "\n")
    tmp.replace(path)
    return True


def fetch(series_id: str, sources: Path, key: str, session: requests.Session | None = None) -> bool:
    """Download one series. Returns True if its file changed."""
    params = {"series_id": series_id}
    payload = {
        "series": get_json("series", params, key, session=session),
        "observations": get_json("series/observations", params, key, session=session),
    }
    validate(series_id, payload)
    sources.mkdir(parents=True, exist_ok=True)
    changed = save(sources / f"{series_id}.json", payload)
    n = len(payload["observations"]["observations"])
    log.info("%s: %s (%d observations)", series_id, "saved" if changed else "unchanged", n)
    return changed


def fetch_all(sources: Path = DEFAULT_SOURCES, only: list[str] | None = None) -> int:
    """Fetch the selected series; returns the number that failed (their old files stay)."""
    known = load_series()
    names = only or known
    unknown = [n for n in names if n not in known]
    if unknown:
        raise SystemExit(f"unknown series {unknown}; add them to {SERIES_FILE.relative_to(ROOT)}")
    key = api_key()
    failures = 0
    with requests.Session() as session:
        for series_id in names:
            try:
                fetch(series_id, sources, key, session)
            except Exception as exc:
                failures += 1
                log.error("%s: fetch failed, keeping existing file: %s", series_id, exc)
    return failures


def load_env() -> None:
    try:  # pick up FRED_API_KEY etc. from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("series", nargs="*", help="subset of the seed's series ids (default: all)")
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    args = ap.parse_args(argv)
    load_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    return 1 if fetch_all(args.sources, args.series) else 0


if __name__ == "__main__":
    sys.exit(main())
