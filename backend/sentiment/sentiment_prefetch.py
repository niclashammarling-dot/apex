"""
sentiment_prefetch.py — Morning pre-fetch of RSS sentiment data.

Runs once at market open via scheduler. Queries the watchlist table for all
active tickers, fetches RSS content via Jina Reader for each, and writes to
the sentiment_cache table in apex.db.

L4 SENTIMENT reads from this cache during the trading day: with yfinance's analysts, short
interest and headlines it is all Grok has to go by, since the call turns no search on
(backend/gate/l4_sentiment.py). A ticker that was not on the watchlist that morning has no text
of the day, and is asked about without it.

Pipeline:
  1. Query watchlist table for active tickers
  2. For each ticker: fetch RSS feeds via Jina Reader (requests)
  3. Write to sentiment_cache table
  4. Log summary

Note: Reddit was removed — Reddit API access requires commercial approval
(reddit.com/prefs/apps now redirects to Responsible Builder Policy), and
Jina is blocked by Reddit's network security.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import requests
from loguru import logger

from backend.db import get_db

# ── RSS feed registry ─────────────────────────────────────────────────────────
# Standard financial RSS feeds for sentiment expansion.
# {ticker} is interpolated where the feed supports ticker-specific content.
# Feeds without {ticker} provide general financial news as broader context.

RSS_FEEDS: list[dict] = [
    {
        "name":   "Seeking Alpha",
        "url":    "https://seekingalpha.com/api/sa/combined/{ticker}.xml",
        "ticker": True,
    },
    {
        "name":   "Benzinga",
        "url":    "https://www.benzinga.com/stock/{ticker}/feed",
        "ticker": True,
    },
    {
        "name":   "MarketWatch",
        "url":    "https://feeds.marketwatch.com/marketwatch/marketpulse/",
        "ticker": False,
    },
    {
        "name":   "Investopedia",
        "url":    "https://www.investopedia.com/feedbuilder/feed/getfeed/?feedName=rss_articles",
        "ticker": False,
    },
    {
        "name":   "CNBC Markets",
        "url":    "https://www.cnbc.com/id/20910258/device/rss/rss.html",
        "ticker": False,
    },
    {
        "name":   "Motley Fool",
        "url":    "https://www.fool.com/feeds/index.aspx?id=foolwatch&symbol={ticker}",
        "ticker": True,
    },
    {
        "name":   "Barrons",
        "url":    "https://www.barrons.com/real-time/feed/rss/market-news",
        "ticker": False,
    },
]

# Jina Reader base URL — converts any URL to clean readable text
JINA_BASE = "https://r.jina.ai/"

# Request settings
REQUEST_TIMEOUT = 10
REQUEST_DELAY   = 0.2   # seconds between requests — polite crawling
MAX_RSS_CHARS   = 3000  # max chars per RSS feed before truncation
MAX_TOTAL_CHARS = 15000 # max total pre-fetched content passed to Grok per ticker


# ── Database helpers ──────────────────────────────────────────────────────────

def _ensure_cache_table() -> None:
    conn = get_db()
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS sentiment_cache (
                ticker       TEXT PRIMARY KEY,
                fetched_at   TEXT NOT NULL,
                reddit_raw   TEXT DEFAULT '',
                rss_raw      TEXT DEFAULT '',
                feed_count   INTEGER DEFAULT 0,
                reddit_posts INTEGER DEFAULT 0
            )
        """)
        conn.commit()
    finally:
        conn.close()


def _get_watchlist_tickers() -> list[str]:
    try:
        conn = get_db()
        try:
            rows = conn.execute(
                "SELECT ticker FROM watchlist ORDER BY ticker"
            ).fetchall()
            return [row["ticker"] for row in rows]
        finally:
            conn.close()
    except Exception as e:
        logger.error(f"SentimentPrefetch: could not query watchlist: {e}")
        return []


def _write_cache(ticker: str, rss_raw: str, feed_count: int) -> None:
    now  = datetime.now(timezone.utc).isoformat()
    conn = get_db()
    try:
        conn.execute("""
            INSERT INTO sentiment_cache (ticker, fetched_at, reddit_raw, rss_raw, feed_count, reddit_posts)
            VALUES (?, ?, '', ?, ?, 0)
            ON CONFLICT(ticker) DO UPDATE SET
                fetched_at   = excluded.fetched_at,
                reddit_raw   = '',
                rss_raw      = excluded.rss_raw,
                feed_count   = excluded.feed_count,
                reddit_posts = 0
        """, (ticker, now, rss_raw, feed_count))
        conn.commit()
    finally:
        conn.close()


