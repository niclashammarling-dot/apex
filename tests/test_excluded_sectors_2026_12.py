"""The R219 cell (backend/backtest/excluded_sectors_2026_12.py): the sector opened in this process only, one position per
name, the registered decision table, and one pass over the synthetic market of tests/test_engine_flag_off_parity.py."""
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest

import backend.backtest.engine_fast as ef
import backend.backtest.excluded_sectors_2026_12 as x
import backend.backtest.ladder_2026_10 as ld
from backend.config import EXCLUDED_SECTORS
from tests.test_engine_flag_off_parity import END, START, synthetic_precomputed


def test_only_open_opens_in_place_and_restores_in_order():
    before = dict(EXCLUDED_SECTORS)
    with x.only_open("Materials"):
        assert "Materials" not in EXCLUDED_SECTORS and len(EXCLUDED_SECTORS) == len(before) - 1
        assert ef.EXCLUDED_SECTORS is EXCLUDED_SECTORS                     # the engine reads the same object
    with pytest.raises(RuntimeError), x.only_open(all_open=True):
        assert not EXCLUDED_SECTORS
        raise RuntimeError
    assert list(EXCLUDED_SECTORS.items()) == list(before.items())
    with pytest.raises(ValueError, match="nothing to open"), x.only_open("Technology"):
        pass


def test_configurations_are_the_books_files():
    """The registered values are the two books' own on the day the cell was written."""
    from backend.ticker_config import get_sectors
    for book, c in x.CONFIGS.items():
        cfg = json.loads((x.Path(__file__).resolve().parents[1] / f"data/{book}_config.json").read_text())
        assert c["tp"] == cfg["take_profit_pct"] and c["tdays"] == cfg["max_hold_days"]
        assert c["pl"] == [cfg["profit_lock_trigger_pct"], cfg["profit_lock_trail_pct"]]
        assert x.WAIT_DAYS == {"loss": cfg["l1_eligibility_exit_cooloff_hours"] / 24,
                               "win": cfg["l1_eligibility_exit_cooloff_win_hours"] / 24}
    assert set(x.COMMODITY) < set(get_sectors()["Materials"]["tickers"])


def _frame(outcomes, ticker="LIN", first="2024-01-02", hold=3, **kw):
    """One row a day for `ticker`; each entry leaves `hold` days later."""
    d0 = date.fromisoformat(first)
    rows = []
    for k, pnl in enumerate(outcomes):
        d = d0 + timedelta(days=k)
        r = {"cell": "Materials", "date": d.isoformat(), "ticker": ticker, "sector": "Materials", "score": 0.70,
             "allocated": True, "market_ok": True}
        for b in x.CONFIGS:
            r.update({f"pnl_{b}": pnl, f"reason_{b}": "TP" if pnl > 0 else "SL", f"exit_{b}": (d + timedelta(days=hold)).isoformat()})
        rows.append({**r, **kw})
    return pd.DataFrame(rows)


def test_one_position_per_name_and_the_wait_after_an_exit():
    wins, losses = x.trades(_frame([0.06] * 30), "demo"), x.trades(_frame([-0.07] * 30), "demo")
    assert list(wins["date"]) == ["2024-01-02", "2024-01-12", "2024-01-22"]          # 3 days held, 7 waited
    assert list(losses["date"])[:3] == ["2024-01-02", "2024-01-06", "2024-01-10"]    # 3 held, 1 waited


@pytest.mark.parametrize("field,value,n", [("score", 0.59, 0), ("market_ok", False, 0), ("allocated", False, 0), ("score", 0.60, 1)])
def test_every_condition_can_stop_an_entry(field, value, n):
    df = _frame([0.06] * 5, **{field: value})
    assert len(x.trades(df, "demo")) == n
    if field == "allocated":
        assert len(x.trades(df, "demo", regime=False)) == 1


def test_an_open_trade_at_the_windows_end_has_no_outcome():
    assert len(x.trades(_frame([0.06], reason_demo="END"), "demo")) == 0


def test_stats_and_its_two_readings():
    dates = [f"20{y}-{m:02d}-05" for y in range(19, 25) for m in range(1, 13)]
    good = x.stats(np.array([0.06, 0.06, 0.06, -0.07] * 18), dates)
    assert good["profit_factor"] == pytest.approx(0.18 / 0.07) and good["evidence"] and good["months"] == 72
    flat = x.stats(np.array([0.06, -0.06] * 36), dates)
    assert flat["profit_factor"] == pytest.approx(1.0) and not flat["evidence"] and flat["too_wide"]
    assert x.stats(np.array([0.06]), ["2024-01-05"]) == {"n": 1}
    assert x.profit_factor(np.array([0.06])) == float("inf") and x.profit_factor(np.array([0.0])) is None


def test_score_adds_is_the_gap_between_the_groups():
    hi, lo = _frame([0.06, 0.02] * 40), _frame([0.01, -0.01] * 40, ticker="APD", score=0.40)
    r = x.score_adds(pd.concat([hi, lo], ignore_index=True), "demo")
    assert r["adds"] == pytest.approx(0.04) and r["ci95"][0] > 0
    assert "adds" not in x.score_adds(hi, "demo")                                   # nothing under the threshold


S = lambda n, pf, hi=2.0: {"n": n, "profit_factor": pf, "pf_ci95": [0.5, hi]}


