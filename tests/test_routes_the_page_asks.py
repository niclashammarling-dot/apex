"""The routes the page asks that no test had run (2026-12-25, the walk through the lowest layer): 22 of signals_router's functions and five of
live_router's stood in tests/coverage/unexercised.txt. Each is called as FastAPI calls it, with the book, the broker or the engine behind it
replaced, so what is tried is what the route itself does: what it hands on, what it says when the thing behind it fails."""
import json
import threading

import pytest
from fastapi import HTTPException

import backend.db as db
from backend.routers import live_router as lr
from backend.routers import signals_router as sr


# ── the live book at the broker ──────────────────────────────────────────────

@pytest.fixture
def broker(monkeypatch):
    from backend.brokers import alpaca
    monkeypatch.setattr(lr, "LIVE_ENABLED", True)
    monkeypatch.setattr(alpaca, "get_account", lambda: {"trading_blocked": False, "account_blocked": False, "status": "ACTIVE", "equity": 10000.0})
    monkeypatch.setattr(alpaca, "get_positions", lambda: [{"ticker": "RTX", "qty": 5}, {"ticker": "HAND", "qty": 1}])
    monkeypatch.setattr(alpaca, "get_orders", lambda limit: [{"n": limit}])
    monkeypatch.setattr(db, "get_open_live_trades", lambda: [{"ticker": "RTX", "timestamp": "2026-12-14T15:09:00+00:00", "sl_price": 170.5}])
    monkeypatch.setattr("backend.live_trades_tracker._trading_days_since", lambda ts: 8)
    return alpaca


def test_the_status_says_off_connected_or_why_not(broker, monkeypatch):
    s = lr.live_status()
    assert (s["enabled"], s["connected"], s["paper"], s["status"]) == (True, True, True, "ACTIVE")
    monkeypatch.setattr(broker, "get_account", lambda: (_ for _ in ()).throw(ConnectionError("no route")))
    assert lr.live_status() == {"enabled": True, "connected": False, "paper": True, "message": "no route"}
    monkeypatch.setattr(lr, "ALPACA_BASE_URL", "https://api.alpaca.markets")
    monkeypatch.setattr(lr, "LIVE_ENABLED", False)
    assert lr.live_status() == {"enabled": False, "connected": False, "paper": False, "message": "LIVE_ENABLED=false"}


def test_a_position_carries_its_own_trades_days_and_stop_and_a_hand_bought_one_none(broker):
    assert lr.live_positions() == [{"ticker": "RTX", "qty": 5, "days_held": 8, "sl_price": 170.5}, {"ticker": "HAND", "qty": 1, "days_held": None, "sl_price": None}]
    assert lr.live_account()["equity"] == 10000.0 and lr.live_orders(limit=7) == [{"n": 7}]


@pytest.mark.parametrize("route, behind", [(lr.live_account, "get_account"), (lr.live_positions, "get_positions"), (lr.live_orders, "get_orders")])
def test_a_broker_that_does_not_answer_is_an_error_and_never_an_empty_book(broker, monkeypatch, route, behind):
    monkeypatch.setattr(broker, behind, lambda *a, **k: (_ for _ in ()).throw(TimeoutError("late")))
    with pytest.raises(HTTPException) as e:
        route()
    assert e.value.status_code == 502 and "late" in e.value.detail
    monkeypatch.setattr(lr, "LIVE_ENABLED", False)
    with pytest.raises(HTTPException) as e:
        route()
    assert e.value.status_code != 502                                             # switched off is another answer than broken


def test_the_trades_of_both_books_come_as_the_database_has_them(monkeypatch):
    monkeypatch.setattr(db, "get_all_live_trades", lambda: ["live"])
    monkeypatch.setattr(db, "get_all_trades", lambda: ["demo"])
    monkeypatch.setattr("backend.wallet.get_portfolio", lambda: {"cash": 1.0})
    assert (lr.live_trades(), sr.get_demo_trades(), sr.get_wallet()) == (["live"], ["demo"], {"cash": 1.0})


