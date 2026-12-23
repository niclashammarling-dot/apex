"""S4: whether the put/call ratio says what a name earns (vault 2026-12-23-apex-s4-does-the-put-call-ratio-say-what-a-name-earns-
preregistration.md; backend/backtest/put_call_2026_12.py): each read on rows whose answer is known."""
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from backend.backtest import put_call_2026_12 as p

DAYS = [d.date().isoformat() for d in pd.bdate_range("2026-05-21", "2026-11-30")]
NAMES = [f"N{k:02d}" for k in range(20)]


def _rows(gain=0.0, seed=1):
    rng = np.random.default_rng(seed)
    d = pd.DataFrame([(n, day, 0.4 + 0.05 * k + rng.normal(0, 0.05)) for day in DAYS for k, n in enumerate(NAMES)], columns=["ticker", "date", "pcr"])
    d["usual"] = p.usual(d)
    d["pnl"] = rng.normal(0.004, 0.03, len(d)) + np.where(d["pcr"] < 0.85, gain, 0.0)
    return d.assign(reason="TP", hold=3)


def test_a_ratio_that_pays_is_seen_and_one_that_does_not_is_not():
    r = p.read(_rows(0.01))
    line = r["under the line of 0.85"]
    assert line["gain a trade"] == pytest.approx(0.01, abs=0.003) and line["odds of 100"] >= 99 and r["the day's lowest fifth less its highest"]["gain a trade"] > 0.005
    assert r["names and days"] == len(DAYS) * 20 and r["sessions"] == len(DAYS) and 0.35 < r["under the line"] < 0.55 and min(r["month by month, under the line less the others"]) == "2026-05"
    assert p.read(_rows(-0.01))["under the line of 0.85"]["odds of 100"] <= 1 and abs(p.read(_rows())["under the line of 0.85"]["gain a trade"]) < 0.003


def test_a_trade_that_has_not_ended_is_left_out_and_counted():
    d = _rows()
    d.loc[d["date"] > "2026-11-20", "reason"] = "END"
    r = p.read(d)
    assert r["to"] == "2026-11-20" and r["not ended"] == int((d["date"] > "2026-11-20").sum()) and r["names and days"] + r["not ended"] == len(d)


def test_the_usual_level_is_the_names_own_past_and_needs_ten_rows():
    d = pd.DataFrame({"ticker": ["A"] * 12 + ["B"] * 2, "date": DAYS[:12] + DAYS[:2], "pcr": [1.0] * 10 + [5.0, 9.0] + [0.1, 0.2]}).sample(frac=1, random_state=3)
    u = p.usual(d)
    a = d.assign(u=u)[d["ticker"] == "A"].sort_values("date")["u"].tolist()
    assert np.isnan(a[:10]).all() and a[10] == 1.0 and a[11] == 1.0 and u[d["ticker"] == "B"].isna().all()                 # the day's own 5.0 is not in its level


def test_only_the_collectors_exact_rows_are_read(tmp_path):
    c = sqlite3.connect(tmp_path / "a.db")
    c.execute("CREATE TABLE lock4_pcr_history (ticker TEXT, date TEXT, pcr REAL, is_dislocation INTEGER)")
    c.executemany("INSERT INTO lock4_pcr_history VALUES (?,?,?,?)", [("A", "2026-11-30", 0.7, 0), ("A", "2026-12-02", 0.8, 0), ("B", "2026-06-05", 0.9, 1)])
    c.commit()
    c.close()
    assert p.ratios(tmp_path / "a.db").values.tolist() == [["A", "2026-11-30", 0.7]]


