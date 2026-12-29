"""S45 part 2 (backend/backtest/past_reports_2026_12.py; vault 2026-12-24-apex-s45-… § Part 2): a trade held past its own exit after a report."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import past_reports_2026_12 as pr

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-04", periods=400)]


def _trade(**kw):
    return {"ticker": "A", "date": DAYS[10], "k": 10, "hold": 5, "next": 13.0, "pnl": 0.06, "reason": "TP", "early": 0.02, **kw}


def test_a_trade_is_held_to_so_many_sessions_after_the_answer_unless_it_falls_through_the_stop():
    close = np.full((60, 1), 100.0)
    close[15:, 0] = 107.0
    close[18, 0] = 110.0
    e = pd.DataFrame([_trade(), _trade(reason="SL", pnl=-0.08), _trade(hold=20, reason="TIME", pnl=0.03), _trade(next=57.0, hold=48)])
    pnl, hold, held = pr.longer(e, close, np.zeros(4, int), 5)
    assert held.tolist() == [True, False, False, False] and pnl.tolist() == pytest.approx([0.10, -0.08, 0.03, 0.06]) and hold.tolist() == [8, 5, 20, 48]
    close[16, 0] = 91.9                                                                                # the stop loss is still in force
    assert pr.longer(e, close, np.zeros(4, int), 5)[0][0] == pytest.approx(-0.081) and pr.longer(e, close, np.zeros(4, int), 5)[1][0] == 6
    close[15:, 0] = np.nan
    assert pr.longer(e, close, np.zeros(4, int), 5)[2].tolist() == [False] * 4                       # no price: as it went


def _world(drift):
    """Names that rise `drift` a session for twenty sessions after each report, whose trades end the day after the answer."""
    rows, moves = [], rng_moves(3)
    for n in range(40):
        for r in range(20 + n % 5, 360, 60):
            moves.iloc[r + 1:r + 21, n] += drift
            for k in (r - 3, r - 2, r - 1):
                rows.append({"ticker": f"N{n:02d}", "date": DAYS[k], "k": k, "hold": r + 1 - k, "next": float(r), "pnl": 0.0, "reason": "TP", "early": 0.0})
    close = 100 * (1 + moves).cumprod()
    e = pd.DataFrame(rows)
    e["pnl"] = [close.iloc[k + h][t] / close.iloc[k][t] - 1 for k, h, t in zip(e["k"], e["hold"], e["ticker"])]
    return e, close


def rng_moves(seed):
    return pd.DataFrame(np.random.default_rng(seed).normal(0, 0.005, (400, 40)), index=DAYS, columns=[f"N{n:02d}" for n in range(40)])


def test_a_planted_rise_after_reports_is_found_and_nothing_is_not():
    up = pr.of_list(*_world(0.003), DAYS)
    ten = up["at least 10 sessions after"]
    assert ten["mean"] == pytest.approx(0.027, abs=0.01) and ten["odds of 100"] == 100 and ten["held longer, of all"] == 1.0 and ten["sessions held"] > up["as they went"]["sessions held"]
    assert pr.answer(up, up) == "the exits are held back [5, 10, 20] sessions after a report, in a book of its own"
    assert not any(k.startswith("beside: a session") and v["trades without one"] for k, v in ten.items())                                # every trade here has a report in it
    sold = ten["beside: what had sold them"]
    assert sold["sold by"] == {"TP": 1.0} and sold["sessions after the answer, the middle one"] == 1.0 and sold["more a trade after a rise"] > 0.01
    none = pr.of_list(*_world(-0.001), DAYS)
    assert pr.answer(none, up).startswith("the trade's own exit decides") and pr.answer(up, none).startswith("the trade's own exit decides")


def test_the_sessions_past_an_exit_are_set_beside_those_of_trades_without_a_report():
    e, close = _world(0.003)
    alone = e.assign(k=e["k"] - 15, next=e["next"], early=np.nan, hold=2)                              # sold two weeks before the report
    alone = alone[alone["k"] >= 0].assign(date=lambda x: [DAYS[k] for k in x["k"]])
    alone["pnl"] = [close.iloc[k + h][t] / close.iloc[k][t] - 1 for k, h, t in zip(alone["k"], alone["hold"], alone["ticker"])]
    r = pr.of_list(pd.concat([e, alone], ignore_index=True), close, DAYS)["at least 5 sessions after"]
    b = next(v for k, v in r.items() if k.startswith("beside: a session"))
    assert b["trades without one"] == len(alone) and b["after a report"] == pytest.approx(0.003, abs=0.0015) and abs(b["without one"]) < 0.0015 and b["odds of 100 the report's is more"] >= 99


def test_the_find_is_asked_of_the_trades_real_prices_ended():
    up, down = _world(0.003), _world(-0.003)
    r = pr.on_real_prices({pr.INDEX: up, pr.OURS: up}, DAYS)
    k = "both lists, at least 20 sessions after"
    assert r["the answer"] == "put to him for demo" and r[k]["n"] == 2 * len(up[0]) and r[k]["odds of 100"] == 100 and r[pr.OURS]["trades"] == len(up[0])
    assert pr.on_real_prices({pr.INDEX: down, pr.OURS: down}, DAYS)["the answer"].startswith("the find was the model's")
    assert pr.on_real_prices({pr.INDEX: up, pr.OURS: _world(-0.0005)}, DAYS)["the answer"] == "asked of the unread quarter"          # over nought together and under it on one of them


def test_the_real_ends_are_read_from_the_stored_bars(tmp_path):
    from backend.backtest import target_path_2026_12 as tp
    real = tp.sessions()
    pd.DataFrame({"ticker": ["A", "B"], "date": [real[10]] * 2, "sector": "S", "list": [pr.OURS, pr.INDEX]}).to_parquet(tmp_path / "picks.parquet", index=False)
    pd.DataFrame({"trade": [0, 1], "form": "x", "pnl": 0.0, "reason": ["TP", "END"], "hold": 3}).to_parquet(tmp_path / "model.parquet", index=False)
    rows = [(n, f"{real[10 + k]} {9 + (5 * b + 30) // 60:02d}:{(5 * b + 30) % 60:02d}", *[100 * 1.01 ** k] * 4) for n in range(2) for k in range(26) for b in range(78)]
    pd.DataFrame(rows, columns=["trade", "at", "open", "high", "low", "close"]).to_parquet(tmp_path / "bars_000.parquet", index=False)
    e = pr.real_trades(tmp_path)
    assert e["ticker"].tolist() == ["A"] and e["reason"].tolist() == ["TP"] and e["hold"].tolist() == [6] and e["pnl"].iloc[0] == pytest.approx(1.01 ** 6 - 1)


def test_both_lists_are_read_and_written(tmp_path, monkeypatch):
    e, close = _world(0.0)
    long = close.stack().rename("Close").reset_index().set_axis(["date", "ticker", "Close"], axis=1)
    long.to_parquet(tmp_path / "bars.parquet", index=False)
    for w in pr.wh.RUNS:
        close.pct_change().to_parquet(tmp_path / f"moves_{w}.parquet")
    monkeypatch.setattr(pr.ar, "sessions", lambda: DAYS)
    monkeypatch.setattr(pr.ht, "spy_closes", lambda o: pd.Series(1.0, index=DAYS))
    monkeypatch.setattr(pr.ar, "events_of", lambda f, d: {})
    monkeypatch.setattr(pr.ar, "ours_of", lambda f, d: {})
    monkeypatch.setattr(pr.ar, "around", lambda t, ev, d: t)
    monkeypatch.setattr(pr.ar, "with_reactions", lambda t, c, s, d: t)
    monkeypatch.setattr(pr.ia, "table", lambda *a: (e, {}))
    monkeypatch.setattr(pr.dr, "table", lambda *a: (e, {}))
    got = {}
    monkeypatch.setattr(pr.archive, "write", lambda path, r, why: got.update({path.name: (r, why)}))
    assert pr.main([str(tmp_path), *(x for k in ("ours", "index", "reports", "filings") for x in (f"--{k}", str(tmp_path)))]) == 0
    r, why = got["past_reports.json"]
    assert why == pr.WHY and r[pr.OURS]["trades"] == r[pr.INDEX]["trades"] == len(e)
    monkeypatch.setattr(pr, "real_trades", lambda paths: pd.concat([e.assign(list=k) for k in (pr.OURS, pr.INDEX)]))
    assert pr.main([str(tmp_path), *(x for k in ("ours", "index", "reports", "filings", "paths") for x in (f"--{k}", str(tmp_path)))]) == 0 and got["past_reports_real.json"][0]["trades followed"] == 2 * len(e)
    folders = [str(tmp_path), *(x for k in ("ours", "index", "reports", "filings") for x in (f"--{k}", str(tmp_path)))]
    assert pr.main([*folders, "--paths", str(tmp_path), "--nobody-sells"]) == 0
    free = got["nobody_sells.json"][0]
    assert free["the answer"] == "the stop loss stays in force during the hold" and free["the daily model"][pr.INDEX]["trades"] == free["real prices"][pr.OURS]["trades"] == len(e)
    with pytest.raises(SystemExit):
        pr.main([*folders, "--nobody-sells"])


def test_with_nobody_selling_a_stopped_trade_is_held_on_like_the_others():
    close = np.full((60, 1), 100.0)
    close[15:, 0] = 90.0
    close[18, 0] = 104.0
    e = pd.DataFrame([_trade(reason="SL", pnl=-0.08), _trade(), _trade(hold=20, reason="SL", pnl=-0.08), _trade(next=57.0, hold=48, reason="SL", pnl=-0.08)])
    pnl, hold, held = pr.longer(e, close, np.zeros(4, int), 5, stop=None)
    assert held.tolist() == [True, True, False, False] and pnl.tolist() == pytest.approx([0.04, 0.04, -0.08, -0.08]) and hold.tolist() == [8, 8, 20, 48]
    assert pr.longer(e, close, np.zeros(4, int), 5)[0].tolist() == pytest.approx([-0.08, -0.10, -0.08, -0.08])


def _stopped(back):
    """Names that go down through the stop loss on the answer, and come `back` that much a session for twenty sessions."""
    moves, rows = rng_moves(5), []
    for n in range(40):
        for r in range(20 + n % 5, 360, 60):
            moves.iloc[r, n] = -0.10
            moves.iloc[r + 1:r + 21, n] += back
            rows.append({"ticker": f"N{n:02d}", "date": DAYS[r - 2], "k": r - 2, "hold": 2, "next": float(r), "pnl": -0.10, "reason": "SL", "early": 0.0})
    return pd.DataFrame(rows), 100 * (1 + moves).cumprod()


def test_what_the_stop_loss_is_worth_in_the_hold_is_read_both_ways():
    up, parts = pr.nobody_sells(*_stopped(0.004), DAYS)
    down, _ = pr.nobody_sells(*_stopped(-0.004), DAYS)
    assert up["mean"] > 0.04 and up["odds of 100"] == 100 and up["parted by the stop loss, of all"] == 1.0 and up["of those parted, better without it"] > 0.9
    assert down["mean"] < -0.04 and down["odds of 100"] == 0 and down["nobody sells"]["worst twentieth"] < down["as ruled"]["worst twentieth"]
    real = pr.together([parts, parts])
    assert pr.without_the_stop(up, up, real).startswith("whole books")
    assert pr.without_the_stop(down, up, real) == pr.without_the_stop(up, down, real) == pr.without_the_stop(up, up, {"gain a trade": 0.0}) == "the stop loss stays in force during the hold"