# ── demo's curve, the lists and the thresholds ───────────────────────────────

def test_demos_curve_is_marked_at_the_newest_poll_and_yahoo_is_not_asked(monkeypatch):
    monkeypatch.setattr("backend.wallet._batch_prices", lambda t: pytest.fail(f"Yahoo was asked for {t}"))
    monkeypatch.setattr(db, "get_equity_curve", lambda current_prices=None: [current_prices])
    assert sr.wallet_equity() == [None]


@pytest.mark.parametrize("typed, kept", [("rtx", "RTX"), (" LLY ", "LLY"), ("BRK.B", None), ("TOOLONG", None), ("", None), ("A1", None)])
def test_a_ticker_is_one_to_five_letters(typed, kept):
    if kept:
        assert sr._validate_ticker(typed) == kept
    else:
        with pytest.raises(HTTPException) as e:
            sr._validate_ticker(typed)
        assert e.value.status_code == 400


def test_the_roster_is_listed_added_to_and_taken_from(monkeypatch):
    monkeypatch.setattr(sr, "_active_sectors", lambda: {"Energy": {"etf": "XLE", "tickers": ["XOM"], "other": 1}})
    assert sr.get_tickers() == {"Energy": {"etf": "XLE", "tickers": ["XOM"]}}
    said = []
    for name in ("add_ticker", "remove_ticker"):
        monkeypatch.setattr(sr, name, lambda s, t, n=name: said.append((n, s, t)) or {s: {"tickers": [t]}})
    assert sr.add_ticker_to_sector("Energy", " cvx ") == {"sector": "Energy", "tickers": ["CVX"]} == sr.remove_ticker_from_sector("Energy", "cvx")
    assert said == [("add_ticker", "Energy", "CVX"), ("remove_ticker", "Energy", "CVX")]
    for name, route in (("add_ticker", sr.add_ticker_to_sector), ("remove_ticker", sr.remove_ticker_from_sector)):
        monkeypatch.setattr(sr, name, lambda s, t: (_ for _ in ()).throw(ValueError("unknown sector")))
        with pytest.raises(HTTPException) as e:
            route("Nowhere", "CVX")
        assert e.value.status_code == 400 and "unknown sector" in e.value.detail


def test_the_thresholds_are_shown_and_worked_out_anew(monkeypatch):
    monkeypatch.setattr("backend.ticker_threshold_calibration.calibrate", lambda: {"Energy": 0.6, "Technology": 0.62})
    assert sr.calibrate_ticker_thresholds() == {"thresholds": {"Energy": 0.6, "Technology": 0.62}, "sectors": 2}
    monkeypatch.setattr(db, "get_ticker_thresholds", dict)
    assert sr.get_ticker_thresholds()["calibrated"] is False
    monkeypatch.setattr(db, "get_ticker_thresholds", lambda: {"Energy": 0.6})
    got = sr.get_ticker_thresholds()
    assert got["calibrated"] is True and got["thresholds"] == {"Energy": 0.6} and isinstance(got["default_fallback"], float)


# ── the sectors and the watchlist ────────────────────────────────────────────

FORECAST = {"available": True, "watching": [{"sector": "Energy"}]}
SIGNALS = {"XOM": {"sector": "Energy", "signal": "recovering", "streak_days": 3, "velocity": "accelerating", "velocity_5d": 0.123456},
           "NVDA": {"sector": "Technology", "signal": "rising", "streak_days": 1, "velocity": "flat", "velocity_5d": None}}


@pytest.fixture
def rotation(monkeypatch):
    monkeypatch.setattr("backend.sector_transitions.get_rotation_forecast", lambda: FORECAST)
    monkeypatch.setattr("backend.sector_transitions.compute_ticker_rotation_scores", lambda: {"NVDA": 0.4, "XOM": 0.9, "GONE": 0.1})
    monkeypatch.setattr("backend.sector_regime.compute_ticker_signals", lambda: SIGNALS)


