"""Tests for fetch_firecrawl.py and the website details in marts.mart_leads.

No network: the Firecrawl session is faked. Database tests use the `conn` fixture from conftest.py and
run only when TEST_DATABASE_URL points at a disposable database.
"""

import json
import os
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_firecrawl  # noqa: E402
from conftest import DB_URL  # noqa: E402
from dbt_runner import build  # noqa: E402
from test_leads import ingest, leads, write_companies, write_serpapi  # noqa: E402

KEY = "fc-secret-123"
SITES = [fetch_firecrawl.Site("A1", "777 - bar restaurant", "https://www.777bar-restaurant.fr/"),
         fetch_firecrawl.Site("B2", "nordlys consulting aps", "https://nordlys.dk")]


def page(markdown="", links=(), status=200, url=None):
    return {"success": True, "data": {"markdown": markdown, "links": list(links),
                                      "metadata": {"statusCode": status, **({"url": url} if url else {})}}}


HOME = page("# 777 Bar\nWelcome", ["https://www.777bar-restaurant.fr/menu", "/contact/",
                                    "https://www.777bar-restaurant.fr/mentions-legales",
                                    "https://other.fr/contact", "https://www.facebook.com/777bar"])


class FakeResponse:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self.headers = status, headers or {}
        self._body = json.dumps(page()).encode() if body is None else (
            body if isinstance(body, bytes) else json.dumps(body).encode())
        self.text = self._body.decode(errors="replace")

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
    monkeypatch.setattr(fetch_firecrawl.time, "sleep", lambda _: None)


def fetch(tmp_path, session, sites=SITES, **kw):
    return fetch_firecrawl.fetch(sites, tmp_path, KEY, interval=0, session=session, **kw)


def saved(tmp_path, pdl_id):
    return json.loads((tmp_path / "firecrawl" / f"{pdl_id}.json").read_text())


def test_scrapes_the_home_page_and_its_contact_page(tmp_path):
    s = FakeSession(FakeResponse(body=HOME), FakeResponse(body=page("Tel: +33 4 11 22 33 44")))
    counts = fetch(tmp_path, s, SITES[:1])
    assert counts == {"scraped": 1, "fresh": 0, "failed": 0, "over_budget": 0}
    url, body, headers = s.calls[0]
    assert url == "https://api.firecrawl.dev/v2/scrape"
    assert body == {"url": "https://www.777bar-restaurant.fr/", "formats": ["markdown", "links"],
                    "onlyMainContent": False}
    assert headers["Authorization"] == f"Bearer {KEY}"
    assert s.calls[1][1]["url"] == "https://www.777bar-restaurant.fr/contact/"  # contact beats mentions légales
    doc = saved(tmp_path, "A1")
    assert doc["website"] == "https://www.777bar-restaurant.fr/"
    assert [p["page"] for p in doc["pages"]] == ["home", "contact"]


def test_contact_page_choice():
    home = "https://shop.de"
    assert fetch_firecrawl.contact_page(home, page(links=["https://shop.de/impressum", "https://shop.de/ueber-uns"])) \
        == "https://shop.de/impressum"
    assert fetch_firecrawl.contact_page(home, page(links=["https://other.de/kontakt", "https://shop.de/kontakt.pdf",
                                                          "mailto:info@shop.de"])) is None
    # The home page redirected: links are relative to where it ended up.
    assert fetch_firecrawl.contact_page(home, page(links=["kontakt"], url="https://www.shop.de/de/")) \
        == "https://www.shop.de/de/kontakt"


def test_a_site_that_is_down_is_saved_without_a_contact_page(tmp_path):
    s = FakeSession(FakeResponse(body=page(links=["/contact"], status=404)))
    assert fetch(tmp_path, s, SITES[:1])["scraped"] == 1 and len(s.calls) == 1
    assert saved(tmp_path, "A1")["pages"][0]["response"]["data"]["metadata"]["statusCode"] == 404


def test_skips_sites_already_scraped_unless_old_forced_or_the_website_changed(tmp_path):
    fetch(tmp_path, FakeSession())
    os.utime(tmp_path / "firecrawl" / "A1.json", (0, 0))  # 1970: very old
    assert fetch(tmp_path, FakeSession())["fresh"] == 2
    assert fetch(tmp_path, FakeSession(), older_than_days=90)["scraped"] == 1
    assert fetch(tmp_path, FakeSession(), force=True)["scraped"] == 2
    moved = [SITES[0], fetch_firecrawl.Site("B2", "nordlys consulting aps", "https://nordlys-consulting.dk")]
    assert fetch(tmp_path, FakeSession(), moved) == {"scraped": 1, "fresh": 1, "failed": 0, "over_budget": 0}
    assert saved(tmp_path, "B2")["website"] == "https://nordlys-consulting.dk"


