"""What the gate is told from outside: the news text, the analysts, the headlines, the put/call collection (2026-12-25, their first tests).

The layer asks whether an input is there and true. Each reader here is asked three things: does it take what the source gives, does it say so
when the source gives nothing, and can a value of another day pass for today's."""
import json
import types
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
import requests

import backend.db as db
from backend.data import fetcher_rss, fetcher_sentiment
from backend.data import l5_positioning_pcr_collector as col
from backend.sentiment import sentiment_prefetch as sp

# ── the news text ────────────────────────────────────────────────────────────


@pytest.fixture
def feeds(monkeypatch):
    """What each feed answers, by a word in its address; the others answer 404."""
    said, asked = {}, []

    def get(url, headers, timeout):
        asked.append(url)
        a = next((v for k, v in said.items() if k in url), None)
        if isinstance(a, Exception):
            raise a
        return types.SimpleNamespace(status_code=404 if a is None else 200, text=a or "")
    monkeypatch.setattr(sp.requests, "get", get)
    monkeypatch.setattr(sp.time, "sleep", lambda s: None)
    conn = db.get_db()
    conn.execute("DROP TABLE IF EXISTS sentiment_cache")
    conn.execute("DELETE FROM watchlist")
    conn.commit()
    conn.close()
    return types.SimpleNamespace(said=said, asked=asked)


def _dated(ticker, when):
    conn = db.get_db()
    conn.execute("UPDATE sentiment_cache SET fetched_at = ? WHERE ticker = ?", (when.isoformat(), ticker))
    conn.commit()
    conn.close()


def test_the_mornings_text_reaches_the_question(feeds):
    db.upsert_watchlist("DIS", "Communication")
    db.upsert_watchlist("WAB", "Industrials")
    feeds.said.update({"combined/DIS": "Disney news", "marketpulse": "x" * 4000, "stock/WAB": requests.exceptions.ReadTimeout("slow")})
    out = sp.run()
    assert (out["tickers"], out["success"], out["failed"]) == (2, 2, 0)
    assert len(feeds.asked) == 14 and all(u.startswith("https://r.jina.ai/https://") for u in feeds.asked)
    text = sp.get_combined_content("DIS")
    assert text.startswith("=== RSS Feeds (2 sources) ===\n[Seeking Alpha]\nDisney news\n\n[MarketWatch]\nxxx") and text.endswith("... [truncated]")
    assert sp.get_combined_content("WAB").startswith("=== RSS Feeds (1 sources) ===")                 # a feed that hangs costs its own text alone
    assert sp.get_combined_content("NVDA") == ""


def test_a_text_of_another_day_is_not_todays(feeds):
    """DIS, 2026-12-16: passed on "bullish RSS articles" fetched on 2026-10-12."""
    db.upsert_watchlist("DIS", "Communication")
    feeds.said["combined/DIS"] = "Disney: Skydance Is A Bullish Catalyst"
    sp.run()
    assert "Skydance" in sp.get_combined_content("DIS")
    for old in (timedelta(days=65), timedelta(days=1)):
        _dated("DIS", datetime.now(UTC) - old)
        assert sp.get_combined_content("DIS") == ""


def test_the_day_is_new_yorks_and_not_greenwichs(feeds, monkeypatch):
    db.upsert_watchlist("DIS", "Communication")
    feeds.said["combined/DIS"] = "news"
    sp.run()
    _dated("DIS", datetime(2026, 12, 28, 14, 35, tzinfo=UTC))

    class At(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 29, 1, 0, tzinfo=UTC).astimezone(tz)                            # eight in the evening of the 28th in New York
    monkeypatch.setattr(sp, "datetime", At)
    assert sp.get_combined_content("DIS") != ""


def test_nothing_to_fetch_and_nothing_fetched_are_said(feeds, monkeypatch):
    assert sp.run() == {"tickers": 0, "success": 0, "failed": 0}
    db.upsert_watchlist("DIS", "Communication")
    monkeypatch.setattr(sp, "_write_cache", lambda *a: (_ for _ in ()).throw(OSError("disk")))
    assert sp.run()["failed"] == 1
    monkeypatch.setattr(sp, "get_db", lambda: (_ for _ in ()).throw(OSError("gone")))
    assert sp._get_watchlist_tickers() == [] and sp.get_combined_content("DIS") == ""


# ── headlines and analysts ───────────────────────────────────────────────────

class Entry(dict):
    published_parsed = (2026, 12, 24, 13, 0, 0, 0, 0, 0)


def test_headlines_with_their_day_and_none_from_a_broken_feed(monkeypatch):
    feed = types.SimpleNamespace(bozo=0, entries=[Entry(title=f"t{i}", link="u") for i in range(7)], feed={"title": "Yahoo"})
    monkeypatch.setattr(fetcher_rss.feedparser, "parse", lambda url: feed)
    r = fetcher_rss.fetch_headlines("DIS")
    assert len(r) == 5 and r[0] == {"ticker": "DIS", "headline": "t0", "source": "Yahoo", "published_at": "2026-12-24T13:00:00+00:00", "url": "u"}
    feed.bozo, feed.entries, feed.bozo_exception = 1, [], "not xml"
    assert fetcher_rss.fetch_headlines("DIS") == []
    monkeypatch.setattr(fetcher_rss.feedparser, "parse", lambda url: 1 / 0)
    assert fetcher_rss.fetch_headlines("DIS") == []


