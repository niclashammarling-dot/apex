"""backend/db.py's two demo exit-check writes, exercised without the network (2026-12-16). Until then only
tests/test_wallet.py reached them, a module-level script that fetches live prices: when the fetch failed or MSFT sat
below its 380 entry, neither ran and the function ratchet failed a push on code nobody had touched."""
from datetime import datetime, timezone

import pytest

from backend import db


@pytest.fixture(autouse=True)
def _remove_rows():
    """The suite shares one test DB: an OPEN trade left here made test_weekly_render_stored value it through
    yfinance, which hung on the unknown ticker for the whole 40-minute run (found 2026-12-16)."""
    yield
    conn = db.get_db()
    try:
        conn.execute("DELETE FROM trades WHERE ticker = 'STAMP'")
        conn.commit()
    finally:
        conn.close()


def _open_trade() -> int:
    db.init_db()
    return db.insert_trade({
        "timestamp": datetime.now(timezone.utc).isoformat(), "ticker": "STAMP", "sector": "Energy",
        "action": "BUY", "price": 100.0, "shares": 1.0, "amount": 100.0, "signal_score": 0.7,
        "sentiment_score": 0.5, "claude_confidence": 0.7, "claude_reasoning": "test", "outcome": "OPEN", "pnl": None,
    })


def _row(tid: int) -> dict:
    conn = db.get_db()
    try:
        r = conn.execute("SELECT peak_price, exits_checked_at FROM trades WHERE id = ?", (tid,)).fetchone()
        return {"peak_price": r[0], "exits_checked_at": r[1]}
    finally:
        conn.close()


def test_peak_price_and_exit_check_stamp_are_written_to_their_row_only():
    tid, other = _open_trade(), _open_trade()
    db.update_trade_peak_price(tid, 104.25)
    db.set_trade_exits_checked(tid, "2026-12-16T15:00:00+00:00")
    assert _row(tid) == {"peak_price": 104.25, "exits_checked_at": "2026-12-16T15:00:00+00:00"}
    assert _row(other)["exits_checked_at"] is None
