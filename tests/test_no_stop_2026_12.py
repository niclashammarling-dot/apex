"""backend/backtest/no_stop_2026_12.py (vault 2026-12-30-apex-no-stop-loss-and-a-shorter-time-stop-…): a trade without a stop loss is sold by its
time stop alone when it falls, both controls stop the books, and the answers follow the note's table."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
from test_exit_grid_2026_12 import DAYS as REAL_DAYS
from test_exit_grid_2026_12 import _frame, _walk

from backend.backtest import engine_fast as ef
from backend.backtest import exit_grid_2026_12 as eg
from backend.backtest import no_stop_2026_12 as ns
from backend.backtest import target_path_2026_12 as tp

DAYS = REAL_DAYS[:30]


def _sold(prices, stop, sessions):
    """The day and the reason a trade bought at 100 on the first day is sold, on closes alone."""
    t = {"ticker": "A", "sector": "S", "entry_date": DAYS[0], "entry_price": 100.0, "peak_price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.5, "tp": 0.06, "sl": stop}
    cache = {("A", d): p for d, p in zip(DAYS, prices)}
    for k, d in enumerate(DAYS[1:len(prices)], 1):
        got = ef._check_exits_fast([t], cache, date.fromisoformat(d), d, 0.06, stop, sessions, None, 0.04, 0.01)
        if got:
            return k, got[0]["record"]["exit_reason"], round(got[0]["record"]["pnl_pct"], 4)
    return None


def test_without_a_stop_loss_a_fall_is_sold_by_the_time_stop_alone_and_the_lock_still_sells():
    fell = [100, 99, 91, 40, 0.01, 0.01, 50, 60, 61, 62, 63, 64]
    assert _sold(fell, 0.08, 10) == (2, "SL", -0.09) and _sold(fell, ns.NEVER, 10) == (10, "TIME", -0.37)          # a bank at nothing is not sold by it either
    assert _sold([100, 105, 103, 90, 80, 70, 70, 70, 70, 70, 70], ns.NEVER, 10) == (2, "TSL", 0.03)
    assert all(k["stop_loss_pct"] == ns.NEVER for k in ns.NO_STOP.values()) and [k["max_hold_days"] for k in ns.EVERY.values()] == [10, 15, 20, 25, 10, 15, 20]


def _book(gain=0.0, seed=1, days=300):
    x = np.random.default_rng(seed).normal(0.0004, 0.01, days) + gain
    return {"days": [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=days + 1)], "returns": x.tolist(), "trades": 9, "closed_fall": 0.17 if gain < 0 else 0.1,
            "book": pd.DataFrame({"invested": [0.5]}), "log": [("d", "S", 0.02, 9), ("d", "S", -0.3 if gain else -0.08, 11)]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """The five windows with a book each; `gain`: arm -> what it earns more a day."""
    gain, arm_of = {}, {}
    monkeypatch.setattr(ns.od.wh, "DRAWS", 200)
    monkeypatch.setattr(ns.ar, "sessions", lambda: DAYS)
    monkeypatch.setattr(ns.ar, "ours_of", lambda *a: {"OWN": [DAYS[2]]})
    monkeypatch.setattr(ns.ar, "events_of", lambda *a: {"BRK.B": [DAYS[2]]})
    monkeypatch.setattr(ns.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(ns.sa, "as_m2s", lambda rows, plateau, w: sum(r["arm"] == ns.sa.TODAY for r in rows))
    windows = [*ns.sa.WINDOWS[ns.sa.OURS], *ns.sa.WINDOWS[ns.sa.INDEX]]

    def each(outdir, high, s30, index, stored):
        for w in windows:
            if not stored(w):
                monkeypatch.setattr(ns.sa, "_SHARED", {"window": w, "pre": {"trading_days": [date.fromisoformat(d) for d in DAYS]}})
                yield w
    monkeypatch.setattr(ns.sa, "each_window", each)
    seen = []

    def held_back(events, h, days, stop=True):
        seen.append((ns.sa._SHARED["window"], sorted(events), h, stop))
        arm_of["now"] = next(a for a, v in ns.AFTER.items() if v == (h, stop))
        return ns.nullcontext()
    monkeypatch.setattr(ns, "held_back", held_back)

    def book(draw, keys=None):
        arm = arm_of.pop("now", None) or next((a for a, v in ns.EVERY.items() if v == keys), ns.sa.TODAY)
        return _book(gain.get(arm, 0.0), draw)
    monkeypatch.setattr(ns.sa, "book", book)
    before = tmp_path / "before"
    before.mkdir()
    for w in windows:
        rows = [{"arm": a, "draw": n, "returns": _book(0.0, n)["returns"]} for a in (ns.fh.PLAIN, ns.fh.FREE, ns.sa.TODAY) for n in ns.sa.draws(w)]
        (before / f"nobody_sells_{w}.json").write_text(json.dumps({"books": rows}))
    return tmp_path, before, gain, seen


def _run(out, before):
    ns.run_all(out, *[out] * 6, before, 1, lambda m: None)


def test_every_window_holds_the_exits_and_those_with_reports_the_holds_too(world):
    out, before, _, seen = world
    _run(out, before)
    arms = {w: {r["arm"] for r in json.loads((out / f"no_stop_{w}.json").read_text())["books"]} for w in ("OLD1", "OOS", "index_IS")}
    assert arms["OLD1"] == {ns.sa.TODAY, *ns.EVERY} and arms["OOS"] == arms["index_IS"] == {ns.sa.TODAY, *ns.EVERY, *ns.AFTER} and ns.RULED in ns.AFTER
    assert {s[1][0] for s in seen if s[0] == "IS"} == {"OWN"} and {tuple(s[1]) for s in seen if s[0] == "index_IS"} == {("BRK-B", "BRK.B")}
    assert {s[2:] for s in seen} == {(h, stop) for h in (10, 15, 20) for stop in (True, False)}


def test_a_book_that_is_not_yesterdays_stops_the_run(world):
    out, before, gain, _ = world
    gain[ns.RULED] = 0.0001
    with pytest.raises(RuntimeError, match="not the books of S45 part 4"):
        _run(out, before)
    with pytest.raises(RuntimeError, match="none to hold them against"):
        ns.as_yesterdays([], before, "IS")


def _real(out, more):
    (out / "no_stop_real.json").write_text(json.dumps({"producer": {}, "trades": 3, "no stop loss": {a: {"both lists": {"a day held, more at an equal swing": more}} for a in ns.NO_STOP}}))


def test_the_answers_follow_the_table(world):
    out, before, gain, _ = world
    first, second = "no stop loss, 15 sessions", "after a report 10 sessions, nobody sells"
    gain.update({first: 0.002, second: -0.002})
    _run(out, before)
    _real(out, 0.1)
    r = ns.read(out)
    assert r["the answers"] == {"after a report": "the stop loss stays", "every trade": f"put to him: {first}"}
    got = r["2. every trade, less today's form"][ns.sa.INDEX][first]
    assert got["after the looks"] == 100 and got["worst trade"] == [-0.3, -0.08] and got["books that met the halt, of all"] == [[0, 20], [0, 20]]
    assert r["1. after a report, less the hold as ruled"][ns.sa.OURS][second]["books that met the halt, of all"] == [[10, 10], [0, 10]]
    _real(out, -0.1)                                                                      # real prices say no: probable at the most
    r = ns.read(out)
    assert r["the answers"]["every trade"].startswith("probable") and "producer" not in r["on real five-minute prices"]


@pytest.mark.parametrize("index, ours, answer", [
    ({"after the looks": 90, "the same at an equal swing": 97, "deeper by": 0.02}, {}, "put to him: a"),
    ({"after the looks": 89, "the same at an equal swing": 80, "deeper by": 0.02}, {}, "probable, asked again of the unread quarter: a"),
    ({"after the looks": 40, "the same at an equal swing": 79, "deeper by": 0.0}, {}, "the stop loss stays"),
    ({"after the looks": 99, "the same at an equal swing": 99, "deeper by": 0.021}, {}, "the stop loss stays"),
    ({"after the looks": 99, "the same at an equal swing": 99, "deeper by": 0.0}, {"the same at an equal swing": 59}, "the stop loss stays"),
    ({"after the looks": 99, "the same at an equal swing": 99, "deeper by": 0.0}, {"deeper by": 0.03}, "the stop loss stays")])
def test_each_line_of_the_table(index, ours, answer):
    assert ns.answer({"a": index}, {"a": {"the same at an equal swing": 60, "deeper by": 0.0, **ours}}) == answer


def test_on_real_prices_the_missing_stop_is_read_and_part_fours_own_holds_come_out_the_same(tmp_path):
    n = 24
    pd.DataFrame({"ticker": "A", "date": REAL_DAYS[10], "sector": "S", "list": [tp.OURS, tp.INDEX] * (n // 2)}).to_parquet(tmp_path / "picks.parquet", index=False)
    pd.DataFrame({"trade": range(n), "form": "x", "pnl": 0.0, "reason": "TP", "hold": 3}).to_parquet(tmp_path / "model.parquet", index=False)
    pd.concat([_frame(_walk(k, swing=0.006), k) for k in range(n)]).to_parquet(tmp_path / "bars_000.parquet", index=False)
    picks, pnl, held = eg.follow(tmp_path, lambda m: None)
    part4 = {"each number by itself": eg.by_itself(picks, pnl, held, eg.forms().index(eg.SATURDAY), picks["date"].str[:7].to_numpy())}
    before = (eg.TARGETS, eg.STOPS, eg.LOCKS)
    r = ns.on_real_prices(tmp_path, part4, lambda m: None)
    assert (eg.TARGETS, eg.STOPS, eg.LOCKS) == before and r["trades"] == n and set(r["no stop loss"]) == set(ns.NO_STOP)
    free = r["no stop loss"]["no stop loss, 25 sessions"]["both lists"]
    assert free["worst trade"] < -0.10 < r["worst trade, demo's form"] < -0.08 and free["sessions held"] > 0
    k = eg.label((*eg.SATURDAY[:3], 15))
    part4["each number by itself"]["sessions"][k]["both lists"]["odds of 100"] += 1
    with pytest.raises(RuntimeError, match="15 sessions with the stop loss kept is another here"):
        ns.on_real_prices(tmp_path, part4, lambda m: None)


def test_what_a_run_needs_is_asked_for_and_the_results_go_through_the_writer(tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        ns.main([str(tmp_path), "--books", "--high", str(tmp_path)])
    got, ran = {}, []
    monkeypatch.setattr(ns.archive, "producer", lambda why: {})
    monkeypatch.setattr(ns.archive, "write", lambda path, r, why: got.update({path.name: why}))
    monkeypatch.setattr(ns, "on_real_prices", lambda paths, part4, log: part4)
    monkeypatch.setattr(ns, "read", lambda out: {})
    monkeypatch.setattr(ns, "run_all", lambda *a: ran.append(a))
    (tmp_path / "p4.json").write_text("{}")
    assert ns.main([str(tmp_path), "--real", "--paths", str(tmp_path), "--part4", str(tmp_path / "p4.json")]) == 0 and ns.main([str(tmp_path), "--read"]) == 0
    assert got == {"no_stop_real.json": ns.WHY, "no_stop.json": ns.WHY}
    folders = [x for n in ("high", "s30", "index", "plateau", "reports", "filings", "before") for x in (f"--{n}", str(tmp_path / n))]
    assert ns.main([str(tmp_path), "--books", *folders, "--workers", "2"]) == 0 and [p.name for p in ran[0][1:8]] == ["high", "s30", "index", "plateau", "reports", "filings", "before"] and ran[0][8] == 2
