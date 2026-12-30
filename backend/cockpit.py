"""The dashboard's first four questions, answered per book (R221 a, 2026-12-22): does it work, what can be lost, does the
challenger win, and why was nothing bought. GET /api/ops/cockpit. Read only; no broker call and no price fetch: the page
already holds the positions' prices and puts them beside the levels given here.

Every part that cannot be read is given as {"error": cause}, never as an empty or zero answer.
"""
from __future__ import annotations

import json
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
REPO = Path(__file__).resolve().parent.parent
NIGHT = REPO / "audit" / "state" / "latest.json"
BOOK_NAMES = ("demo", "live")
JOB = {"demo": "run_gate", "live": "run_live_gate"}
GATE_TABLE = {"demo": "demo_gate_history", "live": "live_gate_history"}

# Why a ticker was not bought, in words, by the rule that stopped it (lock_codes.RULES holds the rules; a rule without
# words here fails tests/test_cockpit.py).
WORDS = {
    (0, "halt_m4_drawdown"): "the book is halted: it has fallen too far from its peak",
    (0, "loss_cap"): "the book is halted: today's loss reached its cap",
    (0, "halt_m4_expectancy"): "the book is halted: its trades earn less than its form does in nineteen of twenty",
    (0, "drawdown_guard"): "the book is halted: the account is too far under its highest, and somebody has to lift it",
    (1, "blocklist"): "on the blocklist",
    (1, "position_open"): "already held",
    (1, "cooloff"): "stopped by the sentiment or the review within hours",
    (1, "exit_cooloff"): "sold without a gain in the last day",
    (1, "exit_cooloff_win"): "sold with a gain in the last week",
    (1, "regime"): "its sector has no allocation",
    (1, "vix"): "VIX is too high",
    (1, "market_trend"): "the market is under its 50-day average",
    (1, "macro_event"): "a macro release is near",
    (1, "macro_pre_event"): "a macro release is near and lowered the score",
    (1, "notional_too_small"): "too little cash for one order",
    (1, "price_missing"): "no price",
    (1, "broker_holds"): "an order is already open at the broker",
    (1, "broker_read_failed"): "the broker did not answer",
    (2, "earnings"): "a report is due",
    (2, "earnings_near"): "a report is near and lowered the score",
    (2, "etf"): "its sector fund is falling",
    (2, "overflow"): "the book is full and the score too low for an extra place",
    (2, "max_positions"): "the book is full",
    (2, "sector_cap"): "its sector has reached its cap",
    (3, "threshold"): "the score is under the sector's bar",
    (4, "grok"): "the sentiment is weak",
    (4, "unavailable"): "the sentiment source did not answer",
    (5, "leading"): "neither price nor options confirm",
    (5, "unavailable"): "price or options data failed",
    (6, "claude"): "the review said no",
    (6, "unavailable"): "the review did not answer",
    (6, "broker_error"): "the broker refused the order",
    (6, "broker_unknown"): "the order's state at the broker is unknown",
}


def _part(fn, *a):
    try:
        return fn(*a)
    except Exception as e:  # noqa: BLE001 — shown on its card with the cause (module docstring)
        return {"error": f"{type(e).__name__}: {e}"}


# ── what can be lost ──────────────────────────────────────────────────────────

def levels(trade: dict, book: str, cfg: dict, logged_stop: float | None = None) -> dict:
    """One open trade's exits as its book runs them. Demo computes them from its config every cycle (wallet.check_exits);
    live rests them at the broker: the row's levels, or the ratchet's last logged stop."""
    trigger, trail = cfg["profit_lock_trigger_pct"], cfg["profit_lock_trail_pct"]
    if book == "demo":
        anchor = float(trade["price"])
        target, stop = anchor * (1 + cfg["take_profit_pct"]), anchor * (1 - cfg["stop_loss_pct"])
        peak = float(trade.get("peak_price") or anchor)
        locked = bool(trigger and trail) and peak / anchor - 1 >= trigger
        if locked:
            stop = max(stop, peak * (1 - trail))
    else:
        from backend.live_trades_tracker import _exit_anchor
        anchor, target = float(_exit_anchor(trade)), trade.get("tp_price")
        stop, locked = logged_stop or trade.get("sl_price"), logged_stop is not None
    return {"id": trade.get("id"), "ticker": trade["ticker"], "qty": trade.get("shares") or trade.get("qty"), "anchor": anchor, "stop": stop,
            "target": target, "lock_at": anchor * (1 + trigger) if trigger else None, "locked": locked}


