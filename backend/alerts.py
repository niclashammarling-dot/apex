"""
Alert dispatcher — sends notifications when live trades execute or risk limits are hit.

Supported channels (configure in .env):
  Slack:  SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...
  Email:  ALERT_EMAIL_TO=you@example.com
          ALERT_EMAIL_FROM=apex@example.com
          ALERT_SMTP_HOST=smtp.gmail.com
          ALERT_SMTP_PORT=587
          ALERT_SMTP_USER=you@gmail.com
          ALERT_SMTP_PASS=app_password

If neither is configured, alerts are logged only (no-op).
"""
import html
import json
import smtplib
import sys
from datetime import UTC, datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import httpx
from loguru import logger

from backend.config import ALPACA_BASE_URL


def _is_paper() -> bool:
    return "paper-api" in ALPACA_BASE_URL


def _mode_label() -> str:
    return "PAPER" if _is_paper() else "LIVE"


# ── Config (lazy — read at send time so .env changes take effect) ─────────────

def _cfg():
    import os
    return {
        "slack_url":   os.getenv("SLACK_WEBHOOK_URL", ""),
        "email_to":    os.getenv("ALERT_EMAIL_TO", ""),
        "email_from":  os.getenv("ALERT_EMAIL_FROM", ""),
        "smtp_host":   os.getenv("ALERT_SMTP_HOST", "smtp.gmail.com"),
        "smtp_port":   int(os.getenv("ALERT_SMTP_PORT", "587")),
        "smtp_user":   os.getenv("ALERT_SMTP_USER", ""),
        "smtp_pass":   os.getenv("ALERT_SMTP_PASS", ""),
    }


# ── Public alert functions ────────────────────────────────────────────────────

def alert_trade_executed(ticker: str, sector: str, notional: float,
                         price: float, tp: float, sl: float,
                         order_id: str) -> None:
    mode   = _mode_label()
    title  = f"[APEX {mode}] Trade Executed — {ticker}"
    body   = (
        f"*{ticker}* ({sector})\n"
        f"Entry:  ${price:.2f}\n"
        f"Size:   ${notional:.2f}\n"
        f"TP:     ${tp:.2f}  (+{(tp/price-1)*100:.1f}%)\n"
        f"SL:     ${sl:.2f}  (-{(1-sl/price)*100:.1f}%)\n"
        f"Order:  {order_id}"
    )
    _dispatch(title, body)


def alert_sentiment_model(asked: str, known: str, answered: str) -> None:
    """L4's answers come from another model than the one its limits were read on (2026-12-25). Once per name (DB latch)."""
    _dispatch(f"[APEX] Another model answers for Grok — {answered}",
              f"L4 SENTIMENT asks for {asked}, which {known} has answered. A reply was signed {answered}.\n"
              "xAI serves a retired name with another model and says so only in the reply. The gate goes on; its limit "
              f"(l4_sentiment_grok_min) was read on {known}'s answers.\n"
              "What to do: read a week of its scores beside the week before, then write the new name in "
              "backend/gate/l4_sentiment.py GROK_SERVED.")


JUDGE_CAUSES = {
    "credit_exhausted": "the account has no money left: fill it, and it is asked again at 09:20 ET",
    "no_api_key":       "its key is missing from .env",
    "auth":             "its key is refused: a new one is needed in .env",
}


def alert_judge_silent(judge: str, lock: str, cause: str) -> None:
    """An outside judge does not answer before the session (2026-12-27, backend/judges.py). Once a day and judge (DB latch)."""
    _dispatch(f"[APEX] CRITICAL — {judge} does not answer: {cause}",
              f"{judge} was asked one question before the exchange opens at 09:30 ET and gave no answer: {JUDGE_CAUSES.get(cause, cause)}.\n"
              f"Until it answers, {lock} refuses every purchase that reaches it, in both books. Sales are not touched.")


def alert_judge_answers_again(judge: str, lock: str) -> None:
    """A judge that was silent earlier the same morning answers (backend/judges.py)."""
    _dispatch(f"[APEX] {judge} answers again", f"{judge} answered the question before the open. {lock} judges as usual.")