def test_each_row_gets_its_own_trade_and_the_answer_is_written(tmp_path, monkeypatch):
    from backend.backtest import engine_fast as ef
    from backend.backtest import excluded_sectors_2026_12 as ex
    from backend.backtest import ladder_2026_10 as ld
    monkeypatch.setattr(ef, "precompute", lambda a, b: {"window": (a, b), "ticker_sector": {}, "sector_etf": {}})
    monkeypatch.setattr(ld, "panels", lambda pre: {"tickers": ["A", "B"], "days": DAYS[:3], "close": pd.DataFrame([[1.0, 1.0], [1.0, np.nan], [1.0, 1.0]]), "sector": {"A": "Technology", "B": "Energy"}})
    monkeypatch.setattr(p.dr, "moves", lambda pre: None)
    monkeypatch.setattr(p.dr, "known_at", lambda m, of, etf: pd.DataFrame({"date": [DAYS[2]], "ticker": ["A"], "last 5": [0.02]}))
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [job(j) for j in jobs])
    monkeypatch.setattr(p.ah, "_trade_job", lambda cells: [(i, j, 0.01 * i + j, "TP", i) for i, j in cells])
    d = pd.DataFrame({"ticker": ["A", "B", "B", "C", "A"], "date": [DAYS[2], DAYS[1], DAYS[0], DAYS[0], DAYS[9]], "pcr": 0.5})
    got = p.with_trades(d, 1)
    assert got[["ticker", "date", "pnl", "hold"]].values.tolist() == [["A", DAYS[2], 0.02, 2], ["B", DAYS[0], 1.0, 0]]                 # no price, no such name, no such day
    assert got["sector"].tolist() == ["Technology", "Energy"] and got["last 5"].tolist()[0] == 0.02 and np.isnan(got["last 5"].tolist()[1])
    monkeypatch.setattr(p, "ratios", lambda db: _rows()[["ticker", "date", "pcr"]])
    monkeypatch.setattr(p, "with_trades", lambda rows, workers: _rows())
    monkeypatch.setattr(p.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert p.main([str(tmp_path / "out.json"), "--db", "none"]) == 0
    r = json.loads((tmp_path / "out.json").read_text())
    assert set(p.READS) < set(r) and r["producer"] == {"commit": "x"} and len(pd.read_parquet(tmp_path / "out.parquet")) == len(_rows())
    monkeypatch.setattr(p, "after", lambda d: {"rows": len(d)})
    assert p.main([str(tmp_path / "out.json"), "--after"]) == 0 and json.loads((tmp_path / "out_after.json").read_text())["rows"] == len(_rows())


def _with_looks(gain, through=None):
    """The gain of a name under its own level; `through`: it is the last week's fall that pays, and the ratio only follows it."""
    d = _rows()
    rng = np.random.default_rng(5)
    for k in (*p.dr.LOOKS, "volatility"):
        d[k] = rng.normal(0, 0.05, len(d))
    if through:
        d[through] = rng.normal(0, 0.03, len(d)) - np.where(d["pcr"] < d["usual"], 0.03, 0.0)
        d["pnl"] += -gain * d[through] / 0.03
    else:
        d["pnl"] += np.where(d["pcr"] < d["usual"], gain, 0.0)
    d["sector"] = np.where(d["ticker"] < "N10", "Technology", "Energy")
    for h in p.dr.AHEAD:
        d[f"next {h}"] = d["pnl"]
    return d


def test_what_was_asked_after_tells_a_gain_of_its_own_from_one_that_price_explains():
    r = p.after(_with_looks(0.01))
    own = r["beside price's six looks and the volatility"]
    assert own["gain a trade"] == pytest.approx(0.01, abs=0.004) and r["within its sector"]["odds of 100"] >= 99 and all(x > 0.005 for x in r["one left out, the gain a trade"]["month"].values())
    assert len([k for k in r if k.startswith("before ")]) == len([k for k in r if k.startswith("from ")]) == 1
    assert set(r["one left out, the gain a trade"]["sector"]) == {"Technology", "Energy"} and len(r["names under their level that stand under 0.85, and over it"]) == 2
    price = p.after(_with_looks(0.01, "last 5"))
    assert price["within its sector"]["gain a trade"] > 0.006 and abs(price["beside price's six looks and the volatility"]["gain a trade"]) < 0.6 * price["within its sector"]["gain a trade"]
