"""
REAL account, read-only (INDEX "APEX REAL tab beside LIVE · PAPER", phase 1; design note
vault raw/notes/2026-11/2026-11-10-apex-real-tab-design-note.md).

One ALPACA_BASE_URL serves one process (backend/config.py), so the real account needs its own client and keys:
ALPACA_REAL_API_KEY and ALPACA_REAL_SECRET_KEY. The client is built with paper=False, always; the live paper client
in backend/brokers/alpaca.py is never built from these keys. Phase 1 reads only: account, positions, orders, equity
history. No order function exists here, and nothing in the gate or the runners imports this module.

Without both keys every read raises RealOffline, which the router turns into an explicit OFFLINE state, never another
book's data.
"""
from alpaca.trading.client import TradingClient

from backend.brokers import alpaca
from backend.brokers.limits import limited


class RealOffline(Exception):
    """No real-account keys configured: the REAL tab shows OFFLINE."""


def configured() -> bool:
    from backend.config import ALPACA_REAL_API_KEY, ALPACA_REAL_SECRET_KEY
    return bool(ALPACA_REAL_API_KEY and ALPACA_REAL_SECRET_KEY)


def _client() -> TradingClient:
    from backend.config import ALPACA_REAL_API_KEY, ALPACA_REAL_SECRET_KEY
    if not (ALPACA_REAL_API_KEY and ALPACA_REAL_SECRET_KEY):
        raise RealOffline("ALPACA_REAL_API_KEY and ALPACA_REAL_SECRET_KEY are not set")
    return limited(TradingClient(ALPACA_REAL_API_KEY, ALPACA_REAL_SECRET_KEY, paper=False))


def get_account() -> dict:
    return alpaca.get_account(client=_client())


def get_positions() -> list[dict]:
    return alpaca.get_positions(client=_client())


def get_orders(limit: int = 50) -> list[dict]:
    return alpaca.get_orders(limit=limit, client=_client())


def get_equity(period: str = "1M") -> list[dict]:
    return alpaca.get_portfolio_history(period, client=_client())
