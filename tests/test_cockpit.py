"""The dashboard's first questions per book (R221 a, 2026-12-22): backend/cockpit.py, /api/ops/cockpit."""
import json
from datetime import UTC, datetime

import pytest

from backend import cockpit, db
from backend.gate.lock_codes import RULES
from tests.book_cfg import demo_cfg, live_cfg

CFG = demo_cfg(take_profit_pct=0.06, stop_loss_pct=0.08, profit_lock_trigger_pct=0.04, profit_lock_trail_pct=0.01, max_hold_days=25)
NOW = datetime(2026, 12, 22, 16, 0, tzinfo=UTC)          # 11:00 in New York, an open session


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()


def _row(table, **kw):
    conn = db.get_db()
    try:
        conn.execute(f"INSERT INTO {table} ({', '.join(kw)}) VALUES ({', '.join('?' * len(kw))})", tuple(kw.values()))
        conn.commit()
    finally:
        conn.close()


def test_every_rule_that_can_stop_a_ticker_has_words():
    rules = {(r.owner, r.name) for r in RULES if not r.history_only}
    assert set(cockpit.WORDS) == rules


def test_demos_levels_are_the_exit_passes_own():
    t = {"ticker": "GD", "price": 100.0, "shares": 2, "peak_price": 103.0}
    a = cockpit.levels(t, "demo", CFG)
    assert (a["stop"], a["target"], a["lock_at"], a["locked"]) == (92.0, 106.0, 104.0, False)
    b = cockpit.levels({**t, "peak_price": 105.0}, "demo", CFG)                  # the lock is on: the trail is the stop
    assert b["locked"] and b["stop"] == pytest.approx(105 * 0.99)


def test_lives_levels_are_the_brokers_legs_and_the_logged_ratchet():
    t = {"ticker": "RTX", "entry_price": 206.64, "signal_price": 206.41, "qty": 3, "tp_price": 218.79, "sl_price": 194.03}
    a, b = cockpit.levels(t, "live", CFG), cockpit.levels(t, "live", CFG, 212.5)
    assert (a["stop"], a["target"], a["locked"], a["anchor"]) == (194.03, 218.79, False, 206.41)
    assert (b["stop"], b["locked"]) == (212.5, True)


def test_the_endpoint_gives_each_book_its_own_open_trades_and_its_room_before_the_halt(base, monkeypatch):
    """Through the route: demo's levels from its config, live's from its row and the ratchet's log, and the room as the
    dollars between realised equity and the halt's line."""
    from backend import demo_config, live_config
    from backend.gate import l0_portfolio
    from backend.routers.signals_router import get_cockpit
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: CFG)
    monkeypatch.setattr(live_config, "get_live_config", lambda: live_cfg(max_hold_days=25))
    monkeypatch.setattr(l0_portfolio, "rule1_now", lambda book: {"max": 0.06, "failed": book == "live", "lifts_itself_on": "2027-01-05" if book == "live" else None,
                        "drawdown": {"equity": 950.0, "peak": 1000.0, "drawdown": 0.05}, "guard": {"equity": 950.0, "peak": 1100.0, "max": 0.2, "failed": False}})
    monkeypatch.setattr(db, "stop_ratchet_summary", lambda: (None, {7: 212.5}))
    _row("trades", timestamp="2026-12-14T18:17:03+00:00", ticker="GD", sector="Defense", action="BUY", price=100.0, shares=2.0,
         amount=200.0, signal_score=0.7, outcome="OPEN", peak_price=101.0)
    _row("live_trades", id=7, timestamp="2026-12-14T16:09:19+00:00", ticker="RTX", sector="Defense", alpaca_order_id="x", entry_price=206.64,
         qty=3.0, notional=620.0, tp_price=218.79, sl_price=194.03, outcome="OPEN", signal_price=206.41)
    books = get_cockpit()["books"]
    demo, live = books["demo"]["risk"], books["live"]["risk"]
    assert [(p["ticker"], p["stop"], p["qty"]) for p in demo["positions"]] == [("GD", 92.0, 2.0)]
    assert [(p["ticker"], p["stop"], p["locked"], p["qty"]) for p in live["positions"]] == [("RTX", 212.5, True, 3.0)]
    assert demo["halt"]["room"] == pytest.approx(950 - 940) and not demo["halt"]["halted"] and live["halt"]["halted"]
    assert live["halt"]["lifts_itself_on"] == "2027-01-05" and demo["halt"]["lifts_itself_on"] is None
    assert demo["positions"][0]["sessions_left"] <= 25


