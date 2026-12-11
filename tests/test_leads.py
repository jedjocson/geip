"""Tests for the lead pipeline: linkedin_checks.py, fetch_serpapi.py, ingest_leads.py and marts.mart_leads.

No network: the SerpApi session is faked. Database tests use the `conn` fixture from conftest.py and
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
import fetch_serpapi  # noqa: E402
import ingest_leads  # noqa: E402
import linkedin_checks  # noqa: E402
from conftest import DB_URL  # noqa: E402
from dbt_runner import build  # noqa: E402

KEY = "serpapi-secret-123"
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


# --------------------------------------------------------------------------- fetch_serpapi


class FakeResponse:
    def __init__(self, status=200, body=b'{"organic_results": []}'):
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

    def get(self, url, params=None, headers=None, **_):
        self.calls.append((url, params, headers))
        r = self.responses.pop(0) if self.responses else (self.default or FakeResponse())
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(fetch_serpapi.time, "sleep", lambda _: None)


def test_fetch_searches_every_company_without_any_linkedin_check(tmp_path):
    write_companies(tmp_path)  # no linkedin_checks.csv at all
    s = FakeSession()
    counts = fetch_serpapi.fetch(tmp_path, KEY, session=s)
    assert counts == {"searched": 4, "fresh": 0, "failed": 0, "over_budget": 0}
    auth = {"api_key": KEY, "output": "json"}
    assert [(u, p) for u, p, _ in s.calls[:2]] == [
        ("https://serpapi.com/search",
         {"engine": "google", "q": '"777 - bar restaurant" France', "gl": "fr", "hl": "fr", **auth}),
        ("https://serpapi.com/search",
         {"engine": "google_maps", "type": "search", "q": "777 - bar restaurant France", "hl": "fr", **auth}),
    ]
    assert s.calls[-2][1]["gl"] == "uk"  # D4, United Kingdom: SerpApi's code is uk, not gb
    assert (tmp_path / "serpapi" / "A1" / "search.json").read_bytes() == b'{"organic_results": []}'
    assert (tmp_path / "serpapi" / "D4" / "maps.json").exists()


def test_fetch_ignores_the_linkedin_checklist(tmp_path):
    write_companies(tmp_path)
    fill_checks(tmp_path, A1="gone", B2="wrong_company")
    assert fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession())["searched"] == 4


def test_fetch_rejects_a_country_without_a_google_country(tmp_path):
    write_companies(tmp_path, [COMPANIES[0][:7] + ["atlantis"]])
    with pytest.raises(fetch_serpapi.FetchError, match="atlantis"):
        fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession())


def test_fetch_skips_companies_already_searched_unless_old_or_forced(tmp_path):
    write_companies(tmp_path)
    fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession())
    for f in (tmp_path / "serpapi" / "A1").iterdir():
        os.utime(f, (0, 0))  # 1970: very old
    assert fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession())["searched"] == 0
    assert fetch_serpapi.fetch(tmp_path, KEY, older_than_days=90, session=FakeSession())["searched"] == 1
    assert fetch_serpapi.fetch(tmp_path, KEY, force=True, session=FakeSession())["searched"] == 4


def test_fetch_respects_max_queries(tmp_path):
    write_companies(tmp_path)
    s = FakeSession()
    counts = fetch_serpapi.fetch(tmp_path, KEY, max_queries=5, session=s)
    assert counts["searched"] == 2 and counts["over_budget"] == 2
    assert len(s.calls) == 4


def test_failed_company_keeps_no_partial_files_and_run_goes_on(tmp_path):
    write_companies(tmp_path)
    s = FakeSession(FakeResponse(), FakeResponse(400, b"bad query"))
    counts = fetch_serpapi.fetch(tmp_path, KEY, session=s)
    assert counts["failed"] == 1 and counts["searched"] == 3
    assert not (tmp_path / "serpapi" / "A1").exists()
    assert (tmp_path / "serpapi" / "B2" / "maps.json").exists()


def test_refused_key_stops_the_run_without_leaking_it(tmp_path):
    write_companies(tmp_path)
    s = FakeSession(FakeResponse(403, b'{"message": "Unauthorized."}'))
    with pytest.raises(fetch_serpapi.AccountError) as exc:
        fetch_serpapi.fetch(tmp_path, KEY, session=s)
    assert KEY not in str(exc.value)
    assert len(s.calls) == 1


def test_hourly_limit_stops_the_run_and_the_next_run_carries_on(tmp_path):
    write_companies(tmp_path)
    body = f'{{"error": "Your account has run out of searches. api_key={KEY}"}}'.encode()
    s = FakeSession(FakeResponse(), FakeResponse(), FakeResponse(429, body))
    with pytest.raises(fetch_serpapi.AccountError) as exc:
        fetch_serpapi.fetch(tmp_path, KEY, session=s)
    assert KEY not in str(exc.value) and len(s.calls) == 3  # no retries against a limit
    assert fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession()) == {
        "searched": 3, "fresh": 1, "failed": 0, "over_budget": 0}


def test_no_results_is_saved_but_other_serpapi_errors_fail(tmp_path):
    write_companies(tmp_path, COMPANIES[:2])
    empty = b'{"error": "Google hasn\'t returned any results for this query."}'
    s = FakeSession(FakeResponse(body=empty), FakeResponse(body=empty),
                    FakeResponse(body=b'{"error": "Unsupported `hl` parameter."}'))
    counts = fetch_serpapi.fetch(tmp_path, KEY, session=s)
    assert counts["searched"] == 1 and counts["failed"] == 1
    assert (tmp_path / "serpapi" / "A1" / "maps.json").read_bytes() == empty


def test_key_echoed_in_a_response_is_not_saved(tmp_path):
    write_companies(tmp_path, COMPANIES[:1])
    echo = json.dumps({"search_parameters": {"api_key": KEY}, "organic_results": []}).encode()
    fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession(default=FakeResponse(body=echo)))
    saved = (tmp_path / "serpapi" / "A1" / "search.json").read_text()
    assert KEY not in saved and json.loads(saved)["search_parameters"]["api_key"] == "<api_key>"


def test_retries_5xx_and_connection_errors_then_gives_up(tmp_path):
    s = FakeSession(FakeResponse(503), requests.ConnectionError(f"https://serpapi.com/search?api_key={KEY}"),
                    FakeResponse(500), FakeResponse(502))
    with pytest.raises(fetch_serpapi.FetchError) as exc:
        fetch_serpapi.download({"q": "x"}, KEY, session=s)
    assert len(s.calls) == 4 and KEY not in str(exc.value)


def test_non_json_response_is_an_error(tmp_path):
    write_companies(tmp_path)
    counts = fetch_serpapi.fetch(tmp_path, KEY, session=FakeSession(default=FakeResponse(body=b"<html>")))
    assert counts["failed"] == 4 and not (tmp_path / "serpapi").exists()


def test_missing_key_or_checklist(tmp_path, monkeypatch):
    monkeypatch.delenv(fetch_serpapi.KEY_ENV, raising=False)
    with pytest.raises(fetch_serpapi.FetchError, match="SERPAPI_API_KEY"):
        fetch_serpapi.fetch(tmp_path)
    with pytest.raises(fetch_serpapi.FetchError, match="does not exist"):
        fetch_serpapi.fetch(tmp_path, KEY)


def test_every_pdl_country_in_the_query_has_a_google_country():
    countries = fetch_serpapi.load_countries()
    assert len(countries) == 10
    assert all(len(gl) == 2 and len(hl) == 2 for gl, hl in countries.values())


# --------------------------------------------------------------------------- ingest + dbt

# A1: Maps result names the company (phone, website, address), plus a generic and a personal email.
# B2: the first Maps result is another business (low), the web results have its Facebook page.
# C3: Google has nothing, but the (optional) LinkedIn check lists a website.  D4: not checked, not searched.
SEARCH = {
    "A1": {"organic_results": [
        {"position": 1, "title": "777 Bar Restaurant - Lyon", "link": "https://www.777bar-restaurant.fr/",
         "snippet": "Réservez: info@777bar-restaurant.fr ou jean.dupont@gmail.com"},
        {"position": 2, "title": "777 - Bar Restaurant | LinkedIn", "link": "https://fr.linkedin.com/company/777-bar",
         "snippet": "..."},
    ]},
    "B2": {"organic_results": [
        {"position": 1, "title": "Nordlys Consulting | Facebook", "link": "https://www.facebook.com/nordlyscons",
         "snippet": "Rådgivning i København"},
        {"position": 2, "title": "Nordlys - Wikipedia", "link": "https://da.wikipedia.org/wiki/Nordlys",
         "snippet": "Nordlys er et lysfænomen. kontakt@wiki.org"},
    ]},
    "C3": {"organic_results": []},
}
MAPS = {
    # Google Maps went straight to one place: place_results instead of local_results.
    "A1": {"place_results": {"title": "777 Bar Restaurant", "address": "1 Rue X, Lyon", "phone": "+33 4 00 00 00",
                             "website": "https://www.777bar-restaurant.fr/", "data_cid": "123456"}},
    "B2": {"local_results": [
        {"position": 1, "title": "Café Hygge", "address": "Vej 2, København", "phone": "+45 11 22 33 44",
         "data_cid": "999"},
        {"position": 2, "title": "Bager Jensen", "phone": "+45 99 99 99 99"},
    ]},
    "C3": {"error": "Google hasn't returned any results for this query."},
}


def write_serpapi(sources: Path) -> None:
    for pid in SEARCH:
        for endpoint, docs in (("search", SEARCH), ("maps", MAPS)):
            p = sources / "serpapi" / pid / f"{endpoint}.json"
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
    write_serpapi(tmp_path)
    files = ingest_leads.discover(tmp_path)
    assert [f.source for f in files] == ["pdl", "linkedin_checks"] + ["serpapi"] * 6
    assert files[0].rows[0][:2] == ("A1", "777 - bar restaurant")


def test_parse_companies_rejects_duplicate_ids(tmp_path):
    path = write_companies(tmp_path, [COMPANIES[0], COMPANIES[0]])
    with pytest.raises(ValueError, match="twice"):
        ingest_leads.parse_companies(path)


def test_mart_leads(conn, tmp_path):
    write_companies(tmp_path)
    fill_checks(tmp_path, A1="exists", C3="exists:https://zebra.de")  # B2 found without a LinkedIn check
    write_serpapi(tmp_path)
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