def alert_daily_loss_cap(loss: float, cap: float) -> None:
    mode  = _mode_label()
    title = f"[APEX {mode}] Daily Loss Cap Hit"
    body  = (
        f"Daily realized loss ${loss:.2f} has reached the cap of ${cap:.2f}.\n"
        "Live gate trading suspended for today."
    )
    _dispatch(title, body)


def alert_live_config_unavailable(cause: str) -> None:
    """R090 a (2026-11-21): a missing or unreadable data/live_config.json halts live entries; nothing is written."""
    title = "[APEX] CRITICAL — live config unavailable, live entries halted"
    body  = (
        f"{cause}.\n"
        "Live entries are halted until data/live_config.json is restored (from data/backups or by hand). "
        "Open positions keep their broker legs and stored per-trade levels; the time stop is off while the file is "
        "missing. The file was not written over.\n"
        "Each gate cycle records the cause on its gate_cycles row."
    )
    _dispatch(title, body)


def alert_demo_config_unavailable(cause: str, exits_halted: bool) -> None:
    """R162 a (2026-11-30): a missing, unreadable or incomplete data/demo_config.json halts demo entries; nothing is
    written. Demo has no broker legs, so its exits run on the last good config while one exists, and halt without."""
    if exits_halted:
        title = "[APEX] CRITICAL — demo config unavailable, demo entries and exits halted"
        exits = ("There is no valid last good copy (data/demo_config.last_good.json) either, so demo exits are halted: "
                 "open demo positions are not managed until the file is restored.")
    else:
        title = "[APEX] CRITICAL — demo config unavailable, demo entries halted"
        exits = ("Demo exits run on the last good config (data/demo_config.last_good.json, written from the last valid "
                 "read) while it exists.")
    body = (
        f"{cause}.\n"
        "Demo entries are halted until data/demo_config.json is restored (it is tracked: git, data/backups or by "
        f"hand). {exits} The file was not written over.\n"
        "Each demo gate cycle records the cause on its gate_cycles row."
    )
    _dispatch(title, body)


def alert_regime_exits(closed: list[dict], mode: str = "DEMO") -> None:
    """Fire once per regime-exit batch with a summary of all positions closed."""
    if not closed:
        return
    total_pnl = sum(c["pnl"] for c in closed)
    title = f"[APEX {mode}] Regime Exit — {len(closed)} position(s) closed"
    lines = [
        title,
        "Trigger: sector dropped below leaderboard cutoff\n",
    ]
    for c in closed:
        pnl_sign  = "+" if c["pnl"] > 0 else ""
        avg_score = c.get("sector_avg_score")
        score_str = f"  sector avg_score={avg_score:.3f}" if avg_score is not None else ""
        held      = c.get("held_days")
        held_str  = f"{held}d" if held is not None else "?"
        notional  = c.get("notional")
        notional_str = f"${notional:,.0f}" if notional is not None else "?"
        entry     = c.get("entry_price")
        exit_p    = c.get("exit_price")
        price_str = (
            f"  entry ${entry:.2f} → exit ${exit_p:.2f}"
            if entry is not None and exit_p is not None else ""
        )
        lines.append(
            f"  {c['ticker']:<6} {c['sector']:<16} "
            f"held {held_str:<5} notional {notional_str}"
        )
        lines.append(
            f"         {price_str}"
        )
        lines.append(
            f"         P&L: {pnl_sign}${c['pnl']:.2f} ({pnl_sign}{c['pnl_pct']*100:.1f}%)  "
            f"{c['outcome']}{score_str}"
        )
        lines.append("")
    total_sign = "+" if total_pnl > 0 else ""
    lines.append(f"Net P&L: {total_sign}${total_pnl:.2f}")
    body = "\n".join(lines)
    _dispatch(title, body)


def alert_ticker_data_gap(symbol: str, sector: str, consecutive: int, rows: int) -> None:
    title = f"[APEX] Ticker Data Gap — {symbol}"
    body  = (
        f"*{symbol}* ({sector}) has returned insufficient history "
        f"for {consecutive} consecutive poll cycles.\n"
        f"Last fetch: {rows} rows (need 55).\n"
        "Possible causes: delisting, acquisition, yfinance outage, or ticker rename.\n"
        "Action: remove from tickers.json and checks_sector.py if delisted."
    )
    _dispatch(title, body)