def _stop(ticker, code, ts, detail=None, decision="FILTERED_L1_ELIGIBILITY"):
    return {"ticker": ticker, "timestamp": ts, "gate_decision": decision, "stop_code": code, "l1_eligibility_reason": detail, "decision_reason": None}


def test_the_reasons_count_each_ticker_once_at_its_newest_look():
    m, g = "FILTERED_L1_ELIGIBILITY_MARKET_TREND", "FILTERED_L1_ELIGIBILITY_REGIME"
    rows = [_stop("AMT", g, "1"), _stop("AMT", m, "2", "SPY under"), _stop("DIS", m, "1"), _stop("ANET", g, "1"),
            _stop("GD", None, "1", decision="TRADE_EXECUTED"), _stop("X", "FILTERED_NEW_THING", "1")]
    out = cockpit.reasons(rows)
    assert [(r["words"], r["tickers"]) for r in out] == [
        ("the market is under its 50-day average", ["AMT", "DIS"]), ("its sector has no allocation", ["ANET"]),
        ("filtered_new_thing", ["X"])]                                            # an unknown code is shown, not dropped
    assert out[0]["detail"] == "SPY under"


def test_a_full_book_without_a_score_bar_says_full_and_not_that_the_score_was_low():
    """Demo's card of 2026-12-28: three names "too low for an extra place", in a book that has none (gate_runner._needs is infinite there)."""
    rows = [_stop("OXY", "FILTERED_L2_RISK_OVERFLOW", "1")]
    assert [cockpit.reasons(rows, bar)[0]["words"] for bar in (True, False)] == ["the book is full and the score too low for an extra place", "the book is full"]


def test_figures_are_per_trade_on_what_it_cost():
    f = cockpit.figures([{"pnl": 10, "notional": 100}, {"pnl": -5, "notional": 100}, {"pnl": None, "notional": 100}])
    assert (f["entries"], f["closed"], f["pnl"], f["profit_factor"], f["win_rate"]) == (3, 2, 5, 2.0, 0.5)
    assert f["mean_return"] == pytest.approx(0.025)
    assert cockpit.figures([])["mean_return"] is None and cockpit.figures([])["profit_factor"] is None


def test_today_reads_the_newest_session_of_its_own_book(base):
    for t, table in (("AAA", "demo_gate_history"), ("BBB", "live_gate_history")):
        _row(table, ticker=t, sector="Technology", signal_score=0.7, timestamp="2026-12-22T15:36:00+00:00",
             gate_decision="FILTERED_L1_ELIGIBILITY", stop_code="FILTERED_L1_ELIGIBILITY_VIX")
    _row("demo_gate_history", ticker="OLD", sector="Technology", signal_score=0.7, timestamp="2026-12-21T15:36:00+00:00",
         gate_decision="FILTERED_L1_ELIGIBILITY", stop_code="FILTERED_L1_ELIGIBILITY_VIX")
    d, v = cockpit.today("demo", NOW), cockpit.today("live", NOW)
    assert (d["session"], d["is_today"], d["looked_at"], d["reasons"][0]["tickers"]) == ("2026-12-22", True, 1, ["AAA"])
    assert v["reasons"][0]["tickers"] == ["BBB"] and v["last_bought"] is None
    assert d["under_bar"] == 0                                                # no cycle has counted them
    for at, refused in (("2026-12-22T15:36:00+00:00", {"Energy": 9}), ("2026-12-22T15:56:00+00:00", {"Energy": 5, "Technology": 6})):
        _row("gate_cycles", job="run_gate", trigger="scheduler", started_at=at, outcome="ok", l3_score_threshold_refused=json.dumps(refused))
    assert cockpit.today("demo", NOW)["under_bar"] == 11 and cockpit.today("live", NOW)["under_bar"] == 0      # the newest look, this book's


def _cycle(job, at, reason="evaluated"):
    _row("gate_cycles", job=job, trigger="scheduler", started_at=at, finished_at=at, outcome="ok", reason=reason)


