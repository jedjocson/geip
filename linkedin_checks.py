"""Keep datasources/pdl/linkedin_checks.csv in step with datasources/pdl/companies.csv.

Optional. LinkedIn can't be fetched automatically, but anyone who opens a company's LinkedIn page can
record what they saw in linkedin_checks.csv, and the Leads page shows it next to the search results. This script adds a row, with the check columns blank,
for every company in companies.csv that the checklist doesn't have yet. Rows already there are
never changed, so it is safe to run at any time; fetch_pdl.py runs it after every fetch. Companies
that dropped out of companies.csv keep their row.

Check columns (fill them in Excel, LibreOffice or Google Sheets and save as CSV):

    linkedin_page           exists | gone | wrong_company   (blank = not checked yet)
    website_on_linkedin     the website the page lists, if any
    last_activity           rough date of the latest post: 2026-11 or 2026-11-20
    employees_on_linkedin   a number, if the page shows one
    notes                   anything else; company facts only, no names of people
    checked_by              your initials
    checked_at              date of the check, 2026-12-11

Nothing depends on it: fetch_serpapi.py searches every company whether checked or not. A website listed
here beats any search result. Commas or semicolons as separators both work, so a spreadsheet saved with European regional settings is fine.

Usage:
    python linkedin_checks.py
"""

from __future__ import annotations

import argparse
import csv
import io
import logging
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_SOURCES = ROOT / "datasources"
FOLDER = "pdl"
COMPANIES = "companies.csv"
FILENAME = "linkedin_checks.csv"

ID_COLUMNS = ["pdl_id", "name", "country", "linkedin_url"]
CHECK_COLUMNS = ["linkedin_page", "website_on_linkedin", "last_activity", "employees_on_linkedin",
                 "notes", "checked_by", "checked_at"]
COLUMNS = ID_COLUMNS + CHECK_COLUMNS
PAGE_VALUES = {"", "exists", "gone", "wrong_company"}

log = logging.getLogger("linkedin_checks")


class ChecksError(Exception):
    """The checklist or the company list can't be read, or a row breaks the rules above."""


def read_csv(path: Path) -> list[dict[str, str]]:
    """Rows of a CSV with lowercase, stripped header names and stripped values.

    Accepts a UTF-8 byte-order mark and ';' as the separator, which spreadsheets add when saving.
    """
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ChecksError(f"cannot read {path}: {exc}") from None
    first = text.split("\n", 1)[0]
    delimiter = ";" if first.count(";") > first.count(",") else ","
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header = [h.strip().lower() for h in next(reader)]
    except StopIteration:
        raise ChecksError(f"{path} is empty") from None
    rows = []
    for line in reader:
        if not any(v.strip() for v in line):
            continue
        if len(line) > len(header):
            raise ChecksError(f"{path}: line {reader.line_num} has more fields than the header")
        rows.append({h: v.strip() for h, v in zip(header, line + [""] * (len(header) - len(line)))})
    return rows


def linkedin_url(raw: str) -> str:
    """PDL stores linkedin.com/company/x; give it a scheme so it is a clickable link."""
    raw = raw.strip()
    if not raw or re.match(r"(?i)^https?://", raw):
        return raw
    return "https://" + raw


def companies(path: Path) -> list[dict[str, str]]:
    rows = read_csv(path)
    for col in ("id", "name", "country", "linkedin_url"):
        if rows and col not in rows[0]:
            raise ChecksError(f"{path} has no {col} column")
    return rows


def validate(rows: list[dict[str, str]], path: Path) -> None:
    """Raise ChecksError if a row has a bad linkedin_page, employee count or date, or a repeated pdl_id."""
    seen = set()
    for i, r in enumerate(rows, start=2):
        if not r.get("pdl_id"):
            raise ChecksError(f"{path}: line {i} has no pdl_id")
        if r["pdl_id"] in seen:
            raise ChecksError(f"{path}: pdl_id {r['pdl_id']} appears twice")
        seen.add(r["pdl_id"])
        if r.get("linkedin_page", "").lower() not in PAGE_VALUES:
            raise ChecksError(f"{path}: line {i}: linkedin_page must be exists, gone or wrong_company, "
                              f"not {r['linkedin_page']!r}")
        if r.get("employees_on_linkedin") and not r["employees_on_linkedin"].isdigit():
            raise ChecksError(f"{path}: line {i}: employees_on_linkedin must be a whole number")
        for col in ("checked_at", "last_activity"):
            if r.get(col) and not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", r[col]):
                raise ChecksError(f"{path}: line {i}: {col} must look like 2026-11 or 2026-11-20, not {r[col]!r}")


def merge(existing: list[dict[str, str]], company_rows: list[dict[str, str]]) -> tuple[list[dict[str, str]], int]:
    """The checklist with a blank row added for each new company. Returns (rows, number added)."""
    have = {r["pdl_id"] for r in existing}
    out = [{c: r.get(c, "") for c in COLUMNS} for r in existing]
    added = 0
    for c in company_rows:
        if c["id"] in have:
            continue
        have.add(c["id"])
        out.append({"pdl_id": c["id"], "name": c["name"], "country": c["country"],
                    "linkedin_url": linkedin_url(c["linkedin_url"]), **{k: "" for k in CHECK_COLUMNS}})
        added += 1
    return out, added


def to_csv(rows: list[dict[str, str]]) -> bytes:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode("utf-8")


def sync(sources: Path = DEFAULT_SOURCES) -> Path:
    """Add new companies to the checklist (creating it if needed). Raises ChecksError."""
    folder = sources / FOLDER
    path = folder / FILENAME
    existing = read_csv(path) if path.exists() else []
    validate(existing, path)
    rows, added = merge(existing, companies(folder / COMPANIES))
    if added or not path.exists():
        tmp = path.with_name(f".{path.name}.new")
        tmp.write_bytes(to_csv(rows))
        tmp.replace(path)
    unchecked = sum(1 for r in rows if not r["linkedin_page"])
    log.info("linkedin checks: %s, %d new companies, %d of %d not checked yet", path, added, unchecked, len(rows))
    return path


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sources", type=Path, default=DEFAULT_SOURCES)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        sync(args.sources)
    except ChecksError as exc:
        log.error("linkedin checks: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