def test_the_rotation_list_is_the_highest_first_and_marks_what_is_forecast(rotation, monkeypatch):
    rows = sr.sectors_rotation_leaderboard(limit=2)
    assert [(r["ticker"], r["pre_rotation"], r["velocity_5d"]) for r in rows] == [("XOM", True, 0.1235), ("NVDA", False, None)]
    assert len(sr.sectors_rotation_leaderboard(limit=0)) == 1 and sr.sectors_rotation_leaderboard()[-1]["signal"] == "weak"      # a ticker with no signal row
    assert sr.sectors_rotation_forecast() is FORECAST
    monkeypatch.setattr("backend.sector_transitions.get_rotation_forecast", lambda: (_ for _ in ()).throw(RuntimeError("no matrix")))
    assert {r["pre_rotation"] for r in sr.sectors_rotation_leaderboard()} == {None}                                             # not told, never "no"


@pytest.mark.parametrize("days, ok", [(0, True), (3650, True), (-1, False), (3651, False)])
def test_the_sector_history_asks_for_days_it_can_have(monkeypatch, days, ok):
    monkeypatch.setattr(sr, "get_sector_history", lambda d: {"days": d})
    if ok:
        assert sr.sectors_history(days) == {"days": days}
    else:
        with pytest.raises(HTTPException) as e:
            sr.sectors_history(days)
        assert e.value.status_code == 400


def test_the_watchlist_shows_each_names_way_since_its_score_before(rotation, monkeypatch):
    entry = {"added_at": "2026-12-01", "source": "auto"}
    monkeypatch.setattr(db, "get_watchlist", lambda: [{"ticker": t, "sector": s, **entry} for t, s in (("XOM", "Energy"), ("NVDA", "Technology"), ("NEW", "Energy"))])
    monkeypatch.setattr(db, "latest_signals", lambda limit: [{"ticker": "XOM", "signal_score": 0.65}, {"ticker": "NVDA", "signal_score": 0.5}])
    monkeypatch.setattr(db, "prev_signals_by_ticker", lambda: {"XOM": 0.6, "NVDA": 0.55})
    rows = {r["ticker"]: r for r in sr.get_watchlist()}
    assert [(rows[t]["trend"], rows[t]["score"], rows[t]["pre_rotation"]) for t in ("XOM", "NVDA", "NEW")] == [("up", 0.65, True), ("down", 0.5, False), ("flat", None, True)]
    monkeypatch.setattr("backend.sector_transitions.get_rotation_forecast", lambda: (_ for _ in ()).throw(RuntimeError("no matrix")))
    assert {r["pre_rotation"] for r in sr.get_watchlist()} == {None}


def test_a_name_goes_on_the_watchlist_with_its_sector_and_off_it(monkeypatch):
    done = []
    monkeypatch.setattr(db, "latest_signals", lambda limit: [{"ticker": "XOM", "sector": "Energy"}])
    monkeypatch.setattr(db, "upsert_watchlist", lambda t, s, source: done.append((t, s, source)))
    monkeypatch.setattr(db, "remove_watchlist", lambda t: t == "XOM")
    assert sr.add_to_watchlist("xom") == {"ticker": "XOM", "status": "added"} and done == [("XOM", "Energy", "manual")]
    assert sr.remove_from_watchlist("xom") == {"ticker": "XOM", "status": "removed"}
    for route in (sr.add_to_watchlist, sr.remove_from_watchlist):
        with pytest.raises(HTTPException) as e:
            route("NOPE")
        assert e.value.status_code == 404


# ── the long jobs ────────────────────────────────────────────────────────────

