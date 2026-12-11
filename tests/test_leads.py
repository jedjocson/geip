"""Tests for the lead pipeline: linkedin_checks.py, fetch_serper.py, ingest_leads.py and marts.mart_leads.

No network: the Serper session is faked. Database tests use the `conn` fixture from conftest.py and
run only when TEST_DATABASE_URL points at a disposable database.
"""

import csv
import json
import os
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_pdl  # noqa: E402
import fetch_serper  # noqa: E402
import ingest_leads  # noqa: E402
import linkedin_checks  # noqa: E402
from conftest import DB_URL  # noqa: E402
from dbt_runner import build  # noqa: E402

KEY = "serper-secret-123"
HEADER = ["ID", "NAME", "WEBSITE", "LINKEDIN_URL", "INDUSTRY", "SIZE", "FOUNDED", "COUNTRY"]
COMPANIES = [
    ["A1", "777 - bar restaurant", "", "linkedin.com/company/777-bar", "restaurants", "1-10", "2024", "france"],
    ["B2", "nordlys consulting aps", "", "linkedin.com/company/nordlys", "consulting", "1-10", "2025", "denmark"],
    ["C3", "zebra tech", "", "linkedin.com/company/zebra-tech", "it", "11-50", "2024", "germany"],
    ["D4", "quiet co", "", "linkedin.com/company/quiet", "design", "1-10", "2024", "united kingdom"],
]


def write_companies(sources: Path, rows=COMPANIES) -> Path:
    path = sources / "pdl" / "companies.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(HEADER)
        w.writerows(rows)
    return path


def fill_checks(sources: Path, **pages) -> Path:
    """Sync the checklist, then set linkedin_page (and website_on_linkedin with 'exists:<url>')."""
    path = linkedin_checks.sync(sources)
    rows = linkedin_checks.read_csv(path)
    for r in rows:
        if r["pdl_id"] in pages:
            page, _, site = pages[r["pdl_id"]].partition(":")
            r.update(linkedin_page=page, website_on_linkedin=site, checked_by="jj", checked_at="2026-12-11")
    path.write_bytes(linkedin_checks.to_csv(rows))
    return path


# --------------------------------------------------------------------------- linkedin_checks


def test_sync_creates_checklist_with_clickable_links(tmp_path):
    write_companies(tmp_path)
    rows = linkedin_checks.read_csv(linkedin_checks.sync(tmp_path))
    assert [r["pdl_id"] for r in rows] == ["A1", "B2", "C3", "D4"]
    assert rows[0]["linkedin_url"] == "https://linkedin.com/company/777-bar"
    assert all(r["linkedin_page"] == "" for r in rows)


def test_sync_keeps_filled_rows_and_adds_new_companies(tmp_path):
    write_companies(tmp_path, COMPANIES[:2])
    fill_checks(tmp_path, A1="exists:https://777.fr")
    write_companies(tmp_path, COMPANIES[1:])  # A1 dropped out, C3 and D4 are new
    rows = {r["pdl_id"]: r for r in linkedin_checks.read_csv(linkedin_checks.sync(tmp_path))}
    assert set(rows) == {"A1", "B2", "C3", "D4"}
    assert rows["A1"]["linkedin_page"] == "exists" and rows["A1"]["website_on_linkedin"] == "https://777.fr"


def test_sync_does_not_rewrite_an_unchanged_checklist(tmp_path):
    write_companies(tmp_path)
    path = linkedin_checks.sync(tmp_path)
    os.utime(path, ns=(1, 1))
    linkedin_checks.sync(tmp_path)
    assert path.stat().st_mtime_ns == 1


def test_read_csv_accepts_spreadsheet_exports(tmp_path):
    path = tmp_path / "x.csv"
    path.write_bytes("﻿PDL_ID;Name;linkedin_page\nA1;café;Exists\n;;\n".encode())
    assert linkedin_checks.read_csv(path) == [{"pdl_id": "A1", "name": "café", "linkedin_page": "Exists"}]


