"""
REAL account, read-only (phase 1 of the REAL tab; backend/brokers/alpaca_real.py). GET only. Without keys every
endpoint but /status answers 503 with "offline", and /status says configured: false: the tab shows OFFLINE, never
another book's data.
"""
from fastapi import APIRouter, HTTPException
from loguru import logger

from backend.brokers import alpaca_real

router = APIRouter(prefix="/api/real")


def _read(fn, what: str, *args):
    try:
        return fn(*args)
    except alpaca_real.RealOffline as e:
        raise HTTPException(status_code=503, detail=f"REAL offline: {e}")
    except Exception as e:
        logger.error(f"real_{what}: {e}")
        raise HTTPException(status_code=502, detail=f"Alpaca error (real): {e}")


@router.get("/status")
def real_status():
    if not alpaca_real.configured():
        return {"configured": False, "connected": False, "paper": False, "message": "no real-account keys"}
    try:
        acct = alpaca_real.get_account()
        return {"configured": True, "connected": True, "paper": False, "status": acct["status"],
                "trading_blocked": acct["trading_blocked"], "account_blocked": acct["account_blocked"]}
    except Exception as e:
        return {"configured": True, "connected": False, "paper": False, "message": str(e)}


@router.get("/account")
def real_account():
    return _read(alpaca_real.get_account, "account")


@router.get("/positions")
def real_positions():
    return _read(alpaca_real.get_positions, "positions")


@router.get("/orders")
def real_orders():
    return _read(alpaca_real.get_orders, "orders")


@router.get("/equity")
def real_equity(period: str = "1M"):
    return _read(alpaca_real.get_equity, "equity", period)
