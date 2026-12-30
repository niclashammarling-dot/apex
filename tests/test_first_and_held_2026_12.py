"""S42 part 2 and S45 part 2 as books (backend/backtest/first_and_held_2026_12.py; vault 2026-12-24-apex-s45-… § The book): a falling sector's names
put first, and a trade kept past its own exit when a report came while it was held."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import engine_fast as ef
from backend.backtest import first_and_held_2026_12 as fh

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=30)]


def _sold(prices, events, h, sells=True):
    """The day and the reason a trade bought at 100 on the first day is sold, on closes alone."""
    t = {"ticker": "A", "sector": "S", "entry_date": DAYS[0], "entry_price": 100.0, "peak_price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.5, "tp": 0.06, "sl": 0.08}
    cache = {("A", d): p for d, p in zip(DAYS, prices)}
    with fh.held_back(events, h, DAYS, stop=sells):
        for k, d in enumerate(DAYS[1:len(prices)], 1):
            got = ef._check_exits_fast([t], cache, date.fromisoformat(d), d, 0.06, 0.08, 25, None, 0.04, 0.01)
            if got:
                assert got[0]["_trade"] is t
                return k, got[0]["record"]["exit_reason"], round(got[0]["record"]["pnl_pct"], 4)
    return None


def test_a_trade_open_at_a_report_is_kept_until_so_many_sessions_after_it():
    up = [100, 101, 102, 107, 107, 108, 109, 111, 112, 112]
    assert _sold(up, {}, 5) == (3, "TP", 0.07)                                                          # no report: its own exit
    assert _sold(up, {"A": [DAYS[2]]}, 5) == (7, "TP", 0.11)                                            # answered on day 2, sold on day 7 at the close
    assert _sold(up, {"A": [DAYS[0]]}, 5) == (3, "TP", 0.07) and _sold(up, {"A": [DAYS[4]]}, 5) == (3, "TP", 0.07)        # answered the day it was bought, or after it was sold
    assert _sold([100, 101, 102, 107, 101, 91.9, 95, 96, 97, 98], {"A": [DAYS[2]]}, 5) == (5, "SL", -0.081)              # the stop loss is in force all along
    assert _sold([100, 101, 105, 103, 101, 100, 99, 98, 97, 96], {"A": [DAYS[2]]}, 5) == (7, "TSL", -0.02)               # the lock would have sold on day 3
    assert _sold([100, 101, 102, 103, 103, 103, 103, 103, 103, 107], {"A": [DAYS[2]]}, 5) == (9, "TP", 0.07)             # nothing would have sold it meanwhile: its own rules go on


def test_with_nobody_selling_the_stop_loss_waits_for_the_last_session_too():
    fell = [100, 101, 102, 91.9, 80, 85, 95, 97, 98, 99]
    assert _sold(fell, {"A": [DAYS[2]]}, 5) == (3, "SL", -0.081) and _sold(fell, {"A": [DAYS[2]]}, 5, sells=False) == (7, "SL", -0.03)
    assert _sold([100, 101, 102, 107, 80, 85, 95, 97, 98, 99], {"A": [DAYS[2]]}, 5, sells=False) == (7, "TP", -0.03)       # its target had come, and the fall after it sells nothing
    assert _sold(fell, {}, 5, sells=False) == (3, "SL", -0.081) and _sold(fell, {"A": [DAYS[4]]}, 5, sells=False) == (3, "SL", -0.081)       # no report, or one after it was sold


def test_the_engines_own_exits_come_back_after_the_block():
    plain = ef._check_exits_fast
    with pytest.raises(KeyError), fh.held_back({}, 5, DAYS):
        assert ef._check_exits_fast is not plain
        raise KeyError
    assert ef._check_exits_fast is plain


def test_the_sectors_whose_fund_stands_so_are_told_by_day():
    told = pd.DataFrame({"date": DAYS[:4], "fund": ["XLE", "XLE", "XLK", "XLE"], "under for": [3, 0, 70, 6], "under its highest": 0.1})
    got = fh.put_first(told, {"Energy": "XLE", "Oil": "XLE", "Technology": "XLK"})
    assert got[fh.NEWLY] == {("Energy", DAYS[0]), ("Oil", DAYS[0])} and got[fh.LONG] == {("Technology", DAYS[2])} and got[fh.BOTH] == got[fh.NEWLY] | got[fh.LONG]


@pytest.mark.parametrize("window,order", [("index_IS", {DAYS[0]: [{"ticker": "B", "sector": "T", "signal_score": 0.9}, {"ticker": "A", "sector": "E", "signal_score": 0.2}]}),
                                          ("IS", {("B", DAYS[0]): 0.9, ("A", DAYS[0]): 0.2}), ("OLD1", None)])
def test_the_chosen_sectors_names_come_before_all_others_however_the_window_tells_its_order(monkeypatch, window, order):
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **k: [{"ticker": "B", "sector": "T", "signal_score": 0.9}, {"ticker": "A", "sector": "E", "signal_score": 0.2}])
    monkeypatch.setattr(fh.sa, "_SHARED", {"window": window, "order": order, "pre": {"ticker_sector": {"A": "E", "B": "T"}}})

    def scores():
        now = fh.sa._SHARED["order"]
        if window == "OLD1":
            return {c["ticker"]: c["signal_score"] for c in ef._get_candidates_from_cache({}, {}, {}, {}, DAYS[0])}
        return {c["ticker"]: c["signal_score"] for c in now[DAYS[0]]} if window == "index_IS" else {t: v for (t, _), v in now.items()}
    with fh.ahead({("E", DAYS[0])}):
        assert scores() == pytest.approx({"A": 0.6, "B": 0.45})
    with fh.ahead(set()):
        assert scores() == pytest.approx({"A": 0.1, "B": 0.45})                                       # nobody chosen: the order is as it was
    assert scores() == {"A": 0.2, "B": 0.9}


def test_each_window_is_run_with_its_arms_and_a_control_that_differs_stops_it(tmp_path, monkeypatch):
    pd.DataFrame({"XLE": [0.0] * 5}, index=DAYS[:5]).to_parquet(tmp_path / "moves_IS.parquet")
    (tmp_path / "runs_IS.json").write_text(json.dumps({"sector_etf": {"Energy": "XLE"}}))
    monkeypatch.setattr(fh.wh, "RUNS", {"IS": ("2019-01-02", "2026-10-16")})
    monkeypatch.setattr(fh.ar, "ours_of", lambda *a: {})
    monkeypatch.setattr(fh.ar, "events_of", lambda *a: {"BRK.B": [DAYS[2]]})
    monkeypatch.setattr(fh.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(fh.sa, "as_m2s", lambda rows, plateau, w: 1)
    seen = []

    def windows(outdir, high, s30, index, stored):
        for w in ("OLD1", "IS", "index_IS"):
            if not stored(w):
                monkeypatch.setattr(fh.sa, "_SHARED", {"window": w, "order": None, "pre": {"trading_days": [date.fromisoformat(d) for d in DAYS], "ticker_sector": {}}})
                yield w
    monkeypatch.setattr(fh.sa, "each_window", windows)
    monkeypatch.setattr(fh.sa, "book", lambda draw: seen.append(fh._SHARED["events"]) or {"days": DAYS[:3], "returns": [0.0, 0.0], "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]}), "log": [(1, 2, 3, 9)]})
    a = [tmp_path] * 7
    fh.run_all(*a, 1, lambda m: None)
    arms = {w: {r["arm"] for r in json.loads((tmp_path / f"first_and_held_{w}.json").read_text())["books"]} for w in ("OLD1", "IS", "index_IS")}
    assert arms["OLD1"] == {fh.sa.TODAY, *fh.FIRST} and arms["IS"] == arms["index_IS"] == {fh.sa.TODAY, *fh.FIRST, *fh.HELD} and set(seen[-1]) == {"BRK.B", "BRK-B"}
    for f in tmp_path.glob("first_and_held_*"):
        f.unlink()
    n = iter(range(10 ** 6))
    monkeypatch.setattr(fh.sa, "book", lambda draw: {"days": DAYS[:3], "returns": [0.0, next(n)], "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]}), "log": [(1, 2, 3, 9)]})
    with pytest.raises(RuntimeError, match="is not the reference"):
        fh.run_all(*a, 1, lambda m: None)


@pytest.mark.parametrize("lock_first", [False, True])
def test_a_held_trade_is_not_the_locks_to_sell_on_the_day_its_peak_is_made(lock_first):
    """The books lay the lock's sale on the day of the peak over the exits (lock_path_2026_12.sells_the_same_day, inside real_book's one_run),
    and the hold before it: until 2026-12-30 that sale took held trades at a per cent under each new peak."""
    from backend.backtest import engine_fast as ef
    from backend.backtest import lock_path_2026_12 as lp
    from backend.backtest.exit_rules import Bar
    price = [100, 104.8, 105, 104, 104] + [103.0] * 25
    top = [100, 105, 112, 105, 105] + [104.0] * 25                                                  # a peak on the second day that is given back the same day
    cache = {("A", d): p for d, p in zip(DAYS, price)}
    bars = {("A", d): Bar(open=p, high=h, low=p - 0.3, close=p) for d, p, h in zip(DAYS, price, top)}

    def sold(events):
        t = {"ticker": "A", "sector": "S", "entry_date": DAYS[0], "entry_price": 100.0, "peak_price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.5, "tp": 0.30, "sl": 0.08}
        lays = [lp.sells_the_same_day(proved_only=True), fh.held_back(events, 20, DAYS)]
        with lays[0 if lock_first else 1], lays[1 if lock_first else 0]:
            for k in range(1, len(price)):
                if got := ef._check_exits_fast([t], cache, date.fromisoformat(DAYS[k]), DAYS[k], 0.30, 0.08, 25, None, 0.04, 0.01, ohlc_cache=bars):
                    return k, got[0]["record"]["exit_reason"], got[0]["record"]["exit_price"]
        return None
    assert sold({}) == (2, "TSL", pytest.approx(110.9, abs=0.2))                                     # not held: the lock sells the peak's own day
    assert sold({"A": [DAYS[1]]}) == (21, "TSL", 103.0)                                              # held to the 20th session after the answer


def test_a_held_trade_that_something_else_sold_stops_the_book():
    """The next layer someone puts over the exits is not known here: what a rule holds is counted from day to day instead."""
    def day(k, trades):
        cache = {("A", d): 101.0 for d in DAYS}
        return ef._check_exits_fast(trades, cache, date.fromisoformat(DAYS[k]), DAYS[k], 0.06, 0.08, 25, None, 0.04, 0.01)
    t = {"ticker": "A", "sector": "S", "entry_date": DAYS[0], "entry_price": 100.0, "peak_price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.5, "tp": 0.06, "sl": 0.08}
    with fh.held_back({"A": [DAYS[2]]}, 5, DAYS):
        assert day(1, [t]) == [] and day(2, []) == []                                                   # not held yet on day 1: gone is no fault
        assert day(3, [t]) == []
        with pytest.raises(RuntimeError, match=f"{DAYS[4]}: A, bought {DAYS[0]}, was held and is gone"):
            day(4, [])
    with fh.held_back({"A": [DAYS[2]]}, 5, DAYS):
        assert day(3, [t]) == [] and day(1, []) == []                                                   # the days begin again: another book


def test_only_the_reports_a_share_rose_on_hold_it_and_the_better_form_is_the_one_put_to_him(tmp_path, monkeypatch):
    close = pd.DataFrame({"A": [100, 101, 102, 101, 103.0], "B": [100, 99, 98, 99, 98.0]}, index=DAYS[:5])
    assert fh.rose_on({"A": [DAYS[2], DAYS[3]], "B": [DAYS[3], DAYS[4]], "Z": [DAYS[1]]}, close) == {"A": [DAYS[2]], "B": [DAYS[3]], "Z": []}
    long = close.stack().rename("Close").reset_index().set_axis(["date", "ticker", "Close"], axis=1)
    long.to_parquet(tmp_path / "bars.parquet", index=False)
    (tmp_path / "s30").mkdir()
    close.rename(columns={"B": "OWN"}).pct_change().to_parquet(tmp_path / "s30" / "moves_IS.parquet")
    pd.DataFrame({"XLE": [0.0] * 5}, index=DAYS[:5]).to_parquet(tmp_path / "moves_IS.parquet")
    (tmp_path / "runs_IS.json").write_text(json.dumps({"sector_etf": {"Energy": "XLE"}}))
    monkeypatch.setattr(fh.wh, "RUNS", {"IS": ("2019-01-02", "2026-10-16")})
    monkeypatch.setattr(fh.ar, "ours_of", lambda *a: {"A": [DAYS[2], DAYS[3]]})
    monkeypatch.setattr(fh.ar, "events_of", lambda *a: {"A": [DAYS[3]], "OWN": [DAYS[3]]})
    monkeypatch.setattr(fh.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(fh.sa, "as_m2s", lambda rows, plateau, w: 1)
    seen, days = [], [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=900)]

    def windows(outdir, high, s30, index, stored):
        for w in ("OLD1", "OOS", "IS", "index_OOS", "index_IS"):
            if not stored(w):
                monkeypatch.setattr(fh.sa, "_SHARED", {"window": w, "order": None, "pre": {"trading_days": [date.fromisoformat(d) for d in DAYS], "ticker_sector": {}}})
                yield w
    monkeypatch.setattr(fh.sa, "each_window", windows)
    gain = {"risen": 0.0004, "events": 0.0002}

    def held_back(events, h, d):
        return fh.nullcontext(seen.append(events) or gain.update(now=0.0 if not events else gain["risen"] if events == fh._SHARED["risen"] else gain["events"]))
    monkeypatch.setattr(fh, "held_back", held_back)

    def book(draw):
        x = np.random.default_rng(draw).normal(0.0004, 0.01, 899) + gain.pop("now", 0.0)
        return {"days": days, "returns": x.tolist(), "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]}), "log": [(1, 2, 3, 9)]}
    monkeypatch.setattr(fh.sa, "book", book)
    fh.run_all(*[tmp_path] * 7, 1, lambda m: None, more="risen")
    assert not (tmp_path / "risen_OLD1.json").exists() and {r["arm"] for r in json.loads((tmp_path / "risen_IS.json").read_text())["books"]} == {fh.sa.TODAY, fh.PLAIN, fh.RISEN}
    assert fh._SHARED["risen"] == {"A": [], "OWN": [DAYS[3]]}                                         # our own names' closes stand beside the index's
    r = fh.read_risen(tmp_path)
    assert r["the form put to him"] == fh.RISEN and r[fh.sa.INDEX]["the second less the first"]["odds of 100 a year is better"] == 100
    gain.update(risen=0.0001)
    for f in tmp_path.glob("risen_*"):
        f.unlink()
    fh.run_all(*[tmp_path] * 7, 1, lambda m: None, more="risen")
    assert fh.read_risen(tmp_path)["the form put to him"] == fh.PLAIN


def test_an_arm_is_put_to_him_only_when_both_lists_say_so(tmp_path, monkeypatch):
    rng = np.random.default_rng(1)
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=1200)]

    def rows(gain):
        base = rng.normal(0.0004, 0.01, 1199)
        return [{"arm": a, "draw": n, "days": days, "returns": (base + (gain if a == fh.held(10) else 0.0)).tolist(), "trades": 9, "invested": 0.7, "sessions held": 12.0} for a in (fh.sa.TODAY, *fh.FIRST, *fh.HELD) for n in (1, 2)]
    for k, windows in fh.sa.WINDOWS.items():
        for w in windows:
            (tmp_path / f"first_and_held_{w}.json").write_text(json.dumps({"producer": {"commit": "c"}, "books": rows(0.0003 if k == fh.sa.INDEX else 0.0002)}))
    r = fh.read(tmp_path)
    assert r["the answers"][fh.held(10)] == "put to him" and r["the answers"][fh.NEWLY] == "no use in a book" and r[fh.sa.OURS][fh.held(10)]["windows"] == 2 and r[fh.sa.OURS][fh.NEWLY]["windows"] == 6
    assert set(r[fh.sa.INDEX][fh.held(10)]["by year"]) == {"2017", "2018", "2019", "2020", "2021"} and r[fh.sa.INDEX][fh.held(10)]["by year"]["2018"] > 0.1
    assert fh.answer({"after the looks": 95, "deeper by": 0.03}, {"the same at an equal swing": 90, "deeper by": 0.0}) == "no use in a book"
    monkeypatch.setattr(fh.archive, "write", lambda path, r, why: None)
    assert fh.main([str(tmp_path), "--read"]) == 0
    with pytest.raises(SystemExit):
        fh.main([str(tmp_path)])


@pytest.mark.parametrize(("gain", "said"), [(0.0004, "put to him"), (-0.0004, "the stop loss stays in force during the hold")])
def test_the_hold_without_the_stop_loss_is_run_beside_the_plain_one_and_read_against_it(tmp_path, monkeypatch, gain, said):
    days = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=900)]
    pd.DataFrame({"XLE": [0.0] * 5}, index=DAYS[:5]).to_parquet(tmp_path / "moves_IS.parquet")
    (tmp_path / "runs_IS.json").write_text(json.dumps({"sector_etf": {"Energy": "XLE"}}))
    monkeypatch.setattr(fh.wh, "RUNS", {"IS": ("2019-01-02", "2026-10-16")})
    monkeypatch.setattr(fh.ar, "ours_of", lambda *a: {"A": [DAYS[2]]})
    monkeypatch.setattr(fh.ar, "events_of", lambda *a: {"A": [DAYS[3]]})
    monkeypatch.setattr(fh.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(fh.sa, "as_m2s", lambda rows, plateau, w: 1)

    def windows(outdir, high, s30, index, stored):
        for w in ("OLD1", "OOS", "IS", "index_OOS", "index_IS"):
            if not stored(w):
                monkeypatch.setattr(fh.sa, "_SHARED", {"window": w, "order": None, "pre": {"trading_days": [date.fromisoformat(d) for d in DAYS], "ticker_sector": {}}})
                yield w
    monkeypatch.setattr(fh.sa, "each_window", windows)
    now = {}
    monkeypatch.setattr(fh, "held_back", lambda events, h, d, stop=True: fh.nullcontext(now.update(gain=0.0 if stop else gain)))

    def book(draw):
        x = np.random.default_rng(draw).normal(0.0004, 0.01, 899) + now.pop("gain", 0.0)
        return {"days": days, "returns": x.tolist(), "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]}), "log": [(1, 2, 3, 9)]}
    monkeypatch.setattr(fh.sa, "book", book)
    fh.run_all(*[tmp_path] * 7, 1, lambda m: None, more="nobody_sells")
    assert not (tmp_path / "nobody_sells_OLD1.json").exists() and {r["arm"] for r in json.loads((tmp_path / "nobody_sells_IS.json").read_text())["books"]} == {fh.sa.TODAY, fh.PLAIN, fh.FREE}
    got = {}
    monkeypatch.setattr(fh.archive, "write", lambda path, r, why: got.update({path.name: r}))
    assert fh.main([str(tmp_path), "--read", "--nobody-sells"]) == 0 and got["nobody_sells.json"]["the answer"] == said