def alert_position_unreconciled(ticker: str, entry_price: float, qty: float,
                                 detail: str) -> None:
    """
    A DB-open live position is gone from the broker with no fill, order, or
    account activity to explain it — the position value did not move through
    a sale. No exit price is fabricated; this requires manual resolution
    (broker support, dashboard inspection) before the trade record is closed.
    """
    mode  = _mode_label()
    title = f"[APEX {mode}] UNRECONCILED — {ticker} vanished with no trail"
    body  = (
        f"{ticker}: entry ${entry_price:.2f} x {qty:g} shares is no longer held "
        f"at the broker, but no fill, order, or account activity record explains "
        f"the close.\n\n"
        f"{detail}\n\n"
        "No exit price has been booked — the trade is frozen as UNRECONCILED, "
        "not closed. Do not resume live trading on this ticker until a human "
        "confirms what happened via broker support/dashboard and manually "
        "resolves the trade record."
    )
    _dispatch(title, body)


def alert_position_without_stop(ticker: str, told: str, refused: str) -> None:
    """
    A close was refused after the position's own orders had been cancelled, so nothing at the broker sells it until the next exit cycle
    (VTR 2026-12-11 and TMO 2026-12-15, five minutes each). No check saw either: the stops are read once in the session's first cycle, before
    the close, and once at night. Once per ticker and session (DB latch without_stop:<ticker>:<day>), which CHECK 92 reads the same night.
    """
    mode  = _mode_label()
    title = f"[APEX {mode}] Position without its stop — {ticker}"
    body  = (
        f"{ticker} is held and {told}.\n"
        f"The close was refused: {refused}\n\n"
        "The next exit cycle, within five minutes, tries to close it again. Until then only a sale by hand at the broker protects it."
    )
    _dispatch(title, body)


def alert_position_untracked(ticker: str) -> None:
    """
    A ticker is held at the broker but has no matching OPEN row in our own
    live_trades table — the mirror image of alert_position_unreconciled.
    Independent of the daily loss cap: this catches a broker/DB divergence
    at the moment it's observed rather than via the equity gap the next day.
    """
    mode  = _mode_label()
    title = f"[APEX {mode}] Position/DB mismatch — {ticker}"
    body  = (
        f"{ticker} is held at the broker but has no OPEN row in live_trades.\n"
        "Either an untracked order was placed outside the gate, or a DB write "
        "was lost. Investigate before the next live cycle."
    )
    _dispatch(title, body)


def alert_broker_holds(ticker: str, orders: list[dict]) -> None:
    """
    An entry was refused because Alpaca already holds an open order for the ticker (E1, 2026-11-28): an order the DB
    does not track, which can fill into a position nobody tracks before the evening CHECK 89 WARNING. Sent once per
    ticker (DB latch broker_holds:<ticker>, released at the ticker's next clean read; Niclas 2026-11-27: "det blir
    ett mejl och inte ett per cycel"). Same family as alert_position_untracked.
    """
    mode  = _mode_label()
    title = f"[APEX {mode}] Open order at the broker — {ticker}"
    lines = [f"  {o.get('id')} {o.get('side')} {o.get('type')} {o.get('status')} "
             f"(client_order_id {o.get('client_order_id')})" for o in orders[:5]]
    body  = (
        f"The gate refused a {ticker} entry: Alpaca holds {len(orders)} open order(s) for it.\n"
        + "\n".join(lines) + "\n"
        "Reconcile each order against live_trades before the next live cycle; an unfilled buy can fill into an "
        "untracked position."
    )
    _dispatch(title, body)


