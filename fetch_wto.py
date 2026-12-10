"""Download WTO services imports (BaTiS indicator BAT_BV_M) into datasources/wto/.

Telecommunications, computer and information services (pc=SI) imported from the
world (p=000), the Philippines (608), India (356) and Viet Nam (704) by 10 EU countries
(Denmark, France, Germany, Ireland, Italy, Norway, Poland, Sweden, Switzerland, United Kingdom)
in million US dollars, for all available years.

Calls the WTO Timeseries API:

    https://api.wto.org/timeseries/v1/data?i=BAT_BV_M&r=208,250,276,372,380,578,616,752,756,826&p=000,608,356,704&pc=SI&ps=all&max=10000

and saves the JSON response, unchanged, to datasources/wto/BAT_BV_M.json.
The file is replaced only after the whole response has been downloaded and
parsed as JSON, so a failed download leaves the previous file untouched. The API
returns 500 rows unless asked for more, which would silently cut the 840 rows (10
reporters x 4 partners x 21 years) short; max=10000 leaves room to grow.

The API key is read from WTO_API_KEY (environment or .env) and sent as the
subscription-key query parameter. Get one at https://apiportal.wto.org/profile

Usage:
    python fetch_wto.py
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
URL = "https://api.wto.org/timeseries/v1/data"
PARAMS = {
    "i": "BAT_BV_M",
    "r": "208,250,276,372,380,578,616,752,756,826",
    "p": "000,608,356,704",  # World, Philippines, India, Viet Nam
    "pc": "SI",
    "ps": "all",
    "max": "10000",  # the API's default page is 500 rows
}
FOLDER = "wto"
FILENAME = "BAT_BV_M.json"
USER_AGENT = "geip-fetch/1.0"
KEY_ENV = "WTO_API_KEY"
MAX_BYTES = 50 * 1024 * 1024

log = logging.getLogger("fetch_wto")


class FetchError(Exception):
    """A download failure whose message never contains the API key."""


def download(key: str, attempts: int = 4, timeout: float = 60,
             session: requests.Session | None = None) -> bytes:
    """GET the WTO data, retrying connection errors, timeouts and 429/5xx with backoff.

    Errors are re-raised as FetchError without the request URL, which carries the key.
    """
    session = session or requests.Session()
    params = {**PARAMS, "subscription-key": key}
    for attempt in range(1, attempts + 1):
        try:
            with session.get(URL, params=params, headers={"User-Agent": USER_AGENT},
                             timeout=timeout, stream=True) as resp:
                if resp.status_code == 429 or resp.status_code >= 500:
                    err = f"HTTP {resp.status_code} {resp.reason}"
                elif resp.status_code >= 400:  # bad key, bad query: won't fix itself
                    raise FetchError(f"HTTP {resp.status_code} {resp.reason}: {resp.text[:200]}")
                else:
                    return _read_capped(resp)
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


def check(blob: bytes) -> dict:
    """Parse the response and make sure it looks like WTO timeseries data."""
    try:
        doc = json.loads(blob)
    except ValueError as exc:
        raise FetchError(f"response is not JSON ({blob[:80]!r})") from exc
    if not isinstance(doc, dict) or not isinstance(doc.get("Dataset"), list):
        raise FetchError(f"response has no 'Dataset' list ({blob[:80]!r})")
    if not doc["Dataset"]:
        raise FetchError("response 'Dataset' is empty")
    return doc


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sources: Path = DEFAULT_SOURCES, key: str | None = None) -> Path:
    key = key or os.environ.get(KEY_ENV, "").strip()
    if not key:
        raise FetchError(f"{KEY_ENV} is not set (see .env.example)")
    log.info("wto: downloading %s?%s", URL, "&".join(f"{k}={v}" for k, v in PARAMS.items()))
    blob = download(key)
    doc = check(blob)
    path = sources / FOLDER / FILENAME
    write_atomic(path, blob)
    log.info("wto: saved %s (%d rows, %d bytes)", path, len(doc["Dataset"]), len(blob))
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    args = ap.parse_args(argv)

    try:  # pick up WTO_API_KEY from .env; real environment variables win
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        fetch(args.sources)
    except FetchError as exc:
        log.error("wto: fetch failed, keeping existing file: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
