"""Demo's form of Saturday as a book other tests change one thing in (backend/backtest/saturday_2026_12.py; vault 2026-12-24-apex-m2-part-2-…
and …-s41-…): what a day that sells everything does, what an arm hands the engine, and that the reference is M2's own book."""
import json
from contextlib import contextmanager
from datetime import date

import pandas as pd
import pytest

from backend.backtest import engine_fast as ef
from backend.backtest import saturday_2026_12 as sa
from backend.backtest.exit_rules import STOP_SLIP_INTRADAY_PCT, Bar

DAY = "2020-03-03"
DEMO = {"l3_score_threshold_min": 0.6, "take_profit_pct": 0.06, "max_hold_days": 25}


def _trade(ticker, price=100.0):
    return {"ticker": ticker, "sector": "Energy", "entry_date": "2020-03-02", "entry_price": price, "shares": 10.0, "amount": 1000.0, "signal_score": 0.7}


def test_a_day_that_sells_everything_does_so_at_the_open_and_leaves_the_rest_to_the_engine(monkeypatch):
    asked = []
    monkeypatch.setattr(ef, "_check_exits_fast", lambda trades, *a, **k: asked.append([t["ticker"] for t in trades]) or [])
    plain, a, b = ef._check_exits_fast, _trade("A"), _trade("B")
    bars = {("A", DAY): Bar(90.0, 120.0, 89.0, 119.0)}
    with sa.sold_out({DAY}):
        got = ef._check_exits_fast([a, b], {}, date(2020, 3, 3), DAY, 0.06, 0.08, 25, ohlc_cache=bars, session_calendar=True)
        assert ef._check_exits_fast([a, b], {}, date(2020, 3, 4), "2020-03-04", 0.06, 0.08, 25, ohlc_cache=bars) == []
    assert ef._check_exits_fast is plain and asked == [["B"], ["A", "B"]]                       # B has no open that day; another day is the engine's
    r = got[0]["record"]
    assert len(got) == 1 and got[0]["_trade"] is a and r["exit_reason"] == sa.SOLD and r["outcome"] == "LOSS" and r["days_held"] == 1
    assert r["pnl"] == pytest.approx(1000 * (0.9 * (1 - STOP_SLIP_INTRADAY_PCT) - 1), abs=0.01)   # not the target its high would have met


@pytest.mark.parametrize("window", ["IS", "index_IS"])
def test_an_arm_hands_the_engine_its_values_its_share_and_its_days(monkeypatch, window):
    seen, order = {}, []

    @contextmanager
    def ordered(o, *a):
        order.append(o)
        yield
    monkeypatch.setattr(sa.pk, "ordered_by", ordered)
    monkeypatch.setattr(sa.wd, "asked", ordered)
    monkeypatch.setattr(sa.rb, "one_run", lambda pre, closed, cfg, arm, chance, draw, **k: seen.update(cfg=cfg, arm=arm, draw=draw, chance=chance, sells=ef._check_exits_fast is not plain, **k) or {})
    plain = ef._check_exits_fast
    monkeypatch.setattr(sa, "_SHARED", {"pre": {}, "closed": {DAY}, "window": window, "demo": DEMO, "order": "S30's", "start": None})
    sa.book(3, {"take_profit_pct": 0.07}, {DAY: 0.0}, {DAY})
    assert seen["cfg"]["take_profit_pct"] == 0.07 and seen["cfg"]["max_hold_days"] == 25 and seen["cfg"]["l3_score_threshold_min"] == 0.0 and seen["scale"] == {DAY: 0.0} and seen["sells"]
    assert seen["arm"] == (False, True, "half") and seen["begin"] == 10_000.0 and seen["add"] == "down" and order == ["S30's"] and seen["draw"] == 3
    sa.book(1)
    assert seen["cfg"]["take_profit_pct"] == 0.06 and seen["scale"] is None and not seen["sells"]
    if window == "IS":
        monkeypatch.setitem(sa._SHARED, "order", None)                                         # the first windows have no weights from years before
        sa.book(1)
        assert len(order) == 2


