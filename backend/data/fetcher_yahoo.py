"""
Yahoo Finance data fetcher.
Fetches OHLCV history per ticker and runs the Phase 2 signal engine.
"""
import math
from datetime import datetime, timedelta, timezone

import pandas as pd
import yfinance as yf
from loguru import logger

from backend.config import SPY_TICKER
from backend.data import daily_bars
from backend.data.daily_bars import whole
from backend.db import get_rolling_win_rate
from backend.regime.regime_bayes import load_regime_state
from backend.signals import (
    aggregator,
    ev_kelly,
    momentum,
    relative_strength,
    trend,
    volume,
)
from backend.ticker_config import polled_sectors

# --------------------------------------------------------------------------- #
#  Consecutive data-gap tracker (process-lifetime; resets on success)          #
# --------------------------------------------------------------------------- #

_HISTORY_FAIL_THRESHOLD = 3
_ROWS = 90                                    # sessions a score is reckoned from, as Yahoo's period="90d" gives them
_CALENDAR_DAYS = timedelta(days=140)          # and the calendar days that hold them, a week's holidays to spare
_history_fail_count: dict[str, int] = {}


# --------------------------------------------------------------------------- #
#  SPY regime — fetched once per poll cycle, shared across all tickers         #
# --------------------------------------------------------------------------- #

def _spy_data(given: pd.DataFrame | None = None) -> dict:
    """
    SPY once per cycle, from `given` or asked for at Yahoo.  Returns:
      regime        — +0.03 if SPY > MA50, -0.03 below, 0.0 on error
      return_20d    — 20-day price return (for relative-strength scoring)
    """
    try:
        df = whole(yf.Ticker(SPY_TICKER).history(period="70d", auto_adjust=True) if given is None else given.iloc[-70:], SPY_TICKER).bars
        if df.empty or len(df) < 50:
            return {"regime": 0.0, "return_20d": 0.0}
        close  = df["Close"].dropna()
        price  = float(close.iloc[-1])
        ma50   = float(close.rolling(50).mean().iloc[-1])
        regime = 0.03 if price > ma50 else -0.03
        ret20  = float(close.iloc[-1] / close.iloc[-20] - 1) if len(close) >= 20 else 0.0
        logger.debug(
            f"SPY regime: {'bullish' if regime > 0 else 'bearish'} "
            f"(price={price:.2f}, MA50={ma50:.2f}, 20d_ret={ret20:.3f})"
        )
        return {"regime": regime, "return_20d": ret20}
    except Exception as e:
        logger.warning(f"SPY data fetch failed: {e}")
        return {"regime": 0.0, "return_20d": 0.0}


def _etf_regime(etf_ticker: str, given: pd.DataFrame | None = None) -> float:
    """
    Returns a signal multiplier based on whether the sector ETF is above its 20d MA.
    1.0 = ETF in uptrend (no penalty), 0.85 = ETF in downtrend (15% score penalty).
    """
    try:
        df = whole(yf.Ticker(etf_ticker).history(period="30d", auto_adjust=True) if given is None else given.iloc[-30:], etf_ticker).bars
        close = df["Close"].dropna() if not df.empty else df       # an empty last close read as under the average for every sector (2026-12-23, 14:15)
        if len(close) < 20:
            return 1.0
        price = float(close.iloc[-1])
        ma20  = float(close.rolling(20).mean().iloc[-1])
        mult  = 1.0 if price >= ma20 else 0.85
        logger.debug(f"{etf_ticker} ETF regime: {'up' if mult == 1.0 else 'down'} (price={price:.2f}, MA20={ma20:.2f})")
        return mult
    except Exception as e:
        logger.warning(f"ETF regime fetch failed for {etf_ticker}: {e}")
        return 1.0


# --------------------------------------------------------------------------- #
#  Per-ticker signal computation                                                #
# --------------------------------------------------------------------------- #

