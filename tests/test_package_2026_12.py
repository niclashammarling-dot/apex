"""S29's package test (vault 2026-12-22-apex-s29-earning-without-choosing-the-day-scope.md § The package test): each step on a case
with a known answer."""
import json

import numpy as np
import pytest

from backend.backtest import package_2026_12 as pk


def test_the_arms_are_the_registered_ten():
    assert list(pk.ARMS) == ["demo from Monday", "exits", "no bar", "order", "add", "all four", "all but exits", "all but no bar", "all but order", "all but add"]
    assert pk.ARMS["all but add"] == ("exits", "no bar", "order") and pk.ARMS["demo from Monday"] == ()
    assert len(pk.jobs()) == 5 * (10 + 6) and {a for a, acc, _ in pk.jobs() if acc == "10,000"} == set(pk.ON_10K)


def test_the_parts_values_go_into_demo_s_file_and_nowhere_else():
    demo = {"stop_loss_pct": 0.08, "take_profit_pct": 0.06, "max_hold_days": 25, "l3_score_threshold_min": 0.6, "max_position_size": 0.15}
    assert pk.values((), "IS", demo) == demo
    assert pk.values(("exits",), "IS", demo) == {**demo, "stop_loss_pct": 0.10, "take_profit_pct": 0.04, "max_hold_days": 40}
    assert pk.values(("exits",), "OLD4", demo)["take_profit_pct"] == 0.06                # the other six windows chose no other target there
    assert pk.values(("no bar", "order", "add"), "IS", demo) == {**demo, "l3_score_threshold_min": 0.0}
    assert demo["stop_loss_pct"] == 0.08


@pytest.fixture
def engine(monkeypatch):
    ef = pytest.importorskip("backend.backtest.engine_fast")
    names = [{"ticker": t, "signal_score": s} for t, s in (("HIGH", 0.90), ("LOW", 0.61), ("MID", 0.70), ("UNDER", 0.59))]
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **kw: [dict(c) for c in names if c["signal_score"] >= a[5]])
    monkeypatch.setattr(ef, "macro_status", lambda d, cpi_nfp_pre_days: ("pre_event" if d.day == 3 else None, None))
    return ef


def _in_order(ef, day, bar):
    got = ef._get_candidates_from_cache({}, {}, {}, {}, day, bar)
    return [c["ticker"] for c in sorted(got, key=lambda c: c["signal_score"], reverse=True)], got


def test_the_new_order_keeps_the_old_bar(engine):
    cfg = {"l3_score_threshold_min": 0.60, "l1_eligibility_macro_event_days": 1, "l1_eligibility_macro_pre_event_penalty": 0.05}
    plain = engine._get_candidates_from_cache
    place = {("LOW", "2024-01-02"): 0.9, ("MID", "2024-01-02"): 0.5, ("HIGH", "2024-01-02"): 0.1, ("LOW", "2024-01-03"): 0.9, ("MID", "2024-01-03"): 0.5}
    with pk.ordered_by(place, cfg):
        order, got = _in_order(engine, "2024-01-02", 0.60)
        assert order == ["LOW", "MID", "HIGH"] and all(0.60 <= c["signal_score"] <= 1.0 for c in got)          # UNDER is still out
        eve, got = _in_order(engine, "2024-01-03", 0.60)
        assert eve == ["MID", "HIGH"] and all(c["signal_score"] * 0.95 >= 0.60 - 1e-9 for c in got)            # 0.61 x 0.95 is under the bar; HIGH has no new score and goes last
        with pk.ordered_by(place, {**cfg, "l3_score_threshold_min": 0.0}):
            assert "UNDER" in [c["ticker"] for c in plain({}, {}, {}, {}, "2024-01-02", 0.0)]
    assert engine._get_candidates_from_cache is plain


def _runs(leads: dict[str, dict[str, float]]) -> dict:
    out = {}
    for k, w in enumerate(pk.wh.RUNS):
        y = np.random.default_rng(k).normal(0.0004, 0.01, 400)
        out[w] = [{"arm": pk.REF, "draw": 1, "returns": y}, *({"arm": a, "draw": 1, "returns": 1.5 * y + x[w] / 252} for a, x in leads.items())]
    return out


def test_a_lead_that_is_only_a_larger_swing_is_none():
    got = pk.lead_at_even_swing(_runs({"wide": dict.fromkeys(pk.wh.RUNS, 0.0), "better": dict.fromkeys(pk.wh.RUNS, 0.15)}), "wide")
    assert all(abs(v) < 1e-9 for v in got.values())
    assert all(v > 0.05 for v in pk.lead_at_even_swing(_runs({"better": dict.fromkeys(pk.wh.RUNS, 0.15)}), "better").values())


def test_the_picking_is_read_where_it_was_not_picked():
    w = list(pk.wh.RUNS)
    luck = {x: (0.12 if x == w[0] else -0.01) for x in w}                       # one great window, behind in the rest
    steady = dict.fromkeys(w, 0.01)
    r = pk.picked({"luck": luck, "steady": steady})
    assert r["best over all windows"] == "luck" and r["its lead there"] == pytest.approx(0.07 / 6)
    assert r["windows"][w[0]] == {"arm": "steady", "lead": 0.01}                # the others would not have picked it there
    assert r["lead where it was not picked"] == pytest.approx((0.01 + 5 * -0.01) / 6)


def test_two_commits_are_not_read_as_one(tmp_path):
    for k, w in enumerate(pk.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": f"c{k > 2}"}, "books": [], "ordered": 0}))
    with pytest.raises(ValueError, match="more than one commit"):
        pk.read(tmp_path)


def test_the_trades_shape_is_per_trade_and_per_day_held():
    r = pk.shape([{"trade": [[0.04, 4], [-0.10, 20]]}, {"trade": [[0.04, 6]]}])
    assert r["a trade"] == pytest.approx(-0.02 / 3) and r["a day held"] == pytest.approx(-0.02 / 30) and r["days held"] == 10 and r["n"] == 3
