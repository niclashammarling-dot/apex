"""The page's list of every name a book may buy (Niclas 2026-12-23; backend/name_list.py, /api/ops/names)."""
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException

from backend import db, demo_config, entry_order, live_config, name_list, ticker_config
from backend.routers.signals_router import get_names, sectors_summary
from tests.book_cfg import demo_cfg, live_cfg

NOW = datetime(2026, 12, 23, 16, 0, tzinfo=UTC)                                    # eleven in New York
YESTERDAY, POLL = "2026-12-22T20:55:00+00:00", "2026-12-23T15:45:00+00:00"
SECTORS = {"Technology": {"etf": "XLK", "tickers": ["AAA", "BBB", "CCC"]}, "Energy": {"etf": "XLE", "tickers": ["DDD", "EEE"]}}


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    monkeypatch.setattr(ticker_config, "get_sectors", lambda: SECTORS)
    monkeypatch.setattr(live_config, "get_live_config", lambda: live_cfg())
    monkeypatch.setattr(db, "get_ticker_thresholds", lambda: {"Technology": 0.6, "Energy": 0.5})
    conn = db.get_db()
    conn.executemany("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, momentum_score, volume_score, trend_score, rs_score, rsi) "
                     "VALUES (?, ?, ?, ?, ?, 0.5, 0.2, 0.3, 0.4, 55.0)",
                     [(ts, t, "Technology" if t < "D" else "Energy", price, score) for t, score in (("AAA", 0.7), ("BBB", 0.4), ("CCC", 0.58), ("DDD", 0.55), ("EEE", 0.1))
                      for ts, price in ((YESTERDAY, 100.0), (POLL, 102.0))])
    conn.commit()
    conn.close()


def _row(table, **kw):
    conn = db.get_db()
    try:
        conn.execute(f"INSERT INTO {table} ({', '.join(kw)}) VALUES ({', '.join('?' * len(kw))})", tuple(kw.values()))
        conn.commit()
    finally:
        conn.close()


def _gate(book, ticker, decision, stop=None, ts="2026-12-23T15:50:00+00:00"):
    _row(name_list.BOOKS[book][0], ticker=ticker, sector="Technology", timestamp=ts, signal_ts=POLL, gate_decision=decision, stop_code=stop, signal_score=0.5)


def _by(r):
    return {n["t"]: n for s in r["sectors"] for n in s["names"]}


def test_a_book_with_a_bar_lists_its_names_by_how_far_each_stands_over_it(base):
    r = name_list.names("live", NOW)
    assert (r["by"], r["names"], r["roster"], r["held"], r["asked"], r["next"]) == ("bar", 5, 5, 0, 0, [])
    assert [[n["t"] for n in s["names"]] for s in r["sectors"]] == [["AAA", "CCC", "BBB"], ["DDD", "EEE"]]
    a = _by(r)["AAA"]
    assert (a["score"], a["bar"], a["rank"], a["state"], a["chg"], a["new"], a["volume"]) == (0.7, 0.6, None, "waiting", 2.0, False, 0.2)


def test_a_book_without_a_bar_lists_them_in_the_order_it_asks_the_widened_ones_too(base, monkeypatch):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: demo_cfg(l3_score_threshold_on=False, names_added_count=2))
    monkeypatch.setattr(ticker_config, "index_names", lambda: {"Energy": ["NEW1", "NEW2"]})
    monkeypatch.setattr(name_list, "companies", lambda: {"NEW1": "New One"})
    _row("signals", timestamp=POLL, ticker="NEW1", sector="Energy", price=10.0, signal_score=0.3)
    asked = {}

    def order(signals, of, etf, now, fetch):
        asked.update(names={s["ticker"] for s in signals}, of=of, fetch=fetch)
        return {"BBB": 1.0, "NEW1": 0.75, "AAA": 0.5, "EEE": 0.25}
    monkeypatch.setattr(entry_order, "order", order)
    r = name_list.names("demo", NOW)
    assert asked["fetch"] is False and asked["names"] == {"AAA", "BBB", "CCC", "DDD", "EEE", "NEW1"} and asked["of"]["NEW1"] == "Energy"
    assert (r["by"], r["names"], r["roster"], r["next"]) == ("order", 7, 5, ["BBB", "NEW1", "AAA", "EEE"])
    assert [[n["t"] for n in s["names"]] for s in r["sectors"]] == [["BBB", "AAA", "CCC"], ["NEW1", "EEE", "DDD", "NEW2"]]          # without a place: by the score, then the unscored
    n = _by(r)
    assert (n["NEW1"]["c"], n["NEW1"]["new"], n["NEW1"]["rank"], n["NEW1"]["chg"]) == ("New One", True, 2, None) and n["NEW2"]["score"] is None


