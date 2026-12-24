"""S30 and S5 by lot (backend/backtest/by_lot_2026_12.py; vault 2026-12-24-apex-the-order-and-the-short-sellers-…). Planted (synthetic)."""
import numpy as np
import pandas as pd

from backend.backtest import by_lot_2026_12 as bl

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=250)]
NAMES = [f"N{n:02d}" for n in range(40)]


def test_a_look_that_tells_the_trade_stands_by_lot_and_what_a_name_only_is_does_not(monkeypatch):
    monkeypatch.setattr(bl.nd, "LOTS", 200)
    rng = np.random.default_rng(5)
    d = pd.DataFrame([(day, n) for day in DAYS for n in NAMES], columns=["date", "ticker"])
    always, look = d["ticker"].map(dict(zip(NAMES, rng.normal(0, 0.02, 40)))), d["ticker"].map(dict(zip(NAMES, rng.normal(0, 1, 40))))
    fresh = rng.normal(0, 1, len(d))
    told = bl.looked(d.assign(pnl=always + 0.004 * fresh + rng.normal(0, 0.03, len(d)), **{bl.ORDER: fresh}), bl.ORDER)
    same = bl.looked(d.assign(pnl=always + rng.normal(0, 0.03, len(d)), **{bl.ORDER: look + rng.normal(0, 0.1, len(d))}), bl.ORDER)
    assert told["by lot"]["odds of 100"] == 100 and told["by months drawn"]["odds of 100"] == 100
    assert same["by months drawn"]["odds of 100"] in (0, 100) and 3 < same["by lot"]["odds of 100"] < 97


def test_the_answers_follow_the_table():
    def r(order, short):
        return {bl.ORDER: {"by lot": {"odds of 100": order}}, bl.SHORT: {"by lot": {"odds of 100": short}}}
    assert bl.answers(r(90, 90)) == {bl.ORDER: "it stands as told", bl.SHORT: "stays a fact of the names"}
    assert bl.answers(r(60, 89.9))[bl.ORDER].startswith("it goes in as ruled") and bl.answers(r(59, 89.9)) == {bl.ORDER: "put to him before Monday", bl.SHORT: "leaning, and no more"}
