"""M4 reset (R174 a, built 2026-12-07; vault raw/notes/2026-12/2026-12-03-apex-m4-reset-button-prep.md): a human resets
rule 1 (the drawdown) per book while it stands failed; the record is append-only, its values computed, its reason
required; rules 2 and 3 are untouched. Positive control: an induced 6 % drawdown halt (planted rows, synthetic) is
reset once, the next evaluation passes rule 1 with the expectancy unchanged, and a second reset is refused."""
import sqlite3
from contextlib import ExitStack
from unittest.mock import patch

import pytest

from backend.config import DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX, LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX, L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT
from backend.gate import l0_portfolio as l0
from tests.book_cfg import demo_cfg, live_cfg

ACCT = {"equity": 10_000.0, "day_pnl": 0.0}
GUARD = 0.2                                                     # the last stop, as both files hold it (tests/test_last_stop.py)
LOSS = -(LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX * 10_000)           # exactly the threshold: rule 1 fails
LEFT = 10_000.0 + LOSS                                              # what stands in the book then
AFTER = "2026-11-01T15:00:00+00:00"                             # after live's frozen expectancy reference


def _t(pnl, exited_at="2026-09-01T15:00:00+00:00", cls="in_session", notional=1000.0):
    return {"pnl": pnl, "exit_price": 1.0, "exited_at": exited_at, "signal_class": cls, "notional": notional}


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    """Its own database: m4_resets refuses DELETE, so tests cannot share one."""
    from backend import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "apex.db")
    db.init_db()
    return db


@pytest.fixture
def client(fresh_db):
    from fastapi.testclient import TestClient

    from backend.main import CLIENT_HEADER, app
    return TestClient(app), {CLIENT_HEADER: "dashboard"}, app


def _live(rows):
    s = ExitStack()
    s.enter_context(patch("backend.db.live_sample_rows", return_value=rows))
    s.enter_context(patch("backend.live_config.get_live_config", return_value=live_cfg(
        {"starting_balance": 10_000.0, "l0_portfolio_drawdown_guard_max": 0.2})))
    return s


def test_a_drawdown_halt_is_reset_once_and_the_next_cycle_passes_rule_1(client):
    c, hdr, app = client
    rows = [_t(LOSS)]
    with _live(rows):
        before = l0.evaluate_live(ACCT, 10_000.0, GUARD)
        assert before["reason"] == l0.HALT_DRAWDOWN
        assert c.post("/api/ops/m4-reset", json={"book": "live", "reason": "x"}).status_code == 403
        assert c.post("/api/ops/m4-reset", json={"book": "live", "reason": "   "}, headers=hdr).status_code == 422
        r = c.post("/api/ops/m4-reset", json={"book": "live", "reason": "drawdown reviewed 12-07"}, headers=hdr)
        assert r.status_code == 200, r.text
        rec = r.json()
        assert (rec["book"], rec["rule"], rec["equity"], rec["peak"]) == ("live", l0.HALT_DRAWDOWN, LEFT, 10_000.0)
        assert abs(rec["drawdown"] - LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX) < 1e-12
        assert rec["host_commit"] == app.state.code_identity["commit"] and rec["reason"] == "drawdown reviewed 12-07"
        after = l0.evaluate_live(ACCT, 10_000.0, GUARD)
        assert after["reason"] is None and after["drawdown"]["drawdown"] == 0.0
        assert after["drawdown"]["peak"] == LEFT and after["reset"]["id"] == rec["id"]
        assert after["expectancy"] == before["expectancy"]                    # rule 3 reads the same rows
        again = c.post("/api/ops/m4-reset", json={"book": "live", "reason": "again"}, headers=hdr)
        assert again.status_code == 409 and "does not stand failed" in again.json()["detail"]
        view = c.get("/api/ops/m4-resets").json()
        assert view["books"]["live"]["failed"] is False and [x["id"] for x in view["records"]] == [rec["id"]]
        assert abs(view["books"]["live"]["guard"]["room"] - (0.2 - LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX)) < 1e-9


def test_the_record_is_append_only(fresh_db):
    rec = fresh_db.insert_m4_reset("live", l0.HALT_DRAWDOWN, LEFT, 10_000.0, LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX, "r", "abc", False)
    conn = fresh_db.get_db()
    try:
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("UPDATE m4_resets SET equity = 1 WHERE id = ?", (rec["id"],))
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute("DELETE FROM m4_resets WHERE id = ?", (rec["id"],))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO m4_resets (book, reset_at, rule, equity, peak, drawdown, reason, host_commit, "
                         "host_dirty) VALUES ('live', 'x', 'r', 1, 1, 0, '  ', 'abc', 0)")   # a blank reason
    finally:
        conn.close()


