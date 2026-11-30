"""
E1, the pre-submit open-order read (Saturday 2026-11-28 order, R102 d; vault scope
raw/notes/2026-11/2026-11-27-apex-e1-pre-submit-broker-read-scope.md; riktning, Niclas 2026-11-27: only the open-order
read, fail closed, one function for both submit sites, CHECK 89 counts the two refusals apart, one mail per ticker).

A broker_unknown entry is cooled 4 hours; after that the gate could submit the ticker again with a new client order id
while the first order still stood unfilled at Alpaca. The serial phase reads broker positions, so a filled order is
already position_open; an accepted but unfilled order has no position, and only an open-order read sees it.
"""
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from backend.brokers import alpaca
from backend.db import clear_alert_latch, get_db
from backend.gate import gate_runner_live, lock_codes
from backend.gate.lock_codes import PASS
from backend.gate.lock_codes import rule_key as K
from tests.test_execution_rule_states import _run_live, _stored

OPEN_ORDERS, MAIL, SUBMIT, INSERT_TRADE = -3, -2, 14, 10     # tests.test_gate_runners._live_patches indexes
PENDING_BUY = [{"id": "ord-pending-1", "ticker": "NVDA", "side": "buy", "type": "market", "status": "accepted",
                "client_order_id": "apex-live-NVDA-20261127T153012-buy"}]


@pytest.fixture(autouse=True)
def _no_latch():
    clear_alert_latch("broker_holds:NVDA")
    yield
    clear_alert_latch("broker_holds:NVDA")


def test_an_open_order_at_the_broker_refuses_the_entry_before_the_submit_and_cools_it():
    results, mocks = _run_live(open_orders=PENDING_BUY)
    mocks[SUBMIT].assert_not_called()
    mocks[INSERT_TRADE].assert_not_called()
    assert mocks[OPEN_ORDERS].call_args.args == ("NVDA",)
    row = _stored(mocks)
    assert row["outcome_reason"].startswith("broker_holds: 1 open order(s): ord-pending-1 buy market accepted")
    stop = lock_codes.stop_of(results[0]["rule_states"])
    assert stop == (1, "broker_holds") and lock_codes.stop_code(*stop) in lock_codes.COOLOFF_STOPS
    assert row["stop_code"] == "FILTERED_L1_ELIGIBILITY_BROKER_HOLDS"
    assert results[0]["l6_review_pass"] == 1                  # Claude approved; L1 refused the order at the submit


def test_a_failed_read_is_broker_read_failed_not_cooled_and_mails_nothing():
    from contextlib import ExitStack
    from tests.test_gate_runners import _live_patches, _signal
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in _live_patches(candidates=[_signal()])]
        mocks[OPEN_ORDERS].side_effect = ConnectionError("reset by peer")
        results = gate_runner_live.run()
    mocks[SUBMIT].assert_not_called()
    mocks[MAIL].assert_not_called()
    row = mocks[9].call_args[0][0]
    assert row["outcome_reason"] == "broker_read_failed: reset by peer"
    stop = lock_codes.stop_of(results[0]["rule_states"])
    assert stop == (1, "broker_read_failed") and lock_codes.stop_code(*stop) not in lock_codes.COOLOFF_STOPS


def test_a_clean_read_submits_as_before_and_records_the_pass():
    results, mocks = _run_live()
    assert results[0]["outcome"] == "TRADE_EXECUTED" and mocks[SUBMIT].called
    assert mocks[OPEN_ORDERS].call_args.args == ("NVDA",)
    assert results[0]["rule_states"][K(1, "broker_holds")] == PASS
    assert K(1, "broker_read_failed") not in results[0]["rule_states"]      # a failure mode: recorded only as a fail
    mocks[MAIL].assert_not_called()


def test_one_mail_per_ticker_until_a_clean_read_releases_the_latch():
    _, first = _run_live(open_orders=PENDING_BUY)
    _, second = _run_live(open_orders=PENDING_BUY)
    assert first[MAIL].call_count == 1 and second[MAIL].call_count == 0          # two refused cycles, one mail
    assert first[MAIL].call_args.args[0] == "NVDA" and first[MAIL].call_args.args[1] == PENDING_BUY
    _run_live()                                                                  # a clean read releases the latch
    _, again = _run_live(open_orders=PENDING_BUY)
    assert again[MAIL].call_count == 1                                           # a recurrence mails again