def test_one_backfill_at_a_time_and_its_end_can_be_asked_for(monkeypatch):
    monkeypatch.setattr(sr, "_backfill_jobs", {})
    go, asked = threading.Event(), []

    def fill(a, b):
        go.wait(5)
        asked.append((a, b))
        if b == "bad":
            raise ValueError("no such day")
        return 12
    monkeypatch.setattr("backend.backtest.sector_backfill.backfill_sector_snapshots", fill)

    def ended(job):
        for t in threading.enumerate():
            if t is not threading.current_thread() and t.daemon and t.name.startswith("Thread"):
                t.join(5)
        return sr.sectors_backfill_status(job)
    first = sr.sectors_backfill(sr.BackfillRequest(start_date="2026-01-01", end_date="2026-02-01"))["job_id"]
    assert sr.sectors_backfill_status(first)["status"] == "running"
    with pytest.raises(HTTPException) as e:
        sr.sectors_backfill(sr.BackfillRequest(start_date="a", end_date="b"))
    assert e.value.status_code == 409
    go.set()
    assert (ended(first)["status"], ended(first)["inserted"]) == ("done", 12)
    second = sr.sectors_backfill(sr.BackfillRequest(start_date="x", end_date="bad"))["job_id"]
    assert (ended(second)["status"], ended(second)["error"]) == ("error", "no such day") and asked == [("2026-01-01", "2026-02-01"), ("x", "bad")]
    with pytest.raises(HTTPException) as e:
        sr.sectors_backfill_status("gone")
    assert e.value.status_code == 404


def test_the_two_engines_run_on_one_preparation(monkeypatch):
    from backend.backtest import engine_fast, engine_sharpe
    seen = []
    monkeypatch.setattr(engine_fast, "precompute", lambda a, b: seen.append(("prepared", a, b)) or "PC")
    monkeypatch.setattr(engine_fast, "run", lambda *a, **k: seen.append(("fast", a, k)) or "A")
    monkeypatch.setattr(engine_sharpe, "run", lambda *a, **k: seen.append(("sharpe", a, k)) or "B")
    req = sr.BacktestABRequest(start_date="2026-01-01", end_date="2026-06-01", trailing_stop_pct=0.05, stop_loss_pct=0.08)
    assert sr.run_backtest_ab(req) == {"a": "A", "b": "B"} and [s[0] for s in seen] == ["prepared", "fast", "sharpe"]
    assert all(s[2]["precomputed"] == "PC" and s[2]["stop_loss_pct"] == 0.08 and s[2]["trailing_stop_pct"] == 0.05 for s in seen[1:])
    for error, code in ((ValueError("window"), 400), (RuntimeError("boom"), 500)):
        monkeypatch.setattr(engine_fast, "precompute", lambda a, b, error=error: (_ for _ in ()).throw(error))
        with pytest.raises(HTTPException) as e:
            sr.run_backtest_ab(req)
        assert e.value.status_code == code
    with pytest.raises(ValueError, match="trailing_stop_pct"):
        sr.BacktestABRequest(start_date="a", end_date="b", trailing_stop_pct=0.7)


# ── the audit's own pages ────────────────────────────────────────────────────

def test_the_weekly_bundle_is_shown_or_said_to_be_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(sr, "_AUDIT_DIR", tmp_path)
    assert sr.get_weekend_bundle()["present"] is False
    (tmp_path / "state").mkdir()
    item = {"key": "finding:33:WARNING:data/x", "section": "findings", "severity": "WARNING", "scope": None}
    (tmp_path / "state/bundle.json").write_text(json.dumps({"generated_at": "2026-12-24T21:38:00+00:00", "items": [item], "counts": {"act": 0}}))
    b = sr.get_weekend_bundle()
    assert b["present"] is True and (b["items"], b["excepted"], b["generated_at"][:10]) == ([item], [], "2026-12-24")


