"""R241 a (Niclas 2026-12-24: "ja lägg till detta"): when a company demo holds has reported (backend/data/company_reports.py), and demo's exits while a
report holds the trade (backend/wallet.py; vault 2026-12-24-apex-r241-demo-holds-a-trade-past-its-report-scope.md)."""
import json
from contextlib import ExitStack
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

from backend import wallet
from backend.data import company_reports as cr
from tests.book_cfg import demo_cfg

NOW = datetime(2026, 11, 20, 13, 0, tzinfo=UTC)                   # a Friday morning in New York


# ── knowing ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_every_name_a_book_may_buy_has_a_number_or_is_asked_of_yahoo():
    from scripts.company_numbers import names
    d = json.loads(cr.NUMBERS.read_text(encoding="utf-8"))
    lacking = set(names()) - set(d["numbers"]) - set(d["asked of Yahoo"])
    assert not lacking, f"{sorted(lacking)}: run scripts/company_numbers.py (a name without a number has its report known by nobody)"
    assert set(d["asked of Yahoo"]) == {"ASML", "SPOT"} and cr.numbers()["AAPL"] == 320193


def test_a_number_is_kept_only_when_the_companys_own_symbols_show_it():
    from scripts.company_numbers import shown
    page = {"form": ["8-K"], "items": ["2.02,9.01"], "acceptanceDateTime": ["2026-11-01T11:00:00.000Z"]}
    said = {1: {"name": "One", "tickers": ["ONE", "BF-B"], "filings": {"recent": page}}, 2: {"name": "Two", "tickers": ["TWO"], "filings": {"recent": {"form": ["6-K"], "items": [""], "acceptanceDateTime": ["x"]}}}}
    out, foreign, without = shown(["ONE", "BF-B", "TWO", "SIX", "NIL"], {"ONE": 1, "BF.B": 1, "TWO": 2, "SIX": 2}, said.get, 0)
    assert out == {"ONE": 1, "BF-B": 1} and foreign == ["TWO"] and set(without) == {"SIX", "NIL"} and "Two" in without["SIX"]
    assert shown(["SYY"], {"SYY": 3}, {3: {"name": "Sysco", "tickers": [], "filings": {"recent": page}}}.get, 0)[0] == {"SYY": 3}          # an empty list says nothing against it


def test_a_report_is_answered_the_same_day_before_the_close_and_the_next_session_after_it(monkeypatch):
    monkeypatch.setattr(cr, "numbers", lambda: {"A": 7})
    sec = {7: ["2026-11-18T12:00:00.000Z", "2026-11-19T21:05:00.000Z", "2026-08-01T12:00:00.000Z", "2026-12-20T12:00:00.000Z"]}
    got = cr.told("A", NOW, sec=sec.get, yahoo=None)
    assert [(d, s) for _, d, s in got] == [("2026-11-18", "sec"), ("2026-11-20", "sec")]                   # the August one is old, the December one lies ahead
    assert cr.told("ASML", NOW, sec=None, yahoo=lambda t: ["2026-11-18T06:00:00+00:00"])[0][1:] == ("2026-11-18", "yahoo")
    assert cr.reaction("2026-11-25T22:00:00Z", cr._sessions(date(2026, 11, 25))) == "2026-11-27"          # Thanksgiving lies between


def test_the_sec_is_asked_by_number_and_yahoo_by_symbol(monkeypatch):
    import requests
    import yfinance as yf
    asked = []

    class Answer:
        def raise_for_status(self):
            asked.append("looked at its status")

        def json(self):
            return {"filings": {"recent": {"form": ["8-K", "8-K", "10-Q"], "items": ["2.02", "5.02", ""], "acceptanceDateTime": ["a", "b", "c"]}}}
    monkeypatch.setattr(requests, "get", lambda url, headers, timeout: asked.append((url, headers)) or Answer())
    assert cr._of_the_sec(320193) == ["a"] and asked == [("https://data.sec.gov/submissions/CIK0000320193.json", cr.WHO), "looked at its status"]
    assert "@" not in cr.WHO["User-Agent"]                                                                # no address is given to a service that asks for none
    days = pd.DataFrame({"x": [1]}, index=pd.DatetimeIndex(["2026-11-18 07:00"], tz="America/New_York"))
    monkeypatch.setattr(yf, "Ticker", lambda t: type("T", (), {"get_earnings_dates": lambda self, limit: days if t == "ASML" else None})())
    assert cr._of_yahoo("ASML") == ["2026-11-18T12:00:00+00:00"]
    with pytest.raises(ValueError, match="Yahoo gave no days"):
        cr._of_yahoo("NIL")


