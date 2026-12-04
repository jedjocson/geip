"""Tests for fetch_eurostat.py. No network: the requests session is faked."""

import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_eurostat  # noqa: E402

HEADER = ("STRUCTURE,STRUCTURE_ID,STRUCTURE_NAME,freq,Time frequency,indic_is,Information society indicator,"
          "unit,Unit of measure,ind_type,Individual type,geo,Geopolitical entity (reporting),TIME_PERIOD,Time,"
          "OBS_VALUE,Observation value,OBS_FLAG,Observation status (Flag) V2 structure,CONF_STATUS,"
          "Confidentiality status (flag)")
ROW = ("dataflow,ESTAT:TIN00098(1.0),Individuals using the internet for selling goods or services,A,Annual,"
       "I_IUSELL,Internet use: selling goods or services,PC_IND,Percentage of individuals,IND_TOTAL,"
       "All individuals,DK,Denmark,2024,,30.34,,,,,")
GOOD = f"{HEADER}\n{ROW}\n".encode()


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
    monkeypatch.setattr(fetch_eurostat.time, "sleep", lambda _: None)


def test_download_sends_query():
    s = FakeSession(FakeResponse())
    assert fetch_eurostat.download(session=s) == GOOD
    [(url, params)] = s.calls
    assert url == "https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/tin00098/1.0/*.*.*.*.*"
    assert params["c[geo]"] == "DK,DE,IE,FR,IT,PL,SE,NO,CH,UK"
    assert params["c[TIME_PERIOD]"] == "2014,2015,2016,2017,2018,2019,2020,2021,2022,2023,2024,2025"
    assert params["c[indic_is]"] == "I_IUSELL"
    assert params["format"] == "csvdata" and params["formatVersion"] == "2.0"


def test_download_retries_5xx_then_succeeds():
    s = FakeSession(FakeResponse(503), requests.ConnectionError("boom"), FakeResponse())
    assert fetch_eurostat.download(session=s) == GOOD
    assert len(s.calls) == 3


def test_download_does_not_retry_400():
    s = FakeSession(FakeResponse(400, b"<S:Fault>INVALID_QUERY_DIMENSION_VALUE</S:Fault>"))
    with pytest.raises(fetch_eurostat.FetchError, match="400"):
        fetch_eurostat.download(session=s)
    assert len(s.calls) == 1


def test_fetch_writes_file(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_eurostat, "download", lambda: GOOD)
    path = fetch_eurostat.fetch(tmp_path)
    assert path == tmp_path / "eurostat" / "tin00098.csv"
    assert path.read_bytes() == GOOD
    assert [p.name for p in path.parent.iterdir()] == ["tin00098.csv"]


@pytest.mark.parametrize("body", [b"<html>oops</html>", b"", f"{HEADER}\n".encode(), b"a,b\n1,2\n", b"\xff\xfe"])
def test_bad_response_keeps_existing_file(monkeypatch, tmp_path, body):
    monkeypatch.setattr(fetch_eurostat, "download", lambda: GOOD)
    path = fetch_eurostat.fetch(tmp_path)
    monkeypatch.setattr(fetch_eurostat, "download", lambda: body)
    with pytest.raises(fetch_eurostat.FetchError):
        fetch_eurostat.fetch(tmp_path)
    assert path.read_bytes() == GOOD
