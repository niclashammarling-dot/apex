"""P&L calendar (backend/pnl_calendar.py, 2026-12-18): realised P&L per New York exit date; live from the canonical
sample; a closed row that cannot be placed is counted, never dropped."""
from unittest.mock import patch

from backend.pnl_calendar import book_calendar, daily_realised


def test_days_are_new_york_exit_dates_and_open_rows_are_skipped():
    rows = [
        {"outcome": "WIN", "pnl": 12.5, "exited_at": "2026-12-16T03:30:00+00:00"},   # 22:30 ET on 12-15
        {"outcome": "LOSS", "pnl": -4.0, "exited_at": "2026-12-16T14:32:41.9+00:00"},
        {"outcome": "WIN", "pnl": 6.0, "exited_at": "2026-12-16T20:59:00"},          # naive = UTC, 15:59 ET
        {"outcome": "OPEN", "pnl": None, "exited_at": None},
    ]
    out = daily_realised(rows)
    assert out["days"] == [{"date": "2026-12-15", "pnl": 12.5, "n": 1, "wins": 1},
                           {"date": "2026-12-16", "pnl": 2.0, "n": 2, "wins": 1}]
    assert out["unplaced"] == 0


def test_a_closed_row_without_exit_time_or_pnl_is_counted_not_dropped():
    rows = [{"outcome": "LOSS", "pnl": -3.0, "exited_at": None},
            {"outcome": "WIN", "pnl": None, "exited_at": "2026-12-16T15:00:00+00:00"},
            {"outcome": "WIN", "pnl": 1.0, "exited_at": "not a time"}]
    assert daily_realised(rows) == {"days": [], "unplaced": 3}


def test_live_reads_the_canonical_sample_and_demo_the_trades_table():
    live_row = {"outcome": "WIN", "pnl": 5.0, "exited_at": "2026-12-17T15:00:00+00:00"}
    with patch("backend.db.live_sample_rows", return_value=[live_row]) as live, \
         patch("backend.db.get_all_trades", return_value=[]) as demo:
        out = book_calendar("live")
        assert live.called and not demo.called
        assert out["days"] == [{"date": "2026-12-17", "pnl": 5.0, "n": 1, "wins": 1}]
        assert "canonical" in out["source"] and "New_York" in out["date_basis"]
        assert book_calendar("demo")["days"] == [] and demo.called


def test_both_routes_are_registered():
    from backend.routers import live_router, signals_router
    assert "/api/live/pnl_calendar" in {r.path for r in live_router.router.routes}
    assert "/api/demo/pnl_calendar" in {r.path for r in signals_router.router.routes}


def test_the_routes_return_the_book_calendar():
    from backend.routers.live_router import live_pnl_calendar
    from backend.routers.signals_router import get_demo_pnl_calendar
    row = {"outcome": "LOSS", "pnl": -2.0, "exited_at": "2026-12-17T15:00:00+00:00"}
    with patch("backend.db.live_sample_rows", return_value=[row]), patch("backend.db.get_all_trades", return_value=[row]):
        assert live_pnl_calendar()["book"] == "live" and live_pnl_calendar()["days"][0]["pnl"] == -2.0
        assert get_demo_pnl_calendar()["book"] == "demo" and get_demo_pnl_calendar()["unplaced"] == 0
