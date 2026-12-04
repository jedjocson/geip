"""Download Eurostat dataset tin00098 into datasources/eurostat/.

Individuals using the internet for selling goods or services (indic_is=I_IUSELL), as a
percentage of all individuals (unit=PC_IND, ind_type=IND_TOTAL), annual, 2014-2025, for
Denmark, Germany, Ireland, France, Italy, Poland, Sweden, Norway, Switzerland and the
United Kingdom.

Calls the Eurostat SDMX 3.0 dissemination API (no key needed):

    https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/tin00098/1.0/*.*.*.*.*
        ?c[freq]=A&c[indic_is]=I_IUSELL&c[unit]=PC_IND&c[ind_type]=IND_TOTAL
        &c[geo]=DK,DE,IE,FR,IT,PL,SE,NO,CH,UK&c[TIME_PERIOD]=2014,...,2025
        &compress=false&format=csvdata&formatVersion=2.0&lang=en&labels=name

and saves the SDMX-CSV response, unchanged, to datasources/eurostat/tin00098.csv.
The file is replaced only after the whole response has been downloaded and checked,
so a failed download leaves the previous file untouched.

Usage:
    python fetch_eurostat.py
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
DATASET = "tin00098"
URL = f"https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/{DATASET}/1.0/*.*.*.*.*"
PARAMS = {
    "c[freq]": "A",
    "c[indic_is]": "I_IUSELL",
    "c[unit]": "PC_IND",
    "c[ind_type]": "IND_TOTAL",
    "c[geo]": "DK,DE,IE,FR,IT,PL,SE,NO,CH,UK",
    "c[TIME_PERIOD]": ",".join(str(y) for y in range(2014, 2026)),
    "compress": "false",
    "format": "csvdata",
    "formatVersion": "2.0",
    "lang": "en",
    "labels": "name",
}
FOLDER = "eurostat"
FILENAME = f"{DATASET}.csv"
USER_AGENT = "geip-fetch/1.0"
MAX_BYTES = 50 * 1024 * 1024
# Columns every SDMX-CSV 2.0 response of this dataset must have (codes, not the English labels).
REQUIRED = ("STRUCTURE_ID", "freq", "indic_is", "unit", "ind_type", "geo", "TIME_PERIOD", "OBS_VALUE")

log = logging.getLogger("fetch_eurostat")


class FetchError(Exception):
    """The download failed or does not look like the expected SDMX-CSV."""


def download(attempts: int = 4, timeout: float = 60, session: requests.Session | None = None) -> bytes:
    """GET the Eurostat data, retrying connection errors, timeouts and 429/5xx with backoff."""
    session = session or requests.Session()
    for attempt in range(1, attempts + 1):
        try:
            with session.get(URL, params=PARAMS, headers={"User-Agent": USER_AGENT},
                             timeout=timeout, stream=True) as resp:
                if resp.status_code == 429 or resp.status_code >= 500:
                    err = f"HTTP {resp.status_code} {resp.reason}"
                elif resp.status_code >= 400:  # bad query: won't fix itself
                    raise FetchError(f"HTTP {resp.status_code} {resp.reason}: {resp.text[:300]}")
                else:
                    return _read_capped(resp)
        except requests.exceptions.SSLError as exc:
            raise FetchError(f"SSL error: {exc}") from None
        except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError) as exc:
            err = f"{type(exc).__name__}: {exc}"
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


def check(blob: bytes) -> list[list[str]]:
    """Parse the response as CSV and make sure it looks like SDMX-CSV with data rows."""
    try:
        rows = list(csv.reader(io.StringIO(blob.decode("utf-8-sig"), newline="")))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise FetchError(f"response is not CSV ({blob[:80]!r})") from exc
    if not rows or not all(c in rows[0] for c in REQUIRED):
        raise FetchError(f"response is not SDMX-CSV with columns {', '.join(REQUIRED)} ({blob[:80]!r})")
    if len(rows) < 2:
        raise FetchError("response has no data rows")
    return rows


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sources: Path = DEFAULT_SOURCES) -> Path:
    log.info("eurostat: downloading %s?%s", URL, "&".join(f"{k}={v}" for k, v in PARAMS.items()))
    blob = download()
    rows = check(blob)
    path = sources / FOLDER / FILENAME
    write_atomic(path, blob)
    log.info("eurostat: saved %s (%d rows, %d bytes)", path, len(rows) - 1, len(blob))
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        fetch(args.sources)
    except FetchError as exc:
        log.error("eurostat: fetch failed, keeping existing file: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