def test_trades_closed_after_the_reset_fold_in_from_its_equity():
    reset = {"id": 1, "reset_at": "2026-12-07T15:00:00+00:00", "equity": LEFT}
    past = LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX + 0.01
    rows = [_t(LOSS), _t(-past * LEFT, "2026-12-08T15:00:00+00:00")]
    v = l0.evaluate(ACCT, rows, 10_000.0, l0.LIVE, reset, guard_max=1.0)       # rule 1 alone: the last stop has its own tests
    assert v["reason"] == l0.HALT_DRAWDOWN and v["drawdown"]["peak"] == LEFT
    assert abs(v["drawdown"]["drawdown"] - past) < 1e-9


def test_an_expectancy_halt_survives_a_drawdown_reset():
    """R174 a as an assertion: the reset moves rule 1 only."""
    losers = [_t(-20.0, AFTER) for _ in range(L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT)]
    rows = [_t(LOSS)] + losers
    reset = {"id": 1, "reset_at": "2026-12-07T15:00:00+00:00", "equity": LEFT - 20.0 * len(losers)}
    without, with_reset = (l0.evaluate(ACCT, rows, 10_000.0, l0.LIVE, r, guard_max=1.0) for r in (None, reset))                    # as above
    assert without["reason"] == l0.HALT_DRAWDOWN and with_reset["reason"] == l0.HALT_EXPECTANCY
    assert with_reset["expectancy"] == without["expectancy"] and with_reset["expectancy"]["breached"]


def test_a_reset_is_refused_while_rule_1_passes_and_for_an_unknown_book(client):
    c, hdr, _ = client
    with _live([_t(LOSS + 1)]):
        r = c.post("/api/ops/m4-reset", json={"book": "live", "reason": "early"}, headers=hdr)
        assert r.status_code == 409
    assert c.post("/api/ops/m4-reset", json={"book": "paper", "reason": "x"}, headers=hdr).status_code == 422


def test_the_demo_book_resets_through_its_own_window(client):
    c, hdr, _ = client
    fall = -DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX * 2_000.0                    # demo's own limit, exactly (R225 a)
    planted = [{"pnl": fall, "exit_price": 1.0, "exited_at": "2026-11-25T15:00:00+00:00", "notional": 400.0}]
    with ExitStack() as s:
        s.enter_context(patch("backend.db.demo_m4_rows", return_value=(planted, 0.0, fall)))
        s.enter_context(patch("backend.wallet._daily_realized_loss", return_value=0.0))
        s.enter_context(patch("backend.demo_config.get_demo_config", return_value=demo_cfg(
            {"starting_balance": 2_000.0, "l0_portfolio_drawdown_guard_max": 0.2})))
        assert l0.evaluate_demo(2_000.0, GUARD)["reason"] == l0.HALT_DRAWDOWN
        r = c.post("/api/ops/m4-reset", json={"book": "demo", "reason": "demo drawdown reviewed"}, headers=hdr)
        assert r.status_code == 200 and r.json()["equity"] == 2_000.0 + fall
        assert l0.evaluate_demo(2_000.0, GUARD)["reason"] is None
        live = c.get("/api/ops/m4-resets").json()["records"]
        assert [x["book"] for x in live] == ["demo"]                        # the live book has no reset


# ── A halt that lifts itself (Niclas 2026-12-24: "Kan vi ställa in så den öppnar sig efter max 5 dagar då") ─────────────

BEGAN = "2026-11-23T15:40:00+00:00"                             # a Monday in New York; the fifth session after it is Tuesday 2026-12-01


def test_a_halt_nobody_lifts_is_lifted_after_five_sessions_and_not_before(fresh_db):
    from datetime import date
    rows = [_t(LOSS, BEGAN)]
    with _live(rows):
        now = l0.rule1_now("live")
        assert now["failed"] and now["failed_since"] == BEGAN and now["lifts_itself_on"] == "2026-12-01"          # Thanksgiving is no session
        for day in (date(2026, 11, 23), date(2026, 11, 29), date(2026, 11, 30)):                              # five sessions it stands, the day it began the first
            assert l0.lift_if_due("live", day) is None
        assert l0.evaluate_live(ACCT, 10_000.0, GUARD)["reason"] == l0.HALT_DRAWDOWN
        rec = l0.lift_if_due("live", date(2026, 12, 1))
        assert (rec["book"], rec["equity"], rec["peak"], rec["reason"]) == ("live", LEFT, 10_000.0, l0.LIFTED_ITSELF) and "nobody had lifted it" in rec["reason"]
        after = l0.evaluate_live(ACCT, 10_000.0, GUARD)
        assert after["reason"] is None and after["drawdown"]["peak"] == LEFT and after["reset"]["id"] == rec["id"]
        assert l0.lift_if_due("live", date(2026, 12, 2)) is None and len(fresh_db.list_m4_resets()) == 1      # once