def test_the_numbers_are_written_only_when_every_name_has_one(tmp_path, monkeypatch, capsys):
    import requests

    from scripts import company_numbers as cn
    page = {"form": ["8-K"], "items": ["2.02"], "acceptanceDateTime": ["x"]}
    said = {1: {"tickers": ["ONE"], "filings": {"recent": page}}, 2: {"name": "Two", "tickers": ["TWO"], "filings": {"recent": page}}}
    monkeypatch.setattr(requests, "get", lambda url, headers, timeout: type("R", (), {"raise_for_status": lambda self: None, "json": lambda self: said[int(url[-15:-5])]})())
    monkeypatch.setattr(cn, "names", lambda: ["ONE", "TWO"])
    monkeypatch.setattr(cn, "PAUSE", 0)
    monkeypatch.setattr(cn, "ROOT", tmp_path)
    monkeypatch.setattr(cn, "OUT", tmp_path / "numbers.json")
    (tmp_path / "current.csv").write_text("Symbol,CIK\nONE,1\n")
    assert cn.main([str(tmp_path / "current.csv"), "--write"]) == 1 and not cn.OUT.exists() and "no number given" in capsys.readouterr().out
    assert cn.main([str(tmp_path / "current.csv"), "TWO=2"]) == 0 and not cn.OUT.exists()
    assert cn.main([str(tmp_path / "current.csv"), "TWO=2", "--write"]) == 0 and json.loads(cn.OUT.read_text())["numbers"] == {"ONE": 1, "TWO": 2}


@pytest.fixture
def fresh_db(tmp_path, monkeypatch):
    from backend import db
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "apex.db")
    db.init_db()
    return db


def test_what_is_told_is_stored_once_and_a_name_that_could_not_be_asked_says_so(fresh_db):
    def of(t, now):
        if t == "BAD":
            raise TimeoutError("no answer")
        return [("2026-11-18T12:00:00+00:00", "2026-11-18", "sec")]
    first, again = cr.ask(["A", "BAD", "A"], NOW, of), cr.ask(["A"], NOW, of)
    assert first["new"] == [("A", "2026-11-18")] and list(first["failed"]) == ["BAD"] and again["new"] == []
    assert fresh_db.reports_answered(["A", "BAD"]) == {"A": ["2026-11-18"]} and fresh_db.reports_answered([]) == {}
    conn = fresh_db.get_db()
    try:
        asks = {r["ticker"]: r["error"] for r in conn.execute("SELECT ticker, error FROM company_report_asks")}
    finally:
        conn.close()
    assert asks["A"] is None and "TimeoutError" in asks["BAD"]


def test_the_scheduler_asks_for_the_names_demo_holds_at_the_start_and_before_the_open(monkeypatch):
    from backend import scheduler
    asked = []
    monkeypatch.setattr(cr, "ask", asked.append)
    monkeypatch.setattr("backend.db.get_open_tickers", lambda: {"B", "A"})
    monkeypatch.setattr(scheduler, "is_session_today", lambda what: True)
    scheduler.ask_company_reports()
    monkeypatch.setattr(scheduler, "is_session_today", lambda what: False)
    scheduler.ask_company_reports()
    monkeypatch.setattr(scheduler, "is_session_today", lambda what: True)
    monkeypatch.setattr("backend.db.get_open_tickers", set)
    scheduler.ask_company_reports()
    assert asked == [["A", "B"]] and "_check_missed_company_reports" in scheduler.STARTUP_CATCHUPS
    monkeypatch.setattr(scheduler, "ask_company_reports", lambda: asked.append("at the start"))
    scheduler._check_missed_company_reports()
    assert asked[-1] == "at the start"
    src = Path(scheduler.__file__).read_text(encoding="utf-8")
    job = src[src.index("        ask_company_reports,\n"):]
    assert "hour=9," in job[:200] and "minute=25," in job[:200]


# ── how long a trade is held ─────────────────────────────────────────────────────────────────────────────────────

def _trade(bought="2026-11-16T15:00:00+00:00", **kw):
    return {"id": 1, "ticker": "A", "timestamp": bought, "price": 100.0, "amount": 1000.0, "peak_price": 100.0, "exits_checked_at": None, "exit_due": None, **kw}


def test_a_trade_is_held_to_the_twentieth_session_after_the_answer_and_only_if_it_stood_in_the_report():
    told = ["2026-11-18"]
    assert wallet.held_to(_trade(), told, 20, date(2026, 11, 18)) == date(2026, 12, 17)                    # Thanksgiving is no session
    assert wallet.held_to(_trade(), told, 20, date(2026, 12, 17)) == date(2026, 12, 17) and wallet.held_to(_trade(), told, 20, date(2026, 12, 18)) is None
    assert wallet.held_to(_trade(), told, 20, date(2026, 11, 17)) is None                                # not answered yet
    assert wallet.held_to(_trade("2026-11-18T15:00:00+00:00"), told, 20, date(2026, 11, 19)) is None     # bought the day it was answered
    assert wallet.held_to(_trade(), ["2026-11-18", "2026-11-20"], 20, date(2026, 11, 23)) == date(2026, 12, 17)          # the amendment two days on is the same report
    assert wallet.held_to(_trade(), [], 20, date(2026, 11, 23)) is None


