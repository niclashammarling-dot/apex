"""S23, buying more of a name already held (vault 2026-11-10-apex-s23-add-to-held-card.md): each step on a case with a known
answer. The engine's option has its own test (test_engine_add_to_held.py)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import add_to_held_2026_12 as ah

DAYS = ["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05", "2024-01-08"]


def test_the_days_a_name_was_held_and_the_side_of_its_entry_price():
    close = {("A", "2024-01-03"): 11.0, ("A", "2024-01-04"): 10.0, ("A", "2024-01-05"): 9.0, ("B", "2024-01-05"): 21.0, ("B", "2024-01-08"): 19.0}
    a = ("A", 10.0, "2024-01-02", "2024-01-05", "SL")
    b = ("B", 20.0, "2024-01-04", "2024-01-08", "END_OF_BACKTEST")
    rows = [{"arm": ah.NONE, "held": [a, b]}, {"arm": ah.NONE, "held": [a]}, {"arm": ah.UP}]          # two draws held A: counted once
    d = ah.held_days(rows, DAYS, close)
    assert [tuple(r) for r in d.itertuples(index=False)] == [
        ("A", "2024-01-02", "2024-01-03", True), ("A", "2024-01-02", "2024-01-04", False),              # sold on the 5th; its entry price is not above
        ("B", "2024-01-04", "2024-01-05", True), ("B", "2024-01-04", "2024-01-08", False)]              # held to the end


def test_an_add_is_counted_from_the_log_and_the_larger_size_puts_the_same_money_to_work():
    got = {"names": [("A", 10, 1), ("A", 11, 1), ("B", 5, 1), ("B", 6, 1)],
           "exits": [("d1", "d5", "TP"), ("d3", "d9", "TP"), ("d1", "d3", "SL"), ("d3", "d6", "TP")]}   # B was sold on the day it was bought again
    assert ah.added(got) == 1
    rows = [{"arm": a, "account": "x", "invested": v} for a, v in ((ah.NONE, 0.40), (ah.NONE, 0.60), (ah.UP, 0.55), (ah.DOWN, 0.60))]
    assert ah.larger(rows, "x") == pytest.approx(1 + 0.15 / 0.50)


def _days(lift: float, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    out = []
    for m in pd.period_range("2000-07", "2026-09", freq="M"):
        n = 40
        again, above = rng.random(n) < 0.3, rng.random(n) < 0.5
        out.append(pd.DataFrame({"date": f"{m}-10", "again": again, "above": above, "pnl": rng.normal(0, 0.03, n) + lift * (again & above), "reason": "TP", "hold": 5}))
    return pd.concat(out, ignore_index=True)


def test_a_planted_gain_on_one_side_is_found_there_and_only_there():
    got = ah.against_other_days(_days(0.01))
    assert got[ah.UP]["answer"] == "sure" and got[ah.UP]["mean"] == pytest.approx(0.01, abs=0.003) and got[ah.DOWN]["answer"] != "sure"
    assert ah.against_other_days(_days(-0.01))[ah.UP]["answer"] == "worse"
    assert set(got[ah.UP]["windows"]) == set(ah.wh.READ)


def test_a_day_whose_trade_never_closed_is_not_read():
    d = _days(0.0)
    late = d.assign(pnl=9.0, reason="END").iloc[:50]
    assert ah.against_other_days(pd.concat([d, late], ignore_index=True)) == ah.against_other_days(d)


def test_the_brake_is_behind_in_four_windows_and_on_average():
    rows = []
    for k, w in enumerate(ah.wh.RUNS):
        for a, cagr in ((ah.NONE, 0.05), (ah.UP, 0.05 - 0.01 * (k < 4)), (ah.DOWN, 0.05 - 0.01 * (k < 3)), (ah.LARGER, 0.045)):
            rows.append({"window": w, "draw": 1, "account": "x", "arm": a, "cagr": cagr, "fall": 0.1, "cagr at 16%": cagr, "scale at 16%": 1.0, "cagr at 10%": cagr,
                         "scale at 10%": 1.0, "positions": 5.0, "invested": 0.5, "highest": 0.9, "trades": 100, "adds": 0, "closed_fall": 0.1, "size": 1.0})
    got = ah.whole_books(pd.DataFrame(rows), ah.rb.FALLS)["x"]
    assert got["the brake stops"] == {ah.UP: True, ah.DOWN: False, ah.LARGER: True}
    assert got["against larger positions"][ah.DOWN]["ahead"]["cagr at 16%"] == 3


def test_a_full_book_is_live_s_nine_places():
    live = pd.DataFrame({"date": [f"{m}-05" for m in pd.period_range("2001-01", "2026-06", freq="M") for _ in range(4)]})
    live["held"] = [9.0, 12.0, 8.0, 0.0] * (len(live) // 4)
    live["pnl"] = np.where(live["held"] >= 9, -0.01, 0.01)
    r = ah.full_book(live)
    assert r["mean"] == pytest.approx(-0.02) and r["kept"]["n"] == r["stopped"]["n"]
    file = json.loads((ah.Path(__file__).resolve().parents[1] / "data/live_config.json").read_text())
    assert ah.FULL == file["l2_risk_max_positions_count"]


def test_the_filters_let_through_what_demo_would(monkeypatch):
    from datetime import date
    ef = pytest.importorskip("backend.backtest.engine_fast")
    names = [{"ticker": t, "sector": s, "signal_score": x} for t, s, x in (("OK", "Tech", 0.70), ("EVE", "Tech", 0.61), ("LAG", "Tech", 0.80), ("FUND", "Energy", 0.65))]
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **kw: list(names))
    monkeypatch.setattr(ef, "macro_status", lambda d, cpi_nfp_pre_days: ({3: "pre_event", 4: "hard_block"}.get(d.day), None))
    monkeypatch.setattr(ef, "etf_return_as_live", lambda closes, d: -2.0 if float(closes.iloc[0]) == 2.0 else 0.5)
    raw = pd.DataFrame({("XT", "Close"): [1.0], ("XE", "Close"): [2.0]})
    raw.columns = pd.MultiIndex.from_tuples(raw.columns)
    pre = {"trading_days": [date(2024, 1, d) for d in (2, 3, 4, 5)], "vix_cache": {"2024-01-05": 30.0}, "signal_cache": {}, "ticker_sector": {}, "spy_cache": {}, "etf_cache": {},
           "sector_etf": {"Tech": "XT", "Energy": "XE"}, "raw_data": raw, "rs_cache": {("LAG", "2024-01-02"): False, ("LAG", "2024-01-03"): False}}
    cfg = {"l3_score_threshold_min": 0.60, "l1_eligibility_macro_event_days": 1, "l1_eligibility_vix_max": 30, "l1_eligibility_macro_pre_event_penalty": 0.05,
           "l2_risk_etf_penalty": 0.15, "l2_risk_etf_floor": -1.0}
    # The 2nd: LAG trails its sector, FUND's sector fell. The 3rd is the eve of a report: 0.61 x 0.95 is under the bar. The 4th is blocked, the 5th has VIX at 30.
    assert ah.passes(pre, cfg, ()) == {("OK", "2024-01-02"), ("EVE", "2024-01-02"), ("OK", "2024-01-03")}


def test_windows_run_on_two_commits_are_not_read_as_one(tmp_path):
    for k, w in enumerate(ah.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": f"c{k > 2}"}, "books": [], "size": {}, "live": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        ah.read(tmp_path)