def held_by_reports(rows: list[dict], sessions: int) -> dict[int, str]:
    """{trade: the session its company's report holds it to} (R241 a, wallet.held_to)."""
    if not sessions:
        return {}
    from datetime import datetime

    from backend.db import reports_answered
    from backend.market_calendar import NY
    from backend.wallet import held_to
    answered, today = reports_answered(sorted({t["ticker"] for t in rows})), datetime.now(NY).date()
    ends = {t["id"]: held_to(t, answered.get(t["ticker"], []), sessions, today) for t in rows}
    return {k: d.isoformat() for k, d in ends.items() if d}


def risk(book: str) -> dict:
    """The open trades' levels, the sessions each has left, and how much more may be lost before M4 halts the book."""
    from backend import db
    from backend.gate.l0_portfolio import rule1_now
    from backend.market_calendar import trading_days_since
    held: dict[int, str] = {}
    if book == "demo":
        from backend.demo_config import get_demo_exit_config
        cfg, rows, logged = get_demo_exit_config(), db.get_open_trades(), {}
        held = held_by_reports(rows, cfg["report_hold_days"])
    else:
        from backend.live_config import get_live_config
        cfg, rows, logged = get_live_config(), db.get_open_live_trades(), db.stop_ratchet_summary()[1]
    halt = rule1_now(book)
    dd, last = halt["drawdown"], halt["guard"]
    return {"positions": [{**levels(t, book, cfg, logged.get(t["id"])),
                           "sessions_left": cfg["max_hold_days"] - trading_days_since(t["timestamp"]),
                           "held_to": held.get(t["id"]), "exit_due": t.get("exit_due"), "exit_due_at": t.get("exit_due_at")} for t in rows],
            "halt": {"max": halt["max"], "drawdown": dd["drawdown"], "peak": dd["peak"], "equity": dd["equity"],
                     "room": min(d["equity"] - d["peak"] * (1 - d["max"]) for d in ({**dd, "max": halt["max"]}, last)), "halted": halt["failed"] or last["failed"],
                     "lifts_itself_on": halt["lifts_itself_on"]}}


# ── why nothing was bought ────────────────────────────────────────────────────

def reasons(rows: list[dict], bar: bool = True) -> list[dict]:
    """The day's tickers by the rule that stopped each at its newest look, the most common first. `bar` False: the book asks no score, so
    it has no extra place to be too low for, and full is full (gate_runner._needs)."""
    from backend.gate.lock_codes import parse_stop_code
    newest: dict[str, dict] = {}
    for r in rows:
        if r["ticker"] not in newest or r["timestamp"] > newest[r["ticker"]]["timestamp"]:
            newest[r["ticker"]] = r
    out: dict[str, dict] = {}
    for t, r in sorted(newest.items()):
        if r["gate_decision"] == "TRADE_EXECUTED":
            continue
        code = r.get("stop_code") or "UNKNOWN"
        try:
            rule = parse_stop_code(code)
            words = WORDS[(2, "max_positions") if rule == (2, "overflow") and not bar else rule]
        except KeyError:
            words = code.lower()
        g = out.setdefault(code, {"code": code, "words": words, "tickers": [], "detail": None})
        g["tickers"].append(t)
        g["detail"] = g["detail"] or r.get("l1_eligibility_reason") or r.get("decision_reason")
    return sorted(out.values(), key=lambda g: (-len(g["tickers"]), g["code"]))