def test_respects_max_pages_and_only(tmp_path):
    s = FakeSession()
    assert fetch(tmp_path, s, max_pages=2) == {"scraped": 1, "fresh": 0, "failed": 0, "over_budget": 1}
    assert fetch(tmp_path, FakeSession(), only={"B2"})["scraped"] == 1


def test_a_failed_site_saves_nothing_and_the_run_goes_on(tmp_path):
    s = FakeSession(FakeResponse(body=HOME), FakeResponse(408, {"success": False, "code": "SCRAPE_TIMEOUT"}))
    counts = fetch(tmp_path, s)
    assert counts["failed"] == 1 and counts["scraped"] == 1
    assert not (tmp_path / "firecrawl" / "A1.json").exists()
    assert (tmp_path / "firecrawl" / "B2.json").exists()


def test_out_of_credits_or_bad_key_stops_the_run_without_leaking_it(tmp_path):
    for status in (401, 402):
        s = FakeSession(FakeResponse(status, f'{{"error": "no credits for {KEY}"}}'.encode()))
        with pytest.raises(fetch_firecrawl.AccountError) as exc:
            fetch(tmp_path, s)
        assert KEY not in str(exc.value) and len(s.calls) == 1


def test_rate_limit_is_waited_out(tmp_path, monkeypatch):
    waits = []
    monkeypatch.setattr(fetch_firecrawl.time, "sleep", waits.append)
    s = FakeSession(FakeResponse(429, {"error": "Request rate limit exceeded."}, {"Retry-After": "90"}))
    assert fetch(tmp_path, s, SITES[1:])["scraped"] == 1
    assert 90 in waits and len(s.calls) == 2


def test_retries_5xx_and_connection_errors_then_gives_up(tmp_path):
    s = FakeSession(FakeResponse(503, b"x"), requests.ConnectionError(f"Bearer {KEY}"),
                    FakeResponse(500, b"x"), FakeResponse(502, b"x"))
    with pytest.raises(fetch_firecrawl.FetchError) as exc:
        fetch_firecrawl.Client(KEY, s, interval=0).scrape("https://x.fr")
    assert len(s.calls) == 4 and KEY not in str(exc.value)


def test_unsuccessful_or_non_json_answers_are_errors(tmp_path):
    for body in (b"<html>", {"success": False, "error": "nope"}):
        counts = fetch(tmp_path, FakeSession(default=FakeResponse(body=body)))
        assert counts["failed"] == 2
    assert not (tmp_path / "firecrawl").exists()


def test_missing_key(tmp_path, monkeypatch):
    monkeypatch.delenv(fetch_firecrawl.KEY_ENV, raising=False)
    with pytest.raises(fetch_firecrawl.FetchError, match="FIRECRAWL_API_KEY"):
        fetch_firecrawl.fetch(SITES, tmp_path)


# --------------------------------------------------------------------------- ingest + dbt


def write_firecrawl(sources: Path, pdl_id: str, website: str, *pages: dict) -> None:
    doc = {"website": website, "pages": [
        {"page": name, "url": website, "response": resp} for name, resp in zip(("home", "contact"), pages)]}
    p = sources / "firecrawl" / f"{pdl_id}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(doc))


def test_mart_leads_takes_details_from_the_website(conn, tmp_path):
    write_companies(tmp_path)
    write_serpapi(tmp_path)
    # A1's website (found on Google Maps, matched): a generic mailbox and a person's, a phone, Facebook.
    write_firecrawl(
        tmp_path, "A1", "https://www.777bar-restaurant.fr/",
        page("Bienvenue", ["https://www.facebook.com/sharer.php?u=x", "https://www.facebook.com/777bar/"]),
        page("Écrivez-nous: [contact@777bar-restaurant.fr](mailto:contact@777bar-restaurant.fr)\n"
             "Jean: jean.dupont@777bar-restaurant.fr\nTél. : +33 4 11 22 33 44\nHotel 12345678",
             ["tel:+33%204%2099%2088%2077"]))
    # C3: scraped for a website that is no longer the one shown (none now): ignored.
    write_firecrawl(tmp_path, "C3", "https://old-zebra.de", page("Telefon: +49 30 1234567",
                                                                 ["mailto:info@old-zebra.de"]))
    assert set(ingest(conn, tmp_path)) == {"loaded"}
    build(conn, DB_URL)
    got = leads(conn)

    a = got["A1"]
    assert a["generic_email"] == "contact@777bar-restaurant.fr"  # the site beats the Google snippet's info@
    assert a["facebook_url"] == "https://www.facebook.com/777bar/"  # not the share button
    assert a["phone"] == "+33 4 00 00 00"  # the matched Google Maps listing still comes first
    assert a["website_status"] == "up" and a["website_scraped_at"] is not None
    assert a["contact_channels"] == "phone, email, website, facebook" and a["match_confidence"] == "high"

    phones = {r[0] for r in conn.execute(
        "select value from staging.stg_firecrawl_contact where pdl_id = 'A1' and channel = 'phone'")}
    assert phones == {"+33 4 11 22 33 44", "+33 4 99 88 77"}  # not Hotel's number
    emails = {r[0] for r in conn.execute(
        "select value from staging.stg_firecrawl_contact where pdl_id = 'A1' and channel = 'email'")}
    assert emails == {"contact@777bar-restaurant.fr"}  # never a person's address

    c = got["C3"]
    assert not c["contactable"] and c["website_status"] is None and c["phone"] is None


