"""What has happened to a company, piece by piece and dated to the minute: Alpaca's news (fiscal.ai), with the key the broker's account has.

Read with the two feeds of fetcher_rss, for the sentiment lock's question (its titles) and for the news judged piece by piece beside it (its
titles and sentences). Measured 2026-12-25 on forty names: a
piece about the company itself for 38 of them within fourteen days, 81 of 100 titles name the company, against 51 of Yahoo Finance's and 71 of
Seeking Alpha's (vault 2026-12-25-apex-s55-is-the-talk-about-a-company-a-signal-preregistration.md § Result). Each piece is a title, one
sentence and the article it comes from. The archive begins 2026-04-29.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from backend.data.fetcher_rss import FEED_TIMEOUT, NEWS_DAYS, NEWS_MOST

URL = "https://data.alpaca.markets/v1beta1/news"


def company_news(ticker: str, now: datetime | None = None) -> list[tuple[str, str, str]] | None:
    """(New York's day, title, sentence) of each piece on `ticker` in the last NEWS_DAYS, the newest first. An empty list is a company nothing was
    written of; None is a source that did not answer."""
    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
    now = now or datetime.now(UTC)
    try:
        r = httpx.get(URL, params={"symbols": ticker.replace("-", "."), "start": (now - timedelta(days=NEWS_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": NEWS_MOST, "sort": "desc", "include_content": "false"},
                      headers={"APCA-API-KEY-ID": ALPACA_API_KEY, "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY}, timeout=FEED_TIMEOUT)
        r.raise_for_status()
        got = r.json()["news"]
        return [(datetime.fromisoformat(x["created_at"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date().isoformat(), " ".join(x["headline"].split()), " ".join((x.get("summary") or "").split()))
                for x in got]
    except Exception as e:
        logger.warning(f"NEWS [{ticker}]: alpaca did not answer — {type(e).__name__}: {e}")
        return None
