"""The new listings by sector (backend/regime/ipo_sentiment.py), run whole on a small EDGAR of the test's own (2026-12-25, its first tests).

The term has stood at one in the posterior since 2026-11-02 (S18 decides its weight); the shares are still fetched every morning, kept in the
trace and shown on the page. In June three faults at once gave "no listings" every day and it read as a quiet market."""
import json
import types
from datetime import date

import pandas as pd
import pytest
import requests

from backend.regime import ipo_sentiment as ipo

REF = date(2026, 12, 24)
SECTORS = {"Healthcare": {}, "Technology": {}, "Energy": {}, "Financials": {}}


def _hit(name, cik=None, fid="0000000009-26-000001"):
    return {"_id": fid, "_source": {"display_names": [name] if name else [], **({"ciks": [cik]} if cik else {})}}


@pytest.fixture
def edgar(monkeypatch, tmp_path):
    st = types.SimpleNamespace(asked=[], fail=0, hits={"S-1": [_hit(f"Co{i}", str(i)) for i in range(1, 5)], "S-1/A": [_hit("Co1", "1"), _hit(None)]},
                               company={1: ("2836", "AAA"), 2: ("7372", "BBB"), 3: ("2836", "OLD"), 4: ("6021", "BANK")}, first={"AAA": "2026-12-10", "BBB": "2026-12-20", "OLD": "2026-11-20", "BANK": "2026-12-15"})

    def get(url, params=None, headers=None, timeout=None):
        st.asked.append((url, params))
        r = requests.Response()
        r.status_code = 200
        if "search-index" in url:
            if st.fail:
                st.fail -= 1
                r.status_code = 503
            body = {"hits": {"hits": st.hits.get(params["forms"], []), "total": {"value": len(st.hits.get(params["forms"], []))}}}
        else:
            sic, ticker = st.company[int(url.split("CIK")[1].split(".")[0])]
            body = {"sic": sic, "tickers": [ticker] if ticker else [], "name": ticker}
        r._content = json.dumps(body).encode()
        return r
    monkeypatch.setattr(ipo.requests, "get", get)
    monkeypatch.setattr(ipo.time, "sleep", lambda s: None)
    monkeypatch.setattr(ipo.yahoo_bars, "download", lambda t, **k: pd.DataFrame({"Close": [1.0]}, index=[pd.Timestamp(st.first[t])]) if st.first.get(t) else pd.DataFrame())
    monkeypatch.setattr(ipo, "CACHE_PATH", tmp_path / "cache.json")
    monkeypatch.setattr(ipo, "HISTORY_PATH", tmp_path / "history.json")
    st.cache, st.history = tmp_path / "cache.json", tmp_path / "history.json"
    return st


def test_a_listing_counts_in_its_sector_and_only_when_it_is_new(edgar):
    r = ipo.IpoSentiment(SECTORS).compute(REF)
    assert {(x.ticker, x.sector) for x in r.listings} == {("AAA", "Healthcare"), ("BBB", "Technology")}      # OLD was listed before the window, a bank is no sector of ours
    assert r.total_ipos == 2 and not r.risk_off and r.ipo_counts == {"Healthcare": 1, "Technology": 1, "Energy": 0}
    assert r.ipo_shares == {"Healthcare": 0.4, "Technology": 0.4, "Energy": 0.2} and "Healthcare" in r.context
    n = len(edgar.asked)
    again = ipo.IpoSentiment(SECTORS).compute(REF)
    assert again.ipo_shares == r.ipo_shares and len(edgar.asked) == n and [x.ticker for x in again.listings] == [x.ticker for x in r.listings]
    assert json.loads(edgar.history.read_text()) == [{"date": "2026-12-24", "total_ipos": 2}]


def test_no_listing_is_neutral_and_a_silent_edgar_is_not_kept(edgar):
    edgar.first.clear()
    r = ipo.IpoSentiment(SECTORS).compute(REF)
    assert r.risk_off and set(r.ipo_shares.values()) == {0.3333} and "RISK-OFF" in r.context and edgar.cache.exists()
    edgar.cache.unlink()
    edgar.fail = 99
    r = ipo.IpoSentiment(SECTORS).compute(REF)
    assert r.total_ipos == 0 and not edgar.cache.exists()                                      # the morning's outage is not the day's answer


def test_a_stumble_is_tried_again(edgar):
    edgar.fail = 2
    assert ipo.IpoSentiment(SECTORS).compute(REF).total_ipos == 2


def test_the_company_is_found_by_its_own_number_then_by_the_filings(edgar):
    s = ipo.IpoSentiment(SECTORS)
    assert s._extract_cik("0001234567-23-000001", "x") == "0001234567"
    edgar.hits["S-1"] = [{"_source": {"entity_id": "77"}}]
    assert s._extract_cik("odd", "Some Co") == "0000000077"
    edgar.hits["S-1"] = []
    assert s._extract_cik("odd", "Some Co") is None
    edgar.fail = 1
    assert s._extract_cik("odd", "Some Co") is None
    assert ipo._entity_name({"display_names": ["A", "B"]}) == "A" and ipo._entity_name({}) == ""


def test_a_company_without_a_ticker_or_a_sic_is_left_out(edgar):
    edgar.company.update({1: ("", "AAA"), 2: ("7372", ""), 3: ("0", "OLD")})
    assert [c["ticker"] for c in ipo.IpoSentiment(SECTORS)._resolve_filings(edgar.hits["S-1"])] == ["BANK"]


def test_a_broken_file_is_read_as_none(edgar):
    s = ipo.IpoSentiment(SECTORS)
    edgar.cache.write_text("{")
    assert s._load_cache("2026-12-24") is None
    edgar.history.write_text("{")
    s._append_history(types.SimpleNamespace(date="2026-12-24", total_ipos=1))                  # logged, never raised
