"""What the halt does to a whole book, and the ways to start again (vault 2026-12-23-apex-m4-what-the-halt-does-to-demos-new-form-and-how-
much-is-out-preregistration.md; backend/backtest/halt_2026_12.py)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import engine_fast
from backend.backtest import halt_2026_12 as h
from tests.test_engine_flag_off_parity import END, RUN_KW, START, synthetic_precomputed

DAYS = [f"d{k:02d}" for k in range(40)]


def _ask(closed, way, level=0.10, under=frozenset(), begin=1000.0):
    return h.decided(DAYS, closed, begin, level, way, set(under))


# ── the halt, day by day ──────────────────────────────────────────────────────

def test_a_day_whose_closed_trades_stand_the_level_under_the_highest_point_buys_nothing():
    share, halts = _ask({"d02": [100.0], "d05": [-60.0, -50.0], "d09": [20.0]}, h.LEFT)              # 1100, then 990: ten per cent under; 1010 on d09 lifts it
    assert share[:12] == [1.0] * 5 + [0.0] * 4 + [1.0] * 3 and halts == [{"from": "d05", "sessions": 4, "again": None}]


def test_the_highest_point_is_taken_trade_by_trade_as_the_engine_does():
    assert _ask({"d01": [110.0, -111.0]}, h.LEFT)[0][1] == 0.0                                      # 1110 within the day, then 999
    assert _ask({"d01": [-111.0, 110.0]}, h.LEFT)[0][1] == 1.0                                      # never over 1000


def test_after_so_many_sessions_the_count_starts_where_the_account_stands():
    share, halts = _ask({"d02": [-150.0], "d30": [-60.0]}, h.WAIT)
    assert share == [1.0] * 2 + [0.0] * h.SESSIONS + [1.0] * (38 - h.SESSIONS) and halts == [{"from": "d02", "sessions": 25, "again": "d27"}]      # 60 of 850 is no new halt


def test_when_spy_is_over_its_average_but_never_the_same_day():
    share, halts = _ask({"d02": [-150.0]}, h.SPY, under={"d03", "d04"})
    assert share[:7] == [1.0, 1.0, 0.0, 0.0, 0.0, 1.0, 1.0] and halts[0]["again"] == "d05"
    assert _ask({"d02": [-150.0]}, h.SPY)[1][0] == {"from": "d02", "sessions": 1, "again": "d03"}


def test_half_size_lasts_until_the_fall_is_under_half_the_level():
    share, halts = _ask({"d02": [-120.0], "d05": [60.0], "d08": [20.0], "d12": [-60.0]}, h.HALF)     # 12 %, 6 %, 4 %, 10 % again
    assert share[:13] == [1.0] * 2 + [0.5] * 6 + [1.0] * 4 + [0.5] and [x["sessions"] for x in halts] == [6, 28]


def test_without_a_level_every_day_is_whole():
    assert _ask({"d02": [-900.0]}, h.NEVER, level=None) == ([1.0] * 40, [])


# ── the book that settles ─────────────────────────────────────────────────────

PRE = synthetic_precomputed()
OPEN = [d.isoformat() for d in PRE["trading_days"] if START <= d <= END]


def _engine(scale, **kw):
    res = engine_fast.run(START.isoformat(), END.isoformat(), precomputed=PRE, exposure_factor=scale, **{**RUN_KW, **kw})
    log = res["trade_log"]
    return {"exits": [(t["entry_date"], t["exit_date"], t["exit_reason"]) for t in log], "pnl": [t["pnl"] for t in log], "log": log}


@pytest.mark.parametrize("level", [0.001, 0.003, 0.01])
@pytest.mark.parametrize("sessions", [3, 10])
def test_a_book_run_again_for_each_halt_is_the_engines_own(monkeypatch, level, sessions):
    monkeypatch.setattr(h, "SESSIONS", sessions)
    begin = float(engine_fast.run(START.isoformat(), END.isoformat(), precomputed=PRE, **RUN_KW)["initial_balance"]) if "initial_balance" not in RUN_KW else float(RUN_KW["initial_balance"])
    whole = dict.fromkeys(OPEN, 1.0)
    own = _engine(whole, l0_portfolio_halt_m4_drawdown=level, m4_reset_sessions=sessions)
    got, halts = h.settled(_engine, OPEN, begin, level, h.WAIT, set())
    assert got["log"] == own["log"]
    nobody = _engine(whole, l0_portfolio_halt_m4_drawdown=level)
    assert h.settled(_engine, OPEN, begin, level, h.LEFT, set())[0]["log"] == nobody["log"]
    if level == 0.001:
        assert halts and own["log"] != _engine(whole)["log"]                                          # the halt changed the path


def test_a_level_nobody_reaches_is_the_book_itself_and_one_that_never_settles_is_said():
    asked = []
    got, halts = h.settled(lambda s: asked.append(1) or _engine(s), OPEN, 10_000.0, 1.0, h.WAIT, set())
    assert got["log"] == _engine(dict.fromkeys(OPEN, 1.0))["log"] and halts == [] and len(asked) == 1
    flip = iter([-500.0, 0.0] * h.TURNS)
    with pytest.raises(RuntimeError, match="not settled"):
        h.settled(lambda s: {"exits": [("a", OPEN[1], "SL")], "pnl": [next(flip)]}, OPEN, 1000.0, 0.10, h.LEFT, set())


def test_a_share_of_the_account_reaches_every_day():
    seen = []
    h.settled(lambda s: seen.append(s) or {"exits": [], "pnl": []}, DAYS, 1000.0, None, h.NEVER, set(), out=0.5)
    assert set(seen[0].values()) == {0.5}


# ── the read ──────────────────────────────────────────────────────────────────

def _row(arm, draw, closed, returns=None, halts=(), days=None):
    n = len(closed)
    return {"arm": arm, "draw": draw, "days": days or [str(d) for d in np.arange("2020-01-01", n, dtype="datetime64[D]")], "returns": returns or [0.0] * n, "trades": 10, "closed_fall": 0.1,
            "halts": [{"from": "x", "sessions": 5, "again": None}] * len(halts), "positions": 10.0, "invested": 0.7, "closed": list(closed)}


def test_how_often_a_level_is_met_within_so_long():
    flat, falls = [1000.0] * 400, [1000.0] * 200 + [890.0] * 200                                        # eleven per cent, once
    got = h.met([_row(h.NEVER, 1, flat), _row(h.NEVER, 2, falls), _row("half out", 1, falls)], h.NEVER)
    starts = len(range(0, 400 - 63, 21))
    hit = sum(k <= 199 and k + 63 >= 200 for k in range(0, 400 - 63, 21))
    assert got["3 months"] == {"6%": pytest.approx(hit / starts / 2), "10%": pytest.approx(hit / starts / 2), "16%": 0.0, "20%": 0.0} and hit > 0


def test_a_year_is_read_only_where_the_window_holds_it_whole():
    days = [str(d) for d in np.arange("2020-01-01", "2021-07-01", dtype="datetime64[D]")]
    row = _row(h.NEVER, 1, [1000.0] * len(days), returns=[0.001] * len(days), days=days)
    assert h.in_years([row], h.NEVER, ("2020",)) == pytest.approx(1.001 ** 366 - 1) and h.in_years([row], h.NEVER, ("2021",)) is None and h.in_years([row], h.WAIT, ("2020",)) is None


@pytest.fixture
def out(tmp_path):
    def books(windows, arms, draws):
        for k, w in enumerate(windows):
            rows = []
            for n in range(1, draws + 1):
                base = np.random.default_rng([k, n]).normal(0.0004, 0.01, 600)
                for a in arms:
                    x = base * h.ARMS[a][2] + (0.0002 if a == h.WAIT else 0.0)
                    rows.append(_row(a, n, 10_000 * np.cumprod(1 + x), returns=x.tolist(), halts=[1] * (2 if a in (h.WAIT, h.SPY) else 0)))
            (tmp_path / f"halt_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": rows}))
    books(h.wh.RUNS, h.ARMS, 2)
    books([f"{h.INDEX}_{w}" for w in h.wd.WINDOWS], h.ON_THE_INDEX, 2)
    return tmp_path


def test_each_way_is_read_against_never_halted_with_its_looks_and_its_halts(out):
    r = h.read(out)
    ours, index = r["our own list"], r["the index as it was"]
    a = ours["against never halted"]
    assert set(a) == set(h.ARMS) - {h.NEVER} and set(index["arms"]) == set(h.ON_THE_INDEX)
    assert a[h.WAIT]["gain a year"] > 0.03 and a[h.WAIT]["looks"] == 4 and a["half out"]["looks"] == 1
    assert a[h.WAIT]["after the looks"] == pytest.approx(max(0.0, 100 - 4 * (100 - a[h.WAIT]["odds of 100 a year is better"])))
    assert ours["arms"][h.WAIT]["halts"] == 2 * 2 * 6 and not a[h.WAIT]["few halts"] and index["against never halted"][h.WAIT]["few halts"]
    assert ours["arms"]["half out"]["worst window's fall"] < ours["arms"][h.NEVER]["worst window's fall"] and a["half out"]["off the worst window's fall"] > 0
    assert set(ours["how often a level is met"]) == set(h.SHARES)
    assert ours["how often a level is met"]["half"]["12 months"]["10%"] <= ours["how often a level is met"]["the whole account"]["12 months"]["10%"]


def test_each_halt_is_set_beside_the_markets_low(monkeypatch, tmp_path):
    days = [f"d{k:03d}" for k in range(300)]
    spy = pd.Series([100.0 - k * 0.2 for k in range(100)] + [80.0 + (k - 100) * 0.1 for k in range(100, 300)], index=days)              # the low on d100
    monkeypatch.setattr(h, "spy_closes", lambda outdir: spy)
    rows = [{"arm": h.WAIT, "halts": [{"from": "d095"}, {"from": "d110"}]}, {"arm": h.WAIT, "halts": [{"from": "d095"}]}, {"arm": h.LEFT, "halts": [{"from": "d001"}]}]
    monkeypatch.setattr(h, "stored", lambda outdir, windows: ({"IS": rows if windows == list(h.wh.RUNS) else []}, "a"))
    monkeypatch.setattr(h.archive, "producer", lambda *a, **k: {"commit": "b"})
    assert h.main([str(tmp_path), "--low"]) == 0
    r = json.loads((tmp_path / "halt_low.json").read_text())
    assert [(x["from"], x["the low"], x["sessions from it"]) for x in r["our own list"]] == [("d095", "d100", -5), ("d110", "d100", 10)] and r["the index as it was"] == []
    assert r["our own list"][0]["SPY after"] == pytest.approx(spy["d155"] / spy["d095"] - 1) and r["run at commit"] == "a"


def test_spys_closes_are_one_series_over_the_windows(monkeypatch, tmp_path):
    def window(w, outdir):
        k = list(h.wh.RUNS).index(w)
        index = pd.DatetimeIndex(pd.bdate_range("2020-01-01", periods=3) + pd.Timedelta(days=7 * k))
        return {"raw_data": pd.DataFrame({("SPY", "Close"): [1.0 + k, None, 3.0 + k]}, index=index)}
    from backend.backtest import engine_fast as ef
    monkeypatch.setattr(h.rb, "_prepare", window)
    monkeypatch.setattr(ef, "_SIGNAL_CACHE_DIR", tmp_path / "cache")
    s = h.spy_closes(tmp_path)
    assert len(s) == 2 * len(h.wh.RUNS) and s.iloc[0] == 1.0 and s.index[0] == "2020-01-01" and list(s.index) == sorted(s.index)
    monkeypatch.setattr(h.rb, "_prepare", lambda w, outdir: pytest.fail("prepared again"))
    pd.testing.assert_series_equal(h.spy_closes(tmp_path), s, check_names=False)                       # the second time it is read, to the last figure
    monkeypatch.setattr(h.wh, "RUNS", {"IS": ("2020-01-01", "2020-01-03")})
    monkeypatch.setattr(h.rb, "_prepare", window)
    assert len(h.spy_closes(tmp_path)) == 2                                                             # other windows are another store


def test_books_of_two_commits_are_not_read_as_one(out):
    p = out / f"halt_{next(iter(h.wh.RUNS))}.json"
    p.write_text(p.read_text().replace('"commit": "a"', '"commit": "b"'))
    with pytest.raises(ValueError, match="more than one commit"):
        h.read(out)


# ── the run ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("window, book", [("IS", "roster_book"), (f"{h.INDEX}_IS", "index_book")])
def test_an_arm_is_run_on_its_own_list_and_a_control_that_fails_stops_the_run(tmp_path, monkeypatch, window, book):
    import pandas as pd
    asked = []

    def one(draw, scale, engine=None):
        asked.append((draw, engine))
        n = len(OPEN)
        got = _engine(scale or dict.fromkeys(OPEN, 1.0), **{k: v for k, v in (engine or {}).items()})
        return {**got, "returns": got["pnl"], "book": pd.DataFrame({"positions": [1.0] * n, "invested": [0.5] * n}), "trades": 3, "closed_fall": 0.02}
    other = "index_book" if book == "roster_book" else "roster_book"
    monkeypatch.setattr(h, book, one)
    monkeypatch.setattr(h, other, lambda *a, **k: pytest.fail("the other list"))
    monkeypatch.setattr("backend.backtest.excluded_sectors_2026_12._map", lambda fn, jobs, workers: map(fn, jobs))
    monkeypatch.setattr(h, "_SHARED", {"window": window, "days": OPEN, "closed": set()})
    h._run(tmp_path, window, {"commit": "a"}, (h.NEVER, h.WAIT), [1, 2], 1, lambda t: None)
    got = json.loads((tmp_path / f"halt_{window}.json").read_text())
    assert [(r["arm"], r["draw"]) for r in got["books"]] == [(h.NEVER, 1), (h.NEVER, 2), (h.WAIT, 1), (h.WAIT, 2)] and all(c["the engine's own"] for c in got["control"])
    assert len(got["books"][0]["closed"]) == len(OPEN)
    monkeypatch.setattr(h, "_control", lambda n: {"draw": n, "the engine's own": False, "a level nobody reaches": True})
    with pytest.raises(RuntimeError, match="the control does not hold"):
        h._run(tmp_path, window, {"commit": "a"}, (h.NEVER,), [1], 1, lambda t: None)


def test_the_new_form_is_saturdays_on_the_account_it_begins_with(monkeypatch):
    seen = {}
    monkeypatch.setattr(h.rb, "one_run", lambda pre, closed, cfg, arm, chance, draw, **k: seen.update(k, cfg=cfg, arm=arm, chance=chance) or {})
    monkeypatch.setattr(h, "_SHARED", {"pre": {}, "closed": set(), "window": "IS", "demo": {"l3_score_threshold_min": 0.6, "l1_eligibility_macro_event_days": 1, "l1_eligibility_macro_pre_event_penalty": 0.05},
                                       "place": {}, "asked": {}, "start": "2017-01-04"})
    h.roster_book(1, {"a": 1.0})
    assert (seen["begin"], seen["add"], seen["arm"], seen["cfg"]["l3_score_threshold_min"], seen["scale"]) == (10_000.0, "down", (False, True, "half"), 0.0, {"a": 1.0})
    h.index_book(1, None, {"m4_reset_sessions": 25})
    assert seen["start"] == "2017-01-04" and seen["engine"]["m4_reset_sessions"] == 25 and seen["chance"] == h.wd.OTHER_LOCKS and seen["cfg"]["l3_score_threshold_min"] == 0.0