@pytest.mark.parametrize("change, message", [
    ({"linkedin_page": "maybe"}, "linkedin_page must be"),
    ({"employees_on_linkedin": "about 5"}, "whole number"),
    ({"checked_at": "11/12/2026"}, "checked_at must look like"),
    ({"pdl_id": "B2"}, "appears twice"),
])
def test_validate_rejects_bad_rows(tmp_path, change, message):
    rows = [{"pdl_id": "A1"}, {"pdl_id": "B2"}]
    rows[0].update(change)
    with pytest.raises(linkedin_checks.ChecksError, match=message):
        linkedin_checks.validate(rows, tmp_path / "x.csv")


def test_fetch_pdl_main_updates_the_checklist(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_pdl, "fetch", lambda sources, query: write_companies(sources))
    monkeypatch.setattr(fetch_pdl, "load_dotenv", lambda *a, **k: None)
    assert fetch_pdl.main(["--sources", str(tmp_path)]) == 0
    assert (tmp_path / "pdl" / "linkedin_checks.csv").exists()


# --------------------------------------------------------------------------- fetch_serper


class FakeResponse:
    def __init__(self, status=200, body=b'{"organic": []}'):
        self.status_code, self.reason, self._body = status, "X", body
        self.text = body.decode(errors="replace")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, chunk_size):
        yield self._body


class FakeSession:
    def __init__(self, *responses, default=None):
        self.responses, self.calls, self.default = list(responses), [], default

    def post(self, url, json=None, headers=None, **_):
        self.calls.append((url, json, headers))
        r = self.responses.pop(0) if self.responses else (self.default or FakeResponse())
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(fetch_serper.time, "sleep", lambda _: None)


def test_fetch_searches_every_company_without_any_linkedin_check(tmp_path):
    write_companies(tmp_path)  # no linkedin_checks.csv at all
    s = FakeSession()
    counts = fetch_serper.fetch(tmp_path, KEY, session=s)
    assert counts == {"searched": 4, "fresh": 0, "failed": 0, "over_budget": 0}
    assert [(u, b) for u, b, _ in s.calls[:2]] == [
        ("https://google.serper.dev/search", {"q": '"777 - bar restaurant" France', "gl": "fr", "hl": "fr"}),
        ("https://google.serper.dev/places", {"q": "777 - bar restaurant France", "gl": "fr", "hl": "fr"}),
    ]
    assert s.calls[-1][1] == {"q": "quiet co United Kingdom", "gl": "gb", "hl": "en"}
    assert s.calls[0][2]["X-API-KEY"] == KEY
    assert (tmp_path / "serper" / "A1" / "search.json").read_bytes() == b'{"organic": []}'
    assert (tmp_path / "serper" / "D4" / "places.json").exists()


def test_fetch_ignores_the_linkedin_checklist(tmp_path):
    write_companies(tmp_path)
    fill_checks(tmp_path, A1="gone", B2="wrong_company")
    assert fetch_serper.fetch(tmp_path, KEY, session=FakeSession())["searched"] == 4


def test_fetch_rejects_a_country_without_a_google_country(tmp_path):
    write_companies(tmp_path, [COMPANIES[0][:7] + ["atlantis"]])
    with pytest.raises(fetch_serper.FetchError, match="atlantis"):
        fetch_serper.fetch(tmp_path, KEY, session=FakeSession())


def test_fetch_skips_companies_already_searched_unless_old_or_forced(tmp_path):
    write_companies(tmp_path)
    fetch_serper.fetch(tmp_path, KEY, session=FakeSession())
    for f in (tmp_path / "serper" / "A1").iterdir():
        os.utime(f, (0, 0))  # 1970: very old
    assert fetch_serper.fetch(tmp_path, KEY, session=FakeSession())["searched"] == 0
    assert fetch_serper.fetch(tmp_path, KEY, older_than_days=90, session=FakeSession())["searched"] == 1
    assert fetch_serper.fetch(tmp_path, KEY, force=True, session=FakeSession())["searched"] == 4


def test_fetch_respects_max_queries(tmp_path):
    write_companies(tmp_path)
    s = FakeSession()
    counts = fetch_serper.fetch(tmp_path, KEY, max_queries=5, session=s)
    assert counts["searched"] == 2 and counts["over_budget"] == 2
    assert len(s.calls) == 4