def alert_broker_unknown_reread(ticker: str, row_id: int, cycle: str, outcome: str, detail: str) -> None:
    """
    The exit pass re-read a broker_unknown entry by its client order id (E1 remainder, 2026-11-28; R102 d, R152 b).
    outcome "found": the order stands at Alpaca with no live_trades row, and the live gate halts (halt_unreconciled)
    until it is cancelled or closed at the broker and resolve_broker_unknown records it, the HON procedure's
    counterpart. outcome "failed": the second failure to read it (the submit's readback was the first); the ticker stays
    cooled and the re-read continues each pass. Sent once per row (DB latch).
    """
    mode = _mode_label()
    if outcome == "found":
        title = f"[APEX {mode}] Order at the broker with no row — {ticker} (gate halted)"
        body = (
            f"A {ticker} entry at the {cycle} cycle recorded broker_unknown (the submit and its readback both failed). "
            f"The re-read found the order standing at Alpaca: {detail}.\n"
            "The live gate refuses new entries until it is resolved:\n"
            "  1. At Alpaca, cancel the open order, or close the position it filled into.\n"
            f"  2. backend.db.resolve_broker_unknown({row_id}, 'CANCELED_AT_BROKER' or 'CLOSED_AT_BROKER', "
            "'<order id and what was done>')\n"
            "Its bracket legs protect it at the broker meanwhile; the DB-driven exits (time stop, ratchet) do not."
        )
    else:
        title = f"[APEX {mode}] broker_unknown entry still unread — {ticker}"
        body = (
            f"A {ticker} entry at the {cycle} cycle recorded broker_unknown, and the re-read by its client order id "
            f"failed again: {detail}.\n"
            "Whether the order stands is unknown. The ticker stays cooled and the exit pass reads it again each pass; "
            "check Alpaca's orders for the ticker by hand if this persists."
        )
    _dispatch(title, body)


def alert_entry_unfilled(ticker: str, trade_id: int, status: str, minutes: float, order_id: str) -> None:
    """
    A booked live entry whose buy order is still unfilled past the 10-minute bound after the later of its submit and the
    session's open (E1 remainder, 2026-11-28; Niclas 2026-11-27: the bound accepted against fills' p95 61 s since
    07-07). Until now the exit pass waited on it at debug level with no age bound. Sent once per trade (DB latch),
    cleared when the order fills or the trade closes.
    """
    mode  = _mode_label()
    title = f"[APEX {mode}] Entry unfilled after {minutes:.0f} min — {ticker}"
    body  = (
        f"Live trade {trade_id} ({ticker}): the entry order {order_id} reads {status} at Alpaca {minutes:.0f} minutes "
        "after it could first have filled (fills since 07-07: median 1 s, max 104 s).\n"
        "Check the order at Alpaca: an entry that never fills is booked as OPEN until the tracker reconciles it."
    )
    _dispatch(title, body)


def alert_data_quality_divergence(broker_day_pnl: float, apex_day_pnl: float | None,
                                   missing_from_broker: list[str],
                                   fill_evidence: dict[str, str] | None = None) -> None:
    """
    Either broker-reported day P&L disagrees with APEX's own realized+
    unrealized reconstruction by more than LIVE_DATA_QUALITY_DIVERGENCE (same
    shape as the 2026-08-11 HON third snapshot-omission: $978 broker-side
    loss, $0 APEX-side), or the APEX-side reconstruction itself couldn't be
    computed (apex_day_pnl is None — broker.get_positions() or the DB read
    failed outright, not just disagreed). Both are "don't trust the broker
    number enough to size off it" — same halt, same alert.

    Worded neutrally (2026-09-25): the alert used to name the broker
    snapshot as the suspect surface, and on 09-16 and 09-25 the broker was
    right — the ledger was minutes behind an exit fill. Which side is wrong
    is what the fill evidence below is for, not something the alert
    presumes. fill_evidence carries, per ticker absent from the broker,
    what the sell-fill lookup found.
    """
    mode  = _mode_label()
    title = f"[APEX {mode}] Ledger/Broker Disagreement — Live Entries Halted"
    if apex_day_pnl is None:
        comparison = (
            "APEX's own realized+unrealized reconstruction could not be computed this "
            "cycle (broker positions unreadable or a DB read failed) — broker day P&L "
            f"(${broker_day_pnl:.2f}) could not be checked against the ledger."
        )
    else:
        comparison = (
            f"Broker day P&L ${broker_day_pnl:.2f}, APEX ledger reconstruction "
            f"${apex_day_pnl:.2f} — difference ${broker_day_pnl - apex_day_pnl:.2f}."
        )
    lines = []
    for ticker in missing_from_broker:
        ev = (fill_evidence or {}).get(ticker, "fill lookup not run")
        lines.append(f"  {ticker}: OPEN in ledger, absent from broker positions; {ev}")
    for ticker, ev in (fill_evidence or {}).items():
        if ticker not in missing_from_broker:
            lines.append(f"  {ticker}: absent from broker positions, explained — {ev}")
    detail = ("\n\nPer ticker:\n" + "\n".join(lines)) if lines else ""
    body  = (
        f"{comparison}{detail}\n\n"
        "New live entries are skipped while the two disagree. The check re-runs "
        "every live gate cycle and entries resume on the first cycle where they "
        "agree; this alert is sent once per distinct problem per trading day. "
        "Not a booked loss. "
        "A ticker absent from the broker with no sell fill since entry is the "
        "HON shape — reconcile it against portfolio-history and the activity "
        "ledger before trusting either number."
    )
    _dispatch(title, body)


