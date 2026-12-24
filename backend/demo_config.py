"""
Demo config manager — reads/writes data/demo_config.json at runtime.

One value per demo fact (M12's demo half, R162 a ruled 2026-11-30; vault
raw/notes/2026-11/2026-11-29-apex-m12-demo-half-probe-exits-need-the-last-good-config.md): the file is the only source.
A missing or unreadable file, or one that gives no value for a runtime key, raises DemoConfigUnavailable: demo entries
halt with the cause on the gate_cycles row, one CRITICAL mail goes out per cause, and nothing is written over the file
(the operator restores it; it is tracked). Demo has no broker legs: wallet.check_exits computes TP, SL, the ratchet and
the time stop from the config every cycle, so the exit pass reads get_demo_exit_config(), which falls back to the last
good config (data/demo_config.last_good.json, written only from a valid read of the file, never from defaults). With
neither, demo exits halt too and say so. Until 2026-11-30 a missing file ran on _defaults() and a corrupt one was
written over with them; _defaults() differed from the file on 8 of 26 keys (stop 0.05 vs 0.07, time stop 40 vs 30).

Usage:
    from backend.demo_config import get_demo_config, get_demo_exit_config, set_demo_config
"""
import json
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from loguru import logger

_CONFIG_PATH = Path(__file__).parent.parent / "data" / "demo_config.json"

_KEYS = [
    "l3_score_threshold_min",
    "l3_score_threshold_on",
    "l4_sentiment_grok_min",
    "l6_review_claude_min",
    "take_profit_pct",
    "stop_loss_pct",
    "l2_risk_max_positions_count",
    "l2_risk_overflow_step",
    "max_position_size",
    "max_hold_days",
    "l1_eligibility_vix_max",
    "l1_eligibility_macro_event_days",
    "l2_risk_earnings_days",
    "l1_eligibility_cooloff_hours",
    "l1_eligibility_exit_cooloff_hours",
    "l1_eligibility_exit_cooloff_win_hours",
    "l2_risk_sector_cap_max",
    "l5_positioning_leading_mode",
    "l5_positioning_leading_price",
    "starting_balance",
    "l0_portfolio_drawdown_guard_max",
    "profit_lock_trigger_pct",
    "profit_lock_trail_pct",
    "l2_risk_etf_floor",
    "l2_risk_etf_penalty",
    "l2_risk_earnings_near_days",
    "l2_risk_earnings_near_penalty",
    "l1_eligibility_macro_pre_event_penalty",
    "l1_eligibility_regime_on",
    "l1_eligibility_position_open_count",
    "l1_eligibility_market_trend_size",
    "sectors_opened",
    "names_added_count",
    "report_hold_days",
]


_LAST_GOOD_PATH = _CONFIG_PATH.with_name("demo_config.last_good.json")
# The copy's age is the time since the last valid read, within this interval: ticker_config's value, one source (12-21).
from backend.ticker_config import _TOUCH_EVERY_S  # noqa: E402


class DemoConfigUnavailable(RuntimeError):
    """data/demo_config.json is missing, unreadable or incomplete (R162 a): demo entries halt until it is restored."""


class _Unreadable(Exception):
    """A stored config that gives no usable value set; the message is the cause."""


_alerted: set[str] = set()


def _unavailable(cause: str, exits_halted: bool = False) -> DemoConfigUnavailable:
    """Log every time, mail once per cause per process (the gate asks every cycle, the exit pass every 5 minutes)."""
    exits = ("demo exits halted too: no last good config" if exits_halted
             else "demo exits run on the last good config while one exists")
    logger.error(f"demo_config: {cause} — demo entries halt until the file is restored (R162 a); {exits}; "
                 f"nothing written")
    if cause not in _alerted:
        _alerted.add(cause)
        try:
            from backend.alerts import alert_demo_config_unavailable
            alert_demo_config_unavailable(cause, exits_halted)
        except Exception as e:
            logger.warning(f"demo_config: alert not sent — {e}")
    return DemoConfigUnavailable(cause)


_warned_legacy = False


def _upgraded(stored: dict) -> dict:
    """The stored or posted keys under their derived names (phase 3 part a: read the old name for one release, write
    the new one). The first fallback is logged once per process."""
    global _warned_legacy
    from backend.gate.lock_codes import has_legacy_keys, upgrade_keys
    if has_legacy_keys(stored) and not _warned_legacy:
        _warned_legacy = True
        logger.warning("demo_config: pre-phase-3 key names read and upgraded; the next save writes the derived names")
    return upgrade_keys(stored)


def missing_keys(stored: dict) -> list[str]:
    """The runtime keys a stored config gives no value for (absent or null), in _KEYS order."""
    return [k for k in _KEYS if stored.get(k) is None]


def _read(path: Path) -> dict:
    """Every runtime key from a stored config; raises _Unreadable(cause) when the file is missing, unreadable or
    gives no value for a runtime key."""
    if not path.exists():
        raise _Unreadable(f"{path.name} missing")
    try:
        stored = _upgraded(json.loads(path.read_text()))
    except Exception as e:                            # noqa: BLE001 — any failure to parse is the cause, re-raised
        raise _Unreadable(f"{path.name} unreadable: {str(e)[:80]}")
    missing = missing_keys(stored)
    if missing:
        raise _Unreadable(f"{path.name} has no value for {', '.join(missing)}")
    return {k: stored[k] for k in _KEYS}


