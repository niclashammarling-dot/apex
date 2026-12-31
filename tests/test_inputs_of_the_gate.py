"""What the gate is told from outside: the titles, the analysts, the put/call collection (2026-12-25, their first tests).

The layer asks whether an input is there and true. Each reader here is asked three things: does it take what the source gives, does it say so
when the source gives nothing, and can a value of another day pass for today's."""
import json
import types
from datetime import UTC, date, datetime, timedelta
from email.utils import format_datetime

import httpx
import pandas as pd
import pytest

import backend.db as db
from backend.data import fetcher_rss, fetcher_sentiment
from backend.data import l5_positioning_pcr_collector as col

# ── titles and analysts ───────────────────────────────────────────────────

RSS = """<?xml version="1.0"?><rss version="2.0"><channel><title>Yahoo</title>{}</channel></rss>"""


def _item(title, at):
    return f"<item><title>{title}</title><pubDate>{format_datetime(at)}</pubDate></item>"


@pytest.fixture
def feeds(monkeypatch):
    """What a feed answers, by a word in its address: a text, a status or a fault."""
    said, asked = {}, []

    def get(url, headers, timeout, follow_redirects):
        asked.append(url)
        a = next(v for k, v in said.items() if k in url)
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a if isinstance(a, int) else 200, request=httpx.Request("GET", url), text="" if isinstance(a, int) else a, headers={"content-type": "text/xml"})
    monkeypatch.setattr(fetcher_rss.httpx, "get", get)
    return types.SimpleNamespace(said=said, asked=asked)


def test_a_title_comes_with_its_day_in_new_york_and_the_newest_first(feeds):
    now = datetime(2026, 12, 28, 15, 0, tzinfo=UTC)
    feeds.said["yahoo"] = RSS.format(_item("Older   news", now - timedelta(days=3)) + _item("Late last evening", datetime(2026, 12, 28, 2, 0, tzinfo=UTC))
                                     + _item("Too old", now - timedelta(days=15)) + "<item><title>No day</title></item>")
    assert fetcher_rss.dated_titles("yahoo", "DIS", now) == ["2026-12-27 Late last evening", "2026-12-25 Older news"]
    assert "s=DIS&" in feeds.asked[0]
    feeds.said["yahoo"] = RSS.format("".join(_item(f"t{i}", now - timedelta(hours=i)) for i in range(20)))
    got = fetcher_rss.dated_titles("yahoo", "DIS", now)
    assert len(got) == fetcher_rss.NEWS_MOST and got[0].endswith("t0")


def test_a_feed_that_is_silent_is_not_one_that_did_not_answer(feeds):
    """An error page counted as one of "4 sources" until 2026-12-25: Barrons 401, Benzinga's bot check, Investopedia 404."""
    feeds.said["seekingalpha"] = RSS.format("")
    assert fetcher_rss.dated_titles("seeking_alpha", "DIS") == []
    for broken in ("<html><title>Just a moment...</title>Performing security verification</html>", 401, httpx.ConnectTimeout("slow")):
        feeds.said["seekingalpha"] = broken
        assert fetcher_rss.dated_titles("seeking_alpha", "DIS") is None


def test_the_analysts_and_what_is_left_when_yahoo_is_silent(monkeypatch):
    recent = pd.Timestamp(datetime.now()) - pd.Timedelta(days=2)
    frame = pd.DataFrame({"Firm": ["F", "Old"], "FromGrade": ["Hold", "x"], "ToGrade": ["Buy", "y"], "Action": ["up", "z"], "currentPriceTarget": [float("nan"), 1.0]},
                         index=[recent, recent - pd.Timedelta(days=30)])
    info = {"longName": "Walt Disney", "shortPercentOfFloat": 0.02, "shortRatio": 1.4, "targetMeanPrice": 120.0, "currentPrice": 100.0,
            "recommendationMean": 1.9, "numberOfAnalystOpinions": 30}
    monkeypatch.setattr(fetcher_sentiment.yf, "Ticker", lambda t: types.SimpleNamespace(
        info=info, upgrades_downgrades=frame))
    r = fetcher_sentiment.fetch_market_signals("DIS")
    assert (r["company_name"], r["analyst_label"], r["upside_pct"], r["analyst_count"]) == ("Walt Disney", "Buy", 20.0, 30)
    assert [(a["firm"], a["to"], a["target"]) for a in r["recent_analyst_actions"]] == [("F", "Buy", None)]
    assert [fetcher_sentiment._analyst_label(x) for x in (1.5, 2.5, 3.5, 4.5, 4.6)] == ["Strong Buy", "Buy", "Hold", "Underperform", "Sell"]

    class Silent:
        def __getattr__(self, name):
            raise ConnectionError(name)
    monkeypatch.setattr(fetcher_sentiment, "_WAIT_S", 0)
    monkeypatch.setattr(fetcher_sentiment, "_last_whole", {})
    monkeypatch.setattr(fetcher_sentiment.yf, "Ticker", lambda t: Silent())
    r = fetcher_sentiment.fetch_market_signals("DIS")
    assert r["analyst_mean"] is None and r["analyst_count"] is None and r["company_name"] == "DIS"