def test_the_orders_come_from_the_years_before_and_every_window_is_prepared_once(monkeypatch, tmp_path):
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2004-2007": {}, "2019-2022": {}}}}))
    d = pd.DataFrame({"date": ["2019-03-04"] * 2, "ticker": ["A", "B"]})
    monkeypatch.setattr(sa.dr, "table", lambda folder, unfinished=False: (d, {}))
    monkeypatch.setattr(sa.ia, "order_place", lambda t, w: pd.Series([0.1, 0.2]))
    monkeypatch.setattr(sa.wd, "everybody", lambda *a: (d, {}))
    monkeypatch.setattr(sa.wd, "the_days_order", lambda t, w: {"2019-02-01": list(w)})
    assert sa.orders(tmp_path, tmp_path) == ({("A", "2019-03-04"): 0.5, ("B", "2019-03-04"): 1.0}, {"2019-02-01": ["2019-2022"]})
    monkeypatch.setattr(sa.rb, "files", lambda: (DEMO, {}))
    monkeypatch.setattr(sa.rb, "_prepare", lambda w, outdir: {"trading_days": [date(2019, 1, 2), date(2019, 2, 1), date(2019, 3, 4)]})
    monkeypatch.setattr(sa.co, "closed_market_days", lambda pre: {DAY})
    monkeypatch.setattr(sa.wd, "with_the_others", lambda pre, bars, of: {**pre, "others": True})
    monkeypatch.setattr(sa.pd, "read_parquet", lambda f: None)
    monkeypatch.setattr(sa.ia, "sectors", lambda f: {})
    got = {w: dict(sa._SHARED) for w in sa.each_window(tmp_path, tmp_path, tmp_path, tmp_path, lambda w: w == "OLD1")}
    assert list(got) == ["OLD2", "OLD3", "OLD4", "OOS", "IS", "index_OOS", "index_IS"] and tuple(got)[-2:] == sa.WINDOWS[sa.INDEX]
    assert got["OLD2"]["order"] is None and got["IS"]["order"] == {("A", "2019-03-04"): 0.5, ("B", "2019-03-04"): 1.0} and got["IS"]["start"] is None and len(got["IS"]["days"]) == 3
    assert got["index_IS"]["start"] == "2019-02-01" and got["index_IS"]["days"] == ["2019-02-01", "2019-03-04"] and got["index_IS"]["pre"]["others"]
    assert sa.draws("IS") == sa.rb.DRAWS and len(sa.draws("index_IS")) == 10


def test_the_reference_must_be_m2s_and_the_windows_one_commits(tmp_path):
    mine = [{"arm": sa.TODAY, "draw": 1, "returns": [0.1]}, {"arm": "another", "draw": 1, "returns": [0.2]}]
    (tmp_path / "plateau_IS.json").write_text(json.dumps({"books": [mine[0]]}))
    assert sa.as_m2s(mine, tmp_path, "IS") == 1
    for wrong in ([{**mine[0], "returns": [0.3]}], mine[1:]):
        with pytest.raises(RuntimeError, match="not M2's book"):
            sa.as_m2s(wrong, tmp_path, "IS")
    for w, c in (("IS", "a"), ("OOS", "a"), ("OLD1", "b")):
        (tmp_path / f"grid_{w}.json").write_text(json.dumps({"producer": {"commit": c}, "books": mine}))
    assert sa.stored_books(tmp_path, "grid", ("IS", "OOS")) == ({"IS": mine, "OOS": mine}, "a")
    with pytest.raises(ValueError, match="more than one commit"):
        sa.stored_books(tmp_path, "grid", ("IS", "OLD1"))
    got = sa.kept({"days": [DAY], "returns": [0.1], "trades": 3, "closed_fall": 0.02, "book": pd.DataFrame({"invested": [0.5, 0.7]}), "log": []})
    assert got == {"days": [DAY], "returns": [0.1], "trades": 3, "closed_fall": 0.02, "invested": pytest.approx(0.6)}