def test_the_time_is_counted_from_the_exit_that_began_the_halt_that_stands():
    past = LOSS - 100.0
    rows = [_t(past, "2026-11-02T15:00:00+00:00"), _t(200.0, "2026-11-03T15:00:00+00:00"), _t(-150.0, BEGAN), _t(-50.0, "2026-11-25T15:00:00+00:00")]
    limit = LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX
    assert l0.failed_since(rows, 10_000.0, limit) == BEGAN                       # the halt of 11-02 had cleared by a gain the day after
    assert l0.failed_since(rows[:2], 10_000.0, limit) is None
    reset = {"id": 1, "reset_at": "2026-11-24T15:00:00+00:00", "equity": LEFT}
    assert l0.failed_since(rows, 10_000.0, limit, reset) is None                 # lifted in between: 50 under the new count's start is no halt


def test_when_it_cannot_be_told_the_halt_stands_and_the_log_says_so(fresh_db, monkeypatch):
    from loguru import logger
    said = []
    sink = logger.add(lambda m: said.append(str(m)), level="ERROR")
    try:
        monkeypatch.setattr(l0, "lifts_itself_on", lambda since: (_ for _ in ()).throw(OSError("no calendar")))
        with _live([_t(LOSS, "2026-10-01T15:00:00+00:00")]):
            assert l0.lift_if_due("live") is None and l0.evaluate_live(ACCT, 10_000.0, GUARD)["reason"] == l0.HALT_DRAWDOWN
    finally:
        logger.remove(sink)
    assert any("so it stands" in x and "no calendar" in x for x in said) and fresh_db.list_m4_resets() == []


def test_both_runners_lift_it_before_they_read_the_rules_and_live_mails(monkeypatch):
    from backend import alerts
    from backend.gate import gate_runner, gate_runner_live
    from backend.gate.cycle import GateCycle
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "backend/gate"
    for f, book in (("gate_runner.py", "demo"), ("gate_runner_live.py", "live")):
        s = (root / f).read_text()
        assert s.index(f'l0_portfolio.lift_if_due("{book}")') < s.index(f"l0_portfolio.evaluate_{book}(")
    order, sent = [], []
    monkeypatch.setattr(alerts, "_dispatch", lambda title, body, *a, **k: sent.append((title, body)) or True)
    row = {"id": 7, "book": "live", "equity": LEFT, "peak": 10_000.0, "drawdown": 0.16, "reason": l0.LIFTED_ITSELF}
    monkeypatch.setattr(l0, "lift_if_due", lambda book: order.append(f"lift {book}") or row)
    monkeypatch.setattr(l0, "evaluate_live", lambda *a: order.append("evaluate") or {"reason": l0.HALT_LOSS_CAP, "l0_portfolio_loss_cap_max": 500.0, "day_loss": 600.0, "drawdown": {"drawdown": 0.0, "peak": 1.0, "equity": 1.0}, "guard": {"drawdown": 0.0}, "expectancy": {}})
    with ExitStack() as s:
        s.enter_context(patch("backend.gate.gate_runner_live.LIVE_ENABLED", True))
        s.enter_context(patch("backend.gate.gate_runner_live.get_unreconciled_live_trades", return_value=[]))
        s.enter_context(patch("backend.brokers.alpaca.get_account", return_value={"trading_blocked": False, "account_blocked": False, "day_pnl": 0.0, "equity": 10_000.0}))
        s.enter_context(patch("backend.brokers.alpaca.get_positions", return_value=[]))
        s.enter_context(patch("backend.gate.gate_runner_live._compute_apex_day_pnl", return_value=(0.0, [], {})))
        s.enter_context(patch("backend.live_config.get_live_config", return_value=live_cfg({"l0_portfolio_loss_cap_max": 500.0, "starting_balance": 10_000.0})))
        s.enter_context(patch("backend.db.get_ticker_thresholds", return_value={}))
        s.enter_context(patch("backend.gate.gate_runner_live.set_alert_latch", return_value=False))
        assert gate_runner_live.run(GateCycle.unrecorded()) == []
    assert order == ["lift live", "evaluate"] and [t for t, _ in sent] == ["[APEX LIVE] The halt has lifted itself"] and "Nobody had lifted it" in sent[0][1]
    assert gate_runner is not None


def test_the_settings_tab_and_the_test_card_read_the_routes():
    """No frontend test runner (frontend/package.json): the convention is a read of the JSX (tests/test_lock_text.py)."""
    from pathlib import Path
    src = Path(__file__).resolve().parent.parent / "frontend/src"
    tab, card = (src / "components/M4ResetTab.jsx").read_text(), (src / "components/M4ResetPanel.jsx").read_text()
    assert 'fetch("/api/ops/m4-reset", { method: "POST"' in tab and "disabled={!reason.trim()}" in tab
    assert "halted = b.failed || last" in tab and "{halted && !confirm && (" in tab and "Confirm reset" in tab        # only while one of them stands; two steps
    assert 'fetch("/api/ops/m4-resets")' in card and "method:" not in card       # the card only reads
    assert "Lifts itself on {b.lifts_itself_on}" in tab and "LIFTS ITSELF {b.lifts_itself_on}" in card
    assert 'activeTab === "m4reset"' in (src / "App.jsx").read_text()
    assert "<M4ResetPanel />" in (src / "components/ApexTerminal.jsx").read_text()