def today(book: str, now: datetime) -> dict:
    """The newest session the gate looked at: candidates, entries, exits, the reasons, and when the book last bought."""
    from zoneinfo import ZoneInfo

    from backend.db import get_db, l3_refused
    from backend.market_calendar import trading_days_since
    ny = ZoneInfo("America/New_York")
    table, trades = GATE_TABLE[book], "trades" if book == "demo" else "live_trades"
    bar = json.loads((REPO / "data" / f"{book}_config.json").read_text(encoding="utf-8")).get("l3_score_threshold_on", True)
    conn = get_db()
    try:
        last = conn.execute(f"SELECT MAX(timestamp) FROM {table}").fetchone()[0]
        bought = conn.execute(f"SELECT MAX(timestamp) FROM {trades}").fetchone()[0]
        day = datetime.fromisoformat(last).astimezone(ny).date() if last else None
        start = datetime.combine(day, datetime.min.time(), tzinfo=ny).astimezone(UTC).isoformat() if day else None
        rows = [dict(r) for r in conn.execute(
            f"SELECT ticker, timestamp, gate_decision, stop_code, l1_eligibility_reason, decision_reason FROM {table} "
            "WHERE timestamp >= ? ORDER BY timestamp", (start,))] if day else []
        exits = [dict(r) for r in conn.execute(
            f"SELECT ticker, exit_reason, pnl, exited_at FROM {trades} WHERE exited_at >= ? ORDER BY exited_at", (start,))] if day else []
    finally:
        conn.close()
    return {"session": day.isoformat() if day else None, "is_today": day == now.astimezone(ny).date(),
            "looked_at": len({r["ticker"] for r in rows}), "under_bar": sum(l3_refused(table, start)["last"].values()) if day else 0, "bought": sorted({r["ticker"] for r in rows if r["gate_decision"] == "TRADE_EXECUTED"}),
            "sold": exits, "reasons": reasons(rows, bar), "last_bought": bought,
            "sessions_since_bought": trading_days_since(bought) if bought else None}


# ── does the challenger win ───────────────────────────────────────────────────

def figures(rows: list[dict]) -> dict:
    """Entries and closed trades of one book over one window: result, and the mean return on what each trade cost."""
    closed = [r for r in rows if r.get("pnl") is not None and r.get("notional")]
    x = [float(r["pnl"]) / float(r["notional"]) for r in closed]
    gain, loss = sum(float(r["pnl"]) for r in closed if r["pnl"] > 0), -sum(float(r["pnl"]) for r in closed if r["pnl"] <= 0)
    return {"entries": len(rows), "closed": len(closed), "pnl": sum(float(r["pnl"]) for r in closed),
            "mean_return": sum(x) / len(x) if x else None, "win_rate": sum(v > 0 for v in x) / len(x) if x else None,
            "profit_factor": gain / loss if loss > 0 else None}


# Demo's series from its new form (R225 a, R226 a, R220 b, S23, R230 a): the day of its first session, and the mark its purchases
# are read against after `after` sessions, demo's less live's, by where SPY stood at the start: what nine right builds of ten reach,
# with the new entries (demo_forms_2026_12). With SPY under its average no build that did not take reached it, over it one in four.
# Positions carry no mark. Vault 2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md, Read 6; no month is
# read in which VIX closed both books throughout.
# `tests`: what a trade of this form gave when the tests sold it on real five-minute prices (backend/backtest/expected_trade_2026_12.py, 5,912
# purchases 2017-2026; vault data/2026-12-29-apex-expected-trade.json): the share that ended over what was paid, and the mean of a trade before
# costs. Demo's own trades since the series began are read beside them, and never added to the older ones (Niclas 2026-12-29).
SERIES = {"since": "2026-12-28", "after": 21, "more_than_live": {"under": 15, "over": 8},
          "tests": {"win_rate": 0.6737, "a_trade": 0.00722, "trades": 5912}}


def series(now: datetime) -> dict | None:
    """What each book has bought and holds since demo's series began, beside the mark; None before its first session."""
    from backend.db import get_db
    from backend.market_calendar import count_sessions
    since, today_ = date.fromisoformat(SERIES["since"]), now.astimezone(NY).date()
    if today_ < since:
        return None
    conn = get_db()
    try:
        def count(sql: str) -> int:
            return conn.execute(sql, (SERIES["since"],)).fetchone()[0]
        books = {b: {"bought": count(f"SELECT COUNT(*) FROM {t} WHERE timestamp >= ?"),
                     "holds": conn.execute(f"SELECT COUNT(DISTINCT ticker) FROM {t} WHERE exited_at IS NULL").fetchone()[0]}
                 for b, t in (("demo", "trades"), ("live", "live_trades"))}
        # Live keeps the stop, so its first session's rows say on which side of the average SPY stood.
        first = conn.execute("SELECT MIN(substr(timestamp, 1, 10)) FROM live_gate_history WHERE timestamp >= ?", (SERIES["since"],)).fetchone()[0]
        under = first and conn.execute("SELECT COUNT(*) FROM live_gate_history WHERE substr(timestamp, 1, 10) = ? AND stop_code = "
                                       "'FILTERED_L1_ELIGIBILITY_MARKET_TREND'", (first,)).fetchone()[0] > 0
    finally:
        conn.close()
    side = None if first is None else "under" if under else "over"
    return {**SERIES, "sessions": count_sessions(since - timedelta(days=1), today_), "books": books, "spy_at_start": side,
            "mark": SERIES["more_than_live"].get(side)}


