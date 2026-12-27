"""backend/backtest/demo_replay_bar_2026_12.py: the bar demo's closed trades are read against (R223 a, 2026-12-27)."""
import json
import sqlite3

import numpy as np
import pytest

from backend.backtest import demo_replay_bar_2026_12 as bar

T = {"id": 1, "ticker": "AAA", "timestamp": "2026-08-03T15:02:00+00:00", "price": 100.0, "price_exit": 107.0, "exited_at": "2026-08-05T15:00:00+00:00", "exit_reason": "TP"}


def bars(*closes, day="2026-08-04"):
    out, before = [], closes[0]
    for i, c in enumerate(closes):
        out.append((f"{day} {9 + (30 + 5 * i) // 60:02d}:{(30 + 5 * i) % 60:02d}", before, max(before, c), min(before, c), c))
        before = c
    return out


def test_a_poll_sells_at_the_price_it_sees_and_the_test_at_its_level():
    path = bars(102, 107)
    assert bar.a_poll(T, path) == {"reason": "TP", "result": pytest.approx(0.07)}
    assert bar.the_test(T, path) == {"reason": "TP", "result": pytest.approx(0.06)}
    fell = bars(98, 92.5)
    assert bar.a_poll(T, fell)["reason"] == "SL" and bar.a_poll(T, fell, {"sl": 0.08})["reason"] == "OPEN"       # the wrong build holds on
    locked = bars(104.5, 103.4)
    assert bar.a_poll(T, locked)["reason"] == "TSL" and bar.a_poll(T, locked, {"trigger": 0.0})["reason"] == "OPEN"
    late = bars(101, 101) + bars(102, 101.5, day=bar.last_day(T, 10))
    assert bar.a_poll(T, late, {"hold": 10}) == {"reason": "TIME", "result": pytest.approx(0.02)} and bar.a_poll(T, late)["reason"] == "OPEN"
    assert bar.the_test(T, late)["reason"] == "OPEN" and bar.last_day({**T, "exited_at": "2026-12-15T15:00:00+00:00"}) < bar.last_day(T)
    assert bar.the_test(T, bars(101, 101) + bars(102, 103, day=bar.last_day(T))) == {"reason": "TIME", "result": pytest.approx(0.03)}


def test_the_bar_is_set_on_the_trades_and_a_wrong_build_goes_over_it():
    test = [{"reason": "TP", "result": 0.06}] * 40
    booked = [{"reason": "TP", "result": 0.06 + (0.004 if i % 4 else 0.0)} for i in range(38)] + [{"reason": "SL", "result": -0.07}] * 2
    b = bar.the_bar(booked, test, np.random.default_rng(1))
    assert (b["apart"], b["same reason"], b["agree"]) == (0.005, 38, 38) and b["may_be_apart"] == 2
    assert bar.over(booked, test, b) == (38, 0.0)
    assert bar.over([{"reason": "TSL", "result": 0.03}] * 40, test, b) == (0, 1.0)


def test_the_run_reads_demo_s_trades_and_fetches_a_path_once(tmp_path, monkeypatch, capsys):
    rows = [{**T, "id": i, "price_exit": 106.0} for i in range(25)] + [{**T, "id": 90, "exit_reason": "REGIME"}, {**T, "id": 91, "exited_at": "2027-01-04T15:00:00+00:00"}]
    monkeypatch.setattr(bar.demo_watch, "closed_trades", lambda conn, since: rows)
    monkeypatch.setattr(bar.sqlite3, "connect", lambda *a, **k: sqlite3.Connection(":memory:"))
    asked, written = [], []
    monkeypatch.setattr(bar.archive, "write", lambda path, result, why: written.append((path.name, result)))
    monkeypatch.setattr(bar.path_of, "__defaults__", (lambda *a: asked.append(a) or [*bars(107, day="2026-08-03")[:1], *bars(102, 107)],))
    assert bar.main([str(tmp_path / "out")]) == 0 and bar.main([str(tmp_path / "out")]) == 0
    assert len(asked) == 25 and len(json.loads((tmp_path / "out/3.json").read_text())) == 3
    out = capsys.readouterr().out
    assert "25 trades: same reason 25, agree 25; apart beyond 0.00 points, at most 0 of 20" in out and "no lock" in out
    assert written[0][0] == "bar.json" and written[0][1]["trades"] == 25 and set(written[0][1]["builds"]) == {"awake", *bar.WRONG}