def _check(trades, prices, answered, hold=20, at="2026-11-19T15:00:00+00:00", caught=None):
    """One pass of demo's exits at `at`: what was closed, and what was written as due."""
    closed, due = [], []
    with ExitStack() as s:
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.fromisoformat(at).astimezone(tz or UTC)
        s.enter_context(patch("backend.wallet.datetime", Clock))
        s.enter_context(patch("backend.wallet.get_open_trades", return_value=trades))
        s.enter_context(patch("backend.wallet.get_demo_exit_config", return_value=demo_cfg({"take_profit_pct": 0.06, "stop_loss_pct": 0.08, "profit_lock_trigger_pct": 0.04, "profit_lock_trail_pct": 0.01, "max_hold_days": 25, "report_hold_days": hold})))
        s.enter_context(patch("backend.wallet._batch_prices", return_value=prices))
        s.enter_context(patch("backend.wallet.reports_answered", return_value=answered))
        s.enter_context(patch("backend.wallet.update_trade_peak_price"))
        s.enter_context(patch("backend.wallet.set_trade_exits_checked"))
        s.enter_context(patch("backend.wallet._trading_days_since", return_value=3))
        walked = s.enter_context(patch("backend.wallet._catch_up", return_value=caught))
        s.enter_context(patch("backend.wallet.set_trade_exit_due", side_effect=lambda i, r, t, price: due.append((i, r))))
        s.enter_context(patch("backend.wallet.close_trade", side_effect=lambda **k: closed.append((k["exit_reason"], k["outcome"], k["price_exit"]))))
        wallet.check_exits()
    return closed, due, walked


TOLD = {"A": ["2026-11-18"]}


def test_the_target_and_the_lock_are_written_and_sell_nothing_while_the_report_holds_it_and_the_stop_loss_sells():
    assert _check([_trade()], {"A": 107.0}, TOLD)[:2] == ([], [(1, "TP")])
    assert _check([_trade(peak_price=105.0)], {"A": 103.0}, TOLD)[:2] == ([], [(1, "TSL")])
    assert _check([_trade(exit_due="TP")], {"A": 109.0}, TOLD)[:2] == ([], [])                             # already due: the first stands
    assert _check([_trade(exit_due="TP")], {"A": 91.0}, TOLD)[:2] == ([("SL", "LOSS", 91.0)], [])
    assert _check([_trade()], {"A": 103.0}, TOLD)[:2] == ([], [])                                         # nothing has come


def test_with_the_key_at_nought_or_without_a_report_the_exits_are_as_they_were():
    for told, hold in ((TOLD, 0), ({}, 20)):
        assert _check([_trade()], {"A": 107.0}, told, hold)[:2] == ([("TP", "WIN", 107.0)], [])
        assert _check([_trade(peak_price=105.0)], {"A": 103.0}, told, hold)[:2] == ([("TSL", "WIN", 103.0)], [])
        assert _check([_trade()], {"A": 91.0}, told, hold)[:2] == ([("SL", "LOSS", 91.0)], [])
        assert _check([_trade()], {"A": 101.0}, told, hold)[:2] == ([], [])


def test_what_is_due_sells_it_in_the_last_minutes_of_its_last_session_and_not_before():
    t = [_trade(exit_due="TP")]
    assert _check(t, {"A": 112.0}, TOLD, at="2026-12-17T20:40:00+00:00")[0] == []
    assert _check(t, {"A": 112.0}, TOLD, at="2026-12-17T20:51:00+00:00")[0] == [("TP", "WIN", 112.0)]
    assert _check([_trade(exit_due="TIME")], {"A": 97.0}, TOLD, at="2026-12-17T20:51:00+00:00")[0] == [("TIME", "EXPIRED", 97.0)]
    assert _check([_trade(exit_due="TSL")], {"A": 97.0}, TOLD, at="2026-12-17T20:51:00+00:00")[0] == [("TSL", "LOSS", 97.0)]
    assert _check([_trade()], {"A": 102.0}, TOLD, at="2026-12-17T20:51:00+00:00")[0] == []                 # nothing due: it goes on under its own exits