def alert_eod_regime_failed(session: str, error: str) -> None:
    """EOD regime update for `session` raised — nothing persisted (2026-09-26)."""
    mode  = _mode_label()
    title = f"[APEX {mode}] EOD Regime Failed — {session} not written"
    body  = (f"The EOD regime update for session {session} failed: {error}\n"
             f"Nothing was persisted (single transaction) and the in-memory regime "
             f"stays on the previous session, so the gate trades on that regime until "
             f"a run succeeds. The next 08:30 ET run (or a backend restart) retries "
             f"{session}; CHECK 77 (2) names it as a missing session at the 16:33 ET audit.")
    _dispatch(title, body)


def alert_startup_catchup_failed(name: str, error: str) -> None:
    """A startup catch-up raised; startup continued without it (2026-09-29)."""
    mode  = _mode_label()
    title = f"[APEX {mode}] Startup catch-up failed — {name}"
    body  = (f"{name} raised during backend startup: {error}\n"
             f"Startup continued and the other catch-ups ran; the job this one covers "
             f"for a missed slot did not run on this start. Traceback in "
             f"logs/apex_<date>.log. Its scheduled job still fires at its next slot; "
             f"a restart retries it.")
    _dispatch(title, body)


def alert_cycles_stale(side: str, last_local: str, age_min: int, process: str, stale_min: int,
                       test: bool = False) -> bool:
    """No scheduled gate run for stale_min+ minutes in market hours (scripts/cycle_watch.py, 2026-10-03)."""
    mode  = _mode_label()
    title = (f"[APEX {mode}] TEST — cycle watch delivery check (not an outage)" if test
             else f"[APEX {mode}] No {side} gate cycle for {age_min} min")
    body  = (f"The {side} gate job last started at {last_local} — {age_min} min ago, "
             f"threshold {stale_min} min, inside NYSE market hours.\n"
             f"Serving port: {process}.\n"
             f"Port free: the backend is down. The market-window task's 5-min repeat should "
             f"relaunch it; if this mail repeats tomorrow or logs/market_window_<date>.log "
             f"shows no new start, the launcher itself is not running.\n"
             f"Port bound but /health silent: the process is hung — kill it; the next repeat "
             f"relaunches.\n"
             f"/health answers: the process is up but its scheduler is not running this job — "
             f"read logs/apex_<date>.log for the job.\n"
             f"One mail per side per day; the watch keeps logging to logs/cycle_watch_<date>.log.")
    if test:
        body = ("TEST MAIL — sent by `scripts/cycle_watch.py --test-alert` to prove the real delivery path "
                "(Windows task -> wsl.exe -> .env -> SMTP). Nothing is wrong. The text below is what a "
                "real alert looks like.\n\n" + body)
    return _dispatch(title, body)


