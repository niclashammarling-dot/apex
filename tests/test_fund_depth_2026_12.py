"""S42 part 2 (backend/backtest/fund_depth_2026_12.py; vault 2026-12-24-apex-s42-part-2-…): how long and how deep the sector's fund has fallen."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import fund_depth_2026_12 as fd

DAYS = [d.date().isoformat() for d in pd.bdate_range("2016-01-04", periods=900)]
OF = {"Energy": "XLE", "Technology": "XLK"}


def test_a_fund_is_told_by_how_long_it_has_stood_under_its_average_and_how_far_under_its_highest():
    m = pd.DataFrame({"XLE": [0.0] * 200 + [-0.1] + [0.0] * 60 + [0.2] + [0.0] * 10}, index=DAYS[:272])
    s = fd.standing(m).set_index("date")
    assert s.index[0] == DAYS[49] and s.loc[DAYS[199], "under for"] == 0 and s.loc[DAYS[200], "under for"] == 1 and s.loc[DAYS[210], "under for"] == 11
    assert s.loc[DAYS[200], "under its highest"] == pytest.approx(0.1) and s.loc[DAYS[261], "under for"] == 0 and s.loc[DAYS[261], "under its highest"] == 0
    assert np.isnan(s.loc[DAYS[100], "under its highest"]) and not np.isnan(s.loc[DAYS[170], "under its highest"])          # two thirds of a year must be there


def _world(effect, seed=5):
    """Energy falls 0.3 % a day for 70 sessions of every 200; a name bought more than 60 sessions into it earns `effect` more."""
    rng = np.random.default_rng(seed)
    down = np.array([k % 200 >= 130 for k in range(900)])
    moves = pd.DataFrame({"XLE": rng.normal(0.001, 0.003, 900) - 0.004 * down, "XLK": rng.normal(0.001, 0.003, 900)}, index=DAYS)
    told = fd.standing(moves)
    late = set(told.loc[(told["fund"] == "XLE") & (told["under for"] > 60), "date"])
    rows = [(d, f"{s[0]}{n:02d}", s, rng.normal(0.005 + (effect if s == "Energy" and d in late else 0), 0.02)) for d in DAYS[60:] for s in OF for n in range(12)]
    return pd.DataFrame(rows, columns=["date", "ticker", "sector", "pnl"]), moves


def test_a_planted_gain_after_a_long_fall_is_found_and_nothing_else():
    d, moves = _world(0.02)
    r = fd.of_list(d, fd.standing(moves), OF)
    long = r["looks"]["under its average for more than 60 sessions"]
    assert long["mean"] == pytest.approx(0.02, abs=0.004) and long["odds of 100"] == 100 and len(r["looks"]) == fd.LOOKS
    a = fd.answer(r, r)
    assert a["under its average for more than 60 sessions"] == "first in the order: a book" and a["more than 20 % under"] in ("too few days", "first in the order: a book")
    d, moves = _world(-0.02)
    worse = fd.of_list(d, fd.standing(moves), OF)
    assert fd.answer(worse, worse)["under its average for more than 60 sessions"] == "staying out: a book"
    assert fd.answer(worse, r)["under its average for more than 60 sessions"] == "neither stay away nor wait"            # one list each way


def test_both_lists_are_read_and_written(tmp_path, monkeypatch):
    d, moves = _world(0.0)
    (tmp_path / "runs_IS.json").write_text(json.dumps({"sector_etf": {**OF, "None": None}}))
    for w in fd.wh.RUNS:
        moves.to_parquet(tmp_path / f"moves_{w}.parquet")
    monkeypatch.setattr(fd.dr, "table", lambda *a: (d, {}))
    monkeypatch.setattr(fd.ia, "table", lambda *a: (d.assign(reason="TP"), {}))
    monkeypatch.setattr(fd.ia, "sectors", lambda f: {t: "Energy" if t[0] == "E" else "Technology" for t in d["ticker"]})
    got = {}
    monkeypatch.setattr(fd.archive, "write", lambda path, r, why: got.update({path.name: (r, why)}))
    assert fd.main([str(tmp_path), "--high", str(tmp_path), "--s30", str(tmp_path), "--index", str(tmp_path)]) == 0
    r, why = got["fund_depth.json"]
    assert why == fd.WHY and set(r) == {"the answers", fd.OURS, fd.INDEX} and "neither stay away nor wait" in r["the answers"].values()
