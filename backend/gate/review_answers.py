"""What Claude was asked in L6 REVIEW, what it answered, and whether the answer settled the purchase (GET /api/ops/review, ReviewPanel.jsx, CHECK 90).

Niclas 2026-12-26 on R245: "a men jag håller med om det som talar emot. Lägg till det från måndag men notera vilka affärer som godkäns eller inte
där L6 var den avgörande faktorn."

Claude is asked last, about a name every lock before it has let through. So its yes settles a purchase that is then made, and its no settles one that
nothing after it would have stopped as well: the sector's cap, an amount that buys nothing. The other noes are the later rule's, whatever
Claude's reason: of live's 47 rejections from 2026-07-07 to 12-23, 45 named the position count or the sector's cap (SIGNAL_REGISTER S19).

The question is kept whole, so that it can be asked again in other words (scripts/ask_l6_again.py --kept).
"""
from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from loguru import logger

from backend.gate import lock_codes

BOOKS = {"live": "live_gate_history", "demo": "demo_gate_history"}
FIRST = "2026-12-28"             # the first session whose answers are kept


def keep(book: str, signal: dict, result: dict, cycle: str, later: Callable[[], str | None]) -> None:
    """One row for a name Claude was asked about, once its gate row is written. `later`: the rule that would have stopped the purchase had Claude said
    yes, None for none; asked only where it did not. Nothing here can stop a trade, so nothing here raises."""
    review = result.get("l6_review") or {}
    asked = review.get("asked")
    if asked is None:
        return
    try:
        from backend.db import insert_review_answer
        from backend.gate.l6_review import FORM, question
        silent = result["rule_states"].get(lock_codes.rule_key(6, "unavailable")) == lock_codes.FAIL
        bought = result["gate_decision"] == lock_codes.TRADE_EXECUTED
        rule, settled = None, True
        if not bought:
            try:
                rule = lock_codes.parse_stop_code(result["stop_code"])[1] if review["passed"] else later()
                settled = rule is None
            except Exception as e:                    # not known, which is neither yes nor no
                rule, settled = f"unread: {type(e).__name__}", None
        insert_review_answer({
            "at": datetime.now(UTC).isoformat(), "cycle": cycle, "book": book, "ticker": signal["ticker"], "sector": signal.get("sector"), "price": signal.get("price"),
            "form": FORM, "question": question(asked["payload"]), "passed": None if silent else int(review["passed"]), "room": review.get("room"),
            "decision": None if silent else review["decision"], "confidence": None if silent else review["confidence"],
            "size": None if silent else review["raw_position_size_pct"], "reasoning": review["reasoning"], "bought": int(bought),
            "settled": None if settled is None else int(settled), "rule": rule, "model": review["model"],
            **{k: asked[k] for k in ("seconds", "tokens_in", "tokens_out")}})
    except Exception as e:
        logger.warning(f"L6 REVIEW [{signal.get('ticker')}]: the answer was not kept — {type(e).__name__}: {e}")


def outcome(r: dict) -> str:
    """What came of it, and whose word it was."""
    if r["bought"]:
        return "bought"
    if r["passed"] is None:
        return "not bought, no answer from Claude"
    rule = (r["rule"] or "").replace("_", " ")
    if r["passed"]:
        return f"not bought, Claude's yes stopped by {rule}"
    return "not bought, Claude alone" if r["settled"] else f"not bought, {rule} would have stopped it as well" if r["settled"] == 0 else "not bought, whether Claude alone is not known"


def _sold(trades: list[dict], paid: str, got: str) -> dict[str, list[tuple[str, float | None, str | None]]]:
    """{ticker: [(when bought, what it came to in per cent or None while open, why it was sold)]}."""
    out: dict = {}
    for t in trades:
        out.setdefault(t["ticker"], []).append((t["timestamp"], 100 * (t[got] / t[paid] - 1) if t[got] and t[paid] else None, t["exit_reason"]))
    return out


def with_change(rows: list[dict]) -> list[dict]:
    """Each row with `change`, the per cent the share has moved since it was judged at its price: to the sale where the book bought and has sold, to
    the last price otherwise, bought or not; and `sold`, why it was sold."""
    from backend import db
    last = {s["ticker"]: s["price"] for s in db.latest_signals(-1)}
    trades = {"demo": _sold(db.get_all_trades(), "price", "price_exit"), "live": _sold(db.get_all_live_trades(), "entry_price", "exit_price")}
    out = []
    for r in rows:
        mine = [x for x in trades[r["book"]].get(r["ticker"], []) if r["bought"] and r["cycle"] <= x[0] <= r["at"]]
        came, why = mine[-1][1:] if mine else (None, None)
        if came is None and r["price"] and last.get(r["ticker"]):
            came = 100 * (last[r["ticker"]] / r["price"] - 1)
        out.append({**r, "change": None if came is None else round(came, 2), "sold": why})
    return out


def lost(conn, since: str) -> tuple[list[str], int]:
    """The names a book's gate rows say Claude judged whose answer is not kept, and how many it judged, from `since` or FIRST. For CHECK 90."""
    since = max(since, FIRST)
    judged = {(b, *r) for b, t in BOOKS.items() for r in conn.execute(f"SELECT ticker, cycle_started_at FROM {t} WHERE l6_review_pass IS NOT NULL AND timestamp >= ?", (since,))}
    has = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'review_answers'").fetchone()
    kept = {tuple(r) for r in conn.execute("SELECT book, ticker, cycle FROM review_answers")} if has else set()
    return [f"{b} {t} {(c or '')[:10]}" for b, t, c in sorted(judged - kept, key=str)], len(judged)


def overview(days: int = 90, latest: int = 40) -> dict:
    from backend import db
    from backend.gate.l6_review import _SONNET_MODEL, FORM
    now = datetime.now(UTC)
    rows = with_change(db.get_review_answers((now - timedelta(days=days)).isoformat()))

    def group(some: list[dict]) -> dict:
        moved = [r["change"] for r in some if r["change"] is not None]
        return {"n": len(some), "change": round(statistics.mean(moved), 2) if moved else None}
    books = {}
    for b in BOOKS:
        mine = [r for r in rows if r["book"] == b]
        books[b] = {"asked": len(mine), "bought": group([r for r in mine if r["bought"]]), "refused": group([r for r in mine if r["passed"] == 0 and r["settled"]]),
                    "silent": sum(r["passed"] is None for r in mine),
                    "others": dict(Counter((r["rule"] or "").replace("_", " ") for r in mine if not r["bought"] and r["passed"] is not None and not r["settled"]))}
    room = {a: {"yes": sum(r["passed"] == 1 for r in rows if r["room"] == a), "no": sum(r["passed"] == 0 for r in rows if r["room"] == a)} for a in ("yes", "no", "unknown")}
    return {"as_of": now.isoformat(), "days": days, "form": FORM, "model": _SONNET_MODEL, "asked": len(rows), "names": len({r["ticker"] for r in rows}),
            "since": rows[0]["at"] if rows else None, "books": books, "room": room,
            "latest": [{**{k: r[k] for k in ("at", "book", "ticker", "room", "decision", "confidence", "passed", "bought", "settled", "reasoning", "question", "change", "sold")}, "outcome": outcome(r)}
                       for r in reversed(rows[-latest:])]}
