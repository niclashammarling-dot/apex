"""
Live config manager — reads/writes data/live_config.json at runtime.

This lets the Promote feature update live thresholds without restarting
the server or editing .env.

One value per live fact (M12, R090 a ruled 2026-11-17, built 2026-11-21): the file is the only source. A missing or
unreadable file raises LiveConfigUnavailable: live entries halt with the cause on the gate_cycles row, a CRITICAL
mail goes out once per cause, open positions keep their broker legs and stored levels, and nothing is written over
the file (the operator restores it). Until 2026-11-21 a missing file traded silently on config.py defaults and a
corrupt one was written over with them; 11 of 27 keys differ from the file (starting balance 100000 vs 10000, stop
0.04 vs 0.06, TP 0.12 vs 0.06; vault raw/notes/2026-11/2026-11-16-apex-live-facts-with-more-than-one-value.md).
A file that lacks a runtime key, or holds null for one, is unavailable in the same way (R150 b, ruled 2026-11-28; vault
raw/notes/2026-11/2026-11-28-apex-get-config-readers-money-path-scope.md): until then get_live_config() returned the
keys present, and the .get() readers on the money path fell to a second value without a word (L3/L4/L6 to the DEMO_
constants, L1's VIX maximum to 25.0 against the file's 30, the exit pass's time stop and ratchet off). Every reader
subscripts, so no default stands anywhere for a key the file must give.

Usage:
    from backend.live_config import get_live_config, set_live_config
"""
import json
import os
import tempfile
from pathlib import Path

from loguru import logger

_CONFIG_PATH = Path(__file__).parent.parent / "data" / "live_config.json"

# Keys that can be overridden at runtime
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
    "live_account_since",
]


class LiveConfigUnavailable(RuntimeError):
    """data/live_config.json is missing or unreadable (R090 a): live entries halt until it is restored."""


_alerted: set[str] = set()


def _unavailable(cause: str) -> LiveConfigUnavailable:
    """Log every time, mail once per cause per process (the gate asks every cycle)."""
    logger.error(f"live_config: {cause} — live entries halt until the file is restored (R090 a); nothing written")
    if cause not in _alerted:
        _alerted.add(cause)
        try:
            from backend.alerts import alert_live_config_unavailable
            alert_live_config_unavailable(cause)
        except Exception as e:
            logger.warning(f"live_config: alert not sent — {e}")
    return LiveConfigUnavailable(cause)


_warned_legacy = False


def _upgraded(stored: dict) -> dict:
    """The stored or posted keys under their derived names (phase 3 part a: read the old name for one release, write
    the new one). The first fallback is logged once per process."""
    global _warned_legacy
    from backend.gate.lock_codes import has_legacy_keys, upgrade_keys
    if has_legacy_keys(stored) and not _warned_legacy:
        _warned_legacy = True
        logger.warning("live_config: pre-phase-3 key names read and upgraded; the next save writes the derived names")
    return upgrade_keys(stored)


def missing_keys(stored: dict) -> list[str]:
    """The runtime keys a stored config gives no value for (absent or null), in _KEYS order."""
    return [k for k in _KEYS if stored.get(k) is None]


def get_live_config() -> dict:
    """The live config: the file's values for every runtime key (one source per fact; module docstring).
    Raises LiveConfigUnavailable when the file is missing, unreadable, or gives no value for a runtime key."""
    if not _CONFIG_PATH.exists():
        raise _unavailable(f"{_CONFIG_PATH.name} missing")
    try:
        with open(_CONFIG_PATH) as f:
            stored = _upgraded(json.load(f))
    except Exception as e:
        raise _unavailable(f"{_CONFIG_PATH.name} unreadable: {str(e)[:80]}")
    missing = missing_keys(stored)
    if missing:
        raise _unavailable(f"{_CONFIG_PATH.name} has no value for {', '.join(missing)}")
    return {k: stored[k] for k in _KEYS}