def test_a_held_order_takes_the_slot_without_spending_cash_and_a_failed_read_takes_nothing():
    tickers = set()
    result = {"rule_states": {}}
    assert gate_runner_live._submit_failed(result, "broker_holds: 1 open order(s): x", "NVDA", 500.0, 2000.0, 3,
                                           tickers) == (2000.0, 4)
    assert tickers == {"NVDA"} and result["outcome_reason"].startswith("broker_holds")
    tickers = set()
    assert gate_runner_live._submit_failed({"rule_states": {}}, "broker_read_failed: x", "NVDA", 500.0, 2000.0, 3,
                                           tickers) == (2000.0, 3)
    assert tickers == set()


def test_the_read_asks_alpaca_for_open_orders_in_the_ticker_and_raises_on_failure(monkeypatch):
    client = MagicMock()
    order = MagicMock(id="o1", symbol="NVDA", client_order_id="cid-1")
    order.side.value, order.order_type.value, order.status.value = "buy", "market", "accepted"
    client.get_orders.return_value = [order]
    monkeypatch.setattr(alpaca, "_client", lambda: client)
    got = alpaca.get_open_orders("NVDA")
    req = client.get_orders.call_args.kwargs["filter"]
    assert req.status.value == "open" and req.symbols == ["NVDA"]
    assert got == [{"id": "o1", "ticker": "NVDA", "side": "buy", "type": "market", "status": "accepted",
                    "client_order_id": "cid-1"}]
    client.get_orders.side_effect = ConnectionError("reset")
    with pytest.raises(ConnectionError):
        alpaca.get_open_orders("NVDA")


def _gate_row(ticker, ts, reason):
    conn = get_db()
    try:
        conn.execute("INSERT INTO live_gate_history (ticker, sector, gate_decision, timestamp, outcome_reason) "
                     "VALUES (?, 'Tech', 'FILTERED_L1_ELIGIBILITY', ?, ?)", (ticker, ts, reason))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture
def _clean_rows():
    yield
    conn = get_db()
    try:
        conn.execute("DELETE FROM live_gate_history WHERE ticker LIKE 'E1%'")
        conn.commit()
    finally:
        conn.close()


def test_check89_warns_on_broker_holds_and_counts_a_failed_read_apart(tmp_path, monkeypatch, _clean_rows):
    import shutil
    import audit.checks_data as cd
    import backend.db as db_module
    _gate_row("E1H", "2026-11-30T15:00:00+00:00", "broker_holds: 1 open order(s): o1 buy market accepted")
    _gate_row("E1F", "2026-11-30T15:05:00+00:00", "broker_read_failed: reset by peer")
    (tmp_path / "data").mkdir()
    shutil.copy(db_module.DB_PATH, tmp_path / "data" / "apex.db")
    found = []
    monkeypatch.setattr(cd, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))
    cd._check89_broker_reads(tmp_path / "data" / "apex.db", "2026-07-07", datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc))
    warn = [m for s, m in found if s == "WARNING"]
    assert len(warn) == 1 and "E1H" in warn[0] and "E1F" not in warn[0]
    info = [m for s, m in found if s == "INFO"]
    assert any(m.startswith("1 broker_holds refusal since") for m in info)
    assert any(m.startswith("1 broker_read_failed refusal since") and "1 this week" in m for m in info)


def test_check89_is_silent_when_neither_refusal_exists(tmp_path, monkeypatch, _clean_rows):
    import shutil
    import audit.checks_data as cd
    import backend.db as db_module
    (tmp_path / "data").mkdir()
    shutil.copy(db_module.DB_PATH, tmp_path / "data" / "apex.db")
    found = []
    monkeypatch.setattr(cd, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))
    cd._check89_broker_reads(tmp_path / "data" / "apex.db", "2026-07-07", datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc))
    assert found == []