ASKS_DAYS = 7


def asks(now: datetime) -> dict | None:
    """How a book without a score bar (S29) asked down its order over the last week: names asked and bought, how many of the bought
    stood under their sector's bar, and what ended the newest walk. None where no cycle has walked."""
    from backend.db import get_db, get_ticker_thresholds
    from backend.demo_config import get_demo_exit_config
    from backend.gate.l3_score import bar
    since = (now - timedelta(days=ASKS_DAYS)).isoformat()
    conn = get_db()
    try:
        walks = [json.loads(r[0]) for r in conn.execute("SELECT l3_score_walk FROM gate_cycles WHERE job = ? AND started_at >= ? AND l3_score_walk IS NOT NULL "
                                                        "ORDER BY started_at", (JOB["demo"], since))]
        bought = conn.execute("SELECT sector, signal_score FROM demo_gate_history WHERE timestamp >= ? AND gate_decision = 'TRADE_EXECUTED' "
                              "AND l3_score_place IS NOT NULL", (since,)).fetchall()
    finally:
        conn.close()
    if not walks:
        return None
    bars, own = get_ticker_thresholds(), get_demo_exit_config()["l3_score_threshold_min"]
    return {"days": ASKS_DAYS, "asked": sum(w["asked"] for w in walks), "bought": sum(w["bought"] for w in walks),
            "under_bar": sum(r["signal_score"] < bar(r["sector"], bars, own) for r in bought), "ended": walks[-1]["ended"], "cause": walks[-1].get("cause")}


def added() -> dict | None:
    """Demo's trades that were added to another at or under its price (S23): how many are open and closed, and what a closed one earned.
    None while there is none; twenty closed is what the add is read on."""
    from backend.db import get_db
    conn = get_db()
    try:
        rows = conn.execute("SELECT outcome, pnl, amount FROM trades WHERE added_to IS NOT NULL").fetchall()
    finally:
        conn.close()
    closed = [r["pnl"] / r["amount"] for r in rows if r["outcome"] != "OPEN" and r["pnl"] is not None and r["amount"]]
    return {"open": sum(r["outcome"] == "OPEN" for r in rows), "closed": len(closed), "a_trade": sum(closed) / len(closed) if closed else None} if rows else None


def watched(since: str) -> tuple[dict | None, dict[str, str]]:
    """(demo's closed trades sold once more by the test's exits, as the night read them; {key: what its change has done so far}), from
    backend/demo_watch.py. A count that fails leaves its key without one: the night's CHECK 119 says why."""
    from backend import demo_watch
    from backend.db import get_db
    conn = get_db()
    try:
        return demo_watch.page(conn, since), {c["key"]: c["words"] for c in demo_watch.changes(conn, since)}
    finally:
        conn.close()