def alert_cycle_watch_unreadable(cause: str, process: str) -> bool:
    """The cycle watch could not read job_runs, so it cannot tell whether the gate jobs run (2026-12-07, 6b)."""
    mode  = _mode_label()
    title = f"[APEX {mode}] Cycle watch cannot read the database"
    body  = (f"scripts/cycle_watch.py could not read job_runs in data/apex.db: {cause}\n"
             f"Serving port: {process}.\n"
             f"Whether the demo and live gate jobs are starting is unknown, not stale: no session flag was "
             f"written. Check the database file (size, permissions, `sqlite3 data/apex.db 'PRAGMA integrity_check'`) "
             f"before the next session. One mail per day; every run logs to logs/cycle_watch_<date>.log.")
    return _dispatch(title, body)


def alert_gate_cycle_raised(book: str, job: str, error: str, started_at: str, latch_note: str = "") -> bool:
    """A scheduled gate cycle raised (2026-12-07, riktning Niclas: "bygg det idag … Med högst ett mejl per bok och dag
    räcker det"). The first raise of the book's UTC day mails; later raises that day only reach gate_cycles, which
    CHECK 105 reads at the evening audit (CRITICAL for live there, so this mail is an event, not a ledger item)."""
    mode  = _mode_label()
    title = f"[APEX {mode}] {book.upper()} gate cycle raised: entries stopped until it is fixed"
    body  = (f"{job} raised at {started_at} UTC:\n{error}\n\n"
             f"The cycle's error is in gate_cycles.outcome; every later cycle that raises today is recorded there "
             f"without a mail (one per book and day). A raise on the roster (RosterUnavailable, R176 a) means "
             f"data/tickers.json and its last good copy are both unreadable. CHECK 105 reports the day's count "
             f"tonight.{latch_note}")
    return _dispatch(title, body)


def alert_gate_blocked(reason: str) -> None:
    mode  = _mode_label()
    title = f"[APEX {mode}] Gate Blocked"
    body  = f"Live gate could not run: {reason}"
    _dispatch(title, body)


def alert_halt_lifted(book: str, row: dict) -> bool:
    """A halt by the drawdown that nobody lifted has lifted itself (l0_portfolio.lift_if_due): the book buys again from this cycle."""
    title = f"[APEX {book.upper()}] The halt has lifted itself"
    body  = (f"Nobody had lifted it, so {book} buys again. The account stands at ${row['equity']:,.2f}, {row['drawdown']:.2%} under its highest "
             f"${row['peak']:,.2f}; the count begins anew from there. Settings, M4 reset, holds the record.")
    return _dispatch(title, body)


def alert_gate_unknown(book: str, rows: list[dict]) -> bool:
    """A gate cycle wrote FILTERED_UNKNOWN rows: outcomes no registered rule covers (lock labels phase 2; Niclas
    2026-10-28: "om ett fel inte täcks av nuvarande regler och markörer så får vi ha en 'unknown', som direkt
    flaggas och skickas till min mail. Därefter får det undersökas och rättas"). One mail per cycle, an event,
    not a standing level: known history never mails. Returns whether a channel delivered."""
    from loguru import logger
    title = f"[APEX {book.upper()}] Gate outcome no rule covers — {len(rows)} row(s)"
    lines = []
    for r in rows:
        states = r.get("rule_states") or {}
        lines.append(f"{r.get('ticker')} at {r.get('timestamp')}: outcome_reason {r.get('outcome_reason')!r}; "
                     f"rules that ran: {', '.join(f'{k}={v}' for k, v in states.items()) or 'none'}")
    body = ("These rows are stored as FILTERED_UNKNOWN. Find what stopped each one, then register its rule in "
            "backend/gate/lock_codes.py RULES.\n\n" + "\n".join(lines))
    logger.error(f"{title} | " + " | ".join(lines))
    return _dispatch(title, body)


# ── Dispatch ──────────────────────────────────────────────────────────────────