@pytest.mark.parametrize("is_,oos,free,opens,on", [
    (S(200, 1.05), S(90, 0.9), S(400, 0.8), True, "with"),              # above neutral, OOS under 1 but not wholly
    (S(200, 1.05), S(90, 0.7, 0.95), S(400, 0.8), False, "with"),       # OOS vetoes: its whole interval is under 1
    (S(200, 1.00), S(90, 1.2), S(400, 1.3), False, "with"),             # at neutral is not above it
    (S(29, 0.5), S(5, 1.0), S(400, 1.2), True, "without")])             # too few entries: the free read decides
def test_the_decision_table(is_, oos, free, opens, on):
    v = x.verdict(is_, oos, free, S(100, 1.1))
    assert v["opens"] is opens and v["read_on"].startswith(on)


def test_nem_and_fcx_leave_only_when_they_drag_and_the_rest_carries(monkeypatch):
    monkeypatch.setattr(x, "SWEEP", [0.60])
    def frames(pair, rest):
        f = pd.concat([_frame(pair * 200, ticker="NEM"), _frame(rest * 200, ticker="LIN")], ignore_index=True)
        ex = f[f["ticker"] == "LIN"].assign(cell="Materials ex NEM FCX")
        df = pd.concat([f, ex], ignore_index=True)
        return {"IS": df, "OOS": df}
    good, bad = [0.06], [-0.06]
    assert x.read(frames(bad, good + good + good + bad))["decision"] == {"demo_opens_materials": True, "basket": "Materials ex NEM FCX"}
    assert x.read(frames(good + good + bad, good + good + bad))["decision"] == {"demo_opens_materials": True, "basket": "Materials"}
    assert x.read(frames(bad, bad + bad + good))["decision"]["demo_opens_materials"] is False


def test_read_book_pairs_by_start():
    rows = [{"cell": c, "shape": "demo", "start": s, "calmar": 0.5 + 0.01 * s + add, "max_drawdown": 0.1, "trades": 9,
             "profit_per_capital_day_252": 0.2 + add, "own_trades": 3, "own_pnl_usd": 10.0}
            for s in range(5) for c, add in (("closed", 0.0), ("Materials", 0.1))]
    r = x.read_book(rows)["demo"]
    assert r["Materials"]["calmar_diff"] == pytest.approx(0.1) and r["Materials"]["ahead_in"] == 5
    assert r["floor_calmar"] == pytest.approx(2 * np.sqrt(2) * np.std([0, .01, .02, .03, .04], ddof=1))


def test_one_pass_on_the_synthetic_market(monkeypatch, tmp_path, capsys):
    """run, book and read end to end, one worker. The synthetic Energy sector plays Materials."""
    pre = synthetic_precomputed()
    pre["ticker_sector"] = {t: "Materials" if s == "Energy" else s for t, s in pre["ticker_sector"].items()}
    pre["sector_etf"]["Materials"] = pre["sector_etf"].pop("Energy")
    pre["trading_days"], pre["raw_data"] = pre["trading_days"][-20:], pre["raw_data"].iloc[-112:]    # 30+ warm-up sessions
    opened = []
    monkeypatch.setattr(ef, "precompute", lambda a, b: opened.append(dict(EXCLUDED_SECTORS)) or dict(pre))
    monkeypatch.setattr("backend.backtest.coverage.CENSUS_DIR", tmp_path / "never")
    monkeypatch.setattr(x, "WINDOWS", {w: (START.isoformat(), END.isoformat()) for w in ("IS", "OOS")})
    monkeypatch.setattr(x, "CELLS", {"Materials": ("Materials", ()), "Materials ex NEM FCX": ("Materials", ("BBA", "BBB"))})
    monkeypatch.setattr(x, "COMMODITY", ("BBA", "BBB"))
    monkeypatch.setattr(x, "BOOK_CELLS", (None, "Materials"))
    monkeypatch.setattr(x, "N_STARTS", 2)
    real, built = ef.build_regime_timeline, {}

    def timeline(p):
        """The engine's own, built once per universe and exclusion list (the book pass asks for the same three)."""
        key = (tuple(p["ticker_sector"]), tuple(EXCLUDED_SECTORS))
        return built.setdefault(key, None) or built.update({key: real(p)}) or built[key]
    monkeypatch.setattr(ef, "build_regime_timeline", timeline)
    before, peak = dict(EXCLUDED_SECTORS), ld.PEAK
    args = [str(tmp_path), "--windows", "IS", "--workers", "1"]
    assert x.main(args) == 0 and x.main([*args, "--book"]) == 0 and x.main([*args, "--read"]) == 0
    assert opened == [{}, {}] and EXCLUDED_SECTORS == before             # every sector open for the signals, closed after
    assert ld.PEAK is peak and peak is not ld.PEAK_MODELS["polled"]      # left as found (CI 537)
    assert len(built) == 3                                               # closed, open, open without two names

    df = pd.read_csv(tmp_path / "sessions_IS.csv")
    assert set(df["cell"]) == {"active", "Materials", "Materials ex NEM FCX"}
    assert set(df.loc[df["cell"] == "active", "sector"]) == {"Technology", "Healthcare"}
    assert set(df.loc[df["cell"] == "Materials ex NEM FCX", "ticker"]) == {"BBC", "BBD"}
    out = json.loads((tmp_path / "read.json").read_text())
    assert set(out["sectors"]["IS"]) == {"Technology", "Healthcare", "Materials", "ALL ACTIVE"} and "verdict" not in out
    book = json.loads((tmp_path / "book_IS.json").read_text())
    assert len(book) == 2 * 2 * 2 and all(r["own_trades"] == 0 for r in book if r["cell"] == "closed")
    assert set(out["book"]["IS"]) == {"live", "demo"}
