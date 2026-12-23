"""S3: the days around a report, as trades (vault 2026-12-23-apex-s3-the-days-around-a-report-as-trades-preregistration.md;
backend/backtest/around_reports_2026_12.py): when a report is known, and each read against an answer that is known."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import around_reports_2026_12 as a

DAYS = a.sessions()


def _page(rows):
    return {"form": [r[0] for r in rows], "items": [r[1] for r in rows], "acceptanceDateTime": [r[2] for r in rows]}


# ── the reports ───────────────────────────────────────────────────────────────

def test_only_filings_of_results_are_taken():
    page = _page([("8-K", "2.02,9.01", "2026-10-20T10:57:06.000Z"), ("8-K", "5.02", "2026-10-01T10:00:00.000Z"), ("10-Q", "", "2026-10-22T10:00:00.000Z"), ("8-K", None, "2026-09-01T10:00:00.000Z"),
                  ("8-K", "7.01,2.02", "2026-07-20T20:05:00.000Z")])
    assert a.results(page) == ["2026-10-20T10:57:06.000Z", "2026-07-20T20:05:00.000Z"]


def test_the_session_that_answers_is_the_days_own_before_the_close_and_the_next_after_it():
    assert a.reaction("2026-10-20T10:57:06.000Z", DAYS) == "2026-10-20"                          # 06:57 in New York
    assert a.reaction("2026-07-20T20:05:00.000Z", DAYS) == "2026-07-21" and a.reaction("2026-07-20T19:59:00.000Z", DAYS) == "2026-07-20"
    assert a.reaction("2026-01-30T21:30:00.000Z", DAYS) == "2026-02-02"                          # a Friday evening, winter time
    assert a.reaction("2025-07-04T14:00:00.000Z", DAYS) == "2025-07-07"                          # a holiday
    assert a.apart(["2026-02-02", "2026-02-05", "2026-02-02", "2026-04-28"]) == ["2026-02-02", "2026-04-28"]


def test_the_fetch_reads_older_pages_as_far_back_as_needed_and_asks_once(tmp_path):
    asked = []

    def get(url):
        asked.append(url.rsplit("/", 1)[1])
        if "submissions-00" in url:
            return _page([("8-K", "2.02", "2015-04-20T11:00:00.000Z")])
        return {"name": "X", "filings": {"recent": _page([("8-K", "2.02", "2026-04-20T11:00:00.000Z")]),
                                         "files": [{"name": "CIK7-submissions-001.json", "filingTo": "2017-01-01"}, {"name": "CIK7-submissions-002.json", "filingTo": "2009-01-01"}]}}
    assert a.fetch(tmp_path / "f", {"XYZ": 7}, get, 0, print) == 1 and asked == ["CIK0000000007.json", "CIK7-submissions-001.json"]
    assert a.fetch(tmp_path / "f", {"XYZ": 7}, get, 0, print) == 0 and a.events_of(tmp_path / "f", DAYS) == {"XYZ": ["2015-04-20", "2026-04-20"]}


def test_the_sec_is_asked_with_a_limit_and_a_name_that_is_nobodys(monkeypatch):
    import requests
    asked = []

    class Page:
        def raise_for_status(self):
            if len(asked) > 1:
                raise requests.HTTPError("403")

        def json(self):
            return {"a": 1}
    monkeypatch.setattr(requests, "get", lambda url, headers, timeout: asked.append((headers["User-Agent"], timeout)) or Page())
    assert a.ask("u") == {"a": 1} and asked == [("apex-research-probe/1.0", (5, 30))]
    with pytest.raises(requests.HTTPError):
        a.ask("u")


def test_our_own_reports_are_the_earnings_cells(tmp_path):
    f = tmp_path / "r.json"
    f.write_text(json.dumps({"reports": {"RTX": [{"day": "2012-01-25", "when": "bmo"}, {"day": "2026-01-27", "when": "bmo"}, {"day": "2026-04-21", "when": "amc"}, {"day": "2026-07-25", "when": "untimed"}]}}))
    assert a.ours_of(f, DAYS) == {"RTX": ["2026-01-27", "2026-04-22", "2026-07-27"]}


# ── what is known on a day ────────────────────────────────────────────────────

def _trades(rows):
    return pd.DataFrame([(d, t, 0.01, why, n) for d, t, why, n in rows], columns=["date", "ticker", "pnl", "reason", "hold"])


def test_where_a_day_stands_between_two_reports():
    events = {"RTX": ["2024-01-23", "2024-04-23", "2025-01-28", "2025-04-22"], "OLD": ["2016-01-05"], "NEW": []}
    t = _trades([("2025-01-13", "RTX", "TP", 3), ("2025-01-28", "RTX", "TP", 3), ("2025-01-29", "RTX", "SL", 80), ("2025-04-21", "RTX", "TP", 1), ("2025-01-29", "OLD", "TP", 3), ("2025-01-29", "NEW", "TP", 3), ("2025-01-29", "RTX", "END", 3)])
    d = a.around(t, events, DAYS).set_index("date")
    assert list(d["ticker"]) == ["RTX"] * 4                                                      # a name whose last report is years old, or that has none, is not compared
    x = d.loc["2025-01-13"]
    assert (x["expected in"], x["real in"], x["days since"]) == (8, 15, 265) and a.near(d, "expected in").loc["2025-01-13"] and not a.near(d, "real in").loc["2025-01-13"]
    assert d.loc["2025-01-28", "since"] == 0 and d.loc["2025-01-29", "since"] == 1 and d.loc["2025-04-21", "real in"] == 1


def test_the_reaction_is_past_the_markets_and_a_trade_is_sold_the_close_before(monkeypatch):
    days = DAYS[2500:2520]
    close = pd.DataFrame({"RTX": [100.0] * 20}, index=days)
    close.loc[days[10]:, "RTX"] = 110.0
    close.loc[days[9], "RTX"] = 104.0
    spy = pd.Series([50.0] * 10 + [51.0] * 10, index=days)
    d = pd.DataFrame({"ticker": ["RTX", "RTX", "RTX", "GONE"], "k": [5, 5, 12, 5], "hold": [5, 4, 3, 9], "last": [np.nan, np.nan, 10, np.nan], "next": [10, 10, np.nan, 10], "pnl": 0.1})
    r = a.with_reactions(d, close, spy, days)
    assert r["reaction"].tolist()[2] == pytest.approx(110 / 104 - 1 - 0.02) and r["early"].tolist()[0] == pytest.approx(0.04)
    assert np.isnan(r["early"].tolist()[1:]).all()                                              # out the day before by itself, no report ahead, no prices


# ── the reads ─────────────────────────────────────────────────────────────────

def _table(gain, seed=1, names=24):
    rng = np.random.default_rng(seed)
    days = [d for d in DAYS if "2017-01-04" <= d <= a.LAST][::5]
    d = pd.DataFrame([(day, f"N{k:02d}") for day in days for k in range(names)], columns=["date", "ticker"])
    d["expected in"], d["since"], d["reaction"] = rng.integers(0, 90, len(d)).astype(float), rng.integers(0, 60, len(d)).astype(float), rng.normal(0, 0.05, len(d))
    d["real in"] = d["expected in"] + rng.integers(-3, 4, len(d))
    d["pnl"] = rng.normal(0.004, 0.03, len(d)) + np.where(d["expected in"].between(3, 14), gain, 0.0)
    d["early"] = np.where(rng.random(len(d)) < 0.2, d["pnl"] * 0.2 + 0.002, np.nan)
    for k in (*a.dr.LOOKS, "volatility"):
        d[k] = rng.normal(0, 1, len(d))
    return d


def test_a_rise_before_the_report_is_seen_there_and_nowhere_else():
    r = a.of_list(_table(0.01))
    before = r["before: expected in 3 to 14 days"]
    assert before["gain a trade"] == pytest.approx(0.01, abs=0.003) and before["odds of 100"] >= 99 and abs(r["after a rise"]["gain a trade"]) < 0.004 and abs(r["after a fall"]["gain a trade"]) < 0.004
    assert r["beside: before, price's looks taken out"]["gain a trade"] == pytest.approx(0.01, abs=0.003) and 0.004 < r["beside: before the real day"]["gain a trade"] < before["gain a trade"]
    assert r["how far off the expected day is, in days"] == {"the middle": 2.0, "nine of ten within": 3.0} and min(before["by year"]) == "2017"


def test_selling_before_is_read_trade_by_trade_with_both_tails():
    r = a.of_list(_table(0.0))["sold before the report"]
    assert r["sold before"]["worst twentieth"] > r["as they went"]["worst twentieth"] and r["of all trades"] == pytest.approx(0.2, abs=0.02) and abs(r["gain a trade"]) < 0.003


def test_the_two_rules_in_shadow_are_read_against_the_names_in_neither():
    d = _table(0.0)
    d["k"], d["next"] = 0, d["real in"].clip(lower=1)                                            # sessions and days one and the same here
    d["pnl"] -= np.where(d["next"] <= 2, 0.02, 0.0)
    r = a.the_rules(d)
    assert r["bought in the last two sessions before"]["gain a trade"] == pytest.approx(-0.02, abs=0.005) and r["bought in the last two sessions before"]["odds of 100"] == 0
    assert abs(r["bought 3 to 14 days before"]["gain a trade"]) < 0.004 and r["the others"]["n"] < r["names and days"]


def test_the_fetch_and_the_read_are_two_commands(tmp_path, monkeypatch, capsys):
    (tmp_path / "ix").mkdir()
    (tmp_path / "ix" / "current.csv").write_text("Symbol,CIK\nN00,7\nZZZ,9\n")
    t = _table(0.0).assign(reason="TP", hold=3)
    monkeypatch.setattr(a.ia, "table", lambda index, ours: (t, []))
    seen = []
    monkeypatch.setattr(a, "fetch", lambda folder, asked, get, pause, log: seen.append(asked) or 1)
    common = [str(tmp_path), "--ours", str(tmp_path), "--index", str(tmp_path / "ix"), "--reports", "r"]
    assert a.main([*common, "--fetch"]) == 0 and seen == [{"N00": 7}] and "23 names of the index without a number" in capsys.readouterr().out
    monkeypatch.setattr(a.ht, "spy_closes", lambda outdir: None)
    monkeypatch.setattr(a.pd, "read_parquet", lambda *x, **k: pd.DataFrame({"ticker": ["A"], "date": ["2020-01-02"], "Close": [1.0]}))
    monkeypatch.setattr(a.dr, "one_series", lambda x: pd.DataFrame({"A": [0.1, np.nan]}))
    monkeypatch.setattr(a.dr, "table", lambda folder: (t, {}))
    monkeypatch.setattr(a, "ours_of", lambda *x: {})
    monkeypatch.setattr(a, "around", lambda trades, events, days: trades)
    monkeypatch.setattr(a, "with_reactions", lambda d, close, spy, days: d)
    monkeypatch.setattr(a.archive, "producer", lambda *x, **k: {"commit": "x"})
    assert a.main(common) == 0 and set(json.loads((tmp_path / "around_reports.json").read_text())) == {"producer", "the index outside our list", "our own list"}
    monkeypatch.setattr(a, "the_rules", lambda d: {"n": len(d)})
    assert a.main([*common, "--rules"]) == 0 and json.loads((tmp_path / "earnings_rules.json").read_text())["our own list"] == {"n": len(t)}
    assert a.closes_of(pd.DataFrame({"A": [0.1, np.nan, 0.1]}))["A"].tolist()[0] == pytest.approx(1.1)