# Runtime alert classes (R160 a, 2026-11-29; Niclas: "Det måste bli en klass-fråga"; vault
# raw/notes/2026-11/2026-11-29-apex-critical-ledger-remainder-scope-runtime-alert-classes-and-ref-checks.md).
# Keyed "<file>:<function>" of _dispatch's caller, as _dispatch reads it; tests/test_alert_classes.py refuses a caller
# without a row. ledger: a decision is owed, so the alert is recorded for the CRITICAL ledger (RUNTIME_CRITICALS, folded
# in by the nightly run); event: a message on a normal day; cycle: visible at its own cycle, which re-reads it.
ALERT_CLASSES = {
    "backend/alerts.py:alert_trade_executed":          "event",
    "backend/alerts.py:alert_daily_loss_cap":          "event",    # an expected stop (riktning 2026-11-21), like M4's halt
    "backend/alerts.py:alert_demo_config_unavailable": "ledger",   # demo entries halted (R162 a)
    "backend/alerts.py:alert_judge_silent":            "ledger",   # every purchase refused until it answers (2026-12-27)
    "backend/alerts.py:alert_judge_answers_again":     "event",
    "backend/alerts.py:alert_live_config_unavailable": "ledger",   # live entries halted (R090 a, R150 b)
    "backend/alerts.py:alert_regime_exits":            "event",
    "backend/alerts.py:alert_ticker_data_gap":         "cycle",    # CHECK 17's family reads coverage nightly
    "backend/alerts.py:alert_position_unreconciled":   "ledger",
    "backend/alerts.py:alert_position_untracked":      "ledger",
    "backend/alerts.py:alert_position_without_stop":   "event",    # once per ticker and session; CHECK 92 is the ledger item
    "backend/alerts.py:alert_broker_holds":            "cycle",    # the entry is refused; the next cycle re-reads
    "backend/alerts.py:alert_broker_unknown_reread":   "ledger",   # the gate halts until resolved (R152 b)
    "backend/alerts.py:alert_entry_unfilled":          "cycle",    # E1's bound; CHECK 89 counts it
    "backend/alerts.py:alert_data_quality_divergence": "ledger",   # live entries halted
    "backend/alerts.py:alert_eod_regime_failed":       "ledger",
    "backend/alerts.py:alert_startup_catchup_failed":  "ledger",
    "backend/alerts.py:alert_cycles_stale":            "ledger",
    "backend/alerts.py:alert_cycle_watch_unreadable":  "ledger",   # gate freshness unknown (6b, 2026-12-07)
    "backend/alerts.py:alert_gate_cycle_raised":       "event",    # first raise per book and day; CHECK 105 counts them at night
    "backend/alerts.py:alert_gate_blocked":            "ledger",
    "backend/alerts.py:alert_sentiment_model":         "event",    # once per new name; the lock goes on
    "backend/alerts.py:alert_halt_lifted":             "event",    # the rule did what it was asked to (Niclas 2026-12-24)
    "backend/alerts.py:alert_gate_unknown":            "ledger",   # FILTERED_UNKNOWN: no rule covers the outcome
    "backend/live_trades_tracker.py:_protection_first_cycle": "ledger",   # a live position without its stop
    "audit/publish_state.py:check_watcher_ran":        "ledger",   # the session heartbeat watcher did not run
    "audit/publish_state.py:route_criticals":          "event",    # the nightly CRITICAL mail: its findings are ledger items
    "audit/publish_state.py:publish_bundle":           "event",    # the weekend bundle mail
}
RUNTIME_CRITICALS = Path(__file__).resolve().parent.parent / "audit" / "state" / "runtime_criticals.jsonl"
_REPO = Path(__file__).resolve().parent.parent


def _caller_key(frame) -> str:
    """"<repo-relative file>:<function>" of a frame (the file, not __name__: publish_state runs as __main__)."""
    try:
        rel = Path(frame.f_code.co_filename).resolve().relative_to(_REPO).as_posix()
    except ValueError:
        rel = frame.f_code.co_filename
    return f"{rel}:{frame.f_code.co_name}"


