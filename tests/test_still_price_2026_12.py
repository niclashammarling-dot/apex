"""What a purchase gives at a price that has stood still (backend/backtest/still_price_2026_12.py; R244, R245)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import still_price_2026_12 as sp

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-04", periods=60)]


def _world():
    rng = np.random.default_rng(1)
    move = pd.DataFrame(rng.normal(0, 0.02, (60, 20)), index=DAYS, columns=[f"N{n:02d}" for n in range(20)])
    move.iloc[20:, 0] = rng.normal(0, 0.0005, 40)                                         # bought for cash on day 20
    d = pd.DataFrame([(day, t) for day in DAYS for t in move], columns=["date", "ticker"])
    still = (d["ticker"] == "N00") & (d["date"] >= DAYS[30])
    return d.assign(pnl=np.where(still, 0.004, 0.01), hold=np.where(still, 24, 12), reason=np.where(d["ticker"] == "N19", "END", "TP"), order=np.where(d["ticker"] == "N00", 2.0, rng.random(len(d)))), 100 * (1 + move).cumprod()


def test_a_still_price_is_told_from_the_others_on_the_day_itself():
    r = sp.of_table(*_world())
    still, others = r["under 0.2 % a day"], r["the others"]
    assert still["names"] == 1 and still["names and days"] == 32 and still["sessions held"] > 23 and still["a trade"] == pytest.approx(0.0042, abs=5e-4)       # from day 28, when nine of the ten sessions are still ones
    assert others["a trade"] == pytest.approx(0.01) and others["a session held"] == pytest.approx(0.01 / 12) and others["names"] == 19                          # N19's trades never ended
    assert still["among the day's first"] == 32 and still["purchases a year among them"] == pytest.approx(32 / still["sessions held"] / 60 * 252, abs=0.01)


def test_the_command_reads_the_index_as_it_was(tmp_path, monkeypatch):
    d, close = _world()
    (tmp_path / "index").mkdir()
    close.stack().rename("Close").reset_index().set_axis(["date", "ticker", "Close"], axis=1).to_parquet(tmp_path / "index" / "bars.parquet", index=False)
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {}}}))
    monkeypatch.setattr(sp.ia, "table", lambda *a: (d.drop(columns="order"), {}))
    monkeypatch.setattr(sp.ia, "order_place", lambda x, w: d["order"])
    got = {}
    monkeypatch.setattr(sp.archive, "write", lambda path, r, why: got.update({path.name: (r, why)}))
    assert sp.main([str(tmp_path), "--high", str(tmp_path), "--s30", str(tmp_path)]) == 0
    r, why = got["still_price.json"]
    assert why == sp.WHY and r["from"] == DAYS[0] and r["under 0.2 % a day"]["names"] == 1
