"""Our own names from Yahoo and from Alpaca side by side, and what each poll got (R235 a and R233 a, Niclas 2026-12-23;
backend/data/two_sources.py)."""
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backend import config, db, entry_order, scheduler, ticker_config
from backend.data import daily_bars, fetcher_yahoo, two_sources
from backend.market_calendar import _nyse_year
from tests.book_cfg import demo_cfg

DUE = date(2026, 12, 23)
DAYS = [d for y in (2025, 2026) for d in _nyse_year(y) if d <= DUE][-300:]
OURS = {"Technology": {"etf": "XLK", "tickers": [f"T{k:02d}" for k in range(12)]}, "Energy": {"etf": "XLE", "tickers": [f"E{k:02d}" for k in range(8)]}}
NAMES = [t for c in OURS.values() for t in c["tickers"]]


def _series(t: str, tilt: float = 1.0) -> pd.DataFrame:
    c = 50 * np.exp(np.cumsum(np.random.default_rng(sum(map(ord, t)) * 7).normal(0.0004, 0.02, len(DAYS))))
    c[-1] *= tilt
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": np.linspace(1e6, 2e6, len(c))},
                        index=pd.DatetimeIndex([pd.Timestamp(d) for d in DAYS]).tz_localize("America/New_York"))


class _Sources:
    def __init__(self):
        self.yahoo, self.alpaca, self.down, self.lacks, self.tilt = [], [], False, set(), {}
        self.waited = []                                                    # questions already asked at each wait for the session's first bar

    def bars(self, names, start, **k):
        self.alpaca.append(sorted(names))
        if self.down:
            raise ConnectionError("down")
        return {t: _series(t, self.tilt.get(t, 1.0)) for t in names if t not in self.lacks}


@pytest.fixture
def world(tmp_path, monkeypatch):
    s = _Sources()

    class T:
        def __init__(self, t):
            self.t = t

        def history(self, period="90d", **k):
            s.yahoo.append(self.t)
            return _series(self.t).iloc[-int(period[:-1]):]
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "t.db")
    db.init_db()
    monkeypatch.setattr(fetcher_yahoo.yf, "Ticker", T)
    monkeypatch.setattr(daily_bars, "bars", s.bars)
    monkeypatch.setattr(daily_bars, "newest_due", lambda now=None: DUE)
    monkeypatch.setattr(daily_bars, "await_first", lambda now=None: s.waited.append(len(s.alpaca)) or 0.0)
    monkeypatch.setattr(daily_bars, "last_finished", lambda now=None: DAYS[-2])
    monkeypatch.setattr(ticker_config, "get_sectors", lambda: OURS)
    monkeypatch.setattr(fetcher_yahoo, "polled_sectors", lambda: OURS)
    monkeypatch.setattr(fetcher_yahoo, "get_rolling_win_rate", lambda: None)
    monkeypatch.setattr("backend.demo_config.get_demo_exit_config", lambda: demo_cfg(l3_score_threshold_min=0.6))
    monkeypatch.setattr(entry_order, "CLOSES_PATH", tmp_path / "closes.parquet")
    return s


def test_the_same_bars_stand_nowhere_apart_and_the_row_says_what_came(world):
    rows = fetcher_yahoo.fetch_all_sectors()
    asked = list(world.yahoo)
    got = two_sources.after_poll(rows, set())
    assert (got["source"], got["names"], got["scored"], got["added"], got["put_back"], got["lacking"]) == ("yahoo", 20, len(rows), 0, 0, 0)
    assert (got["beside"], got["other_side"], got["price_apart"], got["score_apart"]) == (len(rows), 0, 0.0, 0.0) and "first_same" not in got
    assert world.yahoo == asked and world.alpaca == [sorted([*NAMES, "SPY", "XLK", "XLE"])]                  # nothing more is asked of Yahoo
    assert world.waited == [0]                                                                               # and Alpaca is asked once its bar is out
    stored = db.get_price_polls()
    assert len(stored) == 1 and stored[0]["at"] == rows[0]["timestamp"] and stored[0]["first_same"] is None and stored[0]["cause"] is None


def test_a_price_apart_moves_names_over_the_bar_and_out_of_the_first(world):
    pd.DataFrame({t: _series(t)["Close"].to_numpy() for t in [*NAMES, "XLK", "XLE"]}, index=[d.isoformat() for d in DAYS]).to_parquet(entry_order.CLOSES_PATH)
    rows = fetcher_yahoo.fetch_all_sectors()
    same = two_sources.after_poll(rows, set())
    assert same["first_same"] == two_sources.FIRST
    world.tilt = {t: 1.25 if k % 2 else 0.8 for k, t in enumerate(NAMES)}
    moved = two_sources.after_poll(rows, set())
    assert moved["other_side"] > 0 and moved["price_apart"] > 0.15 and moved["score_apart"] > 0 and moved["first_same"] < two_sources.FIRST


@pytest.mark.parametrize("how", ["down", "no session"])
def test_when_alpaca_does_not_answer_the_row_says_why(world, how):
    rows = fetcher_yahoo.fetch_all_sectors()
    world.down, world.lacks = how == "down", {"SPY"} if how == "no session" else set()
    got = two_sources.after_poll(rows, set())
    assert "no bars of the session" in got["cause"] and db.get_price_polls()[0]["beside"] is None and got["scored"] == len(rows)