def _keep_last_good(cfg: dict) -> None:
    """The last good copy's one writer: a valid read of the file, written only when it differs from the copy; otherwise
    its mtime is refreshed at most hourly, so the age the Test tab shows is the time since the last valid read, not the
    last change (2026-12-21, the roster's form; found 2026-12-03)."""
    try:
        if _LAST_GOOD_PATH.exists() and json.loads(_LAST_GOOD_PATH.read_text()) == cfg:
            if time.time() - _LAST_GOOD_PATH.stat().st_mtime >= _TOUCH_EVERY_S:
                os.utime(_LAST_GOOD_PATH)
            return
    except (OSError, ValueError):
        pass                                          # an unreadable copy is replaced by this valid read
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=_LAST_GOOD_PATH.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, _LAST_GOOD_PATH)
    except (OSError, TypeError, ValueError) as e:
        logger.error(f"demo_config: last good copy not written — {e}")
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)


def get_demo_config() -> dict:
    """The demo config: the file's values for every runtime key (one source per fact; module docstring). Raises
    DemoConfigUnavailable when the file is missing, unreadable, or gives no value for a runtime key."""
    try:
        cfg = _read(_CONFIG_PATH)
    except _Unreadable as e:
        raise _unavailable(str(e))
    _keep_last_good(cfg)
    return cfg


def get_demo_exit_config() -> dict:
    """The config demo's exit pass computes its levels from: the file when it is valid, else the last good copy
    (R162 a). Raises DemoConfigUnavailable when neither gives every runtime key: demo exits halt."""
    try:
        return get_demo_config()
    except DemoConfigUnavailable as e:
        try:
            cfg = _read(_LAST_GOOD_PATH)
        except _Unreadable as lg:
            raise _unavailable(f"{e}; {lg}", exits_halted=True)
        logger.error(f"Demo exit check: {e} — exits run on the last good config ({_LAST_GOOD_PATH.name})")
        return cfg


def starting_balance() -> float:
    """The demo book's starting balance, its accounting denominator (cash, equity, sector exposure, the equity curve),
    from the file's starting_balance (2026-11-30, M12's remainder: until then config.DEMO_STARTING_BALANCE stood beside
    it, read by the wallet, db and the weekly report while L0 read the file). Read like the exits (R162 a): the last
    good config while the file is unavailable; raises DemoConfigUnavailable with neither."""
    return float(get_demo_exit_config()["starting_balance"])


def state() -> dict:
    """The demo config's state for the Test tab: the file, the last good copy, and what demo's exits run on."""
    out = {"path": f"data/{_CONFIG_PATH.name}", "last_good_path": f"data/{_LAST_GOOD_PATH.name}"}
    try:
        cfg = get_demo_config()
        file = {"available": True, "cause": None, "keys": len(cfg)}
    except DemoConfigUnavailable as e:
        file = {"available": False, "cause": str(e), "keys": 0}
    try:
        _read(_LAST_GOOD_PATH)
        read_at = datetime.fromtimestamp(_LAST_GOOD_PATH.stat().st_mtime, UTC).isoformat()
        last_good = {"valid": True, "last_valid_read": read_at, "cause": None}
    except _Unreadable as e:
        last_good = {"valid": False, "last_valid_read": None, "cause": str(e)}
    exits = "file" if file["available"] else "last_good" if last_good["valid"] else "halted"
    return {**out, **file, "last_good": last_good, "exits": exits}


def set_demo_config(updates: dict, source: str = "settings") -> dict:
    """Write updates to demo_config.json atomically. Returns the full resulting config."""
    current = get_demo_config()
    updates = _upgraded(updates)
    from backend.config_types import refuse_wrong_types
    refuse_wrong_types(current, updates, _KEYS)          # nothing is written on a wrong kind (2026-12-18)
    for k in _KEYS:
        if k in updates:
            current[k] = updates[k]
    _write_atomic(current, source)
    logger.info(f"demo_config: saved to {_CONFIG_PATH}")
    return current


def ensure_config_exists() -> None:
    """At startup: a missing, unreadable or incomplete demo config is reported (log, CRITICAL mail once per cause),
    never created or completed from defaults (R162 a); a valid one refreshes the last good copy."""
    try:
        get_demo_config()                                 # the same cause as the gate's: one mail
    except DemoConfigUnavailable:
        pass


def _write_atomic(cfg: dict, source: str = "unknown") -> None:
    """Write config to a temp file then rename — prevents corrupt files on crash. Each key the write changes gets a
    config_changes row (2026-11-07, Job 2); a failed record is logged and never blocks the write."""
    try:
        old = json.loads(_CONFIG_PATH.read_text()) if _CONFIG_PATH.exists() else None
    except Exception:
        old = None                                   # unreadable: every key is new
    _CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=_CONFIG_PATH.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f, indent=2)
        os.replace(tmp, _CONFIG_PATH)
    except Exception:
        os.unlink(tmp)
        raise
    try:
        from backend.db import record_config_changes
        record_config_changes(_CONFIG_PATH.name, source, old, cfg)
    except Exception as e:
        logger.error(f"demo_config: config change not recorded — {e}")
