"""M2 part 4 (backend/backtest/exit_grid_2026_12.py; vault 2026-12-24-apex-m2-part-4-…): every form of the exits at once ends each trade where
lock_path_2026_12.replay does, and a form is asked where it was not chosen."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import exit_grid_2026_12 as eg
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import target_path_2026_12 as tp

DAYS = tp.sessions()
BARS = 78


def _walk(seed, sessions=26, swing=0.004):
    """[time, open, high, low, close] of some sessions from the day of the purchase, with gaps between the days."""
    rng, price, out = np.random.default_rng(seed), 100.0, []
    for k in range(sessions):
        price *= 1 + rng.normal(0, 0.012)
        for b in range(BARS):
            o, c = price, price * (1 + rng.normal(0.0001, swing))
            m = 5 * b + 30
            out.append((f"{DAYS[10 + k]} {9 + m // 60:02d}:{m % 60:02d}", o, max(o, c) * (1 + abs(rng.normal(0, swing / 3))), min(o, c) * (1 - abs(rng.normal(0, swing / 3))), c))
            price = c
    return out


def _frame(bars, n=0):
    return pd.DataFrame([(n, *b) for b in bars], columns=["trade", "at", "open", "high", "low", "close"])


def test_every_form_ends_a_trade_where_replay_does():
    every, at, seen = eg.forms(), {d: n for n, d in enumerate(DAYS)}, set()
    assert len(every) == 3150 and len(set(every)) == 3150
    for seed in range(6):
        bars = _walk(seed)
        pnl, held = (v.reshape(-1) for v in eg.of_trade(_frame(bars), DAYS[10], DAYS, at))
        entry = bars[BARS - 1][4]
        for n in np.random.default_rng(seed).choice(3150, 250, replace=False):
            target, stop, lock, hold = every[n]
            path = [b for b in bars if DAYS[10] < b[0][:10] <= DAYS[10 + hold]]
            got = lp.replay(path, entry, list(lock or (9.0, 0.5)), target or 9.0, stop) or {"pnl": path[-1][4] / entry - 1, "reason": "TIME", "at": path[-1][0]}
            assert pnl[n] == pytest.approx(got["pnl"], abs=1e-12) and held[n] == at[got["at"][:10]] - 10, (seed, every[n], got)
            seen.add(got["reason"])
    assert seen == {"TP", "SL", "TSL", "TIME"}


def test_a_trade_without_a_whole_first_day_or_without_a_day_after_it_is_left_out():
    at, bars = {d: n for n, d in enumerate(DAYS)}, _walk(1, 3)
    assert eg.of_trade(_frame(bars[40:]), DAYS[10], DAYS, at) is None and eg.of_trade(_frame(bars[:BARS]), DAYS[10], DAYS, at) is None
    half = [b for b in bars if b[0][:10] != DAYS[10] or b[0][11:] <= "12:55"]
    assert eg.of_trade(_frame(half), DAYS[10], DAYS, at) is not None


def _trades(better, seed=1, n=3000):
    """Trades whose form `better` earns a tenth of a per cent more a day than the others."""
    rng, every = np.random.default_rng(seed), eg.forms()
    base = rng.normal(0.004, 0.05, n)
    pnl = np.repeat(base[:, None], len(every), axis=1) + rng.normal(0, 0.002, (n, len(every)))
    pnl[:, every.index(better)] += 0.012
    picks = pd.DataFrame({"ticker": "A", "date": np.sort(rng.choice(DAYS[:2300], n)), "list": rng.choice([tp.OURS, tp.INDEX], n)})
    return picks, pnl.astype(np.float32), np.full(pnl.shape, 11, np.int8)


def test_a_form_that_is_better_everywhere_is_found_and_one_that_is_better_by_chance_is_not(monkeypatch):
    good = (0.08, 0.10, (0.05, 0.02), 10)
    monkeypatch.setattr(eg, "follow", lambda paths, log: _trades(good))
    r = eg.read(None, None)
    assert r["the answer"] == "put to him for demo" and all(w["the best"] == eg.label(good) and w["asked"]["odds of 100"] == 100 and w["the best one's place where it is asked"] == 1 for w in r["chosen and asked"].values())
    assert set(r["each number by itself"]["target"]) == {eg.label((t, *eg.SATURDAY[1:])) for t in (0.05, 0.07, 0.08, 0.10, None)} and len(r["each number by itself"]["lock"]) == 20
    rng = np.random.default_rng(5)

    def nothing(paths, log):
        picks, pnl, held = _trades(good)
        pnl = pnl * 0 + rng.normal(0.004, 0.05, (len(picks), 1)).astype(np.float32) + rng.normal(0, 0.01, pnl.shape).astype(np.float32)
        return picks, pnl, held
    monkeypatch.setattr(eg, "follow", nothing)
    r = eg.read(None, None)
    assert r["the answer"].startswith("the exits stand on a plateau")
    assert all(w["where it was chosen"]["a day held, more at an equal swing"] > w["asked"]["a day held, more at an equal swing"] for w in r["chosen and asked"].values())


def test_a_day_held_is_counted_after_the_cost_and_at_an_equal_swing():
    pnl, held = np.array([[0.01, 0.02], [0.03, 0.06]]), np.array([[4, 9], [4, 9]])
    rate, swing = eg.a_day(pnl, held)
    assert rate == pytest.approx([(0.04 - 0.001) / 10, (0.08 - 0.001) / 20]) and swing[1] / swing[0] == pytest.approx(2 / 2 ** 0.5)
    assert eg.level(pnl, held, 0) == pytest.approx([rate[0], rate[1] * swing[0] / swing[1]])
    months = np.array(["2020-01", "2020-02"])
    got = eg.lead(pnl[:, 1], held[:, 1], pnl[:, 0], held[:, 0], months)
    assert got["a day held, more at an equal swing"] == pytest.approx(rate[1] * swing[0] / swing[1] - rate[0]) and got["a trade"] == pytest.approx(0.04)


def test_the_stored_trades_are_followed_and_a_form_that_ends_otherwise_stops_the_run(tmp_path, monkeypatch):
    pd.DataFrame({"ticker": ["A", "B", "C"], "date": [DAYS[10]] * 3, "sector": "S", "list": [tp.OURS, tp.INDEX, tp.INDEX]}).to_parquet(tmp_path / "picks.parquet", index=False)
    pd.DataFrame({"trade": [0, 1, 2], "form": "x", "pnl": 0.0, "reason": ["TP", "TP", "END"], "hold": 3}).to_parquet(tmp_path / "model.parquet", index=False)
    pd.concat([_frame(_walk(n), n) for n in range(3)]).to_parquet(tmp_path / "bars_000.parquet", index=False)
    picks, pnl, held = eg.follow(tmp_path, lambda m: None)
    assert picks["ticker"].tolist() == ["A", "B"] and pnl.shape == held.shape == (2, 3150)                 # the third has no end of its own in the data
    monkeypatch.setattr(eg, "SATURDAY", (0.06, 0.10, (0.04, 0.01), 25))
    monkeypatch.setattr(eg.tp, "followed", lambda *a: {"it": (0.5, "TP", 1)})
    with pytest.raises(RuntimeError, match="ends otherwise than replay in 2 trades"):
        eg.follow(tmp_path, lambda m: None)


def test_the_result_is_written_through_the_writer(tmp_path, monkeypatch):
    got = {}
    monkeypatch.setattr(eg, "read", lambda paths, log: {"the answer": "x"})
    monkeypatch.setattr(eg.archive, "producer", lambda why: {})
    monkeypatch.setattr(eg.archive, "write", lambda path, r, why: got.update({path.name: why}))
    assert eg.main([str(tmp_path), "--paths", str(tmp_path)]) == 0 and got == {"exit_grid.json": eg.WHY}