def test_failed_company_keeps_no_partial_files_and_run_goes_on(tmp_path):
    write_companies(tmp_path)
    s = FakeSession(FakeResponse(), FakeResponse(400, b"bad query"))
    counts = fetch_serper.fetch(tmp_path, KEY, session=s)
    assert counts["failed"] == 1 and counts["searched"] == 3
    assert not (tmp_path / "serper" / "A1").exists()
    assert (tmp_path / "serper" / "B2" / "places.json").exists()


def test_refused_key_stops_the_run_without_leaking_it(tmp_path):
    write_companies(tmp_path)
    s = FakeSession(FakeResponse(403, b'{"message": "Unauthorized."}'))
    with pytest.raises(fetch_serper.AccountError) as exc:
        fetch_serper.fetch(tmp_path, KEY, session=s)
    assert KEY not in str(exc.value)
    assert len(s.calls) == 1


def test_retries_5xx_and_connection_errors_then_gives_up(tmp_path):
    s = FakeSession(FakeResponse(503), requests.ConnectionError(f"x-api-key {KEY}"), FakeResponse(429),
                    FakeResponse(502))
    with pytest.raises(fetch_serper.FetchError) as exc:
        fetch_serper.download("search", {"q": "x"}, KEY, session=s)
    assert len(s.calls) == 4 and KEY not in str(exc.value)


def test_non_json_response_is_an_error(tmp_path):
    write_companies(tmp_path)
    counts = fetch_serper.fetch(tmp_path, KEY, session=FakeSession(default=FakeResponse(body=b"<html>")))
    assert counts["failed"] == 4 and not (tmp_path / "serper").exists()


def test_missing_key_or_checklist(tmp_path, monkeypatch):
    monkeypatch.delenv(fetch_serper.KEY_ENV, raising=False)
    with pytest.raises(fetch_serper.FetchError, match="SERPER_API_KEY"):
        fetch_serper.fetch(tmp_path)
    with pytest.raises(fetch_serper.FetchError, match="does not exist"):
        fetch_serper.fetch(tmp_path, KEY)


def test_every_pdl_country_in_the_query_has_a_google_country():
    countries = fetch_serper.load_countries()
    assert len(countries) == 10
    assert all(len(gl) == 2 and len(hl) == 2 for gl, hl in countries.values())


# --------------------------------------------------------------------------- ingest + dbt

# A1: Maps result names the company (phone, website, address), plus a generic and a personal email.
# B2: the first Maps result is another business (low), the web results have its Facebook page.
# C3: Google has nothing, but the (optional) LinkedIn check lists a website.  D4: not checked, not searched.
SEARCH = {
    "A1": {"organic": [
        {"position": 1, "title": "777 Bar Restaurant - Lyon", "link": "https://www.777bar-restaurant.fr/",
         "snippet": "Réservez: info@777bar-restaurant.fr ou jean.dupont@gmail.com"},
        {"position": 2, "title": "777 - Bar Restaurant | LinkedIn", "link": "https://fr.linkedin.com/company/777-bar",
         "snippet": "..."},
    ]},
    "B2": {"organic": [
        {"position": 1, "title": "Nordlys Consulting | Facebook", "link": "https://www.facebook.com/nordlyscons",
         "snippet": "Rådgivning i København"},
        {"position": 2, "title": "Nordlys - Wikipedia", "link": "https://da.wikipedia.org/wiki/Nordlys",
         "snippet": "Nordlys er et lysfænomen. kontakt@wiki.org"},
    ]},
    "C3": {"organic": []},
}
PLACES = {
    "A1": {"places": [
        {"position": 1, "title": "777 Bar Restaurant", "address": "1 Rue X, Lyon", "phoneNumber": "+33 4 00 00 00",
         "website": "https://www.777bar-restaurant.fr/", "cid": "123456"},
    ]},
    "B2": {"places": [
        {"position": 1, "title": "Café Hygge", "address": "Vej 2, København", "phoneNumber": "+45 11 22 33 44",
         "cid": "999"},
    ]},
    "C3": {"places": []},
}


