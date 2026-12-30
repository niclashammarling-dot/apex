"""/api/ops/window, the audit's cell and the put/call rows': a session whose evening isn't due yet reads None, not False."""
from datetime import datetime

from backend.routers.signals_router import _audit_state, _pcr_state
from backend.scheduler import NY


def _at(d, hh, mm):
    return datetime.fromisoformat(f"{d}T{hh:02d}:{mm:02d}").replace(tzinfo=NY)


def test_today_before_publish_is_not_due():
    assert _audit_state("2026-09-30", "2026-09-29", _at("2026-09-30", 10, 0)) is None


def test_today_after_publish_window_without_state_is_false():
    assert _audit_state("2026-09-30", "2026-09-29", _at("2026-09-30", 16, 45)) is False


def test_published_session_is_true():
    assert _audit_state("2026-09-29", "2026-09-29", _at("2026-09-30", 10, 0)) is True


def test_sessions_older_than_the_kept_state_are_unknown():
    assert _audit_state("2026-09-28", "2026-09-29", _at("2026-09-30", 10, 0)) is None


def test_no_state_at_all_and_past_due_is_false():
    assert _audit_state("2026-09-29", None, _at("2026-09-30", 10, 0)) is False


def test_the_put_call_rows_are_missed_only_when_their_hour_has_been():
    """2026-12-30, 14:40 ET: today stood with a red cross, and the rows are read at 16:30."""
    assert _pcr_state("2026-12-30", 0, _at("2026-12-30", 14, 40)) is None
    assert _pcr_state("2026-12-30", 0, _at("2026-12-30", 16, 45)) is False
    assert _pcr_state("2026-12-29", 0, _at("2026-12-30", 10, 0)) is False
    assert _pcr_state("2026-12-30", 83, _at("2026-12-30", 16, 31)) is True