# ── RSS fetching ──────────────────────────────────────────────────────────────

def _fetch_rss_feed(feed: dict, ticker: str) -> str:
    url      = feed["url"].format(ticker=ticker) if feed["ticker"] else feed["url"]
    jina_url = JINA_BASE + url

    try:
        resp = requests.get(
            jina_url,
            headers={"Accept": "text/plain"},
            timeout=REQUEST_TIMEOUT,
        )
        if resp.status_code != 200:
            return ""

        text = resp.text.strip()
        if not text:
            return ""

        if len(text) > MAX_RSS_CHARS:
            text = text[:MAX_RSS_CHARS] + "... [truncated]"

        return f"[{feed['name']}]\n{text}"

    except Exception as e:
        logger.debug(f"SentimentPrefetch: RSS fetch failed ({feed['name']}, {ticker}): {e}")
        return ""


def _fetch_all_rss(ticker: str) -> tuple[str, int]:
    parts = []
    count = 0

    for feed in RSS_FEEDS:
        text = _fetch_rss_feed(feed, ticker)
        if text:
            parts.append(text)
            count += 1
        time.sleep(REQUEST_DELAY)

    combined = "\n\n".join(parts)
    if len(combined) > MAX_TOTAL_CHARS:
        combined = combined[:MAX_TOTAL_CHARS]

    return combined, count


# ── Public API ────────────────────────────────────────────────────────────────

def run() -> dict:
    """
    Run the full pre-fetch pipeline.
    Called by the scheduler at market open (Mon–Fri 9:30 AM ET).
    Returns summary dict with counts.
    """
    logger.info("SentimentPrefetch: starting morning pre-fetch")

    _ensure_cache_table()

    tickers = _get_watchlist_tickers()
    if not tickers:
        logger.warning("SentimentPrefetch: watchlist is empty — nothing to pre-fetch")
        return {"tickers": 0, "success": 0, "failed": 0}

    logger.info(f"SentimentPrefetch: fetching {len(tickers)} watchlist ticker(s)")

    success = failed = 0

    for i, ticker in enumerate(tickers, 1):
        try:
            logger.debug(f"SentimentPrefetch: [{i}/{len(tickers)}] {ticker}")

            rss_raw, feed_count = _fetch_all_rss(ticker)

            _write_cache(ticker, rss_raw, feed_count)
            success += 1

            logger.debug(f"SentimentPrefetch: {ticker} — RSS={feed_count} feeds")

        except Exception as e:
            logger.warning(f"SentimentPrefetch: failed for {ticker}: {e}")
            failed += 1

    summary = {
        "tickers": len(tickers),
        "success": success,
        "failed":  failed,
        "date":    date.today().isoformat(),
    }
    logger.info(
        f"SentimentPrefetch: complete — "
        f"{success}/{len(tickers)} tickers cached, {failed} failed"
    )
    return summary


def get_combined_content(ticker: str) -> str:
    """
    The ticker's RSS text of today, New York's day, as one string for the Grok prompt; empty when none was fetched today.

    Until 2026-12-25 whatever stood in the table was handed over, and the table keeps a name's text for as long as the name is off
    the watchlist: 88 of its 108 names held text older than the last session, sixteen of them from May. On 2026-12-16 Grok passed DIS
    at 0.65, high, on "bullish RSS articles on catalysts" that had been fetched on 2026-10-12.
    """
    try:
        conn = get_db()
        try:
            row = conn.execute("""
                SELECT rss_raw, feed_count, fetched_at
                FROM sentiment_cache
                WHERE ticker = ?
            """, (ticker,)).fetchone()
        finally:
            conn.close()
    except Exception as e:
        logger.debug(f"SentimentPrefetch: cache read failed for {ticker}: {e}")
        return ""

    if not row or not row["rss_raw"]:
        logger.debug(f"SentimentPrefetch: no cache for {ticker}")
        return ""
    ny = ZoneInfo("America/New_York")
    if datetime.fromisoformat(row["fetched_at"]).astimezone(ny).date() != datetime.now(ny).date():
        logger.debug(f"SentimentPrefetch: {ticker}'s text is of {row['fetched_at'][:10]}, not today's — left out")
        return ""

    return f"=== RSS Feeds ({row['feed_count']} sources) ===\n{row['rss_raw']}"
