"""What is written about a name, by day: Yahoo Finance's headlines and Seeking Alpha's news and articles.

Read when L4 SENTIMENT asks (backend/gate/l4_sentiment.py), both in about a second. Until 2026-12-25 a morning job fetched seven feeds for the
names in recovery, which are seldom the names the gate asks about: of 486 questions since 2026-10-07, 31 had a text of the same day and the
middle one's was eleven days old. Six of the seven said nothing of the name: MarketWatch's feed ended on 2025-07-03, Motley Fool's took no
notice of the name, CNBC's is the economy's, and Barrons, Benzinga and Investopedia answered with an error page. The headlines asked of
yfinance beside them never came (0 of 486). (vault 2026-12-25-apex-what-the-sentiment-lock-was-really-asked.md)
"""
from __future__ import annotations

from calendar import timegm
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import feedparser
import httpx
from loguru import logger

from backend.config import RSS_URL_TEMPLATE

FEEDS = {"yahoo": RSS_URL_TEMPLATE, "seeking_alpha": "https://seekingalpha.com/api/sa/combined/{ticker}.xml"}
NEWS_DAYS    = 14          # as the analysts' grade changes beside them (fetcher_sentiment)
NEWS_MOST    = 15          # titles taken of one feed, the newest
FEED_TIMEOUT = 10          # seconds; the gate waits for it


def dated_titles(feed: str, ticker: str, now: datetime | None = None) -> list[str] | None:
    """`feed`'s titles on `ticker` of the last NEWS_DAYS, "2026-12-24 Title", the newest first and dated by New York's day. An empty list is a
    feed that has written nothing; None is one that did not answer, or answered with something else than a feed."""
    now = now or datetime.now(UTC)
    try:
        r = httpx.get(FEEDS[feed].format(ticker=ticker), headers={"User-Agent": "Mozilla/5.0"}, timeout=FEED_TIMEOUT, follow_redirects=True)
        r.raise_for_status()
        got = feedparser.parse(r.content)
    except Exception as e:
        logger.warning(f"NEWS [{ticker}]: {feed} did not answer — {type(e).__name__}: {e}")
        return None
    if not got.version:
        logger.warning(f"NEWS [{ticker}]: {feed} answered with something else than a feed ({r.headers.get('content-type')})")
        return None
    dated = []
    for e in got.entries:
        at = e.get("published_parsed")
        if at and e.get("title"):
            at = datetime.fromtimestamp(timegm(at), UTC)
            if at >= now - timedelta(days=NEWS_DAYS):
                dated.append((at, " ".join(e["title"].split())))
    dated.sort(reverse=True)
    return [f"{at.astimezone(ZoneInfo('America/New_York')).date().isoformat()} {title}" for at, title in dated[:NEWS_MOST]]