def test_a_missed_cycle_is_late_in_the_session_and_not_outside_it(base, monkeypatch, tmp_path):
    from audit import critical_ledger as cl
    monkeypatch.setattr(cl, "load", lambda path=None: {"items": {"a": {}, "b": {"disposition": "fixed"}}})
    _cycle("run_gate", "2026-12-22T14:40:00+00:00")
    _cycle("run_live_gate", "2026-12-22T15:50:00+00:00", "halt_m4_drawdown")
    night = tmp_path / "latest.json"
    night.write_text(json.dumps({"generated_at": "2026-12-22T11:01:58+00:00", "findings": [[1, "t", "WARNING", "w", "x"], [2, "t", "INFO", "w", "x"]]}))
    monkeypatch.setattr(cockpit, "NIGHT", night)
    s = cockpit.status(NOW)
    assert s["gate"]["demo"]["late"] and not s["gate"]["demo"]["halted"]
    assert s["gate"]["live"]["halted"] and not s["gate"]["live"]["late"]
    assert s["criticals"]["open"] == 1 and (s["night"]["warning"], s["night"]["critical"]) == (1, 0)
    assert not cockpit.status(datetime(2026, 12, 23, 2, 0, tzinfo=UTC))["gate"]["demo"]["late"]      # the market is closed


def test_a_part_that_fails_says_so_and_the_others_answer(base, monkeypatch):
    def boom(*a):
        raise RuntimeError("disk")
    monkeypatch.setattr(cockpit, "risk", boom)
    monkeypatch.setattr(cockpit, "status", boom)
    out = cockpit.summary(NOW)
    assert out["status"] == {"error": "RuntimeError: disk"} and out["books"]["demo"]["risk"]["error"]
    assert out["books"]["live"]["today"]["looked_at"] == 0


def test_the_challenger_compares_the_same_days_and_lists_the_listed_keys(base, monkeypatch):
    monkeypatch.setattr(db, "live_sample_since", lambda: "2026-07-07")
    monkeypatch.setattr(db, "get_config_changes", lambda limit=20: [
        {"ts": "2026-12-22T15:26:45", "file": "demo_config.json", "key": "stop_loss_pct", "old": "0.07", "new": "0.08"},
        {"ts": "2026-12-11T12:36:28", "file": "live_config.json", "key": "max_hold_days", "old": "30", "new": "25"}])
    asked = []
    monkeypatch.setattr(db, "demo_m4_rows", lambda t: (asked.append(("demo", t)) or [], 0.0, 0.0))
    monkeypatch.setattr(db, "live_sample_rows", lambda t: asked.append(("live", t)) or [])
    c = cockpit.challenger()
    assert asked == [("demo", "2026-07-07"), ("live", "2026-07-07"), ("demo", "2026-12-22T15:26:45"), ("live", "2026-12-22T15:26:45")]
    assert c["changed"] == [{"key": "stop_loss_pct", "old": 0.07, "new": 0.08}]
    listed = json.loads((cockpit.REPO / "data/config_book_differences.json").read_text())
    assert [k["key"] for k in c["keys"]] == list(listed["differences"])
    assert {k["key"] for k in c["keys"] if k["counted"]} == {k for k, v in listed["differences"].items() if v.get("counts")} and c["replays"] is None   # demo_watch
    assert [(r["key"], r["day"], r["to"]) for r in c["next"]] == [(r["key"], r["in"], r["demo"]) for r in listed["next"]]
    assert all(r["odds"] and r["risk"] for r in c["next"])
    assert [r["waits"] for r in c["next"]] == [r["answer"][-5:-1] if "waits for Niclas" in r["answer"] else None for r in listed["next"]]


def test_a_setting_that_changes_in_steps_is_counted_from_the_step_before():
    """2026-12-30: the page said 0 to 78, 0 to 156, 0 to 234 and 0 to 312 of the new companies that come on four Mondays."""
    def row(day, key, to, answer="probable"):
        return {"in": day, "key": key, "demo": to, "why": "w", "odds": "o", "risk": "r", "answer": answer}
    rows = [row("2027-01-11", "names", 156), row("2027-01-04", "names", 78), row("2027-01-12", "hold", 20, "fell; waits for Niclas (R257)"), row("2027-01-19", "hold", 5)]
    assert [(r["day"][5:], r["key"], r["from"], r["to"], r["waits"]) for r in cockpit.coming(rows, {"names": 0, "hold": 0})] == [
        ("01-04", "names", 0, 78, None), ("01-11", "names", 78, 156, None), ("01-12", "hold", 0, 20, "R257"), ("01-19", "hold", 0, 5, None)]