def test_without_stored_closes_the_list_says_why_and_still_stands(base, monkeypatch, tmp_path):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: demo_cfg(l3_score_threshold_on=False, names_added_count=0))
    monkeypatch.setattr(entry_order, "CLOSES_PATH", tmp_path / "none.parquet")
    r = name_list.names("demo", NOW)
    assert "no stored closes" in r["cause"] and r["names"] == 5 and r["next"] == []


@pytest.mark.parametrize("book", ["demo", "live"])
def test_what_happened_to_each_name_today(base, monkeypatch, book):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: demo_cfg(names_added_count=0))
    trades = name_list.BOOKS[book][1]
    common = {"sector": "Technology", "timestamp": "2026-12-21T15:00:00+00:00", "outcome": "OPEN"}
    _row(trades, ticker="AAA", **common, **({"action": "BUY", "price": 100.0, "shares": 1.0} if book == "demo" else {"alpaca_order_id": "x", "entry_price": 100.0, "qty": 1}))
    _gate(book, "AAA", "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_POSITION_OPEN")
    _gate(book, "BBB", "FILTERED_L4_SENTIMENT", "FILTERED_L4_SENTIMENT_GROK", ts="2026-12-23T15:20:00+00:00")
    _gate(book, "CCC", "TRADE_EXECUTED")
    _gate(book, "EEE", "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_MARKET_TREND", ts="2026-12-22T15:20:00+00:00")                  # yesterday's
    monkeypatch.setattr(db, "get_recently_exited_tickers" if book == "demo" else "get_recently_exited_live_tickers", lambda **k: (set(), {"DDD"}))
    r = name_list.names(book, NOW)
    n = _by(r)
    assert {t: v["state"] for t, v in n.items()} == {"AAA": "held", "BBB": "stopped", "CCC": "bought", "DDD": "resting", "EEE": "waiting"}
    assert n["BBB"]["why"] == "the sentiment is weak" and n["BBB"]["at"].startswith("2026-12-23T15:20") and n["DDD"]["why"] == "sold with a gain in the last week"
    assert (r["held"], r["asked"], r["bought"]) == (1, 2, 1)


def test_the_route_gives_the_list_and_refuses_a_book_it_does_not_know(base, monkeypatch):
    assert get_names("live")["names"] == 5
    with pytest.raises(HTTPException) as e:
        get_names("real")
    assert e.value.status_code == 404
    monkeypatch.setattr(name_list, "names", lambda b: (_ for _ in ()).throw(RuntimeError("no roster")))
    with pytest.raises(HTTPException) as e:
        get_names("demo")
    assert e.value.status_code == 503 and "no roster" in e.value.detail


def test_no_name_falls_off_the_end_of_a_long_list(base, monkeypatch):
    many = [f"N{k:03d}" for k in range(260)]
    monkeypatch.setattr(ticker_config, "get_sectors", lambda: {"Technology": {"etf": "XLK", "tickers": many}})
    monkeypatch.setattr("backend.routers.signals_router._active_sectors", lambda: ticker_config.get_sectors())
    conn = db.get_db()
    conn.executemany("INSERT INTO signals (timestamp, ticker, sector, price, signal_score) VALUES (?, ?, 'Technology', 10.0, ?)", [(POLL, t, k / 1000) for k, t in enumerate(many)])
    conn.commit()
    conn.close()
    assert sectors_summary()[0]["ticker_count"] == 260
    assert sum(n["score"] is not None for n in _by(name_list.names("live", NOW)).values()) == 260


def test_the_companies_of_the_widened_names_are_read_and_a_missing_file_leaves_them_out(tmp_path, monkeypatch):
    assert name_list.companies()["WST"] == "West Pharmaceutical Services"
    monkeypatch.setattr(ticker_config, "_INDEX_PATH", tmp_path / "gone.json")
    assert name_list.companies() == {}
