"""backend/backtest/exits_by_vix_2026_12.py (vault 2026-12-29-apex-the-exit-cards-read-…): an exit that is better at a high VIX alone is found, one
that is better everywhere or by chance is not, and the trades must be part 4's."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import exit_grid_2026_12 as eg
from backend.backtest import exits_by_vix_2026_12 as ev
from backend.backtest import target_path_2026_12 as tp

DAYS = tp.sessions()[:2300]
VIX = {d: 15.0 if n % 40 < 22 else 24.0 if n % 40 < 37 else 35.0 for n, d in enumerate(DAYS)}
SHORT = (ev.T, ev.S, ev.LOCK, 10)


def _forms():
    with ev.the_forms():
        return eg.forms()


def _trades(better=None, where=(20, 30), more=0.04, n=2000):
    """Trades every form ends alike but for a little noise; `better` earns more on the days with VIX in `where`."""
    rng, every = np.random.default_rng(3), _forms()
    picks = pd.DataFrame({"ticker": "A", "date": np.sort(rng.choice(DAYS, n)), "list": rng.choice([tp.OURS, tp.INDEX], n)})
    pnl = rng.normal(0.004, 0.05, (n, 1)) + rng.normal(0, 0.002, (n, len(every)))
    if better:
        at = picks["date"].map(VIX).to_numpy()
        pnl[(at >= where[0]) & (at < where[1]), every.index(better)] += more
    return picks, pnl.astype(np.float32), np.full(pnl.shape, 11, np.int8), every


def test_the_grid_holds_every_arm_and_is_put_back_after():
    before = (eg.TARGETS, eg.STOPS, eg.LOCKS, len(eg.forms()))
    every = _forms()
    assert set(ev.ARMS) <= set(every) and eg.SATURDAY in every and len(ev.ARMS) == 11 and ev.LOOKS == 22
    assert (eg.TARGETS, eg.STOPS, eg.LOCKS, len(eg.forms())) == before == (*before[:3], 3150)
    with pytest.raises(ValueError), ev.the_forms():
        raise ValueError
    assert eg.TARGETS is before[0]


def test_an_exit_better_at_a_high_vix_alone_is_found():
    r = ev.read(*_trades(SHORT), VIX)
    assert r["the answer"] == f"asked again in whole books: {eg.label(SHORT)}"
    assert sum(r["in each class"].values()) < r["trades"] and all(v > 500 for v in r["in each class"].values())      # those at 30 or over are in no class
    assert r["arms"][eg.label(SHORT)][ev.HIGH]["both lists"]["after the looks"] == 100


@pytest.mark.parametrize("better, where", [(None, None), (SHORT, (0, 100)), (SHORT, (0, 20)), (SHORT, (30, 100))], ids=["by chance", "everywhere", "when it is calm", "where nothing is bought"])
def test_any_other_exit_is_not(better, where):
    assert ev.read(*_trades(better, where), VIX)["the answer"] == "the exits are the same at every VIX"


def test_an_exit_must_lead_on_each_list():
    one = {"odds of 100": 99, "after the looks": 90}
    high = {"both lists": one, "a": one, "b": {**one, "odds of 100": 79}}
    calm = {"both lists": {"odds of 100": 59}}
    assert not ev.passes(high, calm) and ev.passes({**high, "b": one}, calm) and not ev.passes({**high, "b": one}, {"both lists": {"odds of 100": 60}})
    assert not ev.passes({**high, "b": one, "both lists": {**one, "after the looks": 79}}, calm)


def test_the_looks_are_counted():
    assert (ev.after_the_looks(0.0), ev.after_the_looks(0.01), ev.after_the_looks(0.2)) == (100, 78, 0)


def test_a_trade_on_a_day_without_a_vix_stops_the_read():
    picks, pnl, held, every = _trades()
    with pytest.raises(RuntimeError, match="without a VIX"):
        ev.read(picks, pnl, held, every, {d: v for d, v in VIX.items() if d != picks["date"][0]})


def test_the_arms_of_part_four_must_come_out_the_same():
    picks, pnl, held, every = _trades(SHORT)
    m, k, months = every.index(eg.SATURDAY), every.index(SHORT), picks["date"].str[:7].to_numpy()
    was = {"each number by itself": {"sessions": {eg.label(SHORT): {"both lists": eg.lead(pnl[:, k], held[:, k], pnl[:, m], held[:, m], months)}}}}
    assert ev.same_as_part_four(picks, pnl, held, every, was) == 1
    with pytest.raises(RuntimeError, match="another here"):
        ev.same_as_part_four(picks, pnl + (np.arange(len(every)) == k) * np.float32(0.001), held, every, was)
    with pytest.raises(RuntimeError, match="none of the arms"):
        ev.same_as_part_four(picks, pnl, held, every, {"each number by itself": {}})


def test_the_whole_run_writes_its_answer(monkeypatch, tmp_path):
    picks, pnl, held, every = _trades(SHORT)
    m, k = every.index(eg.SATURDAY), every.index(SHORT)
    (tmp_path / "rules_IS.json").write_text(json.dumps({"vix": {**VIX, "2099-01-01": None}}))
    (tmp_path / "part4.json").write_text(json.dumps({"each number by itself": {"sessions": {eg.label(SHORT): {"both lists": eg.lead(pnl[:, k], held[:, k], pnl[:, m], held[:, m], picks["date"].str[:7].to_numpy())}}}}))
    monkeypatch.setattr(eg, "follow", lambda paths, log: (log("bars"), (picks, pnl, held))[1])
    monkeypatch.setattr(ev.archive, "producer", lambda why: {})
    monkeypatch.setattr(ev.archive, "write", lambda path, out, why: path.write_text(json.dumps(out)))
    assert ev.main([str(tmp_path / "out"), "--paths", str(tmp_path), "--vix", str(tmp_path), "--part4", str(tmp_path / "part4.json")]) == 0
    out = json.loads((tmp_path / "out/exits_by_vix.json").read_text())
    assert out["arms the same as in part 4, all trades together"] == 1 and out["the answer"].endswith(eg.label(SHORT))
