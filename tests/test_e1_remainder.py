"""E1 remainder: the broker_unknown re-read, cooled until resolved, a found order halts the gate, the unfilled bound.

Vault: raw/notes/2026-11/2026-11-28-apex-e1-remainder-reread-and-unfilled-bound-scope.md; R102 d (Niclas 2026-11-17: "Om
ingen verifiering kan göras måste det omprövas och ytterligare fail ger en varning") and R152 b (2026-11-28): a found
order is resolved on its row, mailed, and blocks the gate as the HON case did, until resolve_broker_unknown. Arrival is
~0 (0 broker_unknown rows since the 11-14 build; fills since 07-07 median 1 s, max 104 s), so every path is planted here.
"""
import shutil
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend import db
from backend.gate.cycle import GateCycle
from backend.live_trades_tracker import _clear_unfilled_latches, _entry_unfilled_past_bound, _reread_broker_unknown
from tests.test_gate_runners import _live_patches, _signal

OLD = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()      # past the 4 h cooloff
CYCLE = "2026-11-17T15:08:25.123456+00:00"


@pytest.fixture(autouse=True)
def _clean():
    yield
    conn = db.get_db()
    try:
        conn.execute("DELETE FROM live_gate_history WHERE ticker LIKE 'EQ%'")
        conn.execute("DELETE FROM alert_latches WHERE key LIKE 'broker_unknown_reread:%' OR key LIKE 'entry_unfilled:%' "
                     "OR key LIKE 'unreconciled_broker_unknown:%'")
        conn.commit()
    finally:
        conn.close()


def _unknown_row(ticker: str, ts: str = OLD, reread: str | None = None) -> int:
    conn = db.get_db()
    try:
        cur = conn.execute("INSERT INTO live_gate_history (ticker, sector, gate_decision, timestamp, cycle_started_at, "
                           "outcome_reason, stop_code, broker_reread) VALUES (?, 'Tech', 'FILTERED_L6_REVIEW', ?, ?, "
                           "'broker_unknown: submit x; readback y', 'FILTERED_L6_REVIEW_BROKER_UNKNOWN', ?)",
                           (ticker, ts, CYCLE, reread))
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def _reread_of(row_id: int) -> str | None:
    conn = db.get_db()
    try:
        return conn.execute("SELECT broker_reread FROM live_gate_history WHERE id = ?", (row_id,)).fetchone()[0]
    finally:
        conn.close()


def _broker(read):
    from backend.brokers import alpaca
    b = SimpleNamespace(client_order_id=alpaca.client_order_id, ENTRY_NOT_RECEIVED=alpaca.ENTRY_NOT_RECEIVED,
                        get_order_by_client_id=MagicMock(side_effect=read))
    return b


def test_the_id_is_rebuilt_as_the_submit_built_it():
    rid = _unknown_row("EQA")
    b = _broker(lambda cid: None)
    _reread_broker_unknown(b)
    b.get_order_by_client_id.assert_called_once_with("apex-live-EQA-20261117T150825-buy")
    assert _reread_of(rid) == "not placed"


def test_not_placed_ends_the_cooling():
    rid = _unknown_row("EQB")
    assert "EQB" in db.get_recently_failed_live_tickers(4)                    # open: cooled past the 4 hours
    _reread_broker_unknown(_broker(lambda cid: None))
    assert _reread_of(rid) == "not placed" and "EQB" not in db.get_recently_failed_live_tickers(4)


def test_a_terminal_status_is_not_placed():
    rid = _unknown_row("EQC")
    _reread_broker_unknown(_broker(lambda cid: {"id": "o1", "status": "canceled", "filled_qty": None}))
    assert _reread_of(rid) == "not placed: canceled"


def test_a_second_failure_mails_once_and_keeps_it_cooled():
    rid = _unknown_row("EQD")
    with patch("backend.alerts.alert_broker_unknown_reread") as mail:
        _reread_broker_unknown(_broker(ConnectionError("reset")))
        _reread_broker_unknown(_broker(ConnectionError("reset again")))
    assert _reread_of(rid).startswith("failed 2: reset again")
    assert mail.call_count == 1 and mail.call_args.args[3] == "failed"
    assert "EQD" in db.get_recently_failed_live_tickers(4)
    _reread_broker_unknown(_broker(lambda cid: None))                         # a later read resolves it
    assert _reread_of(rid) == "not placed"


def test_a_found_order_is_marked_mailed_and_not_read_again():
    rid = _unknown_row("EQE")
    b = _broker(lambda cid: {"id": "o9", "status": "new", "filled_qty": None})
    with patch("backend.alerts.alert_broker_unknown_reread") as mail:
        _reread_broker_unknown(b)
        _reread_broker_unknown(b)
    assert _reread_of(rid) == "found o9 new"
    assert mail.call_count == 1 and mail.call_args.args[3] == "found"
    assert b.get_order_by_client_id.call_count == 1                           # awaiting the hand resolution
    assert [r["id"] for r in db.get_broker_unknown_rows("found")] == [rid]
    assert "EQE" in db.get_recently_failed_live_tickers(4)


def _live_run(**kw):
    from backend.gate import gate_runner_live
    cycle = GateCycle("run_live_gate", "scheduler", "2026-10-05T13:41:00.000000+00:00")
    with ExitStack() as stack:
        mocks = [stack.enter_context(p) for p in _live_patches(**kw)]
        gate_runner_live.run(cycle=cycle)
    return cycle, mocks


