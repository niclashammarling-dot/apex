"""The lock chain review (vault 2026-12-23-apex-s19-lock-chain-review.md): each split on a case with a known answer."""
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from backend.backtest import lock_review_2026_12 as lr


def test_what_a_condition_stops_and_what_it_stops_alone():
    d = pd.DataFrame({"allocated": [True, False, False, True], "trend": [True, True, False, True], "vix": [15.0, 15.0, 15.0, 40.0],
                      "rs": [True] * 4, "etf5": [0.0] * 4})
    out = lr.alone(d)
    assert out["name-days"] == 4 and out["pass every condition"] == 0.25
    assert out["conditions"]["sector regime"] == {"stops": 0.5, "stops alone": 0.25}
    assert out["conditions"]["market trend"] == {"stops": 0.25, "stops alone": 0.0}
    assert out["conditions"]["VIX under 30"] == {"stops": 0.25, "stops alone": 0.25}


def test_the_candidates_are_the_open_sectors_over_the_bar():
    d = pd.DataFrame({"score": [0.70, 0.70, 0.50], "sector": ["Energy", "Financials", "Energy"]})
    assert list(lr.candidates(d).index) == [0]


@pytest.mark.parametrize("rs, va, pcr, calls, want", [
    (0, 0, 1, 0, "price only"), (1, 0, 0, 0, "options only"), (0, 0, 0, 0, "both"), (0, 1, 0, 1, "neither (a later rule)")])
def test_a_group_passes_when_either_of_its_checks_does(rs, va, pcr, calls, want):
    checks = {"relative_strength": rs, "volume_accumulation": va, "put_call_ratio": pcr, "unusual_calls": calls}
    assert lr.group_of(json.dumps({k: {"pass": bool(v)} for k, v in checks.items()})) == want


def test_a_row_without_its_checks_says_so():
    assert lr.group_of(None) == lr.group_of("nonsense") == "no checks stored"


@pytest.fixture
def con():
    c = sqlite3.connect(":memory:")
    for t in ("live_gate_history", "demo_gate_history"):
        c.execute(f"CREATE TABLE {t} (timestamp TEXT, ticker TEXT, gate_decision TEXT, stop_code TEXT, l5_positioning_checks TEXT, l6_review_pass INTEGER, decision_reason TEXT)")
    return c


def _row(c, ts, t, decision, code, checks=None, ok=None, why=None, table="live_gate_history"):
    c.execute(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?, ?)", (ts, t, decision, code, checks, ok, why))


def test_each_event_takes_the_days_last_row_of_its_lock(con):
    _row(con, "2026-12-01T15:00:00", "A", "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_VIX")
    _row(con, "2026-12-01T16:00:00", "A", "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_REGIME")
    _row(con, "2026-12-01T17:00:00", "A", "FILTERED_L4_SENTIMENT", "FILTERED_L4_SENTIMENT_GROK")
    e = pd.DataFrame({"ticker": ["A", "B"], "d": ["2026-12-01", "2026-12-01"]})
    assert list(lr.labels(con, e, "eligibility")) == ["regime", "no row"]


def test_a_part_that_loses_is_told_apart_and_a_small_one_is_only_counted():
    rng = np.random.default_rng(1)
    days = [f"d{k:02d}" for k in range(60)]
    rows = [{"layer": "entered", "d": d, "pnl": 0.02 + rng.normal(0, 0.01), "fwd10": 0.0} for d in days]
    rows += [{"layer": "leading", "d": d, "pnl": -0.02 + rng.normal(0, 0.01), "fwd10": 0.0} for d in days]
    rows += [{"layer": "leading", "d": d, "pnl": 0.02 + rng.normal(0, 0.01), "fwd10": 0.0} for d in days]
    rows += [{"layer": "leading", "d": "d00", "pnl": 0.0, "fwd10": 0.0}] * 3
    m = pd.DataFrame(rows)
    label = pd.Series(["options only"] * 60 + ["price only"] * 60 + ["both"] * 3, index=m.index[60:])
    out = lr.split(m, "leading", label, rng, perms=400)
    assert out["options only"]["pnl"]["diff"] == pytest.approx(0.04, abs=0.005) and out["options only"]["pnl"]["p"] < 0.01
    assert out["price only"]["pnl"]["p"] > 0.05 and out["both"] == {"n": 3, "mean": 0.0}


@pytest.mark.parametrize("why, want", [
    ("Portfolio is at the maximum position limit (9/9 open positions).", "the position count (L2)"),
    ("Healthcare sector exposure at 35.8% already exceeds the 30% max_sector_exposure limit.", "the sector's cap (L2)"),
    ("RealEstate sector exposure at 33.2% is approaching the 45% dynamic cap but is not the primary concern; the gate history shows four failures.", "its own"),
    ("The news points at a pending recall.", "its own"), (None, "its own")])
def test_what_a_rejection_rests_on(why, want):
    assert lr.reason_of(why) == want


def test_claudes_first_word_on_a_ticker_day_counts(con):
    c6 = "FILTERED_L6_REVIEW_CLAUDE"
    _row(con, "2026-12-01T15:00:00", "A", "FILTERED_L6_REVIEW", c6, ok=0, why="9/9 open positions")
    _row(con, "2026-12-01T16:00:00", "A", "TRADE_EXECUTED", "TRADE_EXECUTED", ok=1, why="clear")
    _row(con, "2026-12-01T15:00:00", "B", "TRADE_EXECUTED", "TRADE_EXECUTED", ok=1, why="clear")
    _row(con, "2026-12-01T15:00:00", "C", "FILTERED_L6_REVIEW", "FILTERED_L6_REVIEW_UNAVAILABLE", ok=0, why="anthropic_unavailable")
    _row(con, "2026-07-01T15:00:00", "D", "FILTERED_L6_REVIEW", c6, ok=0, why="before the sample")
    assert lr.claude(con, "live_gate_history") == {"ticker-days": 3, "approved": 1, "no answer": 1, "rejected": {"the position count (L2)": 1}}