def test_the_poll_stores_its_scores_first_and_a_reading_that_breaks_is_only_said(world, monkeypatch):
    said = []
    monkeypatch.setattr(scheduler, "is_market_open", lambda: True)
    monkeypatch.setattr(scheduler, "_snapshot_sectors", lambda rows: None)
    monkeypatch.setattr(scheduler, "_record_ticker_history", lambda rows: None)
    monkeypatch.setattr(scheduler, "_sync_watchlist", lambda: None)
    monkeypatch.setattr(two_sources, "after_poll", lambda rows, came: (_ for _ in ()).throw(RuntimeError("broken")))
    monkeypatch.setattr(scheduler.logger, "warning", said.append)
    scheduler.poll_all_sectors()
    assert len(db.latest_signals(limit=-1)) == len(NAMES) and any("no row for this poll" in s and "broken" in s for s in said)


# ── Alpaca first, Yahoo the reserve ───────────────────────────────────────────

def test_with_alpaca_first_yahoo_is_asked_only_for_what_alpaca_does_not_give(world, monkeypatch):
    before = {r["ticker"]: r["signal_score"] for r in fetcher_yahoo.fetch_all_sectors()}
    world.yahoo.clear()
    monkeypatch.setattr(config, "PRICE_SOURCE_FIRST", "alpaca")
    world.lacks = {"T03", "XLE"}
    got = {r["ticker"]: r["signal_score"] for r in fetcher_yahoo.fetch_all_sectors()}
    assert sorted(world.yahoo) == ["T03", "XLE"] and got == before
    assert two_sources.after_poll([{"ticker": "T00", "timestamp": "2027-01-19T15:00:00+00:00"}], set())["source"] == "alpaca" and db.get_price_polls()[-1]["beside"] is None


def test_with_alpaca_first_and_down_every_name_of_ours_comes_from_yahoo(world, monkeypatch):
    monkeypatch.setattr(config, "PRICE_SOURCE_FIRST", "alpaca")
    world.down = True
    assert len(fetcher_yahoo.fetch_all_sectors()) == len(NAMES) and sorted(world.yahoo) == sorted([*NAMES, "SPY", "XLK", "XLE"])


def test_the_source_stands_at_yahoo_until_the_two_have_been_read():
    assert config.PRICE_SOURCE_FIRST == "yahoo"


# ── the two questions ─────────────────────────────────────────────────────────

def _poll(at: datetime, **o):
    db.insert_price_poll({"at": at.isoformat(), "source": "yahoo", "names": 93, "scored": 93, "added": 0, "added_scored": 0, "beside": 93, "first_same": 14, "other_side": 0, **o})


def test_the_two_agree_by_the_limits_given_before_he_answered(world):
    t = datetime(2027, 1, 4, 15, 0, tzinfo=UTC)
    for k in range(40):
        _poll(t + timedelta(minutes=5 * k), first_same=12 if k < 2 else 13, other_side=1 if k < 37 else 0)
    _poll(t.replace(hour=13), first_same=2, other_side=60)                                 # before the open: not read
    a = two_sources.agree()
    assert (a["polls"], a["same"], a["ordered"], a["other_side"], a["names"], a["agree"]) == (40, 38, 40, 37, 3720, True)
    _poll(t + timedelta(minutes=205), first_same=12)
    assert not two_sources.agree()["agree"]                                                # 38 of 41 is under 95 of 100
    assert two_sources.agree(date(2027, 1, 5)) == {"since": None, "sessions": 0, "polls": 0, "ordered": 0, "same": 0, "names": 0, "other_side": 0, "agree": False}


@pytest.mark.parametrize("sessions, scored, grows", [(5, 78, True), (4, 78, True), (3, 78, False), (5, 77, False)])
def test_the_list_may_grow_after_a_week_whose_prices_came(world, sessions, scored, grows):
    for k in range(sessions):
        for h in (15, 16, 17):
            _poll(datetime(2027, 1, 4 + k, h, tzinfo=UTC), added=78, added_scored=scored)
    w = two_sources.came(datetime(2027, 1, 11, 12, tzinfo=UTC))
    assert (w["sessions"], w["may grow"]) == (sessions, grows) and w["asked"] == 78 * 3 * sessions
    assert two_sources.came(datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=400))["may grow"] is grows          # read from the rows, whatever the day


def test_the_script_that_writes_demos_file_asks_these_rows(world):
    from scripts import demo_apply
    now = datetime.now(UTC).replace(hour=15, minute=0)
    for k in range(1, 6):
        _poll(now - timedelta(days=k), added=78, added_scored=78 if k > 1 else 70)
    w = demo_apply.week_came()
    assert (w["sessions"], w["scored"], w["asked"], w["may grow"]) == (5, 382, 390, False)


def test_without_an_added_name_there_is_no_week_to_judge(world):
    _poll(datetime(2027, 1, 4, 15, tzinfo=UTC))
    w = two_sources.came(datetime(2027, 1, 5, tzinfo=UTC))
    assert (w["asked"], w["share"], w["may grow"]) == (0, None, False)


def test_the_command_reads_both_out(world, capsys, monkeypatch):
    from scripts import price_sources as ps

    class NextDay(datetime):                                                                  # three weeks back from now are read: the poll below must not age out of them
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 1, 5, 15, tzinfo=tz)
    monkeypatch.setattr(two_sources, "datetime", NextDay)
    assert ps.beside_since(None) == 1 and "no poll laid side by side yet" in capsys.readouterr().out
    _poll(datetime(2027, 1, 4, 15, tzinfo=UTC), added=78, added_scored=78)
    assert ps.main(["beside", "--since", "2027-01-04"]) == 0
    said = capsys.readouterr().out
    assert "the first 14 the same but for one in 1 of 1" in said and "within the limits" in said and "78 of 78 prices came; the list may not grow" in said