def test_the_analysts_and_what_is_left_when_yahoo_is_silent(monkeypatch):
    recent = pd.Timestamp(datetime.now()) - pd.Timedelta(days=2)
    frame = pd.DataFrame({"Firm": ["F", "Old"], "FromGrade": ["Hold", "x"], "ToGrade": ["Buy", "y"], "Action": ["up", "z"], "currentPriceTarget": [float("nan"), 1.0]},
                         index=[recent, recent - pd.Timedelta(days=30)])
    info = {"longName": "Walt Disney", "shortPercentOfFloat": 0.02, "shortRatio": 1.4, "targetMeanPrice": 120.0, "currentPrice": 100.0,
            "recommendationMean": 1.9, "numberOfAnalystOpinions": 30}
    monkeypatch.setattr(fetcher_sentiment.yf, "Ticker", lambda t: types.SimpleNamespace(
        info=info, upgrades_downgrades=frame, news=[{"content": {"title": "A"}}, {"title": "B"}, {"content": {}}]))
    r = fetcher_sentiment.fetch_market_signals("DIS")
    assert (r["company_name"], r["analyst_label"], r["upside_pct"], r["analyst_count"], r["news_titles"]) == ("Walt Disney", "Buy", 20.0, 30, ["A", "B"])
    assert [(a["firm"], a["to"], a["target"]) for a in r["recent_analyst_actions"]] == [("F", "Buy", None)]
    assert [fetcher_sentiment._analyst_label(x) for x in (1.5, 2.5, 3.5, 4.5, 4.6)] == ["Strong Buy", "Buy", "Hold", "Underperform", "Sell"]

    class Silent:
        def __getattr__(self, name):
            raise ConnectionError(name)
    monkeypatch.setattr(fetcher_sentiment.yf, "Ticker", lambda t: Silent())
    r = fetcher_sentiment.fetch_market_signals("DIS")
    assert r["analyst_mean"] is None and r["analyst_count"] == 0 and r["news_titles"] == [] and r["company_name"] == "DIS"


# ── the evening's put/call collection ────────────────────────────────────────

def _chain(calls, puts):
    return types.SimpleNamespace(calls=pd.DataFrame({"openInterest": calls}), puts=pd.DataFrame({"openInterest": puts}))


def test_put_call_is_read_over_two_expiries_and_silence_is_none(monkeypatch):
    chains = {"e1": _chain([100, None], [50]), "e2": _chain([100], [50]), "e3": _chain([1], [999])}
    monkeypatch.setattr(col.yf, "Ticker", lambda t: types.SimpleNamespace(options=tuple(chains), option_chain=chains.get))
    assert col._fetch_pcr("DIS") == {"pcr": 0.5, "call_oi": 200, "put_oi": 100, "expiry_1": "e1", "expiry_2": "e2"}
    chains.update({"e1": _chain([0], [7]), "e2": _chain([0], [0])})
    assert col._fetch_pcr("DIS")["pcr"] == 99.0
    chains["e1"] = _chain([0], [0])
    assert col._fetch_pcr("DIS") is None
    monkeypatch.setattr(col.yf, "Ticker", lambda t: types.SimpleNamespace(options=()))
    assert col._fetch_pcr("DIS") is None
    monkeypatch.setattr(col.yf, "Ticker", lambda t: 1 / 0)
    assert col._fetch_pcr("DIS") is None


def test_the_vix_of_the_evening(monkeypatch):
    monkeypatch.setattr(col.yf, "download", lambda *a, **k: pd.DataFrame({"Close": [17.0, 31.5]}))
    assert col._fetch_vix() == 31.5
    monkeypatch.setattr(col.yf, "download", lambda *a, **k: pd.DataFrame())
    assert col._fetch_vix() is None
    monkeypatch.setattr(col.yf, "download", lambda *a, **k: 1 / 0)
    assert col._fetch_vix() is None


def test_an_evening_with_alpaca_alone_is_a_finished_one(tmp_path, monkeypatch):
    """The marker asked for yfinance's rows, so an evening without Yahoo was read as unfinished and CHECK 78 judged neither table."""
    monkeypatch.setattr(col, "get_sectors", lambda: {"S": {"tickers": ["DIS"]}})
    monkeypatch.setattr(col, "_fetch_vix", lambda: 31.0)
    monkeypatch.setattr(col, "_fetch_pcr", lambda t: None)
    alp = {"pcr": 0.4, "call_oi": 5, "put_oi": 2, "expiry_1": "e1", "expiry_2": "e2", "oi_date": "2026-12-28"}
    monkeypatch.setattr(col, "_fetch_pcr_alpaca", lambda t, d: alp)
    monkeypatch.setattr(col, "PCR_DONE_PATH", tmp_path / "done.json")
    out = col.collect_pcr_snapshot(today=date(2026, 12, 29))
    assert out["is_dislocation"] and json.loads((tmp_path / "done.json").read_text())["date"] == "2026-12-29"
    assert db.pcr_rows_by_day("2026-12-29") == {"yfinance": {}, "alpaca": {"2026-12-29": 1}}
    monkeypatch.setattr(col, "_fetch_pcr_alpaca", lambda t, d: None)
    (tmp_path / "done.json").unlink()
    col.collect_pcr_snapshot(today=date(2026, 12, 30))
    assert not (tmp_path / "done.json").exists()                                                       # nothing from either is a gap


def test_the_page_counts_the_source_that_decides(monkeypatch):
    """Yahoo's rows before Alpaca's first day, Alpaca's from it on: an evening Alpaca missed is a zero and not Yahoo's number."""
    import backend.routers.signals_router as sr
    monkeypatch.setattr(db, "pcr_rows_by_day", lambda since: {"yfinance": {"2026-11-20": 102, "2026-11-23": 102, "2026-11-24": 102}, "alpaca": {"2026-11-23": 98}})
    rows = {s["date"]: s["eod"]["pcr_rows"] for s in sr.get_market_window(days=(date.today() - date(2026, 11, 18)).days)["sessions"]}
    assert (rows["2026-11-20"], rows["2026-11-23"], rows["2026-11-24"]) == (102, 98, 0)