def test_a_refused_call_is_asked_again_and_the_days_last_whole_answer_stands_in(monkeypatch):
    """2026-12-28: HTTP 401 for one call in five. yfinance raises, or gives the half without the analysts, or an empty table of grades."""
    whole = {"longName": "Axon", "numberOfAnalystOpinions": 20, "recommendationMean": 1.7, "shortPercentOfFloat": 0.0889}
    grades = pd.DataFrame({"Firm": ["F"], "FromGrade": ["Hold"], "ToGrade": ["Buy"], "Action": ["up"], "currentPriceTarget": [1.0]}, index=[pd.Timestamp.now()])
    answers, asked, said = [], [], []

    class Yahoo:
        def __init__(self, t):
            pass

        @property
        def info(self):
            asked.append("info")
            a = answers.pop(0) if answers else TypeError("argument of type 'NoneType' is not iterable")
            if isinstance(a, Exception):
                raise a
            return a
        upgrades_downgrades = property(lambda self: grades_now[0])
    grades_now = [grades]
    monkeypatch.setattr(fetcher_sentiment.yf, "Ticker", Yahoo)
    monkeypatch.setattr(fetcher_sentiment, "_WAIT_S", 0)
    monkeypatch.setattr(fetcher_sentiment, "_last_whole", {})
    monkeypatch.setattr(fetcher_sentiment.logger, "warning", said.append)
    told = []
    monkeypatch.setattr(fetcher_sentiment.logger, "info", told.append)

    answers[:] = [TypeError("None"), {"longName": "Axon"}, whole]                 # raises, half, whole: the third try is used
    r = fetcher_sentiment.fetch_market_signals("AXON")
    assert (r["analyst_count"], r["short_pct_float"], len(asked), said) == (20, 0.0889, 3, [])
    assert told == ["fetcher_sentiment [AXON]: info whole at try 3 — a part of the answer is missing"]

    asked.clear()
    grades_now[0] = pd.DataFrame()                                                # an hour later Yahoo refuses every call
    r = fetcher_sentiment.fetch_market_signals("AXON")
    assert (r["analyst_count"], r["short_pct_float"], len(r["recent_analyst_actions"]), len(asked)) == (20, 0.0889, 1, 3)
    assert len(said) == 2 and all("the last whole one of the day is used" in s for s in said)

    said.clear()
    answers[:] = [{"longName": "Visa"}] * 3                                       # a name with no whole answer today: what came is used, and the log says so
    r = fetcher_sentiment.fetch_market_signals("V")
    assert (r["company_name"], r["analyst_count"], r["short_pct_float"]) == ("Visa", None, None)          # None: refused
    assert "none to use instead" in said[0]


def test_a_company_without_analysts_or_short_interest_is_an_answer_and_no_refused_call(monkeypatch):
    """2026-12-31: Yahoo's whole answer for ERIE and L holds no analysts and for VYLR no short interest. The first two were asked for three times
    and written down as refused. Our own 93 names have both, the index's 402 do not."""
    asked, said = [], []
    whole = {"ERIE": {"sector": "Financial Services", "shortPercentOfFloat": 0.04}, "VYLR": {"sector": "Basic Materials", "numberOfAnalystOpinions": 9}}

    class Yahoo:
        def __init__(self, t): self.t = t
        info = property(lambda self: (asked.append(self.t), whole[self.t])[1])
        upgrades_downgrades = property(lambda self: (asked.append(self.t), pd.DataFrame())[1])
    monkeypatch.setattr(fetcher_sentiment.yf, "Ticker", Yahoo)
    monkeypatch.setattr(fetcher_sentiment, "_WAIT_S", 0)
    monkeypatch.setattr(fetcher_sentiment, "_last_whole", {})
    monkeypatch.setattr(fetcher_sentiment.logger, "warning", said.append)
    r = fetcher_sentiment.fetch_market_signals("ERIE")
    assert (r["analyst_count"], r["short_pct_float"], asked, said) == (0, 0.04, ["ERIE", "ERIE"], [])
    asked.clear()
    r = fetcher_sentiment.fetch_market_signals("VYLR")
    assert (r["analyst_count"], r["short_pct_float"]) == (9, None) and len(asked) == 4      # it has analysts, so no grades at all is a refused call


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
    monkeypatch.setattr(col.yahoo_bars, "download", lambda *a, **k: pd.DataFrame({"Close": [17.0, 31.5]}))
    assert col._fetch_vix() == 31.5
    monkeypatch.setattr(col.yahoo_bars, "download", lambda *a, **k: pd.DataFrame())
    assert col._fetch_vix() is None
    monkeypatch.setattr(col.yahoo_bars, "download", lambda *a, **k: 1 / 0)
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