def test_the_ops_card_counts_both_refusals_apart(_clean_rows):
    from backend.routers.signals_router import _order_integrity
    before = _order_integrity("2026-07-07")
    _gate_row("E1H2", "2026-11-30T15:00:00+00:00", "broker_holds: 1 open order(s): o1")
    _gate_row("E1F2", "2026-11-30T15:05:00+00:00", "broker_read_failed: x")
    _gate_row("E1F3", "2026-11-30T15:06:00+00:00", "broker_read_failed: y")
    after = _order_integrity("2026-07-07")
    assert after["broker_holds"] == before["broker_holds"] + 1
    assert after["broker_read_failed"] == before["broker_read_failed"] + 2


# ── Part two: the entry order's status read back after the submit, stored on the row (R102 d, 2026-11-28) ─────────

def _trade_row(mocks) -> dict:
    return mocks[INSERT_TRADE].call_args[0][0]                     # insert_live_trade's row


def test_after_a_submit_the_order_is_read_back_and_its_status_stored_on_the_row():
    results, mocks = _run_live(readback={"id": "ord-123", "status": "accepted"})
    assert results[0]["outcome"] == "TRADE_EXECUTED"
    assert mocks[-1].call_args.args[0] == mocks[SUBMIT].call_args.kwargs["client_order_id"]
    assert _trade_row(mocks)["entry_order_status"] == "accepted"


def test_a_failed_readback_after_the_submit_books_the_entry_with_the_status_unread():
    results, mocks = _run_live(readback=ConnectionError("dns failure"))
    assert results[0]["outcome"] == "TRADE_EXECUTED"                # the submit returned an order id
    assert _trade_row(mocks)["entry_order_status"] == "unread: dns failure"
    results, mocks = _run_live(readback=None)
    assert _trade_row(mocks)["entry_order_status"] == "unread: not found"


def test_a_status_alpaca_did_not_take_is_stored_and_the_entry_booked_as_before():
    results, mocks = _run_live(readback={"id": "ord-123", "status": "rejected"})
    assert results[0]["outcome"] == "TRADE_EXECUTED"
    assert _trade_row(mocks)["entry_order_status"] == "rejected"
    assert alpaca.ENTRY_NOT_RECEIVED == {"rejected", "canceled", "expired"}


def test_the_readback_found_path_stores_the_status_it_found():
    results, mocks = _run_live(broker_raises=TimeoutError("read timed out"),
                               readback={"id": "ord-found-1", "status": "filled"})
    assert results[0]["outcome"] == "TRADE_EXECUTED" and mocks[-1].call_count == 1      # read once, in the except path
    assert _trade_row(mocks)["entry_order_status"] == "filled"


def test_insert_live_trade_writes_the_status_column():
    from backend.db import insert_live_trade
    tid = insert_live_trade({"timestamp": "2026-11-30T15:00:00+00:00", "ticker": "E1DB", "sector": "Tech",
                             "alpaca_order_id": "o-e1", "entry_price": 10.0, "qty": 1, "notional": 10.0,
                             "tp_price": 10.6, "sl_price": 9.4, "entry_order_status": "accepted"})
    conn = get_db()
    try:
        assert conn.execute("SELECT entry_order_status FROM live_trades WHERE id = ?", (tid,)).fetchone()[0] == "accepted"
        conn.execute("DELETE FROM live_trades WHERE id = ?", (tid,))
        conn.commit()
    finally:
        conn.close()


def test_check89_warns_on_an_unconfirmed_entry_and_not_on_a_confirmed_one(tmp_path, monkeypatch):
    import shutil
    import audit.checks_data as cd
    import backend.db as db_module
    from backend.db import insert_live_trade
    ids = [insert_live_trade({"timestamp": f"2026-11-30T15:0{i}:00+00:00", "ticker": t, "sector": "Tech",
                              "alpaca_order_id": f"o-{t}", "entry_price": 10.0, "qty": 1, "notional": 10.0,
                              "tp_price": 10.6, "sl_price": 9.4, "entry_order_status": s})
           for i, (t, s) in enumerate([("E1U", "unread: dns failure"), ("E1R", "rejected"), ("E1A", "accepted")])]
    try:
        (tmp_path / "data").mkdir()
        shutil.copy(db_module.DB_PATH, tmp_path / "data" / "apex.db")
        _keep_only(tmp_path / "data" / "apex.db", ids)
        found = []
        monkeypatch.setattr(cd, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))
        cd._check89_entry_status(tmp_path / "data" / "apex.db", "2026-07-07",
                                 datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc))
        warn = [m for s, m in found if s == "WARNING"]
        assert len(warn) == 1 and "E1U" in warn[0] and "E1R" in warn[0] and "E1A" not in warn[0]
        assert ("INFO", "3 live entries since 2026-11-28 (the readback's build): 1 confirmed at the readback, "
                        "1 unread, 1 not received, 0 with no status") in found
    finally:
        conn = get_db()
        try:
            conn.execute(f"DELETE FROM live_trades WHERE id IN ({','.join('?' * len(ids))})", ids)
            conn.commit()
        finally:
            conn.close()


