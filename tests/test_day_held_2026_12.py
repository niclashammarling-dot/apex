"""S48 (backend/backtest/day_held_2026_12.py; vault 2026-12-24-apex-s48-…): what a day held gives at each step, and the money that lies still."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import day_held_2026_12 as dh

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=600)]


def test_each_step_is_the_one_before_it_taken_away():
    rng = np.random.default_rng(1)
    n = 4000
    base = rng.normal(0.0048, 0.03, n)
    e = pd.DataFrame({"date": rng.choice(DAYS, n), "spy": base, "any": base + 0.0024, "own": base + 0.0024 + rng.normal(0.0012, 0.01, n), "hold": 10})
    e["pnl"] = (e["own"] - 0.0024) * 10 / 12
    r = dh.steps(e)
    s = r["each step"]
    assert s["what the list gives"]["a day"] == pytest.approx(0.0002) and s["what the order gives"]["odds of 100"] >= 99 and s["what the exits give"]["a day"] == pytest.approx(-0.0002) and s["what the exits give"]["odds of 100"] == 0
    assert r["a day held"][dh.DEMO] == pytest.approx(e["pnl"].sum() / (10 * n)) and r["sessions held"] == 10


def test_a_trade_is_read_beside_its_day_and_its_market():
    close = pd.DataFrame({"A": np.linspace(100, 160, 60), "B": 100.0, "C": np.linspace(100, 130, 60)}, index=pd.Index(DAYS[:60], name="date"))
    names = pd.DataFrame([(d, t) for d in DAYS[:40] for t in "ABC"], columns=["date", "ticker"])
    e = dh.beside(pd.DataFrame({"ticker": ["A", "A"], "date": [DAYS[5], DAYS[55]], "pnl": 0.01, "hold": 3}), names, close, pd.Series(np.linspace(100, 112, 60), index=DAYS[:60]))
    assert len(e) == 1 and e["own"].iloc[0] == pytest.approx(close["A"].iloc[17] / close["A"].iloc[5] - 1)            # the second trade's twelve sessions are cut by the data's end
    assert e["any"].iloc[0] == pytest.approx(np.mean([close[t].iloc[17] / close[t].iloc[5] - 1 for t in "ABC"])) and e["spy"].iloc[0] > 0


def _row(n=6):
    return {"arm": dh.st.NO_CAP, "draw": 1, "days": DAYS[:n], "returns": [0.0] * (n - 1), "still": [1.0, 0.5, 0.5, 0.4, 0.4, 0.4][:n], "closed": [], "days closed": 0}


def test_what_lies_still_earns_the_rate_of_the_day_before_or_spys_day():
    rate = pd.Series([0.0002, 0.0004], index=[DAYS[0], DAYS[2]])
    assert dh.with_the_rest(_row(), rate, None, set(), False) == pytest.approx([0.0002, 0.0001, 0.0002, 0.00016, 0.00016])
    spy = pd.Series([100, 101, 101, 103.02, 103.02, 104.0502], index=DAYS[:6])
    got = dh.with_the_rest(_row(), rate, spy, {DAYS[1], DAYS[2]}, True)
    # bought at the close of a day whose own state is known the evening before: in on days 0, 3 and 4, out over 1 and 2
    assert got == pytest.approx([0.01 - 0.0002, 0.0001 - 0.0002, 0.0002, 0.0 - 0.4 * 0.0002, 0.4 * 0.01])


def test_the_rate_is_read_as_a_sessions_share_and_a_wrong_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(dh.mf, "the_file", lambda url: f"observation_date,{dh.BILLS}\n2017-01-03,2.52\n2017-01-04,\n2017-01-05,5.04\n")
    assert dh.main([str(tmp_path), "--bills"]) == 0 and dh.bills(tmp_path).tolist() == pytest.approx([0.0001, 0.0002])
    (tmp_path / "bills.csv").write_text("<html>")
    with pytest.raises(ValueError, match="the answer began"):
        dh.bills(tmp_path)
    with pytest.raises(SystemExit):
        dh.main([str(tmp_path)])


def _books(windows, seed=1):
    rng, out = np.random.default_rng(seed), {}
    for w, (a, b) in windows.items():
        days = [d.date().isoformat() for d in pd.bdate_range(a, b)]
        out[w] = [{"arm": arm, "draw": n, "days": days, "returns": rng.normal(0.0004, 0.01, len(days) - 1).tolist(), "still": [0.4] * len(days)} for n in (1, 2) for arm in (dh.st.NO_CAP, "capped")]
    return out


def test_bills_add_their_rate_and_spy_is_judged_at_an_equal_swing():
    runs = _books({"OOS": ("2017-01-03", "2018-12-31"), "IS": ("2019-01-02", "2021-12-31")})
    days = sorted({d for rows in runs.values() for d in rows[0]["days"]})
    rng = np.random.default_rng(3)
    spy = pd.Series(100 * np.cumprod(1 + rng.normal(0.0004, 0.01, len(days))), index=days)
    t = dh.put_to_work(runs, pd.Series([0.04 / 252], index=[days[0]]), spy, set())
    assert t[dh.IN_BILLS]["gain a year"] == pytest.approx(0.4 * 0.04, abs=0.001) and t[dh.IN_BILLS]["odds of 100 a year is better"] == 100 and t["lies still, of the account"] == pytest.approx(0.4)
    assert t[dh.IN_SPY]["swing, with and without"][0] > t[dh.IN_SPY]["swing, with and without"][1] and set(t[dh.IN_SPY]["a year more, window by window"]) == {"OOS", "IS"}
    a = {k: {"each step": {"what the exits give": {"odds of 100": 10}, "what the order gives": {"odds of 100": 95}}} for k in (dh.tp.INDEX, dh.tp.OURS)}
    good = {k: {dh.IN_SPY: {"the same at an equal swing": 85, "deeper in the worst window": 0.01}} for k in ("x", "y")}
    assert dh.answer(a, good) == {"the exits": "they cost, on both lists: told beside what they take off the fall", "the order": "it is where the profit is made: what sends the book past its first names is weighed next",
                                  "bills": "put to him as something for the account", "SPY": "put to him"}
    good["y"][dh.IN_SPY]["deeper in the worst window"] = 0.03
    assert dh.answer(a, good)["SPY"] == "more money out is a dial, as before"


def _bars(trade, sessions=26):
    """Five-minute bars of some sessions from the day of the purchase, a tenth of a per cent up each day."""
    real, out = dh.tp.sessions(), []
    for k in range(sessions):
        p = 100 * 1.001 ** k
        out += [(trade, f"{real[10 + k]} {9 + (5 * b + 30) // 60:02d}:{(5 * b + 30) % 60:02d}", p, p, p, p) for b in range(78)]
    return pd.DataFrame(out, columns=["trade", "at", "open", "high", "low", "close"])


def test_the_book_is_set_beside_so_much_of_the_market_that_both_swing_alike():
    runs = _books({"OOS": ("2017-01-03", "2018-12-31"), "IS": ("2019-01-02", "2021-12-31")})
    days = sorted({d for rows in runs.values() for d in rows[0]["days"]})
    spy = pd.Series(100 * np.cumprod(1 + np.random.default_rng(3).normal(0.0012, 0.02, len(days))), index=days)
    r = dh.against_the_market(runs, pd.Series([0.0], index=[days[0]]), spy)
    a, b = r["swing, with and without"]
    assert a == pytest.approx(b, rel=0.01) and 0.3 < r["of SPY"] < 0.5 and r["SPY and bills, a year"] < r["SPY alone, a year"] and r["windows"] == 2


def test_part_threes_trades_are_followed_under_saturdays_form(tmp_path):
    pd.DataFrame({"ticker": ["A", "B"], "date": [dh.tp.sessions()[10]] * 2, "sector": "S", "list": [dh.tp.OURS, dh.tp.INDEX]}).to_parquet(tmp_path / "picks.parquet", index=False)
    pd.DataFrame({"trade": [0, 1], "form": "x", "pnl": 0.0, "reason": ["TP", "END"], "hold": 3}).to_parquet(tmp_path / "model.parquet", index=False)
    pd.concat([_bars(n) for n in range(2)]).to_parquet(tmp_path / "bars_000.parquet", index=False)
    e = dh.on_real_prices(tmp_path)
    assert e["ticker"].tolist() == ["A"] and e["hold"].iloc[0] == 25 and e["pnl"].iloc[0] == pytest.approx(1.001 ** 25 - 1)


def test_both_lists_are_read_and_written(tmp_path, monkeypatch):
    rng = np.random.default_rng(6)
    close = pd.DataFrame(100 * np.cumprod(1 + rng.normal(0, 0.01, (600, 6)), axis=0), index=pd.Index(DAYS, name="date"), columns=list("ABCDEF"))
    close.stack().rename("Close").reset_index().set_axis(["date", "ticker", "Close"], axis=1).to_parquet(tmp_path / "bars.parquet", index=False)
    (tmp_path / "s30").mkdir()
    for w in dh.wh.RUNS:
        close.pct_change().to_parquet(tmp_path / "s30" / f"moves_{w}.parquet")
    names = pd.DataFrame([(d, t, "Energy", False) for d in DAYS for t in "ABCDEF"], columns=["date", "ticker", "sector", "ours"])
    trades = pd.DataFrame({"ticker": rng.choice(list("ABCDEF"), 400), "date": rng.choice(DAYS[:500], 400), "list": [dh.tp.OURS, dh.tp.INDEX] * 200, "pnl": rng.normal(0, 0.05, 400), "hold": 10})
    monkeypatch.setattr(dh, "on_real_prices", lambda p: trades)
    monkeypatch.setattr(dh.ht, "spy_closes", lambda o: close["A"])
    monkeypatch.setattr(dh.dr, "table", lambda *a, **k: (names, {}))
    monkeypatch.setattr(dh.wd, "everybody", lambda *a: (names, {}))
    monkeypatch.setattr(dh.rb, "_prepare", lambda w, o: {})
    monkeypatch.setattr(dh.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(dh.sa, "stored_books", lambda d, name, w: (_books({"IS": ("2017-01-03", "2018-06-29")}), "c"))
    monkeypatch.setattr(dh.archive, "producer", lambda why: {})
    (tmp_path / "bills.csv").write_text(f"observation_date,{dh.BILLS}\n2017-01-03,2.52\n")
    got = {}
    monkeypatch.setattr(dh.archive, "write", lambda path, r, why: got.update({path.name: json.loads(json.dumps(r))}))
    assert dh.main([str(tmp_path), *(x for k in ("paths", "books", "high", "s30", "index") for x in (f"--{k}", str(tmp_path)))]) == 0
    r = got["day_held.json"]
    assert set(r["A, where a day's earnings come from"]) == {dh.tp.OURS, dh.tp.INDEX} and set(r["B, the money that lies still"]) == set(dh.sa.WINDOWS)
