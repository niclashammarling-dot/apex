"""A book's own values on the engine's keywords, for the page's backtest (2026-12-27; vault apex Friday 12-25 order, Inkommet 8).

A field left empty on the page ran on demo's numbers of May 2026 (backend/backtest/historical.py): a target of 6 %, a stop of 5 %, a score of
0.70, four positions, a sale after 40 days, with "default" written in it in grey. It takes the chosen book's own value now, read from its
file when the run starts, and the page writes that value in the field. An archived analysis still gets May's.
"""
import math

FIELDS = ("take_profit_pct", "stop_loss_pct", "time_stop_days", "l3_score_threshold_min")          # those the page has a field for
# What the book does and the engine does not, said beside the form so that a run is not read as the book.
UNLIKE = {"live": "The engine asks neither the options, the news nor Claude.",
          "demo": "The engine picks by score where demo buys in its own order, buys at full size under SPY's average, and asks neither the options, the news nor Claude."}


def _config(book: str) -> dict:
    from backend.demo_config import get_demo_config
    from backend.live_config import get_live_config
    return {"demo": get_demo_config, "live": get_live_config}[book]()


def engine_values(cfg: dict) -> dict:
    """The keywords of engine_fast.run that a book's file says something of. A book without a bar asks of every name, whatever its score."""
    return {"take_profit_pct": cfg["take_profit_pct"], "stop_loss_pct": cfg["stop_loss_pct"], "time_stop_days": cfg["max_hold_days"],
            "l3_score_threshold_min": cfg["l3_score_threshold_min"] if cfg["l3_score_threshold_on"] else 0.0,
            "profit_lock_trigger_pct": cfg["profit_lock_trigger_pct"], "profit_lock_trail_pct": cfg["profit_lock_trail_pct"],
            "l2_risk_max_positions_count": cfg["l2_risk_max_positions_count"], "l2_risk_sector_cap_max": cfg["l2_risk_sector_cap_max"],
            "size_fixed": cfg["max_position_size"], "l1_eligibility_vix_max": cfg["l1_eligibility_vix_max"],
            "sl_cooldown_days": math.ceil(cfg["l1_eligibility_exit_cooloff_hours"] / 24),
            "tp_cooldown_days": math.ceil(cfg["l1_eligibility_exit_cooloff_win_hours"] / 24),
            "l1_eligibility_macro_pre_event_penalty": cfg["l1_eligibility_macro_pre_event_penalty"],
            "l2_risk_etf_penalty": cfg["l2_risk_etf_penalty"] or None, "l2_risk_etf_floor": cfg["l2_risk_etf_floor"],
            "regime_layer": cfg["l1_eligibility_regime_on"]}


def for_run(book: str, given: dict) -> dict:
    """The book's values with those the page gave in their place."""
    return engine_values(_config(book)) | {k: v for k, v in given.items() if v is not None}


def page(book: str) -> dict:
    """What stands in the page's empty fields, what a run of this book leaves out, and the last day it may be asked to: from 2026-12-28 the
    form's own end, today, is a day no test may read (backend/backtest/unread.py), and a run as the page opened was refused."""
    from backend.backtest import unread
    values = engine_values(_config(book))
    return {"book": book, "fields": {k: values[k] for k in FIELDS}, "unlike": UNLIKE[book], "until": unread.until()}
