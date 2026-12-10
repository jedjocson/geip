"""Tests for fetch_wto.py. No network: the requests session is faked."""

import json
import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_wto  # noqa: E402

KEY = "secret-key-123"
ROW = {"IndicatorCode": "BAT_BV_M", "ReportingEconomyCode": "372", "Year": 2025, "Value": 35349.0}
GOOD = json.dumps({"Dataset": [ROW]}).encode()


class FakeResponse:
    def __init__(self, status=200, body=GOOD):
        self.status_code, self.reason, self._body = status, "X", body
        self.text = body.decode(errors="replace")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def iter_content(self, chunk_size):
        yield self._body


class FakeSession:
    def __init__(self, *responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, **_):
        self.calls.append((url, params))
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(fetch_wto.time, "sleep", lambda _: None)


def test_download_sends_query_and_key():
    s = FakeSession(FakeResponse())
    assert fetch_wto.download(KEY, session=s) == GOOD
    [(url, params)] = s.calls
    assert url == "https://api.wto.org/timeseries/v1/data"
    assert params == {"i": "BAT_BV_M", "r": "208,250,276,372,380,578,616,752,756,826",
                      "p": "000,608,356,704", "pc": "SI", "ps": "all", "max": "10000",
                      "subscription-key": KEY}


def test_download_retries_5xx_then_succeeds():
    s = FakeSession(FakeResponse(503), requests.ConnectionError(f"...subscription-key={KEY}"), FakeResponse())
    assert fetch_wto.download(KEY, session=s) == GOOD
    assert len(s.calls) == 3


def test_download_errors_never_contain_key():
    s = FakeSession(*[requests.ConnectionError(f"https://api.wto.org/...?subscription-key={KEY}")] * 4)
    with pytest.raises(fetch_wto.FetchError) as exc:
        fetch_wto.download(KEY, session=s)
    assert KEY not in str(exc.value)


def test_download_does_not_retry_401():
    s = FakeSession(FakeResponse(401, b'{"message": "Access denied"}'))
    with pytest.raises(fetch_wto.FetchError, match="401"):
        fetch_wto.download(KEY, session=s)
    assert len(s.calls) == 1


def test_fetch_writes_file(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_wto, "download", lambda key: GOOD)
    path = fetch_wto.fetch(tmp_path, key=KEY)
    assert path == tmp_path / "wto" / "BAT_BV_M.json"
    assert path.read_bytes() == GOOD
    assert [p.name for p in path.parent.iterdir()] == ["BAT_BV_M.json"]


@pytest.mark.parametrize("body", [b"<html>oops</html>", b"[]", b'{"Dataset": []}', b'{"foo": 1}'])
def test_bad_response_keeps_existing_file(monkeypatch, tmp_path, body):
    monkeypatch.setattr(fetch_wto, "download", lambda key: GOOD)
    path = fetch_wto.fetch(tmp_path, key=KEY)
    monkeypatch.setattr(fetch_wto, "download", lambda key: body)
    with pytest.raises(fetch_wto.FetchError):
        fetch_wto.fetch(tmp_path, key=KEY)
    assert path.read_bytes() == GOOD


def test_missing_key(monkeypatch, tmp_path):
    monkeypatch.delenv("WTO_API_KEY", raising=False)
    with pytest.raises(fetch_wto.FetchError, match="WTO_API_KEY"):
        fetch_wto.fetch(tmp_path)