def _score_ticker(
    symbol: str,
    sector: str,
    spy_regime: float,
    spy_return_20d: float,
    rolling_win_rate: float | None,
    etf_mult: float = 1.0,
    poll_ts: str | None = None,
    regime_state: str = "neutral",
    given: pd.DataFrame | None = None,
    quiet: bool = False,
) -> dict | None:
    """One name's row. `given`: its series where it does not come from Yahoo (_from_alpaca). `quiet`: no line in the log (two_sources)."""
    try:
        series = whole(yf.Ticker(symbol).history(period="90d", auto_adjust=True) if given is None else given, symbol)
        df = series.bars
        # Need 55 bars: MA50(50) + a few extra to avoid edge NaNs
        if df.empty or len(df) < 55:
            rows = len(df)
            if given is not None:                                # a member listed this quarter: no fault of the source, and nothing to mail
                logger.info(f"{symbol}: {rows} sessions, too few for a score")
                return None
            _history_fail_count[symbol] = _history_fail_count.get(symbol, 0) + 1
            consecutive = _history_fail_count[symbol]
            logger.warning(f"{symbol}: insufficient history ({rows} rows) — consecutive failures: {consecutive}")
            if consecutive == _HISTORY_FAIL_THRESHOLD:
                from backend.alerts import alert_ticker_data_gap
                alert_ticker_data_gap(symbol, sector, consecutive, rows)
            return None

        mom = momentum.compute(df)
        if mom.get("rsi_blocked"):
            logger.debug(f"{symbol}: RSI {mom['rsi']:.1f} >= 80 — blocked")
            return None
        vol = volume.compute(df)
        trd = trend.compute(df)
        rs  = relative_strength.compute(df, spy_return_20d)

        # ATR(14) as % of price — used for dynamic Kelly stop-loss floor
        atr_raw = (df["High"] - df["Low"]).rolling(14).mean().iloc[-1]
        if mom["price"] and not math.isnan(atr_raw):
            atr_pct = float(atr_raw / mom["price"])
        else:
            atr_pct = 0.0

        evk = ev_kelly.compute(spy_regime, rolling_win_rate, atr_pct=atr_pct)
        score = aggregator.compute(
            mom["momentum_score"],
            vol["volume_score"],
            trd["trend_score"],
            rs["rs_score"],
            regime_state=regime_state,
        )

        # Sector ETF regime: down-weight score if ETF is below its 20d MA
        score = round(min(max(score * etf_mult, 0.0), 1.0), 4)

        # Scale position size by signal strength.
        # Signals near the threshold get ~65% of base Kelly;
        # high-conviction signals (0.90+) get the full amount.
        kelly_scaled = round(evk["kelly_size"] * min(1.0, max(0.5, score)), 4)

        logger.log(
            "DEBUG" if quiet else "INFO",
            f"{symbol} [{sector}] "
            f"score={score:.3f}  "
            f"mom={mom['momentum_score']:.3f}  "
            f"vol={vol['volume_score']:.3f}  "
            f"ev={evk['ev_norm']:.3f}  "
            f"trend={trd['trend_score']:.3f}  "
            f"rs={rs['rs_score']:.3f}  "
            f"rsi={mom['rsi']:.1f}  "
            f"p_win={evk['p_win']:.2f}  "
            f"atr={atr_pct:.3f}  "
            f"kelly={kelly_scaled:.4f}  "
            f"etf_mult={etf_mult:.2f}"
        )

        _history_fail_count.pop(symbol, None)
        # The newest daily bar's own date, in exchange time (Finding 1, 2026-10-10):
        # the gate requires this session's bar. In session yfinance's last row is the
        # forming bar for today; before the open it is the prior session's.
        last_bar = df.index[-1]
        if getattr(last_bar, "tzinfo", None) is not None:
            last_bar = last_bar.tz_convert("America/New_York")
        return {
            "timestamp":         poll_ts or datetime.now(timezone.utc).isoformat(),
            "bar_date":          last_bar.date().isoformat(),
            "bars_put_back":     series.put_back,         # finished sessions Yahoo had no close for, laid in from Alpaca (2026-12-23)
            "bars_lacking":      series.lacking,          # and those neither gave: the score is reckoned without them
            "ticker":            symbol,
            "sector":            sector,
            # momentum
            "price":             mom["price"],
            "ma20":              mom["ma20"],
            "rsi":               mom["rsi"],
            "momentum_score":    mom["momentum_score"],
            # volume
            "volume":            vol["volume"],
            "volume_ratio":      vol["volume_ratio"],
            "volume_score":      vol["volume_score"],
            # ev/kelly
            "ev":                evk["ev"],
            "kelly_size":        kelly_scaled,
            "atr_pct":           evk["atr_pct"],
            # trend (MACD + MA50)
            "trend_score":       trd["trend_score"],
            "ma50":              trd["ma50"],
            # relative strength vs SPY
            "rs_score":          rs["rs_score"],
            "ticker_return_20d": rs["ticker_return_20d"],
            "excess_return":     rs["excess_return"],
            # aggregate
            "signal_score":      score,
        }

    except Exception as e:
        logger.error(f"{symbol}: scoring failed — {e}")
        return None