def test_a_found_order_halts_the_gate_until_resolved():
    rid = _unknown_row("EQF", reread="found o7 accepted")
    cycle, mocks = _live_run(candidates=[_signal("NVDA")])
    mail = mocks[2]                                                             # the harness's alert_gate_blocked
    assert cycle.reason == "halt_unreconciled"
    assert "resolve_broker_unknown" in mail.call_args.args[0] and "EQF" in mail.call_args.args[0]
    db.resolve_broker_unknown(rid, "CANCELED_AT_BROKER", "o7 cancelled in the Alpaca dashboard")
    assert _reread_of(rid).startswith("resolved CANCELED_AT_BROKER: o7 cancelled")
    assert _live_run(candidates=[_signal("NVDA")])[0].reason == "evaluated"   # control: the halt was this row
    assert "EQF" not in db.get_recently_failed_live_tickers(4)


def test_the_resolver_refuses_what_it_cannot_record():
    rid = _unknown_row("EQG", reread="found o8 new")
    with pytest.raises(ValueError, match="resolution"):
        db.resolve_broker_unknown(rid, "BOOKED", "x")                         # R152 b: no booking path
    with pytest.raises(ValueError, match="evidence"):
        db.resolve_broker_unknown(rid, "CLOSED_AT_BROKER", "  ")
    other = _unknown_row("EQH")
    with pytest.raises(ValueError, match="not a found"):
        db.resolve_broker_unknown(other, "CLOSED_AT_BROKER", "x")


# 2031-03-07 is a Friday NYSE session; the open is 14:30 UTC (EST), as tests/test_signal_freshness.py uses it.
OPEN = datetime(2031, 3, 7, 14, 30, tzinfo=timezone.utc)


def test_an_entry_unfilled_past_ten_minutes_mails_once():
    trade = {"id": 9001, "ticker": "EQI", "timestamp": "2031-03-07T14:31:00+00:00"}
    with patch("backend.alerts.alert_entry_unfilled") as mail:
        assert not _entry_unfilled_past_bound(trade, "new", "o1", now=OPEN + timedelta(minutes=10))     # 9 min
        assert _entry_unfilled_past_bound(trade, "new", "o1", now=OPEN + timedelta(minutes=12))         # 11 min
        assert _entry_unfilled_past_bound(trade, "new", "o1", now=OPEN + timedelta(minutes=13))
    assert mail.call_count == 1 and mail.call_args.args[:3] == ("EQI", 9001, "new")
    _clear_unfilled_latches(set())                                              # filled or closed: released
    with patch("backend.alerts.alert_entry_unfilled") as mail:
        assert _entry_unfilled_past_bound(trade, "new", "o1", now=OPEN + timedelta(minutes=14))
    assert mail.call_count == 1


def test_a_pre_open_submit_is_measured_from_the_open_and_no_session_waits():
    trade = {"id": 9002, "ticker": "EQJ", "timestamp": "2031-03-07T13:00:00+00:00"}
    with patch("backend.alerts.alert_entry_unfilled"):
        assert not _entry_unfilled_past_bound(trade, "accepted", "o2", now=OPEN + timedelta(minutes=9))
        assert _entry_unfilled_past_bound(trade, "accepted", "o2", now=OPEN + timedelta(minutes=11))
        assert not _entry_unfilled_past_bound(trade, "accepted", "o2",
                                              now=datetime(2031, 3, 8, 16, 0, tzinfo=timezone.utc))  # Saturday


def test_check89_an_open_row_is_critical_at_any_age_and_the_resolved_are_counted(tmp_path, monkeypatch):
    import audit.checks_data as cd
    for t, r in (("EQK", None), ("EQL", "failed 2: reset"), ("EQM", "found o3 new"), ("EQN", "not placed"),
                 ("EQO", "resolved CLOSED_AT_BROKER: o4 closed")):
        _unknown_row(t, ts="2026-08-01T15:00:00+00:00", reread=r)              # months old: still open is open
    (tmp_path / "data").mkdir()
    shutil.copy(db.DB_PATH, tmp_path / "data" / "apex.db")
    found = []
    monkeypatch.setattr(cd, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))
    cd._check89_broker_unknown(tmp_path / "data" / "apex.db", "2026-07-07", datetime(2026, 11, 28, 21, 0, tzinfo=timezone.utc))
    told = [m for s, m in found if s == "CRITICAL"]
    assert len(told) == 1 and all(t in told[0] for t in ("EQK", "EQL", "EQM")) and "EQN" not in told[0]
    assert any(s == "INFO" and m.startswith("2 broker_unknown entries resolved") for s, m in found)


def test_the_ops_card_counts_the_open_ones():
    from backend.routers.signals_router import _order_integrity
    before = _order_integrity("2026-07-07")["broker_unknown_open"]
    _unknown_row("EQP")
    _unknown_row("EQQ", reread="not placed")
    assert _order_integrity("2026-07-07")["broker_unknown_open"] == before + 1


def test_the_two_mails_say_what_happened_and_what_to_do():
    """The mail functions run here unpatched (only the dispatch is caught): every test above patches them, which is how
    CI 394 found alert_broker_holds never ran (the function ratchet)."""
    from backend import alerts
    sent = []
    with patch.object(alerts, "_dispatch", lambda title, body: sent.append((title, body))):
        alerts.alert_broker_unknown_reread("EQZ", 7, CYCLE, "found", "o1 new")
        alerts.alert_broker_unknown_reread("EQZ", 7, CYCLE, "failed", "reset")
        alerts.alert_entry_unfilled("EQZ", 9, "new", 12.0, "o2")
    (t1, b1), (t2, b2), (t3, b3) = sent
    assert "gate halted" in t1 and "resolve_broker_unknown(7, 'CANCELED_AT_BROKER' or 'CLOSED_AT_BROKER'" in b1
    assert "still unread" in t2 and "reset" in b2 and "stays cooled" in b2
    assert "12 min" in t3 and "o2" in b3 and "median 1 s" in b3
