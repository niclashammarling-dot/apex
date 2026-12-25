"""S18 IPO inventory producer (2026-12-07): the IPO flag, the month listing and the issuer cache, on planted EDGAR
responses (no network)."""
import json

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "s18_inv", Path(__file__).resolve().parent.parent / "scripts" / "s18_ipo_inventory_2026_12.py")
inv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inv)


def test_an_issuer_with_a_periodic_report_before_its_first_424b4_is_a_follow_on():
    sub = {"forms": [("S-1", "2018-01-02"), ("424B4", "2018-02-01"), ("10-Q", "2018-05-01")]}
    assert inv.classify("2018-02-01", sub) == "ipo"
    sub["forms"].append(("10-K", "2017-03-01"))
    assert inv.classify("2018-02-01", sub) == "follow_on"
    assert inv.classify("2018-02-01", {"forms": [("20-F", "2016-04-01")]}) == "follow_on"


def test_months_run_from_2015_through_the_bound():
    ms = list(inv.months((2016, 2)))
    assert ms[0] == (2015, 1) and ms[-1] == (2016, 2) and len(ms) == 14
    assert next(inv.months((2016, 2), (2001, 1))) == (2001, 1)


def _hit(adsh, cik, sic, d, seq=1, form="424B4"):
    return {"_source": {"form": form, "sequence": seq, "ciks": [cik], "display_names": [f"Co {cik}"], "sics": [sic],
                        "file_date": d, "adsh": adsh}}


def test_a_month_pages_dedups_filings_and_refuses_a_lower_bound(tmp_path, monkeypatch):
    pages = [{"hits": {"total": {"value": 3, "relation": "eq"},
                       "hits": [_hit("a", "1", "2834", "2019-03-01"), _hit("a", "1", "2834", "2019-03-01", seq=2)]}},
             {"hits": {"total": {"value": 3, "relation": "eq"}, "hits": [_hit("b", "2", "6770", "2019-03-05")]}}]
    monkeypatch.setattr(inv, "_get", lambda url, params=None: pages.pop(0))
    got = inv.month_filings(2019, 3, tmp_path)
    assert [f["adsh"] for f in got["filings"]] == ["a", "b"]
    assert inv.month_filings(2019, 3, tmp_path) == got                # cached: no second fetch (pages is empty)
    monkeypatch.setattr(inv, "_get", lambda url, params=None: {"hits": {"total": {"value": 10000, "relation": "gte"},
                                                                         "hits": []}})
    try:
        inv.month_filings(2019, 4, tmp_path)
        raise AssertionError("a lower-bound total must refuse")
    except RuntimeError as e:
        assert "lower bound" in str(e)


def test_build_counts_ipos_spacs_and_survivors_and_keeps_unresolved(tmp_path, monkeypatch):
    months = {"2015-01": [{"cik": "1", "name": "Bio", "sic": "2834", "file_date": "2015-01-10", "adsh": "x1"},
                          {"cik": "2", "name": "Spac", "sic": "6770", "file_date": "2015-01-12", "adsh": "x2"},
                          {"cik": "3", "name": "Old", "sic": "7372", "file_date": "2015-01-15", "adsh": "x3"},
                          {"cik": "4", "name": "Gone", "sic": "2834", "file_date": "2015-01-20", "adsh": "x4"}]}
    monkeypatch.setattr(inv, "month_filings", lambda y, m, c: {"filings": months.get(f"{y}-{m:02d}", [])})
    subs = {"1": {"sic": "2834", "tickers": ["BIO"], "forms": [("424B4", "2015-01-10")]},
            "2": {"sic": "6770", "tickers": [], "forms": []},
            "3": {"sic": "7372", "tickers": ["OLD"], "forms": [("10-K", "2014-03-01")]}}

    def sub(cik, cache):
        if cik == "4":
            raise RuntimeError("404")
        return subs[cik]
    monkeypatch.setattr(inv, "submissions", sub)
    res = inv.build(tmp_path, (2015, 1))
    y = res["by_year"]["2015"]
    assert (y["ipo"], y["spac"], y["follow_on"]) == (1, 1, 1)
    assert y["ipo_not_listed_now"] == 0 and len(res["unresolved_issuers"]) == 1
    assert json.dumps(res)                                              # serialisable


class _Resp:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise inv.requests.HTTPError(str(self.status_code))

    def json(self):
        return self._body


def test_get_backs_off_on_a_rate_limit_and_raises_after_the_last_try(monkeypatch):
    monkeypatch.setattr(inv.time, "sleep", lambda s: None)
    monkeypatch.setenv("SEC_CONTACT", "somebody@example.com")
    seq, sent = [_Resp(429), _Resp(200, {"ok": 1})], []
    monkeypatch.setattr(inv.requests, "get", lambda *a, **k: sent.append(k["headers"]) or seq.pop(0))
    assert inv._get("u") == {"ok": 1}
    assert sent[0]["User-Agent"] == "apex-research somebody@example.com"          # the address made for APEX and no other (R240 b)
    monkeypatch.setattr(inv.requests, "get", lambda *a, **k: _Resp(503))
    try:
        inv._get("u", tries=2)
        raise AssertionError("a persistent 503 must raise")
    except inv.requests.HTTPError:
        pass


def test_submissions_reads_older_pages_and_caches(tmp_path, monkeypatch):
    calls = []

    def get(url, params=None):
        calls.append(url)
        if "submissions-" not in url:
            return {"sic": "2834", "name": "Bio", "tickers": [],
                    "filings": {"recent": {"form": ["424B4"], "filingDate": ["2016-05-01"]},
                                "files": [{"name": "CIK0000000001-submissions-001.json"}]}}
        return {"form": ["S-1"], "filingDate": ["2016-01-01"]}
    monkeypatch.setattr(inv, "_get", get)
    s = inv.submissions("1", tmp_path)
    assert s["forms"] == [["424B4", "2016-05-01"], ["S-1", "2016-01-01"]] or \
        [tuple(f) for f in s["forms"]] == [("424B4", "2016-05-01"), ("S-1", "2016-01-01")]
    assert inv.submissions("1", tmp_path)["sic"] == "2834" and len(calls) == 2      # second read from the cache


def test_main_refuses_without_an_outdir_and_writes_the_inventory(tmp_path, monkeypatch):
    assert inv.main([]) == 2
    monkeypatch.setattr(inv, "build", lambda out, through, since: {
        "producer": {"through": f"{through[0]}-{through[1]:02d}", "since": since}, "failed_months": [], "unresolved_issuers": [],
        "issuers": 0, "by_year": {}})
    assert inv.main([str(tmp_path), "--through", "2015-03"]) == 0
    assert json.loads((tmp_path / "inventory.json").read_text())["producer"] == {"through": "2015-03", "since": None}
    assert inv.main([str(tmp_path), "--since", "2001-01", "--through", "2015-03"]) == 0
    assert json.loads((tmp_path / "inventory.json").read_text())["producer"]["since"] == [2001, 1]