# --------------------------------------------------------------------------- #
#  Public API                                                                   #
# --------------------------------------------------------------------------- #

def _from_alpaca(names: list[str], otherwise: str) -> dict[str, pd.DataFrame]:
    """The series of `names` from Alpaca in one question, each cut to the length Yahoo gives. A name without the bar of the session that is
    due is left out, and all of them when the question fails; `otherwise` says in the log what happens to those. The day's first poll begins
    before Alpaca has the session's bar and waits for it: without it the added names had no row at demo's first gate, and one poll in some 27
    without them is under the 99 in 100 that lets demo's list grow (two_sources.came)."""
    if not names:
        return {}
    daily_bars.await_first()
    due = daily_bars.newest_due()
    try:
        got = daily_bars.bars(names, due - _CALENDAR_DAYS)
    except Exception as e:  # noqa: BLE001 — any failure of the source is the same to the poll, and is said with its cause
        logger.warning(f"poll: no bars from Alpaca for {len(names)} names, {otherwise} — {type(e).__name__}: {e}")
        return {}
    fresh = {t: df.iloc[-_ROWS:] for t, df in got.items() if daily_bars.days(df)[-1] == due}
    if len(fresh) < len(names):
        gone = [t for t in names if t not in fresh]
        logger.warning(f"poll: {len(gone)} of {len(names)} names without a bar of {due} at Alpaca, {otherwise}: {gone[:8]}")
    return fresh


def roster() -> set[str]:
    """Our own names, whichever book may buy them."""
    from backend.ticker_config import get_sectors
    return {t for cfg in get_sectors().values() for t in cfg["tickers"]}


def score(polled: dict, frames: dict[str, pd.DataFrame], ours: set[str], poll_ts: str, given_only: bool = False) -> list[dict]:
    """Every polled name's row: from `frames` where it holds the name, its fund or SPY, else asked for at Yahoo, one question a name. A name
    outside `ours` is never asked for at Yahoo, whose address live lives on: without a frame it has no row this poll, so the gate has nothing
    fresh on it and the book buys from the rest. `given_only`: nothing is asked for (two_sources)."""
    if given_only:
        polled = {s: {**c, "tickers": [t for t in c["tickers"] if t in frames]} for s, c in polled.items() if c["etf"] in frames}
    spy, rolling_win_rate, regime_state = _spy_data(frames.get(SPY_TICKER)), get_rolling_win_rate(), load_regime_state()
    out = []
    for sector_name, cfg in polled.items():
        etf_mult = _etf_regime(cfg["etf"], frames.get(cfg["etf"]))
        for symbol in cfg["tickers"]:
            if symbol not in ours and symbol not in frames:
                continue
            row = _score_ticker(symbol, sector_name, spy["regime"], spy["return_20d"], rolling_win_rate, etf_mult,
                                poll_ts=poll_ts, regime_state=regime_state, given=frames.get(symbol), quiet=given_only)
            if row:
                out.append(row)
    return out


def fetch_all_sectors(came: set[str] | None = None) -> list[dict]:
    """Fetch every configured sector. Called by the scheduler. All of a poll's rows share its timestamp, so that comparisons over time hold.
    `came` is filled with the added names whose series came: a name may come and still have no row, by a rule of the score's own (RSI 80)."""
    from backend import config
    poll_ts = datetime.now(timezone.utc).isoformat()
    polled, ours = polled_sectors(), roster()                    # open in at least one book (R220 b); one score for both
    added = [t for cfg in polled.values() for t in cfg["tickers"] if t not in ours]
    if config.PRICE_SOURCE_FIRST == "alpaca":
        own = [SPY_TICKER, *dict.fromkeys(cfg["etf"] for cfg in polled.values()), *(t for cfg in polled.values() for t in cfg["tickers"] if t in ours)]
        frames = {**_from_alpaca(own, "asked for at Yahoo"), **_from_alpaca(added, "not scored")}
    else:
        frames = _from_alpaca(added, "not scored")
    if came is not None:
        came.update(t for t in added if t in frames)
    all_signals = score(polled, frames, ours, poll_ts)
    lacked = [r for r in all_signals if r.get("bars_put_back") or r.get("bars_lacking")]
    if lacked:
        logger.warning(f"poll: {len(lacked)} of {len(all_signals)} series lacked a finished session at Yahoo; "
                       f"{sum(not r.get('bars_lacking') for r in lacked)} made whole from Alpaca")
    return all_signals
