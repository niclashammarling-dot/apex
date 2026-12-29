"""What a trade of demo's form gave in the tests (backend/backtest/expected_trade_2026_12.py): a win is a trade over what was paid."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import exit_grid_2026_12 as eg
from backend.backtest import expected_trade_2026_12 as et


def test_a_trade_sold_on_time_over_what_was_paid_is_a_win_and_one_at_the_same_price_is_not():
    got = et.of(np.array([0.06, 0.01, 0.0, -0.08]), np.array([3, 25, 25, 4]))
    assert got == {"trades": 4, "win_rate": 0.5, "a_trade": -0.0025, "a_win": 0.035, "a_loss": -0.04, "sessions": 14.2}


def test_the_grid_holds_demos_form_while_it_is_read_and_its_own_afterwards():
    before = eg.forms()
    with et.only_demos_form():
        assert eg.SATURDAY in eg.forms() and len(eg.forms()) < 5
    assert eg.forms() == before
    with pytest.raises(RuntimeError), et.only_demos_form():
        raise RuntimeError("a fault in the reading")
    assert eg.forms() == before


def test_the_read_takes_demos_form_and_no_other(monkeypatch, tmp_path):
    def follow(paths, log):
        n = len(eg.forms())
        pnl = np.full((3, n), 9.0)
        pnl[:, eg.forms().index(eg.SATURDAY)] = [0.02, -0.01, 0.06]
        return pd.DataFrame({"ticker": ["A", "B", "C"], "date": ["2019-01-02", "2019-05-02", "2020-01-02"],
                             "list": [eg.tp.OURS, eg.tp.INDEX, eg.tp.INDEX]}), pnl, np.full((3, n), 5)
    monkeypatch.setattr(eg, "follow", follow)
    got = et.read(tmp_path, print)
    assert got["all"]["trades"] == 3 and got["all"]["win_rate"] == 0.6667
    assert [v["trades"] for v in got["by list"].values()] == [1, 2] and {y: v["trades"] for y, v in got["by year"].items()} == {"2019": 2, "2020": 1}
