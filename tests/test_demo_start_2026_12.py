"""Demo as it starts on 2026-12-28 (vault 2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md): each
step on a case with a known answer. No engine run."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import demo_start_2026_12 as ds
from backend.config import EXCLUDED_SECTORS

rb, wh = ds.rb, ds.wh


def test_the_arms_are_the_rulings():
    assert ds.ARMS[ds.MONDAY] == ("demo", False, "half", ("ConsumerStaples", "Utilities"))          # R225 a, R226 a, R220 b
    assert ds.ARMS[ds.LIVE] == ("live", True, "stop", ()) and ds.ARMS[ds.TODAY] == ("demo", True, "stop", ())
    assert set(ds.ARMS["with all four"][3]) == set(EXCLUDED_SECTORS)                                # every one is closed today


def test_a_sector_is_open_in_its_own_book_only(monkeypatch):
    seen = {}

    def one_run(pre, closed, cfg, arm, chance, draw, start=None, end=None, begin="the test's"):
        seen[len(seen)] = (sorted(EXCLUDED_SECTORS), cfg, arm, chance, draw, start, end, begin)
        return {}
    monkeypatch.setattr(rb, "one_run", one_run)
    monkeypatch.setattr(ds, "_SHARED", {"pre": {}, "closed": set(), "files": {"demo": "D", "live": "L"}})
    before = dict(EXCLUDED_SECTORS)
    ds.book(ds.MONDAY, 3, "a", "b")
    ds.book(ds.LIVE, 1)
    ds.book(ds.MONDAY + ds.OWN, 3)
    assert seen[0] == (["Financials", "Materials"], "D", (False, True, "half"), ds.CHANCE, 3, "a", "b", "the test's")
    assert seen[1] == (sorted(before), "L", (True, True, "stop"), ds.CHANCE, 1, None, None, "the test's")
    assert seen[2] == (["Financials", "Materials"], "D", (False, True, "half"), ds.CHANCE, 3, None, None, ds.DEMO_DOLLARS)
    assert ds.LIVE + ds.OWN not in ds.ACCOUNTS and len(ds.ACCOUNTS) == 13
    assert list(EXCLUDED_SECTORS.items()) == list(before.items())


def _got(n_closed, n_days=30, why=("TP", "SL", "TSL", "TIME")):
    days = [f"d{k:02d}" for k in range(n_days)]
    exits = [("d00", days[1 + k], why[k % len(why)]) for k in range(n_closed)] + [("d00", days[-1], "END_OF_BACKTEST")]
    log = [("d00", "Utilities" if k < 3 else "Energy", {"TP": 0.06, "SL": -0.08, "TSL": 0.03, "TIME": -0.01}[why[k % len(why)]], 1 + k) for k in range(n_closed)]
    return {"days": days, "exits": exits, "log": [*log, ("d00", "Utilities", 0.5, 29)], "book": pd.DataFrame({"positions": range(n_days)}, index=days)}


def test_a_start_is_read_when_its_twentieth_trade_has_closed():
    row = ds.twenty(_got(24))
    assert row["sessions"] == 21 and row["positions after a month"] == ds.AFTER - 1            # the twentieth left on the 21st session
    assert [row[k] for k in ds.KINDS] == [5, 5, 5, 5] and row["winners"] == 10
    assert row["days held"] == pytest.approx(10.5) and row["in the opened sectors"] == 3       # the last four, and the open one, are not read
    assert row["a target exit's result"] == pytest.approx(0.06) and row["a stop exit's result"] == pytest.approx(-0.08)
    assert ds.twenty(_got(24, why=("TP",)))["a stop exit's result"] is None
    late = ds.twenty(_got(19))
    assert late == {"sessions": 31, "positions after a month": 20.0}                           # nineteen: the start never got there
    assert ds.twenty({**_got(3, n_days=10)})["positions after a month"] is None


def test_the_starts_leave_room_for_a_whole_run():
    days = [str(k) for k in range(200)]
    got = ds.starts(days)
    assert got[0] == ("0", str(ds.SHORT - 1)) and [int(a) for a, _ in got] == list(range(0, 117, rb.STEP))
    assert all(int(b) - int(a) + 1 == ds.SHORT for a, b in got) and int(got[-1][1]) <= 199
    assert ds.starts(days[: ds.SHORT - 1]) == []


def _own(n=400, seed=1):
    rng = np.random.default_rng(seed)
    return pd.DataFrame({"arm": ds.MONDAY, "draw": 1, "start": "d", "under": False, "sessions": rng.normal(25, 5, n), "winners": rng.normal(13, 2, n),
                         "days held": rng.normal(8, 1, n), "a stop exit's result": np.where(rng.random(n) < 0.2, np.nan, -0.08)})


def test_the_check_calls_few_of_its_own_starts_wrong_and_finds_a_planted_fault():
    own = _own()
    band = ds.bands(own)
    assert set(band) == {"sessions", "winners", "days held", "a stop exit's result"} and band["a stop exit's result"] == (-0.08, -0.08)
    k = ds.allowed(own, band)
    assert k == 1 and ds.misbehaves(own, band, k).mean() <= ds.WRONG_AT_MOST < ds.misbehaves(own, band, k - 1).mean()
    planted = own.assign(**{"winners": own["winners"] - 8, "days held": own["days held"] + 5})
    assert ds.misbehaves(planted, band, k).mean() > 0.95
    silent = pd.DataFrame({"sessions": [float(ds.SHORT + 1)], "winners": [np.nan], "days held": [np.nan], "a stop exit's result": [np.nan]})
    assert list(ds.outside(silent, band)) == [1] and list(ds.misbehaves(silent, band, k)) == [True]     # hardly trades: a miss by itself


def test_the_twenty_trades_read_the_layer_as_a_fault():
    own = _own()
    out = ds.twenty_trades(pd.concat([own.assign(under=[k % 4 == 0 for k in range(len(own))]), _own(200, 2).assign(arm=ds.TODAY, sessions=70.0)]))
    assert out["layer still on, caught"] == 1.0 and out["own starts called wrong"] <= ds.WRONG_AT_MOST
    assert out["starts"] == 400 and out["SPY under its average at the start"]["starts"] == 100 and out["own starts that never closed twenty"] == 0.0


def test_the_count_after_a_month_and_its_mark():
    got = _got(24)
    assert ds.month(got) == {"held": ds.AFTER - 1, "bought": 25}                               # all bought on the first day
    late = {**got, "exits": [("d25", "d28", "TP"), *got["exits"]]}
    assert ds.month(late)["bought"] == 25 and ds.month(_got(3, n_days=10)) == {"held": 9, "bought": 4}
    rows = [{"arm": a, "window": "IS", "start": f"s{k:02d}", "draw": 1, "under": k < 10, "month": {"held": n, "bought": 2 * n}}
            for k in range(40) for a, n in ((ds.LIVE, 5), (ds.MONDAY, 5 + (0 if k in (0, 1) else 8)), (ds.TODAY, 5 + (9 if k % 4 == 0 else 1)))]
    out = ds.count_against_live(pd.DataFrame(rows))
    assert out["all starts"]["held"] == {"starts": 40, "demo": 12.6, "live": 5.0, "layer still on": 8.0, "mark": 8.0,
                                         "right builds that reach it": 0.95, "builds that did not take and reach it": 0.25}
    assert out["all starts"]["bought"]["mark"] == 16.0 and out["SPY under its average"]["held"]["starts"] == 10
    shut = [{**r, "month": {"held": 0, "bought": 0}} if r["start"] in ("s02", "s20", "s21", "s22") else r for r in rows]             # a month VIX closes for both
    got = ds.count_against_live(pd.DataFrame(shut))
    assert got["all starts, somebody could buy"]["held"]["starts"] == 36 and got["SPY under its average, somebody could buy"]["held"]["starts"] == 9
    assert got["all starts"]["held"]["mark"] == 0.0 and got["all starts, somebody could buy"]["held"]["mark"] == 8.0
    assert "month" not in ds.measures(pd.DataFrame(rows))


def test_the_lead_is_read_apart_when_the_index_is_weak(monkeypatch):
    n = 63 + 2 * rb.STEP + 1
    days = [f"d{k:03d}" for k in range(n + 1)]
    a = np.zeros(n)
    a[:63] = 0.001                                                                   # ahead in the first period, less in the second and third
    d = pd.DataFrame([{"arm": x, "window": "IS", "draw": 1, "days": days, "returns": list(r)} for x, r in (("A", a), ("B", np.zeros(n)))])
    monkeypatch.setattr(rb, "PERIODS", {"3 months": 63})
    got = ds.lead(d, "A", "B", {"IS": {"d001"}})["3 months"]
    assert got["all starts"]["periods"] == 3 and got["all starts"]["ahead"] == 1.0
    assert got["SPY under its average"]["periods"] == 1 and got["SPY under its average"]["mean"] == pytest.approx(1.001 ** 63 - 1)     # the first day's return is d001's
    assert got["all starts"]["mean"] == pytest.approx(np.mean([1.001 ** m - 1 for m in (63, 42, 21)]))


def test_the_read_says_when_the_brake_stops_the_sectors(tmp_path):
    rng = np.random.default_rng(3)
    base = {w: rng.normal(0.0004, 0.006, 300) for w in wh.RUNS}
    days = [f"{k:03d}" for k in range(301)]
    own = _own(60)

    def write(cost):
        for w in wh.RUNS:
            gain = {ds.MONDAY: cost, ds.LIVE: -0.0005, ds.MONDAY + ds.OWN: -0.0001}
            long = [{"arm": a, "draw": n, "days": days, "returns": list(base[w] + gain.get(a, 0.0)), "trades": 10, "closed_fall": 0.05,
                     "positions": 5.0, "invested": 0.4, "highest": 0.6, "at_limit": 0.1, "hold": 7.0, "opened": 0.1} for a in ds.ACCOUNTS for n in (1, 2)]
            short = [{**r, "start": f"{k}", "month": {"held": 5, "bought": 9}} for a in (ds.MONDAY, ds.TODAY, ds.LIVE, ds.MONDAY + ds.OWN, ds.TODAY + ds.OWN)
                     for k, r in enumerate(own.assign(arm=a).astype(object).where(own.notna(), None).to_dict("records"))]
            (tmp_path / f"runs_{w}.json").write_text(json.dumps({"long": long, "short": short, "under": days[:100]}, default=float))
        return ds.read(tmp_path, [0.16, 0.10])
    worse, better = write(-0.0002), write(+0.0002)
    assert worse["the brake stops"][ds.MONDAY] and not better["the brake stops"][ds.MONDAY] and not worse["the brake stops"]["with Utilities"]
    assert better["the brake stops, own account"][ds.MONDAY + ds.OWN] and better["what the smallest order costs"][ds.MONDAY]["cagr"]["mean"] < 0
    assert better["the brake, against R225 and R226"][ds.MONDAY]["ahead"]["cagr"] == 6 and better["demo against live"]["yearly"]["cagr"]["mean"] > 0
    assert list(better["arms"]) == ds.ACCOUNTS and better["what the smallest order costs"][ds.BESIDE]["cagr"]["mean"] == 0.0
