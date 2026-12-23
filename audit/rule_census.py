"""
Money-path rule census (INDEX "APEX money-path rule census", built 2026-12-18; Niclas 2026-10-18: "ja ruling").

Four sessions found a money-path rule dead or firing through an undesigned path, each by a one-off question
(PCR-P25, transition priors, get_prior_close 09-14, the earnings rules and the REGIME exit 10-18). This counts, per
book, how often every registered gate rule (backend/gate/lock_codes.RULES, the one table of rules) failed on a stored
row, and how often every exit closed a trade. CHECK 109 reads it against audit/rule_census_reasons.json: a rule or exit
that never fired needs a stated reason. Its INFO line is the reader of the go-live line "every money-path rule
measured firing at least once".

What a firing is:
- a gate rule: a "fail" verdict under its key in rule_states (live_gate_history / demo_gate_history). That includes
  the penalty rules, which record fail when they apply. A rule's `since` (the session its current placement began)
  bounds the count, so a moved rule is not credited with its old place. A rule placed after the book's latest row has
  had no session yet: it is neither fired nor silent (`waits`).
- a gate rule that stops before any row is written (Rule.counted: the score's bar, in the candidate query since
  2026-12-23): the tickers its column on gate_cycles counts.
- an exit: a closed trade with that exit_reason (live_trades / trades).

Real has no gate and books no trades in phase 1, so it is not counted yet. Its book joins when phase 2 writes rows
(the three-book rule, vault raw/notes/2026-12/2026-12-18-apex-three-books-real-step-checks-book-pairs-shared-canon.md).
"""
from __future__ import annotations

import json
import sqlite3

from audit.gate_cycles import GATE_JOB
from backend.gate import lock_codes as lc

GATE_TABLE = {"live": "live_gate_history", "demo": "demo_gate_history"}
TRADE_TABLE = {"live": "live_trades", "demo": "trades"}
# The exits the trackers write today. TP, SL and TSL come from the broker's legs (live) and the simulator (demo);
# TIME from the time stop (live_trades_tracker.py, wallet.py), REGIME from the regime exit (live_trades_tracker.py,
# wallet.py). Names outside this list (MANUAL, RECONCILIATION, TRAILING_STOP before TSL) are reported, not required.
EXITS = ("TP", "SL", "TSL", "TIME", "REGIME")


def rules_for(book: str) -> list[lc.Rule]:
    """The rules a book runs that can fire on a new row (history-only rules excluded)."""
    return [r for r in lc.RULES if book in r.books and not r.history_only]


def _counted(conn: sqlite3.Connection, book: str, column: str, since: str) -> tuple[int, str | None]:
    """A counted rule's stops on the book's cycles, and the last date one was counted. A database the serving process
    has not yet opened with the new code lacks the column: nothing is counted there."""
    if column not in {r[1] for r in conn.execute("PRAGMA table_info(gate_cycles)")}:
        return 0, None
    rows = conn.execute(f"SELECT substr(started_at, 1, 10), {column} FROM gate_cycles WHERE job = ? AND {column} IS NOT NULL "
                        "AND started_at >= ?", (GATE_JOB[GATE_TABLE[book]], since)).fetchall()
    stops = [(day, sum(json.loads(n).values())) for day, n in rows]
    return sum(n for _, n in stops), max((day for day, n in stops if n), default=None)


def gate_firings(conn: sqlite3.Connection, book: str) -> dict[str, dict]:
    """{rule_key: {"fails": n, "last": date or None, "since": rule.since, "waits": no session since it was placed}} for
    the book's rules."""
    table = GATE_TABLE[book]
    latest = conn.execute(f"SELECT MAX(substr(timestamp, 1, 10)) FROM {table}").fetchone()[0]
    out = {}
    for r in rules_for(book):
        key = lc.rule_key(r.owner, r.name)
        fails, last = _counted(conn, book, r.counted, r.since) if r.counted else conn.execute(
            f"SELECT COUNT(*), MAX(substr(timestamp, 1, 10)) FROM {table} "
            f"WHERE rule_states IS NOT NULL AND json_extract(rule_states, '$.' || ?) = 'fail' AND timestamp >= ?",
            (key, r.since or "")).fetchone()
        out[key] = {"fails": fails, "last": last, "since": r.since, "waits": bool(latest and r.since > latest)}
    return out


def exit_firings(conn: sqlite3.Connection, book: str) -> dict[str, dict]:
    """{exit_reason: {"fails": n, "last": date}} for every exit seen, plus the required EXITS at 0 when absent."""
    table = TRADE_TABLE[book]
    seen = {reason: {"fails": n, "last": last} for reason, n, last in conn.execute(
        f"SELECT exit_reason, COUNT(*), MAX(substr(exited_at, 1, 10)) FROM {table} "
        f"WHERE exit_reason IS NOT NULL AND exit_reason NOT LIKE '[%' GROUP BY exit_reason").fetchall()}
    for e in EXITS:
        seen.setdefault(e, {"fails": 0, "last": None})
    return seen


def census(conn: sqlite3.Connection, book: str) -> dict:
    return {"book": book, "rules": gate_firings(conn, book),
            "exits": {f"EXIT_{k}": v for k, v in exit_firings(conn, book).items()}}