def test_every_setting_is_shown_with_what_is_known_of_its_value():
    """The settings page said "Above 6: signal quality degrades" over the nine and the fourteen places the tests stand behind (seen 2026-12-30)."""
    from backend import demo_config, live_config
    got = sr.get_config_sources()
    for book, keys in (("demo", demo_config._KEYS), ("live", live_config._KEYS)):
        assert set(got[book]) <= set(keys) and {"stop_loss_pct", "take_profit_pct", "l2_risk_max_positions_count", "max_hold_days"} <= set(got[book])
        assert all(r["kind"] in ("measured", "chosen", "structural") and len(r["source"]) > 20 for r in got[book].values())


def test_what_has_been_acted_on_since_the_bundle_was_built_is_not_told_as_waiting(tmp_path, monkeypatch):
    """The bundle of 2026-12-24 had one open CRITICAL. It was mended the day after, and on 12-30 the page still said that it had waited seven days."""
    monkeypatch.setattr(sr, "_AUDIT_DIR", tmp_path)
    (tmp_path / "state").mkdir()
    act = [{"key": f"act:{k}", "section": "act", "severity": "CRITICAL", "scope": s} for k, s in (("32|.git/|2026-12-23", None), ("65|x|2026-12-24", None), ("89|y|2026-12-24", "read it"))]
    (tmp_path / "state/bundle.json").write_text(json.dumps({"generated_at": "2026-12-24T21:38:00+00:00", "items": act, "counts": {"act": 3, "no_scope": 2}}))
    before = sr.get_weekend_bundle()                                                   # no ledger to ask: nothing is taken for done
    assert before["counts"] == {"act": 3, "no_scope": 2} and not any("done" in i for i in before["items"])
    (tmp_path / "state/critical_ledger.json").write_text(json.dumps({"items": {
        "32|.git/|2026-12-23": {"disposition": {"action": "fixed", "ref": "d0b9466"}}, "65|x|2026-12-24": {"disposition": None},
        "89|y|2026-12-24": {"disposition": {"action": "dated", "ref": "2027-01-04"}}}}))
    b = sr.get_weekend_bundle()
    assert [i.get("done") for i in b["items"]] == ["fixed d0b9466", None, "dated 2027-01-04"]
    assert b["counts"] == {"act": 1, "no_scope": 1}


def test_the_funnel_counts_every_row_since_the_beginning(monkeypatch):
    """The rows beside it are today's; on 2026-06-03 the funnel was narrowed with them by mistake (a second CHECK 49 read the source for it
    each night until 2026-12-25; here it is asked before it is pushed)."""
    asked = []
    for name in ("get_demo_gate_funnel_counts", "get_live_gate_funnel_counts"):
        monkeypatch.setattr(db, name, lambda *a, n=name, **k: asked.append((n, a, k)) or {})
    monkeypatch.setattr(db, "get_demo_gate_history", lambda *a, **k: [])
    monkeypatch.setattr(db, "get_live_gate_history", lambda *a, **k: [])
    sr.gate_history()
    lr.live_gate_history()
    assert asked == [("get_demo_gate_funnel_counts", (), {}), ("get_live_gate_funnel_counts", (), {})]


def test_a_broker_that_does_not_answer_does_not_read_as_a_gate_nothing_stops(monkeypatch):
    from backend.brokers import alpaca
    for name, answer in (("get_live_gate_funnel_counts", {}), ("get_live_gate_history", [])):
        monkeypatch.setattr(db, name, lambda *a, answer=answer, **k: answer)
    monkeypatch.setattr(lr, "LIVE_ENABLED", True)
    monkeypatch.setattr(alpaca, "get_account", lambda: (_ for _ in ()).throw(TimeoutError("late")))
    assert lr.live_gate_history()["blocked_reason"] == "not told: the broker or the book's file could not be read (TimeoutError)"
    monkeypatch.setattr(lr, "LIVE_ENABLED", False)
    assert lr.live_gate_history()["blocked_reason"] is None