def _keep_only(db_path, ids):
    """The check reads every live_trades row since the build, so the copy keeps only this test's rows."""
    import sqlite3
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(f"DELETE FROM live_trades WHERE id NOT IN ({','.join('?' * len(ids))})", ids)
        conn.commit()
    finally:
        conn.close()


def test_check89_warns_on_a_live_entry_with_no_status_after_the_build_and_reports_zero(tmp_path, monkeypatch):
    # R163 a (2026-11-30): every live entry goes through _submit_entry, which always sets entry_order_status, so a row
    # after the build (da62f9d) holding NULL means the readback never ran (a serving process older than the build, or
    # an insert path that bypasses it). The check read only NOT NULL rows, so that case had no line; and with no entry
    # at all it printed nothing, so the first real readback could not be told from a check that never ran.
    import shutil
    import audit.checks_data as cd
    import backend.db as db_module
    from backend.db import insert_live_trade
    base = {"sector": "Tech", "entry_price": 10.0, "qty": 1, "notional": 10.0, "tp_price": 10.6, "sl_price": 9.4}
    ids = [insert_live_trade({**base, "timestamp": ts, "ticker": t, "alpaca_order_id": f"o-{t}"})
           for t, ts in [("E1N", "2026-11-30T15:00:00+00:00"), ("E1OLD", "2026-11-17T15:09:00+00:00")]]
    try:
        (tmp_path / "data").mkdir()
        copy = tmp_path / "data" / "apex.db"
        shutil.copy(db_module.DB_PATH, copy)
        _keep_only(copy, ids)
        found = []
        monkeypatch.setattr(cd, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))
        now = datetime(2026, 12, 1, 21, 0, tzinfo=timezone.utc)
        cd._check89_entry_status(copy, "2026-07-07", now)
        warn = [m for s, m in found if s == "WARNING"]
        assert len(warn) == 1 and "E1N" in warn[0] and "readback after the submit never ran" in warn[0]
        assert "E1OLD" not in warn[0]   # before the build: NULL is the old form, not counted
        assert ("INFO", "1 live entry since 2026-11-28 (the readback's build): 0 confirmed at the readback, "
                        "0 unread, 0 not received, 1 with no status") in found

        _keep_only(copy, [ids[1]])   # only the pre-build row left: nothing since the build
        found.clear()
        cd._check89_entry_status(copy, "2026-07-07", now)
        assert found == [("INFO", "0 live entries since 2026-11-28 (the readback's build): 0 confirmed at the "
                                  "readback, 0 unread, 0 not received, 0 with no status")]
    finally:
        conn = get_db()
        try:
            conn.execute(f"DELETE FROM live_trades WHERE id IN ({','.join('?' * len(ids))})", ids)
            conn.commit()
        finally:
            conn.close()


def test_the_broker_holds_mail_names_the_ticker_and_each_order(monkeypatch):
    # CI 394 (2026-11-28): the function ratchet failed this commit's parent build because every gate test patches the
    # mail away, so alert_broker_holds itself never ran. This runs it with only the dispatch stubbed.
    from backend import alerts
    sent = []
    monkeypatch.setattr(alerts, "_dispatch", lambda title, body: sent.append((title, body)) or True)
    alerts.alert_broker_holds("NVDA", PENDING_BUY + [{"id": "ord-tp-2", "side": "sell", "type": "limit",
                                                       "status": "new", "client_order_id": None}])
    (title, body), = sent
    assert "Open order at the broker" in title and title.endswith("NVDA")
    assert "Alpaca holds 2 open order(s)" in body and "ord-pending-1 buy market accepted" in body
    assert "ord-tp-2 sell limit new" in body and "Reconcile" in body
