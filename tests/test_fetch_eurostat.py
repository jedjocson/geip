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
TIN = fetch_eurostat.DATASETS["tin00098"]
ICT = fetch_eurostat.DATASETS["isoc_bde15ag"]
ICT_GOOD = (b"STRUCTURE,STRUCTURE_ID,STRUCTURE_NAME,freq,Time frequency,nace_r2,Statistical classification of "
            b"economic activities in the European Community (NACE Rev. 2),geo,Geopolitical entity (reporting),"
            b"TIME_PERIOD,Time,OBS_VALUE,Observation value,OBS_FLAG,Observation status (Flag) V2 structure,"
            b"CONF_STATUS,Confidentiality status (flag)\n"
            b"dataflow,ESTAT:ISOC_BDE15AG(1.0),Percentage of the ICT sector in Gross value added,A,Annual,ICT,"
            b"Information and Communication Technology - total,DK,Denmark,2023,,4.17,,,,,\n")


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
    assert fetch_eurostat.download(TIN, session=s) == GOOD
    [(url, params)] = s.calls
    assert url == "https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/tin00098/1.0/*.*.*.*.*"
    assert params["c[geo]"] == "DK,DE,IE,FR,IT,PL,SE,NO,CH,UK"
    assert params["c[TIME_PERIOD]"] == "2014,2015,2016,2017,2018,2019,2020,2021,2022,2023,2024,2025"
    assert params["c[indic_is]"] == "I_IUSELL"
    assert params["format"] == "csvdata" and params["formatVersion"] == "2.0"


def test_ict_gva_query():
    assert ICT.url == "https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/isoc_bde15ag/1.0/*.*.*"
    assert ICT.params["c[nace_r2]"] == "ICT,C_ICT,G-U_ICT"
    assert ICT.params["c[geo]"] == "DK,DE,IE,FR,IT,PL,SE,NO,CH,UK"  # no EU aggregates
    assert ICT.params["c[TIME_PERIOD]"] == "ge:2014"


def test_ai_query_leaves_out_countries_it_lacks():
    ai = fetch_eurostat.DATASETS["isoc_eb_ain2"]
    assert ai.url == "https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/isoc_eb_ain2/1.0/*.*.*.*.*.*"
    assert ai.params["c[geo]"] == "DK,DE,IE,FR,IT,PL,SE,NO"  # no CH or UK: the API rejects them
    assert ai.params["c[indic_is]"] == "E_AI_TANY,E_AI_P1ANY,E_AI_EC,E_AI_ADOWN"
    assert ai.params["c[size_emp]"] == "GE10" and ai.params["c[unit]"] == "PC_ENT"
    assert ai.required == ("STRUCTURE_ID", "freq", "size_emp", "nace_r2", "indic_is", "unit", "geo", "TIME_PERIOD", "OBS_VALUE")


def test_labour_cost_query():
    lci = fetch_eurostat.DATASETS["lc_lci_lev"]
    assert lci.url == "https://ec.europa.eu/eurostat/api/dissemination/sdmx/3.0/data/dataflow/ESTAT/lc_lci_lev/1.0/*.*.*.*.*"
    assert lci.params["c[geo]"] == "DK,DE,IE,FR,IT,PL,SE,NO,CH,UK"
    assert lci.params["c[lcstruct]"] == "D1_D4_MD5,D11,D12_D4_MD5,D2-D4_MD5_RAT"
    assert lci.params["c[nace_r2]"] == "J" and lci.params["c[unit]"] == "EUR"
    assert lci.required == ("STRUCTURE_ID", "freq", "unit", "lcstruct", "nace_r2", "geo", "TIME_PERIOD", "OBS_VALUE")


def test_download_retries_5xx_then_succeeds():
    s = FakeSession(FakeResponse(503), requests.ConnectionError("boom"), FakeResponse())
    assert fetch_eurostat.download(TIN, session=s) == GOOD
    assert len(s.calls) == 3


def test_download_does_not_retry_400():
    s = FakeSession(FakeResponse(400, b"<S:Fault>INVALID_QUERY_DIMENSION_VALUE</S:Fault>"))
    with pytest.raises(fetch_eurostat.FetchError, match="400"):
        fetch_eurostat.download(TIN, session=s)
    assert len(s.calls) == 1


def test_fetch_writes_file(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_eurostat, "download", lambda ds: GOOD)
    path = fetch_eurostat.fetch(tmp_path, TIN)
    assert path == tmp_path / "eurostat" / "tin00098.csv"
    assert path.read_bytes() == GOOD
    assert [p.name for p in path.parent.iterdir()] == ["tin00098.csv"]


def test_fetch_checks_the_datasets_own_dimensions(monkeypatch, tmp_path):
    monkeypatch.setattr(fetch_eurostat, "download", lambda ds: ICT_GOOD)
    assert fetch_eurostat.fetch(tmp_path, ICT).read_bytes() == ICT_GOOD
    with pytest.raises(fetch_eurostat.FetchError, match="indic_is"):  # right file, wrong dataset
        fetch_eurostat.fetch(tmp_path, TIN)


def test_main_fetches_every_dataset_even_if_one_fails(monkeypatch, tmp_path):
    def download(ds):
        if ds is TIN:
            raise fetch_eurostat.FetchError("HTTP 503")
        return ICT_GOOD

    monkeypatch.setattr(fetch_eurostat, "download", download)
    monkeypatch.setattr(fetch_eurostat, "DATASETS", {"tin00098": TIN, "isoc_bde15ag": ICT})
    assert fetch_eurostat.main(["--sources", str(tmp_path)]) == 1
    assert [p.name for p in (tmp_path / "eurostat").iterdir()] == ["isoc_bde15ag.csv"]


@pytest.mark.parametrize("body", [b"<html>oops</html>", b"", f"{HEADER}\n".encode(), b"a,b\n1,2\n", b"\xff\xfe"])
def test_bad_response_keeps_existing_file(monkeypatch, tmp_path, body):
    monkeypatch.setattr(fetch_eurostat, "download", lambda ds: GOOD)
    path = fetch_eurostat.fetch(tmp_path, TIN)
    monkeypatch.setattr(fetch_eurostat, "download", lambda ds: body)
    with pytest.raises(fetch_eurostat.FetchError):
        fetch_eurostat.fetch(tmp_path, TIN)
    assert path.read_bytes() == GOOD