def write_serper(sources: Path) -> None:
    for pid in SEARCH:
        for endpoint, docs in (("search", SEARCH), ("places", PLACES)):
            p = sources / "serper" / pid / f"{endpoint}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(docs[pid]))


def ingest(conn, sources: Path) -> list[str]:
    return [ingest_leads.load(conn, p) for p in ingest_leads.discover(sources)]


def leads(conn) -> dict[str, dict]:
    cur = conn.execute("select * from marts.mart_leads")
    cols = [c.name for c in cur.description]
    return {r[0]: dict(zip(cols, r)) for r in cur.fetchall()}


def test_discover_parses_every_lead_file(tmp_path):
    write_companies(tmp_path)
    fill_checks(tmp_path, A1="exists")
    write_serper(tmp_path)
    files = ingest_leads.discover(tmp_path)
    assert [f.source for f in files] == ["pdl", "linkedin_checks"] + ["serper"] * 6
    assert files[0].rows[0][:2] == ("A1", "777 - bar restaurant")


def test_parse_companies_rejects_duplicate_ids(tmp_path):
    path = write_companies(tmp_path, [COMPANIES[0], COMPANIES[0]])
    with pytest.raises(ValueError, match="twice"):
        ingest_leads.parse_companies(path)


def test_mart_leads(conn, tmp_path):
    write_companies(tmp_path)
    fill_checks(tmp_path, A1="exists", C3="exists:https://zebra.de")  # B2 found without a LinkedIn check
    write_serper(tmp_path)
    assert set(ingest(conn, tmp_path)) == {"loaded"}
    assert set(ingest(conn, tmp_path)) == {"skipped"}  # rerun loads nothing
    build(conn, DB_URL)
    got = leads(conn)

    a = got["A1"]
    assert a["linkedin_url"] == "https://linkedin.com/company/777-bar"
    assert a["country_code"] == "FRA" and a["linkedin_status"] == "exists"
    assert a["phone"] == "+33 4 00 00 00" and a["address"] == "1 Rue X, Lyon"
    assert a["maps_url"] == "https://maps.google.com/?cid=123456"
    assert a["found_website"] == "https://www.777bar-restaurant.fr/"
    assert a["generic_email"] == "info@777bar-restaurant.fr"  # the gmail address is a person's: never kept
    assert a["contact_channels"] == "phone, email, website"
    assert a["contactable"] and a["match_confidence"] == "high"
    assert a["searched_at"] is not None

    b = got["B2"]
    assert b["facebook_url"] == "https://www.facebook.com/nordlyscons"
    assert b["phone"] == "+45 11 22 33 44"  # first Maps result, another name: shown, but low
    assert b["generic_email"] is None  # the Wikipedia snippet doesn't mention the company
    assert b["contactable"] and b["match_confidence"] == "low"
    assert b["linkedin_status"] == "not checked" and b["linkedin_url"] == "https://linkedin.com/company/nordlys"

    c = got["C3"]  # Google found nothing, but LinkedIn lists a website
    assert c["found_website"] == "https://zebra.de" and c["contact_channels"] == "website"
    assert c["match_confidence"] == "high"

    d = got["D4"]
    assert d["linkedin_status"] == "not checked" and not d["contactable"] and d["match_confidence"] == "none"
    assert d["linkedin_url"] == "https://linkedin.com/company/quiet"


def test_newest_saved_checklist_wins_even_after_undoing_an_edit(conn, tmp_path):
    write_companies(tmp_path)
    path = fill_checks(tmp_path, A1="exists")
    original = path.read_bytes()
    os.utime(path, ns=(10**18, 10**18))
    ingest(conn, tmp_path)
    fill_checks(tmp_path, A1="gone")
    os.utime(path, ns=(2 * 10**18, 2 * 10**18))
    ingest(conn, tmp_path)
    path.write_bytes(original)  # undo the edit and save again
    os.utime(path, ns=(3 * 10**18, 3 * 10**18))
    assert "loaded" in ingest(conn, tmp_path)
    build(conn, DB_URL)
    assert leads(conn)["A1"]["linkedin_status"] == "exists"
