"""Download Eurostat datasets into datasources/eurostat/, one SDMX-CSV file per dataset.

tin00098      Individuals using the internet for selling goods or services (indic_is=I_IUSELL), as
              a percentage of all individuals (unit=PC_IND, ind_type=IND_TOTAL), 2014-2025.
isoc_bde15ag  Percentage of the ICT sector in gross value added: ICT total, ICT manufacturing and
              ICT services (nace_r2=ICT, C_ICT, G-U_ICT), 2014 onwards.
isoc_eb_ain2  Enterprises' use of artificial intelligence, % of enterprises with 10+ persons employed
              (size_emp=GE10, unit=PC_ENT) in all activities except agriculture, mining and finance
              (nace_r2=C10-S951_X_K): using at least one AI technology (E_AI_TANY), using AI for at
              least one purpose (E_AI_P1ANY), ever considered using AI (E_AI_EC), AI developed by
              own employees (E_AI_ADOWN). 2021 onwards (the survey skipped 2022).
lc_lci_lev    Hourly labour costs in information and communication (nace_r2=J), in euros (unit=EUR):
              total labour cost (lcstruct=D1_D4_MD5), wages and salaries (D11), non-wage costs
              (D12_D4_MD5), and the share of non-wage costs (D2-D4_MD5_RAT), which is a percentage
              although Eurostat files it under unit EUR. 2008, 2012 and 2016, then yearly from 2020.

All annual, for Denmark, Germany, Ireland, France, Italy, Poland, Sweden, Norway, Switzerland and
the United Kingdom (no EU aggregates: dbt has no ISO3 code for them). isoc_eb_ain2 has no data for
Switzerland or the UK, and asking for them is a 400, so it leaves them out. They come from the Eurostat
SDMX 3.0 dissemination API (no key needed), e.g.

    https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/tin00098/1.0/*.*.*.*.*
        ?c[freq]=A&c[indic_is]=I_IUSELL&c[unit]=PC_IND&c[ind_type]=IND_TOTAL
        &c[geo]=DK,DE,IE,FR,IT,PL,SE,NO,CH,UK&c[TIME_PERIOD]=2014,...,2025
        &compress=false&format=csvdata&formatVersion=2.0&lang=en&labels=name

and each response is saved, unchanged, to datasources/eurostat/<dataset>.csv. A file is replaced
only after its whole response has been downloaded and checked, so a failed download leaves the
previous file untouched; one dataset failing doesn't stop the others.

Usage:
    python fetch_eurostat.py                       # every dataset
    python fetch_eurostat.py --dataset isoc_bde15ag
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
BASE_URL = "https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT"
COUNTRIES = "DK,DE,IE,FR,IT,PL,SE,NO,CH,UK"
FORMAT = {"compress": "false", "format": "csvdata", "formatVersion": "2.0", "lang": "en", "labels": "name"}
FOLDER = "eurostat"
USER_AGENT = "geip-fetch/1.0"
MAX_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True)
class Dataset:
    code: str           # Eurostat dataset code, also the file name
    key: str            # SDMX key path, one * per dimension
    filters: dict       # c[...] filters, besides geo
    dimensions: tuple   # dimension columns besides freq and geo (codes, not the English labels)
    countries: str = COUNTRIES  # c[geo]; the dataset may not cover every country in COUNTRIES

    @property
    def url(self) -> str:
        return f"{BASE_URL}/{self.code}/1.0/{self.key}"

    @property
    def params(self) -> dict:
        return {**{f"c[{k}]": v for k, v in self.filters.items()}, "c[geo]": self.countries, **FORMAT}

    @property
    def filename(self) -> str:
        return f"{self.code}.csv"

    @property
    def required(self) -> tuple:
        """Columns every SDMX-CSV 2.0 response of this dataset must have."""
        return ("STRUCTURE_ID", "freq", *self.dimensions, "geo", "TIME_PERIOD", "OBS_VALUE")


DATASETS = {d.code: d for d in (
    Dataset(
        "tin00098", "*.*.*.*.*",
        {"freq": "A", "indic_is": "I_IUSELL", "unit": "PC_IND", "ind_type": "IND_TOTAL",
         "TIME_PERIOD": ",".join(str(y) for y in range(2014, 2026))},
        ("indic_is", "unit", "ind_type"),
    ),
    # Listing years the dataset doesn't have yet is a 400 here, so ask for 2014 onwards instead.
    Dataset(
        "isoc_bde15ag", "*.*.*",
        {"freq": "A", "nace_r2": "ICT,C_ICT,G-U_ICT", "TIME_PERIOD": "ge:2014"},
        ("nace_r2",),
    ),
    Dataset(
        "isoc_eb_ain2", "*.*.*.*.*.*",
        {"freq": "A", "size_emp": "GE10", "nace_r2": "C10-S951_X_K",
         "indic_is": "E_AI_TANY,E_AI_P1ANY,E_AI_EC,E_AI_ADOWN", "unit": "PC_ENT", "TIME_PERIOD": "ge:2021"},
        ("size_emp", "nace_r2", "indic_is", "unit"),
        countries="DK,DE,IE,FR,IT,PL,SE,NO",
    ),
    Dataset(
        "lc_lci_lev", "*.*.*.*.*",
        {"freq": "A", "unit": "EUR", "lcstruct": "D1_D4_MD5,D11,D12_D4_MD5,D2-D4_MD5_RAT", "nace_r2": "J",
         "TIME_PERIOD": "ge:2008"},
        ("unit", "lcstruct", "nace_r2"),
    ),
)}

log = logging.getLogger("fetch_eurostat")


class FetchError(Exception):
    """The download failed or does not look like the expected SDMX-CSV."""


def download(ds: Dataset, attempts: int = 4, timeout: float = 60, session: requests.Session | None = None) -> bytes:
    """GET one dataset, retrying connection errors, timeouts and 429/5xx with backoff."""
    session = session or requests.Session()
    for attempt in range(1, attempts + 1):
        try:
            with session.get(ds.url, params=ds.params, headers={"User-Agent": USER_AGENT},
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
        log.warning("%s: %s, retrying in %ds (%d/%d)", ds.url, err, wait, attempt, attempts)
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


def check(blob: bytes, ds: Dataset) -> list[list[str]]:
    """Parse the response as CSV and make sure it looks like SDMX-CSV with data rows."""
    try:
        rows = list(csv.reader(io.StringIO(blob.decode("utf-8-sig"), newline="")))
    except (UnicodeDecodeError, csv.Error) as exc:
        raise FetchError(f"response is not CSV ({blob[:80]!r})") from exc
    if not rows or not all(c in rows[0] for c in ds.required):
        raise FetchError(f"response is not SDMX-CSV with columns {', '.join(ds.required)} ({blob[:80]!r})")
    if len(rows) < 2:
        raise FetchError("response has no data rows")
    return rows


def write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.new")
    tmp.write_bytes(content)
    tmp.replace(path)


def fetch(sources: Path, ds: Dataset) -> Path:
    """Download one dataset to <sources>/eurostat/<dataset>.csv. Raises FetchError."""
    log.info("eurostat: downloading %s?%s", ds.url, "&".join(f"{k}={v}" for k, v in ds.params.items()))
    blob = download(ds)
    rows = check(blob, ds)
    path = sources / FOLDER / ds.filename
    write_atomic(path, blob)
    log.info("eurostat: saved %s (%d rows, %d bytes)", path, len(rows) - 1, len(blob))
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    ap.add_argument("--dataset", choices=DATASETS, action="append",
                    help="dataset to download (repeatable); default: all")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    failed = 0
    for code in args.dataset or DATASETS:
        try:
            fetch(args.sources, DATASETS[code])
        except FetchError as exc:
            log.error("eurostat %s: fetch failed, keeping existing file: %s", code, exc)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
