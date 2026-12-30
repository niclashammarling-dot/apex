"""What each poll got from its sources, and our own names read from both side by side (R235 a, Niclas 2026-12-23: "lägg alpaca som primär
och Yahoo som backup då. Så gör vi en review om 4 veckor"; vault 2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md).

After the poll has stored its scores, the same names are reckoned once more from Alpaca's bars, and one row a poll says how far the two
stood apart: `price_polls`. Nothing trades on it and nothing in the poll waits for it. It answers two questions.

  May our own names, live's too, be read from Alpaca first (config.PRICE_SOURCE_FIRST, 2027-01-19)? If in AGREE_POLLS of the polls the first
  FIRST names of demo's order were the same but for one, and at most AGREE_NAMES of the names stood on the other side of their bar.
  May demo's list grow by its next step (R233 a)? If the prices of CAME of the added names came over the last WEEK sessions (scripts/demo_apply.py).
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
from loguru import logger

NY = ZoneInfo("America/New_York")
FIRST = 14                              # demo's places
AGREE_POLLS = 0.95                      # R235's position, sealed before he answered, and the next
AGREE_NAMES = 0.01
WEEK = 5                                # R233 a: "fewer than one price request in a hundred failed the week before", and the next
CAME = 0.99


def apart(mine: list[dict], theirs: list[dict], bars: dict[str, float], fallback: float, order=None) -> dict:
    """How far two readings of the same names stand from each other. `order`: rows -> name's place, None where no closes are stored."""
    a, b = ({r["ticker"]: r for r in rows if r.get("price")} for rows in (mine, theirs))
    both = sorted(set(a) & set(b))
    if not both:
        return {"beside": 0}
    bar = {t: bars.get(a[t]["sector"], fallback) for t in both}
    out = {"beside": len(both), "other_side": sum((a[t]["signal_score"] >= bar[t]) != (b[t]["signal_score"] >= bar[t]) for t in both),
           "price_apart": float(np.median([abs(b[t]["price"] / a[t]["price"] - 1) for t in both])),
           "score_apart": float(np.median([abs(b[t]["signal_score"] - a[t]["signal_score"]) for t in both]))}
    if order and len(both) > FIRST:
        first = [set(sorted(p, key=lambda t: (-p[t], t))[:FIRST]) for p in (order([x[t] for t in both]) for x in (a, b))]
        out["first_same"] = len(first[0] & first[1])
    return out


def _order(polled: dict):
    """Demo's order on the closes already stored; None before its first cycle has fetched any."""
    from backend import entry_order
    of, etf = {t: s for s, c in polled.items() for t in c["tickers"]}, {s: c["etf"] for s, c in polled.items()}

    def places(rows: list[dict]) -> dict[str, float]:
        return entry_order.order(rows, of, etf, fetch=False)
    return places if entry_order.CLOSES_PATH.exists() else None


def after_poll(rows: list[dict], came: set[str]) -> dict:
    """One row for the poll that has just stored `rows`. A failure is on the row with its cause; the poll is never told. `came`: the added names
    whose series the source gave. What R233 a counts is a price request that failed; until 2026-12-31 a name without a score was counted, and one
    of 78 over RSI 80 for a week would have kept the next step of the list out (seen in a rehearsal of a rising day)."""
    from backend import config, db
    from backend.config import SPY_TICKER
    from backend.data import fetcher_yahoo as poll
    from backend.demo_config import get_demo_exit_config
    polled, ours = poll.polled_sectors(), poll.roster()
    added = {t for c in polled.values() for t in c["tickers"]} - ours
    own = [r for r in rows if r["ticker"] in ours]
    out = {"at": rows[0]["timestamp"], "source": config.PRICE_SOURCE_FIRST, "names": sum(t in ours for c in polled.values() for t in c["tickers"]), "scored": len(own),
           "added": len(added), "added_scored": len(added & came),
           "put_back": sum(bool(r.get("bars_put_back")) for r in rows), "lacking": sum(bool(r.get("bars_lacking")) for r in rows)}
    if config.PRICE_SOURCE_FIRST == "yahoo":
        try:
            mine = {s: {**c, "tickers": [t for t in c["tickers"] if t in ours]} for s, c in polled.items()}
            frames = poll._from_alpaca([SPY_TICKER, *dict.fromkeys(c["etf"] for c in mine.values()), *(t for c in mine.values() for t in c["tickers"])], "not laid beside Yahoo's")
            if SPY_TICKER not in frames:
                raise LookupError("no bars of the session from Alpaca")
            out |= apart(own, poll.score(mine, frames, ours, rows[0]["timestamp"], given_only=True), db.get_ticker_thresholds() or {},
                         get_demo_exit_config()["l3_score_threshold_min"], _order(polled))
        except Exception as e:  # noqa: BLE001 — a reading that fails is a row that says so, never the poll's concern
            out["cause"] = f"{type(e).__name__}: {e}"[:300]
            logger.warning(f"two sources: not laid side by side this poll — {out['cause']}")
    db.insert_price_poll(out)
    return out


def _in_session(rows: list[dict]) -> list[dict]:
    def inside(at: str) -> bool:
        t = datetime.fromisoformat(at).astimezone(NY)
        return (9, 30) <= (t.hour, t.minute) <= (16, 20)
    return [r for r in rows if inside(r["at"])]


def came(now: datetime | None = None) -> dict:
    """The added names over the last WEEK sessions that polled any: those whose prices came of those asked, and whether the list may grow."""
    from backend import db
    rows = [r for r in _in_session(db.get_price_polls((now or datetime.now(UTC)) - timedelta(days=21))) if r["added"]]
    days = sorted({r["at"][:10] for r in rows})[-WEEK:]
    rows = [r for r in rows if r["at"][:10] in days]
    asked, scored = sum(r["added"] for r in rows), sum(r["added_scored"] for r in rows)
    return {"sessions": len(days), "asked": asked, "scored": scored, "share": scored / asked if asked else None,
            "may grow": len(days) >= WEEK - 1 and scored >= CAME * asked}                       # a week with a holiday has four


def agree(since: date | datetime | None = None) -> dict:
    """R235's two limits over the polls in a session since `since` (its first by default)."""
    from backend import db
    rows = [r for r in _in_session(db.get_price_polls(since)) if r["beside"]]
    ordered = [r for r in rows if r["first_same"] is not None]
    same, names = sum(r["first_same"] >= FIRST - 1 for r in ordered), sum(r["beside"] for r in rows)
    other = sum(r["other_side"] for r in rows)
    return {"since": rows[0]["at"][:10] if rows else None, "sessions": len({r["at"][:10] for r in rows}), "polls": len(rows), "ordered": len(ordered), "same": same,
            "names": names, "other_side": other,
            "agree": bool(ordered) and same >= AGREE_POLLS * len(ordered) and other <= AGREE_NAMES * names}