def _record_runtime(caller: str, title: str) -> None:
    """Append a ledger-class alert to RUNTIME_CRITICALS (one JSON line; the nightly run folds it into the ledger, the
    ledger's one writer). An unclassed caller is recorded as ledger (fails closed) and logged. Never raises."""
    cls = ALERT_CLASSES.get(caller)
    if cls is None:
        logger.error(f"Alert class missing for {caller}: recorded for the ledger (R160: an unclassed alert fails closed)")
        cls = "ledger"
    if cls != "ledger":
        return
    subject = title.split(" — ", 1)[1].strip() if " — " in title else ""
    line = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "alert": caller, "subject": subject,
            "title": title}
    try:
        RUNTIME_CRITICALS.parent.mkdir(parents=True, exist_ok=True)
        with open(RUNTIME_CRITICALS, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError as e:
        logger.error(f"Runtime CRITICAL not recorded for the ledger ({e}) | {title}")


def _dispatch(title: str, body: str) -> bool:
    """Send to all configured channels. Failures are logged, never raised.
    Returns whether any channel delivered (2026-10-03: the cycle watch's test mode
    needs the outcome; existing callers ignore it). A ledger-class alert (ALERT_CLASSES, by the caller) is recorded
    for the CRITICAL ledger first (R160 a)."""
    _record_runtime(_caller_key(sys._getframe(1)), title)
    cfg = _cfg()
    sent = False

    if cfg["slack_url"]:
        sent |= _send_slack(cfg["slack_url"], title, body)

    if cfg["email_to"] and cfg["smtp_user"] and cfg["smtp_pass"]:
        sent |= _send_email(cfg, title, body)

    if not sent:
        # "no channel configured" and "every configured channel failed" are
        # different facts — the second was logged as the first for 8 days
        # (2026-09-03→11, Gmail 535 on a dead app password) and read as benign.
        configured = bool(cfg["slack_url"]) or bool(cfg["email_to"] and cfg["smtp_user"] and cfg["smtp_pass"])
        if configured:
            logger.error(f"Alert NOT DELIVERED (all configured channels failed) | {title} | {body}")
        else:
            logger.info(f"Alert (no channel configured) | {title} | {body}")
    return sent


def _send_slack(webhook_url: str, title: str, body: str) -> bool:
    try:
        text = f"*{title}*\n{body}"
        resp = httpx.post(webhook_url, json={"text": text}, timeout=10)
        resp.raise_for_status()
        logger.info(f"Slack alert sent: {title}")
        return True
    except Exception as e:
        logger.warning(f"Slack alert failed: {e}")
        return False


def verify_email_channel() -> tuple[bool, str]:
    """
    Prove the email channel can deliver WITHOUT sending anything: EHLO,
    STARTTLS, LOGIN. Run at each publication by audit/publish_state.py, whose
    CHECK 116 is CRITICAL when it fails. Exists because the channel died
    on 2026-09-03 (Gmail 535, dead app password) while the app ran normally
    for eight days — five paper executions and six data-gap alerts dispatched
    into nothing, each logged as benign. A watchdog whose last link is an
    unverified channel watches faithfully and tells nobody.
    """
    cfg = _cfg()
    if not (cfg["email_to"] and cfg["smtp_user"] and cfg["smtp_pass"]):
        return False, "email channel not configured (ALERT_EMAIL_TO/ALERT_SMTP_USER/ALERT_SMTP_PASS)"
    try:
        with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"], timeout=20) as server:
            server.ehlo()
            server.starttls()
            server.login(cfg["smtp_user"], cfg["smtp_pass"])
        return True, f"SMTP login ok via {cfg['smtp_host']}"     # not as whom: the text is published on a public branch (2026-12-25)
    except Exception as e:
        return False, f"SMTP login failed: {e}"


def _send_email(cfg: dict, title: str, body: str, html_body: str | None = None) -> bool:
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = title
        msg["From"]    = cfg["email_from"]
        msg["To"]      = cfg["email_to"]
        msg.attach(MIMEText(body, "plain"))
        # Escaped (2026-10-03): the first real cycle-watch mail showed "logs/market_window_.log"
        # because the HTML part dropped "<date>" as a tag; every path placeholder was affected.
        msg.attach(MIMEText(html_body if html_body else html.escape(body).replace("\n", "<br>"), "html"))

        with smtplib.SMTP(cfg["smtp_host"], cfg["smtp_port"]) as server:
            server.ehlo()
            server.starttls()
            server.login(cfg["smtp_user"], cfg["smtp_pass"])
            server.sendmail(cfg["email_from"], cfg["email_to"], msg.as_string())

        logger.info(f"Email alert sent: {title}")
        return True
    except Exception as e:
        logger.warning(f"Email alert failed: {e}")
        return False