def test_the_trades_bought_once_more_are_counted(base):
    assert cockpit.added() is None
    for t, out, pnl, first in (("A", "WIN", 6.0, None), ("A", "WIN", 6.0, 1), ("B", "LOSS", -4.0, 7), ("C", "OPEN", None, 9)):
        _row("trades", timestamp="2026-12-29T15:40:00+00:00", ticker=t, sector="Energy", action="BUY", price=1.0, shares=100.0, amount=100.0, outcome=out, pnl=pnl, added_to=first)
    assert cockpit.added() == {"open": 1, "closed": 2, "a_trade": pytest.approx(0.01)}


def test_the_asks_of_a_book_without_a_bar_are_counted_over_a_week(base, monkeypatch):
    monkeypatch.setattr(db, "get_ticker_thresholds", lambda: {"Energy": 0.6})
    _cycle("run_gate", "2026-12-22T15:36:00+00:00")
    assert cockpit.asks(NOW) is None                                              # a book with a bar walks nowhere
    for at, walk in (("2026-12-10T15:36:00+00:00", {"asked": 50, "bought": 9, "ended": "filled"}), ("2026-12-21T15:36:00+00:00", {"asked": 10, "bought": 2, "ended": "filled"}),
                     ("2026-12-22T15:56:00+00:00", {"asked": 0, "bought": 0, "ended": "order_unavailable", "cause": "no closes"})):
        _row("gate_cycles", job="run_gate", trigger="scheduler", started_at=at, outcome="ok", l3_score_walk=json.dumps(walk))
    for t, score, place in (("LOW", 0.4, 0.9), ("HIGH", 0.7, 0.8), ("OLD WAY", 0.4, None)):
        _row("demo_gate_history", ticker=t, sector="Energy", signal_score=score, timestamp="2026-12-21T15:40:00+00:00", gate_decision="TRADE_EXECUTED", l3_score_place=place)
    assert cockpit.asks(NOW) == {"days": 7, "asked": 10, "bought": 2, "under_bar": 1, "ended": "order_unavailable", "cause": "no closes"}


def test_the_endpoint_is_registered_and_the_page_reads_it():
    from backend.routers import signals_router
    assert "/ops/cockpit" in {r.path.replace("/api", "") for r in signals_router.router.routes}
    assert '"/api/ops/cockpit"' in (cockpit.REPO / "frontend/src/components/Cockpit.jsx").read_text()


def test_demos_series_counts_purchases_beside_lives_from_its_first_session(base, monkeypatch):
    """R225.3: whether the three changes took is read from the count. Live keeps the stop under SPY's average, so its own rows on
    the first session say which mark applies."""
    since = cockpit.SERIES["since"]
    assert cockpit.series(datetime(2026, 12, 27, 16, 0, tzinfo=UTC)) is None
    day = datetime(2026, 12, 28, 21, 0, tzinfo=UTC)
    assert cockpit.series(day) | {"books": 0} == {**cockpit.SERIES, "sessions": 1, "books": 0, "spy_at_start": None, "mark": None}
    for t, at, out in (("OLD", "2026-12-14", None), ("A", since, None), ("B", since, f"{since}T20:00:00+00:00")):
        _row("trades", timestamp=f"{at}T15:40:00+00:00", ticker=t, sector="Energy", action="BUY", price=1.0, shares=1.0, amount=1.0, outcome="OPEN", exited_at=out)
    _row("live_gate_history", ticker="X", sector="Energy", signal_score=0.7, timestamp=f"{since}T15:36:00+00:00", gate_decision="FILTERED_L1_ELIGIBILITY",
         stop_code="FILTERED_L1_ELIGIBILITY_MARKET_TREND")
    s = cockpit.series(datetime(2027, 1, 5, 21, 0, tzinfo=UTC))
    assert (s["sessions"], s["books"], s["spy_at_start"], s["mark"]) == (6, {"demo": {"bought": 2, "holds": 2}, "live": {"bought": 0, "holds": 0}}, "under", 15)
    conn = db.get_db()
    conn.execute("UPDATE live_gate_history SET stop_code = 'FILTERED_L1_ELIGIBILITY_REGIME'")
    conn.commit()
    conn.close()
    assert cockpit.series(day)["mark"] == 8


def test_the_marks_are_the_registered_reads():
    """demo_forms_2026_12's purchases after a month for the new entries, read 2026-12-23 at 91f99c6: nine right builds of ten reach them."""
    from backend.backtest import demo_start_2026_12 as ds
    assert cockpit.SERIES["after"] == ds.AFTER and cockpit.SERIES["more_than_live"] == {"under": 15, "over": 8}
