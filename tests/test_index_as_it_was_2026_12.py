"""The package's rules on the index as it was (vault 2026-12-23-apex-s29-the-rules-read-once-on-the-index-as-it-was-preregistration.md):
who was a member when, what a name that disappears costs, and each rule on a case with a known answer."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import index_as_it_was_2026_12 as ix


@pytest.fixture
def files(tmp_path):
    (tmp_path / "members.csv").write_text('date,tickers\n2016-06-01,"AAA,OLD,FB,BRK.B"\n2018-01-10,"AAA,FB,NEW,BRK.B"\n2022-01-03,"AAA,META,NEW,BRK.B"\n')
    (tmp_path / "current.csv").write_text('Symbol,Security,GICS Sector,GICS Sub-Industry\nAAA,A,Information Technology,Semiconductors\nNEW,N,Health Care,Biotechnology\nBRK.B,B,Financials,Multi-Sector Holdings\n')
    (tmp_path / "left.csv").write_text('# by hand\nticker,company,sector\nOLD,O,Energy\n')
    return tmp_path


def test_the_members_of_a_day_are_the_last_list_before_it(files):
    m = ix.members(files / "members.csv")
    assert ix.on(m, "2016-05-31") == frozenset() and "OLD" in ix.on(m, "2018-01-09") and "OLD" not in ix.on(m, "2018-01-10")
    assert ix.outside(m, {"AAA", "BRK-B", "META"}) == ["NEW", "OLD"]                              # FB is META's own past, BRK.B the roster's BRK-B
    assert ix.sectors(files / "current.csv", files / "left.csv") == {"AAA": "Semiconductors", "NEW": "Healthcare", "BRK.B": "Financials", "OLD": "Energy"}


def test_every_member_that_left_has_a_sector_the_roster_knows():
    of = ix.sectors.__globals__["pd"].read_csv(ix.SECTORS_LEFT, comment="#")
    roster = json.loads((ix.Path(ix.__file__).resolve().parents[2] / "data/tickers.json").read_text())
    assert len(of) > 260 and set(of["sector"]) <= set(roster.get("sectors", roster)) and of["ticker"].is_unique
    assert set(ix.SECTOR.values()) | set(ix.SUB.values()) <= set(roster.get("sectors", roster))


def test_the_fetch_names_what_it_could_not_get(files, monkeypatch):
    monkeypatch.setattr(ix.archive, "producer", lambda why: {"commit": "x"})
    monkeypatch.setattr(ix.lp, "_keys", dict)
    (files / "source_commit.txt").write_text("f4ded53\n")
    ix.fetch(files, {"AAA", "BRK-B", "META"}, 1, lambda m: None, lambda s, h, p: [{"t": "2017-01-03T05:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2, "v": 9}] if s == "OLD" else [])
    b, note = pd.read_parquet(files / "bars.parquet"), json.loads((files / "bars.json").read_text())
    assert b.to_dict("records") == [{"ticker": "OLD", "date": "2017-01-03", "Open": 1, "High": 2, "Low": 1, "Close": 2, "Volume": 9}]
    assert note["without bars"] == ["NEW"] and note["members at"] == "f4ded53"


def test_a_running_trade_counts_only_while_it_is_open_and_only_under_its_price():
    days = [f"d{k:02d}" for k in range(8)]
    d = pd.DataFrame({"ticker": "A", "date": days, "close": [10, 9, 11, 9.5, 8, 8, 8, 8], "hold": [3, 1, 1, 2, 9, 1, 1, 1]})
    # d0 (10) is open through d2; d1 is under it, d2 is over; d3 is under d2 but d2's trade closed on d3; d4 is under d3 (open to d5); d5 to d7 stand at d4's price
    assert list(ix.under_a_running_trade(d, days)) == [False, True, False, False, True, True, True, True]
    gap = d.drop(index=[1, 2]).reset_index(drop=True)                                             # a day without a signal is no session less
    assert list(ix.under_a_running_trade(gap, days)) == [False, False, True, True, True, True]


def test_the_order_uses_each_window_s_own_weights():
    d = pd.DataFrame([{"date": day, "ticker": t, **{k: float(v) for k in ix.dr.KNOWN}} for day in ("2018-05-01", "2020-05-01", "2014-05-01") for t, v in (("A", 1), ("B", 2))])
    one = dict.fromkeys(ix.dr.KNOWN, 0.0)
    got = ix.order_place(d, {"2015-2018": {**one, "last 5": 1.0}, "2019-2022": {**one, "last 5": -1.0}})
    assert got.iloc[1] > got.iloc[0] and got.iloc[3] < got.iloc[2] and got.iloc[4:].isna().all()


def test_a_name_that_disappears_is_closed_at_its_last_price_and_a_stopped_one_is_lost(monkeypatch):
    pytest.importorskip("backend.backtest.engine_fast")
    from tests import test_engine_flag_off_parity as p
    raw = p.synthetic_raw()
    end = "2025-05-15"
    bars = pd.concat([raw[t].assign(ticker=n, date=raw.index.strftime("%Y-%m-%d")).query("date <= @end") for t, n in (("AAA", "GONE"), ("AAA", "SIVB"))], ignore_index=True)
    market = raw[["XTK", "SPY", "^VIX"]]
    days = [d.date() for d in raw.index if "2025-03-03" <= d.strftime("%Y-%m-%d")]
    exits = {"tp": 9.0, "sl": 9.0, "pl": None, "tdays": 25}                                        # nothing but time ends a trade
    monkeypatch.setattr(ix, "_SHARED", {"bars": bars, "market": market, "sectors": {"GONE": "Technology", "SIVB": "Technology"}, "etf": {"Technology": "XTK"}, "days": days,
                                        "vix": {}, "vix_max": 99.0, "exits": exits, "waits": exits})
    d = pd.DataFrame(ix._chunk_job(["GONE", "SIVB"]), columns=ix.COLUMNS)
    assert d["date"].max() == end and set(d["last bar"]) == {end}                                  # no trade begins after the last bar
    gone, lost = (d[d["ticker"] == n].set_index("date") for n in ("GONE", "SIVB"))
    close, late = raw["AAA"]["Close"], "2025-05-05"
    assert gone.loc[late, "pnl"] == pytest.approx(close[end] / close[late] - 1, abs=1e-3) and lost.loc[late, "pnl"] == -1.0
    early = gone.index[0]
    assert lost.loc[early, "pnl"] == gone.loc[early, "pnl"] > -1.0                                 # closed before the end: as any other


def test_a_name_is_asked_about_on_its_own_days_alone_and_answers_the_same():
    days = list(pd.bdate_range("2030-01-02", periods=160))
    walk = {n: 50 * np.exp(np.cumsum(np.random.default_rng(k).normal(0.0004, 0.02, len(days)))) for k, n in enumerate(("AAA", "BBB"))}
    raw = pd.concat({n: pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6 + 1e4 * np.arange(len(days))}, index=days) for n, c in walk.items()}, axis=1)
    asked = [d.date() for d in days[80:]]
    on = {d.isoformat(): {"AAA"} if k < 30 else {"AAA", "BBB"} if k < 50 else {"BBB"} for k, d in enumerate(asked)}
    of = {"AAA": "Semiconductors", "BBB": "Energy"}
    every, own = ix.signals(raw, of, {}, {}, {}, asked, None), ix.signals(raw, of, {}, {}, {}, asked, on)
    assert len(every) > 100 and own == {(n, d): r for (n, d), r in every.items() if n in on[d]} and len(own) < len(every)


def test_the_rules_read_a_planted_answer():
    rng = np.random.default_rng(4)
    days = list(pd.bdate_range("2017-01-03", "2026-09-30").strftime("%Y-%m-%d"))[::12]
    n = 60
    d = pd.DataFrame({"date": np.repeat(days, n), "ticker": np.tile([f"N{k}" for k in range(n)], len(days))})
    for c in (*ix.dr.KNOWN,):
        d[c] = rng.normal(0, 1, len(d))
    d["score"], d["close"], d["hold"], d["reason"] = rng.uniform(0.2, 0.9, len(d)), 10.0, 5, "TP"
    d["pnl"] = rng.normal(0.005, 0.04, len(d)) - 0.01 * (d["score"] >= 0.6) + 0.02 * (d["7 to 12 months"] > 1)
    d["pnl waits"], d["reason waits"], d["hold waits"] = d["pnl"] + 0.004, "TP", 10
    w = {k: {**dict.fromkeys(ix.dr.KNOWN, 0.0), "7 to 12 months": 1.0} for k in ("2015-2018", "2019-2022", "2023-2026")}
    r = ix.rules(d, days, w)
    assert r["1 no bar: over 0.60 less under"]["odds of 100"] == 0 and r["2 the chosen order: highest fifth less lowest"]["odds of 100"] == 100
    assert r["4 the exits that wait, less demo's"]["mean"] == pytest.approx(0.004) and r["names"] == n