def test_an_early_close_has_its_last_minutes_early():
    told = {"A": ["2026-10-29"]}                                                                          # the twentieth session after is Friday 2026-11-27, closing at one
    t = [_trade("2026-10-26T15:00:00+00:00", exit_due="TP")]
    assert wallet.held_to(t[0], told["A"], 20, date(2026, 11, 27)) == date(2026, 11, 27)
    assert _check(t, {"A": 112.0}, told, at="2026-11-27T17:40:00+00:00")[0] == [] and _check(t, {"A": 112.0}, told, at="2026-11-27T17:52:00+00:00")[0] == [("TP", "WIN", 112.0)]


def test_a_last_session_nobody_checked_and_a_key_set_back_sell_what_is_due_at_the_next_check():
    late = [_trade(exit_due="TP")]
    assert _check(late, {"A": 104.0}, TOLD, at="2026-12-18T15:00:00+00:00")[0] == [("TP", "WIN", 104.0)]
    assert _check(late, {"A": 104.0}, TOLD, hold=0)[0] == [("TP", "WIN", 104.0)]
    assert _check(late, {"A": 90.0}, TOLD, hold=0)[0] == [("SL", "LOSS", 90.0)]


def test_bars_that_were_missed_are_walked_with_the_stop_loss_alone():
    *_, walked = _check([_trade()], {"A": 101.0}, TOLD)
    assert walked.call_args.args[2:] == (wallet.FAR, 0.08, None, 0.01)
    *_, walked = _check([_trade()], {"A": 101.0}, {})
    assert walked.call_args.args[2:] == (0.06, 0.08, 0.04, 0.01)
    bars = [{"ts": "x", "open": 100.0, "high": 130.0, "low": 99.0, "close": 120.0}, {"ts": "y", "open": 120.0, "high": 121.0, "low": 91.0, "close": 95.0}]
    assert wallet._walk_bars(100.0, 100.0, bars, wallet.FAR, 0.08, None, 0.01)["exit"]["reason"] == "SL"


def test_what_is_due_is_written_once(fresh_db):
    i = fresh_db.insert_trade({"timestamp": "2026-11-16T15:00:00+00:00", "ticker": "A", "sector": "S", "action": "BUY", "price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.5, "sentiment_score": None,
                               "claude_confidence": None, "claude_reasoning": None, "outcome": "OPEN", "pnl": None, "added_to": None})
    fresh_db.set_trade_exit_due(i, "TSL", "t1", 104.0)
    fresh_db.set_trade_exit_due(i, "TP", "t2", 106.0)
    t = fresh_db.get_open_trades()[0]
    assert (t["exit_due"], t["exit_due_at"], t["exit_due_price"]) == ("TSL", "t1", 104.0)


# ── the key ──────────────────────────────────────────────────────────────────────────────────────────────────────

def test_live_refuses_the_key_and_demo_takes_a_whole_number_of_sessions():
    from backend.config_types import ConfigTypeError, refuse_wrong_types
    from backend.live_config import _PROMOTE_EXCLUDE, set_live_config
    from tests.book_cfg import live_cfg
    with patch("backend.live_config.get_live_config", return_value=live_cfg({"report_hold_days": 0})), pytest.raises(ConfigTypeError, match="report_hold_days: live sells by its own exits"):
        set_live_config({"report_hold_days": 20})
    refuse_wrong_types({"report_hold_days": 0}, {"report_hold_days": 20}, ["report_hold_days"])
    for wrong in (2.5, -1, 61):
        with pytest.raises(ConfigTypeError, match="a whole number of sessions"):
            refuse_wrong_types({"report_hold_days": 0}, {"report_hold_days": wrong}, ["report_hold_days"])
    assert "report_hold_days" in _PROMOTE_EXCLUDE


def test_the_page_says_to_which_day_and_what_has_come(monkeypatch):
    from backend import cockpit
    monkeypatch.setattr("backend.db.reports_answered", lambda t: TOLD)
    monkeypatch.setattr(cockpit, "datetime", None, raising=False)
    rows = [_trade(), _trade(id=2, timestamp="2026-11-18T15:00:00+00:00")]
    with patch("backend.wallet.held_to", side_effect=lambda t, a, n, today: date(2026, 12, 17) if t["id"] == 1 else None):
        assert cockpit.held_by_reports(rows, 20) == {1: "2026-12-17"} and cockpit.held_by_reports(rows, 0) == {}
    jsx = (Path(__file__).resolve().parent.parent / "frontend/src/components/ApexTerminal.jsx").read_text(encoding="utf-8")
    assert "p.level.held_to" in jsx and "p.level.exit_due" in jsx


def test_the_tests_engine_reads_the_same_rule_for_the_day_of_the_answer():
    from backend.backtest import around_reports_2026_12 as ar
    assert ar.reaction is cr.reaction and ar.results is cr.results and ar.apart is cr.apart
    assert isinstance(pd.Timestamp("2026-11-18"), pd.Timestamp)