def challenger(at: datetime | None = None) -> dict:
    """Demo against live over the same days: since live's sample began, and since demo's newest change; and every key the
    two differ on, with why and since when, and the changes that wait for their day with their odds and risk
    (data/config_book_differences.json, held to the files by its test; scripts/demo_apply.py puts the waiting ones in)."""
    from backend import db
    start = db.live_sample_since()
    changes = [c for c in db.get_config_changes(limit=200) if c["file"] == "demo_config.json"]
    since = max((c["ts"] for c in changes), default=None)

    def both(t: str) -> dict:
        return {"since": t, "demo": figures(db.demo_m4_rows(t)[0]), "live": figures(db.live_sample_rows(t))}
    newest = [c for c in changes if c["ts"] == since]
    listed = json.loads((REPO / "data" / "config_book_differences.json").read_text(encoding="utf-8"))
    keys, now = listed["differences"], json.loads((REPO / "data" / "demo_config.json").read_text(encoding="utf-8"))
    replays, counted = watched(SERIES["since"])
    return {"since_start": both(start), "since_change": both(since) if since else None, "asks": asks(at or datetime.now(UTC)), "added": added(), "replays": replays,
            "changed": [{"key": c["key"], "old": json.loads(c["old"]) if c["old"] else None,
                         "new": json.loads(c["new"]) if c["new"] else None} for c in newest],
            "keys": [{"key": k, "live": v["live"], "demo": v["demo"], "since": v["since"], "why": v["why"], "counted": counted.get(k)} for k, v in keys.items()],
            "next": coming(listed.get("next", []), now)}


def coming(rows: list[dict], now: dict) -> list[dict]:
    """The changes that wait for their day, in the order they come, each from what the file will hold by then: the new companies come in four steps
    under one key, 0 to 78 and then 78 to 156. A find that fell promises no day, and nothing after it counts on it."""
    held, out = dict(now), []
    for r in sorted(rows, key=lambda r: r["in"]):
        waits = (re.search(r"waits for Niclas \((R\d+)\)", r["answer"]) or [None, None])[1]
        out.append({"key": r["key"], "day": r["in"], "from": held.get(r["key"]), "to": r["demo"], "why": r["why"], "odds": r["odds"], "risk": r["risk"], "waits": waits})
        if not waits:
            held[r["key"]] = r["demo"]
    return out


# ── does it work ──────────────────────────────────────────────────────────────

def status(now: datetime) -> dict:
    """The last gate cycle of each book, the age of the newest sector scores, open CRITICALs and halts."""
    from audit import critical_ledger as cl
    from backend.config import GATE_INTERVAL
    from backend.db import get_db
    from backend.gate.l0_portfolio import REASONS
    from backend.scheduler import NY, _nyse_session_bounds
    bounds = _nyse_session_bounds(now.astimezone(NY).date().isoformat())
    in_session = bool(bounds) and bounds[0] <= now <= bounds[1]
    # the first cycle is due one interval after the open; before that nothing is late
    due = in_session and (now - bounds[0]).total_seconds() / 60 > 2 * GATE_INTERVAL

    def age(ts: str | None) -> float | None:
        return round((now - datetime.fromisoformat(ts)).total_seconds() / 60, 1) if ts else None
    conn = get_db()
    try:
        gate = {}
        for book, job in JOB.items():
            r = conn.execute("SELECT started_at, reason, outcome FROM gate_cycles WHERE job = ? ORDER BY started_at DESC LIMIT 1", (job,)).fetchone()
            a = age(r["started_at"]) if r else None
            gate[book] = {"last": r["started_at"] if r else None, "age_min": a, "reason": r["reason"] if r else None,
                          "outcome": r["outcome"] if r else None, "late": due and (a is None or a > 2 * GATE_INTERVAL),
                          "halted": bool(r and r["reason"] in REASONS)}
        newest = conn.execute("SELECT MAX(timestamp) FROM sector_snapshots").fetchone()[0]
    finally:
        conn.close()
    led = cl.load()
    opened = [k for k, it in led.get("items", {}).items() if not it.get("disposition")]
    night = json.loads(NIGHT.read_text(encoding="utf-8"))
    levels_ = [f[2] for f in night.get("findings", [])]
    return {"in_session": in_session, "interval_min": GATE_INTERVAL, "gate": gate,
            "scores": {"last": newest, "age_min": age(newest), "late": due and (newest is None or age(newest) > 2 * GATE_INTERVAL)},
            "criticals": {"open": len(opened), "names": opened[:5]},
            "night": {"at": night.get("generated_at"), "critical": levels_.count("CRITICAL"), "warning": levels_.count("WARNING")}}


def summary(now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    return {"as_of": now.isoformat(), "status": _part(status, now), "challenger": _part(challenger),
            "series": _part(series, now),
            "books": {b: {"risk": _part(risk, b), "today": _part(today, b, now)} for b in BOOK_NAMES}}
