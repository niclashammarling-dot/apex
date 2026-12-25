"""
Weekly report re-render from a stored snapshot (2026-10-31): the reader of db.get_weekly_snapshot. The stored
commentary is used verbatim with no second model call; a week without a snapshot raises.
"""
from unittest.mock import patch

import pytest

from backend import weekly_report as wr
from backend.db import init_db, insert_weekly_snapshot

init_db()

SNAP = {"week": "2031-W10", "since": "2031-03-03T00:00:00+00:00", "until": "2031-03-10T00:00:00+00:00",
        "code": {"commit": "abc", "dirty": False, "dirty_files": 0},
        "optimizer": {"state": "absent", "detail": "no file", "result": None},
        "sweep": {"state": "absent", "detail": "no file", "top": None},
        "thresholds": {"flat": 0.6, "sectors": []}, "recal_changes": {},
        "commentary": "STORED COMMENTARY: Lock 1 Eligibility filtered most candidates.",
        "commentary_min_n": 10, "reference_weeks": 8}


def test_a_stored_week_renders_its_commentary_without_a_model_call():
    insert_weekly_snapshot("2031-W10", SNAP)
    # No network: open trades another test leaves in the shared DB are valued at cost (2026-12-16, a 40-minute hang
    # in yfinance on a test ticker).
    with patch.object(wr, "_gpt4o_commentary", side_effect=AssertionError("model called")), \
            patch.object(wr, "_fetch_prices", return_value={}):
        plain = wr.render_stored("2031-W10")
    assert "STORED COMMENTARY: Lock 1 Eligibility filtered most candidates." in plain
    assert "Week ending" in plain.splitlines()[0]


def test_a_week_without_a_snapshot_raises():
    with pytest.raises(LookupError):
        wr.render_stored("2031-W11")


def test_what_stood_open_is_the_weeks_own_and_an_older_week_says_it_is_not(monkeypatch):
    """Weeks 46 to 51 all read "Unrealized $+5.16, equity $10,056.39" on 2026-12-25: the day's own, under a past week's heading."""
    held = {"demo": {"open_positions": 9, "open_cost": 1000.0, "open_market_value": 1012.34, "unrealized_pnl": 12.34, "open_at_cost": 0, "balance": 2063.4, "starting": 2000.0},
            "live": {"open_positions": 7}, "sectors": {"demo_open": {"Energy": 9}, "live_open": {"Defense": 7}}}
    monkeypatch.setattr(wr, "_fetch_prices", lambda t: {})
    insert_weekly_snapshot("2031-W12", {**SNAP, "week": "2031-W12", "standing": held})
    plain = wr.render_stored("2031-W12")
    assert "Unrealized: $+12.34" in plain and "Total equity: $2,063.40" in plain and "Defense 0/7, Energy 9/0" in plain
    assert "of the day this was rendered" not in plain
    insert_weekly_snapshot("2031-W13", {**SNAP, "week": "2031-W13"})
    assert "What stood open, its value and demo's equity are of the day this was rendered" in wr.render_stored("2031-W13")


def test_the_sent_report_stores_what_stood_open(monkeypatch):
    monkeypatch.setattr(wr, "_gpt4o_commentary", lambda *a, **k: "")
    monkeypatch.setattr(wr, "_fetch_prices", lambda t: {})
    kept = {}
    wr.build_report(capture=kept)
    assert set(kept["standing"]) == {"demo", "live", "sectors"} and set(kept["standing"]["demo"]) == set(wr._STANDING)
