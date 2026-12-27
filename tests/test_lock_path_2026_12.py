"""The profit lock on five-minute prices (cell P, vault 2026-12-22-apex-improvement-and-noise-defined-five-cells-preregistration.md):
each rule against a path whose exit is known. No download."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import lock_path_2026_12 as lp
from backend.backtest.exit_rules import STOP_SLIP_GAP_PCT, STOP_SLIP_INTRADAY_PCT

LOCK, SLIP = [0.04, 0.01], STOP_SLIP_INTRADAY_PCT


def _bars(closes, day="2024-01-02", spread=0.05):
    """Five-minute bars that open at the last close and reach `spread` past both ends."""
    out, last = [], closes[0]
    for n, c in enumerate(closes):
        out.append((f"{day} {9 + (30 + 5 * n) // 60:02d}:{(30 + 5 * n) % 60:02d}", last, max(last, c) + spread, min(last, c) - spread, c))
        last = c
    return out


def test_the_lock_sells_the_day_it_arms():
    r = lp.replay(_bars([102, 103, 105, 104.5, 103.5, 106.5]), 100.0, LOCK, 0.06, 0.08)
    assert r["reason"] == "TSL" and r["at"] == "2024-01-02 09:50"
    assert r["pnl"] == pytest.approx(1.05 * 0.99 * (1 - SLIP) - 1)                 # the stop at the highest polled price less 1 %


def test_the_looser_trail_lets_the_same_dip_pass_and_reaches_the_target():
    r = lp.replay(_bars([102, 103, 105, 104.5, 103.5, 106.5]), 100.0, [0.04, 0.02], 0.06, 0.08)
    assert (r["reason"], round(r["pnl"], 6)) == ("TP", 0.06)


def test_a_peak_no_poll_saw_does_not_arm_it():
    bars = _bars([102, 103, 103, 101])
    bars[1] = (*bars[1][:2], 104.9, *bars[1][3:])                                   # a spike inside the bar, the poll reads 103
    assert lp.replay(bars, 100.0, LOCK, 0.06, 0.08) is None


def test_a_gap_under_the_stop_fills_at_the_open():
    bars = _bars([103, 104.5]) + _bars([101, 101], day="2024-01-03")
    r = lp.replay(bars, 100.0, LOCK, 0.06, 0.08)
    assert r["at"] == "2024-01-03 09:30" and r["pnl"] == pytest.approx(max(1.01 * (1 - STOP_SLIP_GAP_PCT), 1.0095) - 1)


def test_unarmed_the_fixed_stop_holds():
    r = lp.replay(_bars([99, 95, 91.5]), 100.0, LOCK, 0.06, 0.08)
    assert r["reason"] == "SL" and r["pnl"] == pytest.approx(0.92 * (1 - SLIP) - 1)


def test_the_polled_stop_rests_only_once_the_lock_has_armed():
    assert lp._polled_stop({"entry_price": 100.0, "peak_price": 105.0}, *LOCK) == pytest.approx(1.05 * 0.99)
    assert lp._polled_stop({"entry_price": 100.0, "peak_price": 103.9}, *LOCK) is None


def test_the_chance_of_a_sale_falls_with_the_close_over_the_stop():
    assert [lp.chance_sold(x) for x in (-3.0, 0.0, 0.1, 0.3, 0.6, 0.9, 1.2, 40.0)] == [0.88, 0.88, 0.91, 0.58, 0.42, 0.23, 0.13, 0.13]
    draws = np.array([lp._draw(f"T{k}", "2024-01-02") for k in range(4000)])
    assert lp._draw("AAPL", "2024-01-02") == lp._draw("AAPL", "2024-01-02") and 0.47 < draws.mean() < 0.53 and 0.12 < (draws < 0.13).mean() < 0.15


def _daily_trade(ohlc):
    from backend.backtest.exit_rules import Bar
    days = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2024-01-02", periods=len(ohlc))]
    P = {"days": days, "tickers": ["A"], "sector": {"A": "S"}, "close": pd.DataFrame({"A": [float(c) for *_, c in ohlc]}, index=days)}
    return P, {"price_cache": {("A", d): float(b[3]) for d, b in zip(days, ohlc)}, "ohlc_cache": {("A", d): Bar(*map(float, b)) for d, b in zip(days, ohlc)}}


CFG = {"tp": 0.06, "sl": 0.08, "pl": [0.04, 0.01], "tdays": 25}


def _run(P, pre, pl, **model):
    from contextlib import nullcontext

    from backend.backtest.excluded_sectors_2026_12 import polled_peak
    with polled_peak() as ld, lp.sells_the_same_day(**model) if model else nullcontext():
        return ld._simulate(P, pre, 0, 0, {**CFG, "pl": pl})


def test_the_day_a_close_proves_the_sale_the_lock_sells():
    from backend.backtest import engine_fast as ef
    P, pre = _daily_trade([(100, 100, 100, 100), (100, 105.26, 100, 102), (102, 103, 101.5, 102), (102, 107, 102, 106.5), (106, 107, 105, 106)])
    plain = ef._check_exits_fast
    stored, new = _run(P, pre, CFG["pl"]), _run(P, pre, CFG["pl"], proved_only=True)
    loose, none = _run(P, pre, [0.10, 0.01], proved_only=True), _run(P, pre, None, proved_only=True)
    assert stored["exit_idx"] == 2 and new["exit_idx"] == 1                        # the bar model waits for the next open
    assert new["pnl"] == pytest.approx(1.05 * 0.99 * (1 - SLIP) - 1, abs=1e-3) and (new["reason"], new["hold"]) == ("TSL", 1)
    assert (loose["reason"], loose["exit_idx"]) == (none["reason"], none["exit_idx"]) == ("TP", 3)       # never armed, or no lock: the plain trade
    assert ef._check_exits_fast is plain


def test_as_live_the_draw_decides_the_days_that_do_not_tell(monkeypatch):
    P, pre = _daily_trade([(100, 100, 100, 100), (100, 105.26, 100, 104.8), (105, 105.2, 104.1, 105), (105, 107, 104.9, 106.5), (106, 107, 105, 106)])
    assert _run(P, pre, CFG["pl"], proved_only=True)["reason"] == "TP"              # every close is over the trail
    monkeypatch.setattr(lp, "_draw", lambda *a: 0.10)
    sold = _run(P, pre, CFG["pl"], proved_only=False)
    assert (sold["reason"], sold["exit_idx"]) == ("TSL", 1) and sold["pnl"] == pytest.approx(1.05 * 0.99 * (1 - SLIP) - 1, abs=1e-3)
    monkeypatch.setattr(lp, "_draw", lambda *a: 0.95)
    assert _run(P, pre, CFG["pl"], proved_only=False)["reason"] == "TP"


def test_as_live_speaks_only_of_the_trail_it_was_measured_on():
    P, pre = _daily_trade([(100, 100, 100, 100), (100, 105.26, 100, 102), (102, 103, 101.5, 102)])
    with pytest.raises(ValueError, match="measured on a trail of 1%"):
        _run(P, pre, [0.04, 0.02], proved_only=False)
    assert lp.modelled() == [("same day", "lock 4/1"), ("same day", "lock 4/2"), ("as live", "lock 4/1")]


def test_as_live_some_targets_were_sold_on_the_way(monkeypatch):
    P, pre = _daily_trade([(100, 100, 100, 100), (101, 107, 100.5, 106.5), (106, 107, 105, 106)])
    monkeypatch.setattr(lp, "_draw", lambda *a: 0.10)
    r = _run(P, pre, CFG["pl"], proved_only=False)
    assert (r["reason"], r["exit_idx"]) == ("TSL", 1) and r["pnl"] == pytest.approx(0.04 - 0.01 + lp.SOLD_ON_THE_WAY, abs=1e-4)
    assert _run(P, pre, CFG["pl"], proved_only=True)["reason"] == "TP"
    P, pre = _daily_trade([(100, 100, 100, 100), (104.5, 107, 104, 106.5), (106, 107, 105, 106)])
    assert _run(P, pre, CFG["pl"], proved_only=False)["reason"] == "TP"             # opened over the trigger: six in a hundred, not ten


def test_the_arming_day_is_the_first_high_at_the_trigger():
    high = np.array([110, 102, 103.99, 104, 109.0])
    assert lp.arming_day(high, 0, 4, 100.0, 0.04) == 3
    assert lp.arming_day(high, 0, 2, 100.0, 0.04) is None                           # the trade had closed before


def test_regular_keeps_the_session_in_new_york_time():
    raw = [{"t": t, "o": 1, "h": 2, "l": 0.5, "c": 1.5} for t in ("2024-01-02T14:25:00Z", "2024-01-02T14:30:00Z", "2024-07-02T13:30:00Z",
                                                                  "2024-01-02T20:55:00Z", "2024-01-02T21:00:00Z")]
    assert [b[0] for b in lp.regular(raw)] == ["2024-01-02 09:30", "2024-07-02 09:30", "2024-01-02 15:55"]


def _raw(closes, day):
    return [{"t": f"{day}T{14 + (30 + 5 * n) // 60:02d}:{(30 + 5 * n) % 60:02d}:00Z", "o": c, "h": c, "l": c, "c": c} for n, c in enumerate(closes)]


def test_a_trade_reads_pages_until_both_locks_have_sold_and_scales_to_the_engines_price():
    row = {"ticker": "BRK-B", "date": "2024-01-01", "arm": "2024-01-02", "exit_no lock": "2024-01-09", "entry_price": 200.0, "arm_close": 206.0,
           "arm_high": 210.0, "pnl_no lock": 0.03}
    pages = {None: {"bars": _raw([103, 105, 103], "2024-01-02"), "next_page_token": "b"},
             "b": {"bars": _raw([102, 101], "2024-01-03"), "next_page_token": "c"}}
    asked = []

    def page(symbol, start, end, token, headers, pace):
        asked.append((symbol, token))
        return pages[token]
    r = lp.path_of(row, {}, None, page)
    assert asked == [("BRK.B", None), ("BRK.B", "b")]                               # the third page was never needed
    assert r["factor"] == pytest.approx(2.0) and r["high_gap"] == pytest.approx(0.0)
    assert r["lock 4/1|at"][:10] == "2024-01-02" and r["lock 4/2|at"][:10] == "2024-01-03"      # 103 is inside 2 % of 105
    assert lp.path_of(row, {}, None, lambda *a: {"bars": [], "next_page_token": None})["note"] == "no bars"


def test_a_lock_that_never_sold_gives_the_trade_without_it():
    row = {"ticker": "A", "date": "2024-01-01", "arm": "2024-01-02", "exit_no lock": "2024-01-02", "entry_price": 100.0, "arm_close": 104.5,
           "arm_high": 104.5, "pnl_no lock": 0.045}
    r = lp.path_of(row, {}, None, lambda *a: {"bars": _raw([102, 104, 104.5], "2024-01-02"), "next_page_token": None})
    assert r["lock 4/1|pnl"] == 0.045 and r["lock 4/1|reason"] == "as no lock"


def test_the_pace_spaces_the_calls(monkeypatch):
    slept = []
    monkeypatch.setattr(lp.time, "sleep", slept.append)
    monkeypatch.setattr(lp.time, "monotonic", lambda: 100.0)
    p = lp.Pace(120)
    for _ in range(3):
        p.wait()
    assert slept == [0.0, 0.5, 1.0]


def test_the_verdict_table():
    sure = {"mean": 0.002, "p_better": 0.001, "windows": {"a": 0.001, "b": 0.002, "c": 0.003}}
    assert lp.verdict(sure) == "R222's premise stands"
    assert lp.verdict({**sure, "windows": {"a": 0.001, "b": -0.002, "c": 0.003}}) == "better, not sure"
    assert lp.verdict({**sure, "p_better": 0.2}) == "better, not sure"
    assert lp.verdict({**sure, "mean": -0.001, "p_better": 0.9}).startswith("not better")


def test_the_windows_and_locks_are_the_registered_ones():
    assert lp.LOCKS == {"lock 4/1": lp.wh.BASE["pl"], "lock 4/2": lp.wh.ARMS["lock 4/2 %"]["pl"]}
    years = [y for a, b in lp.WINDOWS.values() for y in range(int(a), int(b) + 1)]
    assert years == list(range(2016, 2027))


def test_read_joins_the_real_path_and_a_trade_that_never_armed(tmp_path, monkeypatch):
    rng = np.random.default_rng(3)
    n = 600
    days = pd.bdate_range("2016-01-04", "2026-10-01")[rng.integers(0, 2700, n)].strftime("%Y-%m-%d")
    base = pd.DataFrame({"date": days, "ticker": [f"T{k}" for k in range(n)], "sector": "S", "entry": True, "entry_regime": np.arange(n) % 2 == 0,
                         "reason_base": "TP", "reason_no lock": "TP", "pnl_no lock": 0.03, "pnl_base": 0.02, "pnl_lock 4/2 %": 0.025,
                         "same day lock 4/1|pnl": 0.015, "same day lock 4/2|pnl": 0.02, "as live lock 4/1|pnl": 0.012, "exit_no lock": days, "arm": [d if k % 3 else None for k, d in enumerate(days)]})
    empty = base.iloc[:0]
    for w in lp.wh.RUNS:
        (base if w == "IS" else empty).to_parquet(tmp_path / f"trades_{w}.parquet", index=False)
    armed = base[base["arm"].notna()]
    path = armed[["ticker", "date", "arm", "exit_no lock"]].assign(note="", factor=1.0, bars=10, high_gap=0.0)
    for k, v in {"lock 4/1": 0.01, "lock 4/2": 0.02}.items():
        path[f"{k}|pnl"], path[f"{k}|reason"], path[f"{k}|at"] = v, "TSL", armed["arm"] + " 10:00"
    path.iloc[0, path.columns.get_loc("high_gap")] = 0.05                          # its bars are not the engine's name
    path.to_parquet(tmp_path / "path_000.parquet", index=False)
    r = lp.read(tmp_path)
    cell = r["read"]["entry"]
    assert r["unlike_the_daily_high"] == 1 and cell["trades"] == n - 1
    share = (len(armed) - 1) / (n - 1)
    assert cell["no lock less lock 4/1, real path"]["mean"] == pytest.approx(0.02 * share)
    assert cell["no lock less lock 4/1, daily model"]["mean"] == pytest.approx(0.01)
    assert cell["no lock less lock 4/1, as live model"]["mean"] == pytest.approx(0.018) and r["2000-2026, as live model"]["mean"] == pytest.approx(0.018)
    assert cell["lock 4/1, sold by the lock"]["same_day"] == 1.0
    assert cell["verdict"] == "R222's premise stands"


def test_the_model_refuses_a_target_it_was_not_measured_on_unless_told_why():
    """2026-12-24: 10 % by 20 sessions read +1.7 % a year at 100 of 100 by the model and nothing on real five-minute prices (M2 part 3)."""
    P, pre = _daily_trade([(100, 100, 100, 100), (100, 105, 100, 104.8), (105, 112, 104.5, 111), (111, 112, 110, 111)])
    from backend.backtest.excluded_sectors_2026_12 import polled_peak
    with polled_peak() as ld, lp.sells_the_same_day():
        assert ld._simulate(P, pre, 0, 0, CFG)["reason"] in ("TP", "TSL")
        for other in ({"tp": 0.10}, {"tp": wh_none()}, {"pl": [0.05, 0.01]}):
            with pytest.raises(ValueError, match="measured on a target of 6%"):
                ld._simulate(P, pre, 0, 0, {**CFG, **other})
        with lp.beyond_the_measured("a test"):
            assert ld._simulate(P, pre, 0, 0, {**CFG, "tp": 0.10})["pnl"] <= 0.10
        with pytest.raises(ValueError, match="measured on a target"):
            ld._simulate(P, pre, 0, 0, {**CFG, "tp": 0.10})
    with polled_peak() as ld, lp.sells_the_same_day(proved_only=True):
        assert ld._simulate(P, pre, 0, 0, {**CFG, "tp": 0.10})["reason"]                             # only what the bar proves: nothing was measured for it


def wh_none():
    from backend.backtest import wider_history_2026_12 as wh
    return wh.NONE
