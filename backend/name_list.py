"""Every name a book may buy, in the order it asks, and what happened to each today: GET /api/ops/names, drawn by NameMap.jsx.

Niclas 2026-12-23: "Då får vi ägna en liten stund på hur allt presenteras på dashboard igen. Det nästan dubblar våra namn, och fler kommer
det bli." (vault 2026-12-23-apex-demo-widened-by-whole-sectors-of-the-index-scope.md, The page). Stored rows only: no broker call and no
price fetch. A book without a bar (S29) asks by entry_order's places; one with a bar is listed by how far each score stands over it.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
BOOKS = {"demo": ("demo_gate_history", "trades"), "live": ("live_gate_history", "live_trades")}
NEXT = 10                                                          # names listed as next in turn


def companies() -> dict[str, str]:
    """The index's names in words (data/index_names.json); the roster's own are the page's (companyNames.js)."""
    from backend.ticker_config import _INDEX_PATH
    try:
        return json.loads(_INDEX_PATH.read_text(encoding="utf-8")).get("companies", {})
    except (OSError, ValueError):
        return {}                                                  # a name without its company is still a name; index_names() logs the file


def _resting(book: str, cfg: dict) -> dict[str, str]:
    """Name -> why the gate will not ask about it now: sold, or stopped by the sentiment or the review, within its hours."""
    from backend import db
    from backend.cockpit import WORDS
    failed, exited = ((db.get_recently_failed_tickers, db.get_recently_exited_tickers) if book == "demo"
                      else (db.get_recently_failed_live_tickers, db.get_recently_exited_live_tickers))
    lost, won = exited(sl_hours=cfg["l1_eligibility_exit_cooloff_hours"], tp_hours=cfg["l1_eligibility_exit_cooloff_win_hours"])
    out = dict.fromkeys(failed(cfg["l1_eligibility_cooloff_hours"]), WORDS[(1, "cooloff")])
    return {**out, **dict.fromkeys(won, WORDS[(1, "exit_cooloff_win")]), **dict.fromkeys(lost, WORDS[(1, "exit_cooloff")])}


def _day(book: str, now: datetime) -> tuple[list[dict], dict[str, float]]:
    """The day's gate rows of `book`, and each name's last price before the session: what today's move is counted from."""
    from backend import db
    start = datetime.combine(now.astimezone(NY).date(), datetime.min.time(), tzinfo=NY).astimezone(UTC).isoformat()
    opened = datetime.combine(now.astimezone(NY).date(), datetime.min.time().replace(hour=9, minute=30), tzinfo=NY).astimezone(UTC).isoformat()
    conn = db.get_db()
    try:
        rows = [dict(r) for r in conn.execute(f"SELECT ticker, timestamp, gate_decision, stop_code, l1_eligibility_reason, decision_reason FROM {BOOKS[book][0]} "
                                              "WHERE timestamp >= ? ORDER BY timestamp", (start,))]
        before = {r[0]: r[1] for r in conn.execute("SELECT ticker, price FROM (SELECT ticker, price, ROW_NUMBER() OVER (PARTITION BY ticker ORDER BY timestamp DESC, id DESC) AS k "
                                                   "FROM signals WHERE price IS NOT NULL AND timestamp < ?) WHERE k = 1", (opened,))}
    finally:
        conn.close()
    return rows, before


def _happened(book: str, cfg: dict, rows: list[dict]) -> dict[str, dict]:
    """Name -> held, bought today, stopped today with the words for the rule, or resting with its reason."""
    from backend import db
    from backend.cockpit import reasons
    held = db.get_open_tickers() if book == "demo" else db.get_open_live_tickers()
    bought = {r["ticker"] for r in rows if r["gate_decision"] == "TRADE_EXECUTED"}
    at = {r["ticker"]: r["timestamp"] for r in rows}
    out = {t: {"state": "resting", "why": w} for t, w in _resting(book, cfg).items()}
    out |= {t: {"state": "stopped", "why": g["words"], "at": at[t]} for g in reasons(rows, cfg.get("l3_score_threshold_on", True)) for t in g["tickers"] if (g["code"] or "") and t not in held}
    out |= {t: {"state": "held"} for t in held}
    return out | {t: {"state": "bought", "at": at[t]} for t in bought}


def names(book: str, now: datetime | None = None) -> dict:
    from backend import db, entry_order
    from backend.demo_config import get_demo_exit_config
    from backend.live_config import get_live_config
    from backend.ticker_config import get_sectors, open_sectors
    now = now or datetime.now(UTC)
    cfg = get_demo_exit_config() if book == "demo" else get_live_config()
    sectors, roster = open_sectors(cfg), {t for c in get_sectors().values() for t in c["tickers"]}
    of = {t: s for s, c in sectors.items() for t in c["tickers"]}
    newest = {s["ticker"]: s for s in db.latest_signals(limit=-1) if s["ticker"] in of}
    by_order, place, cause = not cfg["l3_score_threshold_on"], {}, None
    if by_order:
        try:
            place = entry_order.order(list(newest.values()), of, {s: c["etf"] for s, c in sectors.items()}, now, fetch=False)
        except entry_order.OrderUnavailable as e:
            cause = str(e)[:300]
    rank = {t: k for k, t in enumerate(sorted(place, key=lambda t: (-place[t], t)), 1)}
    bars = db.get_ticker_thresholds() or {}
    rows, before = _day(book, now)
    happened, words = _happened(book, cfg, rows), companies()

    def one(t: str) -> dict:
        s = newest.get(t) or {}
        price, was = s.get("price"), before.get(t)
        return {"t": t, "c": words.get(t), "rank": rank.get(t), "score": s.get("signal_score"), "bar": bars.get(of[t], cfg["l3_score_threshold_min"]),
                "price": price, "chg": round(100 * (price / was - 1), 2) if price and was else None, "momentum": s.get("momentum_score"),
                "volume": s.get("volume_score"), "rsi": s.get("rsi"), "new": t not in roster, **happened.get(t, {"state": "waiting"})}

    def turn(n: dict) -> tuple:
        ahead = -(n["score"] - n["bar"]) if n["score"] is not None else 9.0
        return (n["rank"] is None, n["rank"] or 0, ahead, n["t"]) if by_order else (ahead, n["t"])
    out = [{"sector": s, "names": sorted((one(t) for t in c["tickers"]), key=turn)} for s, c in sectors.items()]
    every = [n for s in out for n in s["names"]]

    def count(*states: str) -> int:
        return sum(n["state"] in states for n in every)
    waiting = sorted((n for n in every if n["state"] == "waiting" and n["rank"]), key=turn) if by_order else []
    return {"book": book, "by": "order" if by_order else "bar", "at": max((s["timestamp"] for s in newest.values()), default=None), "cause": cause, "names": len(every),
            "roster": sum(not n["new"] for n in every), "held": count("held"), "bought": count("bought"), "asked": count("stopped", "bought"),
            "next": [n["t"] for n in waiting[:NEXT]], "sectors": out}