def test_scrapes_already_in_the_database_are_skipped_and_logs_can_be_redacted(tmp_path, caplog):
    s = FakeSession(FakeResponse(400, b'{"error": "cannot scrape https://www.777bar-restaurant.fr/"}'))
    loaded = {"B2": ("https://nordlys.dk", 9e12)}
    counts = fetch(tmp_path, s, loaded=loaded, redact=True)
    assert counts == {"scraped": 0, "fresh": 1, "failed": 1, "over_budget": 0}
    assert "777" not in caplog.text and "A1: HTTP 400" in caplog.text
    moved = {"B2": ("https://old-nordlys.dk", 9e12)}  # scraped for another website: scrape again
    assert fetch(tmp_path, FakeSession(), SITES[1:], loaded=moved)["scraped"] == 1


def test_loaded_in_db_is_the_newest_scrape(conn, tmp_path):
    write_companies(tmp_path)
    write_firecrawl(tmp_path, "A1", "https://old.fr", page())
    os.utime(tmp_path / "firecrawl" / "A1.json", ns=(10**18, 10**18))
    ingest(conn, tmp_path)
    write_firecrawl(tmp_path, "A1", "https://new.fr", page())
    ingest(conn, tmp_path)
    assert fetch_firecrawl.loaded_in_db(conn)["A1"][0] == "https://new.fr"


DNS = {"success": False, "code": "SCRAPE_DNS_RESOLUTION_ERROR", "error": "DNS resolution failed"}


def test_a_domain_that_does_not_exist_is_saved_not_failed(tmp_path):
    s = FakeSession(FakeResponse(body=DNS))
    assert fetch(tmp_path, s, SITES[:1]) == {"scraped": 1, "fresh": 0, "failed": 0, "over_budget": 0}
    assert len(s.calls) == 1  # no contact page to look for
    assert saved(tmp_path, "A1")["pages"][0]["response"]["code"] == "SCRAPE_DNS_RESOLUTION_ERROR"


def test_social_pages_given_as_websites_and_dead_domains(conn, tmp_path):
    write_companies(tmp_path)
    for pid, search, maps in [
        # C3: Maps gives its Facebook page as the website, the knowledge panel linkedin.com.
        ("C3", {"knowledge_graph": {"title": "Zebra Tech", "website": "http://www.linkedin.com/"}},
         {"local_results": [{"position": 1, "title": "Zebra Tech", "website": "https://www.facebook.com/zebratech"}]}),
        # D4: a website with tracking parameters, whose domain no longer exists.
        ("D4", {"organic_results": []},
         {"local_results": [{"position": 1, "title": "Quiet Co", "phone": "+44 20 0000 0000",
                             "website": "https://quietco.co.uk/?utm_source=google&utm_medium=wix"}]}),
    ]:
        for endpoint, doc in (("search", search), ("maps", maps)):
            p = tmp_path / "serpapi" / pid / f"{endpoint}.json"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(doc))
    write_firecrawl(tmp_path, "D4", "https://quietco.co.uk/", DNS)
    ingest(conn, tmp_path)
    build(conn, DB_URL)
    got = leads(conn)

    c = got["C3"]
    assert c["found_website"] is None and c["facebook_url"] == "https://www.facebook.com/zebratech"
    assert c["contact_channels"] == "facebook" and c["match_confidence"] == "high"

    d = got["D4"]
    assert d["found_website"] == "https://quietco.co.uk/"
    assert d["website_status"] == "no such domain"