def set_live_config(updates: dict, source: str = "settings") -> dict:
    """Write updates to live_config.json atomically. Returns the full resulting config."""
    current = get_live_config()
    updates = _upgraded(updates)
    from backend.config_types import ConfigTypeError, refuse_wrong_types
    refuse_wrong_types(current, updates, _KEYS)          # nothing is written on a wrong kind (2026-12-18)
    if updates.get("l1_eligibility_position_open_count", 1) != 1:
        # One bracket a name rests at the broker and live_trades refuses a second open row: a second trade in a name is its own build.
        raise ConfigTypeError("l1_eligibility_position_open_count: live holds one trade a name (S23 is demo's; live's form is not built)")
    if not updates.get("l3_score_threshold_on", True):
        # Without a bar a book asks in its order and stops at its last place; live's runner asks everybody over the bar at once.
        raise ConfigTypeError("l3_score_threshold_on: live has a bar (S29's entries are demo's; live's form is not built)")
    if not updates.get("l5_positioning_leading_price", True):
        raise ConfigTypeError("l5_positioning_leading_price: live's L5 judges the price until live gets a ruling of its own (S29's entries are demo's)")
    if updates.get("names_added_count"):
        raise ConfigTypeError("names_added_count: live buys the roster's names (the longer list is demo's, S37; live's has no ruling)")
    if updates.get("report_hold_days"):
        # Live's target and stop rest at the broker as one order: holding back is taking the target away and leaving the stop, a build of its own.
        raise ConfigTypeError("report_hold_days: live sells by its own exits (held past a report is demo's, R241; live's form is not built)")
    for k in _KEYS:
        if k in updates:
            current[k] = updates[k]
    _write_atomic(current, source)
    logger.info(f"live_config: saved to {_CONFIG_PATH}")
    return current


def ensure_config_exists() -> None:
    """At startup: a missing, unreadable or incomplete live config is reported (log, CRITICAL mail once per cause),
    never created or completed from defaults (R090 a, R150 b)."""
    try:
        get_live_config()                                 # the same cause as the gate's: one mail
    except LiveConfigUnavailable:
        pass


def _write_atomic(cfg: dict, source: str = "unknown") -> None:
    """Write config to a temp file then rename — prevents corrupt files on crash. Each key the write changes gets a
    config_changes row (2026-11-07, Job 2); a failed record is logged and never blocks the write."""
    try:
        old = json.loads(_CONFIG_PATH.read_text()) if _CONFIG_PATH.exists() else None
    except (OSError, ValueError):
        old = None                                   # unreadable (the corrupt-reset path): every key is new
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
        logger.error(f"live_config: config change not recorded — {e}")


# Settings that must never be promoted from demo — account-size specific.
# starting_balance: each book's own denominator (10,000 in both since 2026-12-28; demo 2,000 and live 100,000 before)
# (l0_portfolio_loss_cap_max left both config files on 2026-11-21, R111 a: the cap is L0's share of equity in both
#  books, so no dollar cap is configured to leak.)
# The eight below are demo's experiments: each reaches live by its own ruling, when twenty closed demo trades have behaved
# (R223 a), never with a button that copies everything.
_PROMOTE_EXCLUDE = {"starting_balance", "l1_eligibility_regime_on", "l1_eligibility_market_trend_size", "sectors_opened",
                    "l1_eligibility_position_open_count", "l3_score_threshold_on", "l5_positioning_leading_price", "names_added_count",
                    "report_hold_days"}


def own_ruling() -> set[str]:
    """The keys the Promote button leaves alone: those above, and every key demo's list says the books differ on
    (data/config_book_differences.json). Until 2026-12-27 the button left the first alone and took the rest: four of the eleven keys of demo's
    new form (fourteen places, a sector's cap of 0.5, the sentiment's and the score's limits), half a form nobody had tried. Raises when
    the list cannot be read: then nothing is promoted."""
    from backend.demo_list import LIST
    return _PROMOTE_EXCLUDE | set(json.loads(LIST.read_text(encoding="utf-8"))["differences"])


def demo_thresholds() -> dict:
    """Demo's values the Promote button may take into live: none that own_ruling() names."""
    from backend.demo_config import get_demo_config
    held = _PROMOTE_EXCLUDE | own_ruling()
    return {k: v for k, v in get_demo_config().items() if k not in held}
