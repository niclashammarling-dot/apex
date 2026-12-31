"""Daily bars from Alpaca, and the sessions another source leaves out (vault 2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md)."""
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pandas as pd
import pytest

from backend.data import daily_bars as db

DAYS = [date(2026, 12, d) for d in (16, 17, 18, 21, 22, 23)]


def _yahoo(closes, days=DAYS, tz="America/New_York"):
    i = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": [100.0] * len(closes)}, index=i.tz_localize(tz) if tz else i)


class _Alpaca:
    """Answers as the raw client does, and keeps the question."""
    def __init__(self, rows):
        self.rows, self.asked = rows, []

    def get_stock_bars(self, q):
        self.asked.append(q)
        return self.rows


def _raw(day, close):
    return {"t": f"{day}T05:00:00Z", "o": close - 1, "h": close + 1, "l": close - 2, "c": close, "v": 10, "n": 1, "vw": close}


def test_many_names_are_one_question_under_yahoos_symbols_and_shaped_as_its_history():
    api = _Alpaca({"BRK.B": [_raw("2026-12-22", 500), _raw("2026-12-23", 501)], "ADI": [_raw("2026-12-22", 356.59)], "NEW": []})
    got = db.bars(["BRK-B", "ADI", "NEW"], date(2026, 12, 1), client=api)
    q = api.asked[0]
    assert len(api.asked) == 1 and q.symbol_or_symbols == ["ADI", "BRK.B", "NEW"]
    assert (q.adjustment.value, q.feed.value) == ("all", "sip") and datetime.now(UTC) - q.end.replace(tzinfo=UTC) >= timedelta(minutes=15)
    assert set(got) == {"BRK-B", "ADI"} and list(got["BRK-B"].columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert db.days(got["BRK-B"]) == [date(2026, 12, 22), date(2026, 12, 23)] and got["BRK-B"]["Close"].iloc[-1] == 501.0


def test_prices_as_they_stood_on_the_day_leave_the_dividends_out():
    api = _Alpaca({"ADI": [_raw("2026-12-22", 356.59)]})
    db.bars(["ADI"], date(2026, 12, 1), client=api, dividends=False)
    assert api.asked[0].adjustment.value == "split"


def test_no_names_ask_nothing():
    api = _Alpaca({})
    assert db.bars([], date(2026, 12, 1), client=api) == {} and api.asked == []


def test_a_session_without_a_row_or_without_a_close_is_lacking_and_a_holiday_is_not():
    whole = _yahoo([1.0, 2, 3, 4, 5, 6])
    assert db.lacking(whole, date(2026, 12, 23)) == []
    assert db.lacking(whole.drop(whole.index[4]), date(2026, 12, 23)) == [date(2026, 12, 22)]
    empty = whole.copy()
    empty.loc[empty.index[4], "Close"] = float("nan")
    assert db.lacking(empty, date(2026, 12, 23)) == [date(2026, 12, 22)]
    assert db.lacking(whole, date(2026, 12, 28)) == [date(2026, 12, 24), date(2026, 12, 28)]        # Christmas Day is no session
    assert db.lacking(whole.iloc[:0], date(2026, 12, 28)) == []


def test_the_day_is_put_back_in_its_place_at_the_series_own_level():
    mine = _yahoo([10.0, 11, 12, 13, 15], [d for d in DAYS if d.day != 22])
    other = _yahoo([20.0, 22, 24, 26, 28, 30])                                      # the same company at twice the level: a dividend counted otherwise
    got = db.put_back(mine, other, [date(2026, 12, 22)])
    assert db.days(got) == DAYS and got["Close"].tolist() == [10, 11, 12, 13, 14, 15] and got["Volume"].iloc[4] == 100
    assert mine["Close"].tolist() == [10, 11, 12, 13, 15]                           # the series given is left as it was


def test_an_empty_close_is_replaced_and_a_day_neither_has_stays_out():
    mine = _yahoo([10.0, 11, 12, 13, float("nan"), 15])
    got = db.put_back(mine, _yahoo([10.0, 11, 12, 13, 14, 15]), [date(2026, 12, 22)])
    assert got["Close"].tolist() == [10, 11, 12, 13, 14, 15] and len(got) == 6
    short = _yahoo([10.0, 11], DAYS[:2])
    assert db.put_back(mine, short, [date(2026, 12, 22)]) is mine


def test_a_series_without_a_time_zone_stays_without_one():
    mine = _yahoo([10.0, 11, 12, 13, 15], [d for d in DAYS if d.day != 22], tz=None)
    got = db.put_back(mine, _yahoo([10.0, 11, 12, 13, 14, 15]), [date(2026, 12, 22)])
    assert got.index.tz is None and db.days(got) == DAYS


@pytest.mark.parametrize("cause", [RuntimeError("429"), ConnectionError("down")])
def test_a_failed_question_is_raised_for_the_caller_to_judge(cause):
    class Down:
        def get_stock_bars(self, q):
            raise cause
    with pytest.raises(type(cause)):
        db.bars(["ADI"], date(2026, 12, 1), client=Down())


# ── every reader's series made whole ──────────────────────────────────────────

TODAY = datetime(2026, 12, 23, 15, 0, tzinfo=UTC)                                  # ten in New York: the session has begun, Tuesday 12-22 is the last finished
GONE = date(2026, 12, 22)


class _Answers:
    """Alpaca with a year of made-up sessions for any name it is asked for; counts the questions, and can be down."""
    def __init__(self):
        self.asked, self.down = [], False

    def __call__(self, symbols, start, **k):
        self.asked.append((set(symbols), start))
        if self.down:
            raise ConnectionError("down")
        return {t: _year(t)[[d >= start for d in db.days(_year(t))]] for t in symbols if t != "HALTED"}


def _year(t, tz="America/New_York"):
    from backend.market_calendar import _nyse_year
    days = [d for y in (2025, 2026) for d in _nyse_year(y) if d <= date(2026, 12, 23)][-260:]
    c = 100 * np.exp(np.cumsum(np.random.default_rng(sum(map(ord, t))).normal(0.0005, 0.02, len(days))))
    i = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    return pd.DataFrame({"Open": c, "High": c * 1.01, "Low": c * 0.99, "Close": c, "Volume": 1e6 + 1e3 * np.arange(len(days))}, index=i.tz_localize(tz) if tz else i)


def _without(df, day=GONE):
    return df[[d != day for d in db.days(df)]]


@pytest.fixture
def alpaca(monkeypatch):
    a = _Answers()
    monkeypatch.setattr(db, "bars", a)
    monkeypatch.setattr(db, "last_finished", lambda now=None: GONE)
    monkeypatch.setattr(db, "_polled", lambda: {"SPY", "XLK", "AAA", "BBB"})
    return a


@pytest.mark.parametrize("now, last", [
    (datetime(2026, 12, 23, 15, 0, tzinfo=UTC), date(2026, 12, 22)),               # in the session
    (datetime(2026, 12, 23, 21, 10, tzinfo=UTC), date(2026, 12, 22)),              # just closed: its bar may not be shown yet
    (datetime(2026, 12, 23, 21, 20, tzinfo=UTC), date(2026, 12, 23)),
    (datetime(2026, 12, 26, 12, 0, tzinfo=UTC), date(2026, 12, 24)),               # Saturday after Christmas
    (datetime(2027, 1, 2, 12, 0, tzinfo=UTC), date(2026, 12, 31)),                 # the year's first days look back over New Year
])
def test_the_last_finished_session(now, last):
    assert db.last_finished(now) == last


def test_the_first_series_that_lacks_a_session_asks_for_every_polled_name_and_the_rest_are_served_from_it(alpaca):
    for t in ("AAA", "BBB", "SPY", "AAA"):
        w = db.whole(_without(_year(t)), t)
        assert (w.put_back, w.lacking) == (1, 0) and w.bars["Close"].tolist() == pytest.approx(_year(t)["Close"].tolist())
    assert len(alpaca.asked) == 1 and alpaca.asked[0][0] == {"SPY", "XLK", "AAA", "BBB"} and alpaca.asked[0][1] == GONE - db.BACK
    assert db.whole(_without(_year("CCC")), "CCC").put_back == 1 and "CCC" in alpaca.asked[1][0] and len(alpaca.asked) == 2


def test_a_series_that_lacks_nothing_asks_nothing_and_is_the_same_object(alpaca):
    df = _year("AAA")
    w = db.whole(df, "AAA")
    assert w.bars is df and (w.put_back, w.lacking) == (0, 0) and alpaca.asked == []


@pytest.mark.parametrize("now, due", [
    (datetime(2026, 12, 23, 14, 29, tzinfo=UTC), date(2026, 12, 22)),              # a minute before the open
    (datetime(2026, 12, 23, 14, 30, tzinfo=UTC), date(2026, 12, 23)),
    (datetime(2026, 12, 25, 16, 0, tzinfo=UTC), date(2026, 12, 24)),               # Christmas Day
])
def test_the_session_a_last_bar_should_be_of(now, due):
    assert db.newest_due(now) == due


@pytest.mark.parametrize("now, waited", [
    (datetime(2026, 12, 31, 14, 29, 59, tzinfo=UTC), 0),                           # before the open the last finished session is due
    (datetime(2026, 12, 31, 14, 30, 33, tzinfo=UTC), 42),                          # when the first poll asked on the 31st, and got none
    (datetime(2026, 12, 31, 14, 31, 15, tzinfo=UTC), 0),
    (datetime(2026, 12, 31, 14, 45, 33, tzinfo=UTC), 0),
    (datetime(2026, 12, 25, 14, 30, 33, tzinfo=UTC), 0),                           # Christmas Day
    (datetime(2027, 7, 1, 13, 30, 33, tzinfo=UTC), 42),                            # summer time
])
def test_a_question_in_the_opening_minute_waits_for_the_sessions_bar(monkeypatch, now, waited):
    slept = []
    monkeypatch.setattr(db.time, "sleep", slept.append)
    assert db.await_first(now) == waited and slept == ([waited] if waited else [])


@pytest.mark.parametrize("df", [pd.DataFrame(), pd.DataFrame({"Close": [1.0, 2.0]}), pd.DataFrame({"Open": [1.0]}, index=pd.DatetimeIndex(["2026-12-01"]))])
def test_a_series_without_dates_or_closes_is_left_alone(alpaca, df):
    assert db.whole(df, "AAA").bars is df and alpaca.asked == []


def test_an_earlier_day_reaches_further_back_with_one_more_question(alpaca):
    db.whole(_without(_year("AAA")), "AAA")
    old = date(2026, 11, 10)
    w = db.whole(_without(_year("BBB"), old), "BBB")
    assert w.put_back == 1 and alpaca.asked[1][1] == old - db.BACK and alpaca.asked[1][0] == alpaca.asked[0][0]
    assert db.whole(_without(_year("AAA")), "AAA").put_back == 1 and len(alpaca.asked) == 2


def test_when_alpaca_is_down_the_series_stays_and_it_is_not_asked_once_a_name(alpaca, monkeypatch):
    alpaca.down = True
    for t in ("AAA", "BBB", "SPY"):
        df = _without(_year(t))
        w = db.whole(df, t)
        assert w.bars is df and (w.put_back, w.lacking) == (0, 1)
    assert len(alpaca.asked) == 1
    alpaca.down = False
    monkeypatch.setattr(db.time, "monotonic", lambda: db._failed["at"] + db.RETRY_S + 1)
    assert db.whole(_without(_year("AAA")), "AAA").put_back == 1 and len(alpaca.asked) == 2


def test_a_name_that_did_not_trade_stays_lacking_and_is_asked_for_once(alpaca):
    for _ in range(3):
        w = db.whole(_without(_year("HALTED")), "HALTED")
        assert (w.put_back, w.lacking) == (0, 1)
    assert len(alpaca.asked) == 1


def test_a_table_of_closes_and_a_download_are_made_whole_name_by_name(alpaca):
    full = pd.DataFrame({t: _year(t, None)["Close"] for t in ("AAA", "BBB", "HALTED")})
    got, left = db.whole_closes(_without(full))
    assert left == ["HALTED"] and list(got) == list(full) and db.days(got) == db.days(full)
    assert got["AAA"].tolist() == pytest.approx(full["AAA"].tolist()) and pd.isna(got["HALTED"].iloc[-2])
    same, none = db.whole_closes(full)
    assert same is full and none == []
    raw = pd.concat({t: _year(t, None) for t in ("AAA", "BBB")}, axis=1)
    got, left = db.whole_download(_without(raw))
    assert left == [] and got["BBB"]["Close"].tolist() == pytest.approx(raw["BBB"]["Close"].tolist()) and got["BBB"]["Volume"].iloc[-2] == raw["BBB"]["Volume"].iloc[-2]
    assert db.whole_download(raw)[0] is raw


# ── each reader, with the session left out: the figure is the one the whole series gives ──────────

def _yahoo_without(monkeypatch, module, day=GONE):
    class T:
        def __init__(self, s):
            self.s = s

        def history(self, period="90d", **k):
            return _without(_year(self.s), day).iloc[-int(period[:-1]):]
    monkeypatch.setattr(module.yf, "Ticker", T)


def test_the_polls_score_is_the_whole_series_and_says_what_was_put_back(alpaca, monkeypatch):
    from backend.data import fetcher_yahoo as f
    sectors = {"Technology": {"etf": "XLK", "tickers": ["AAA", "BBB"]}}
    monkeypatch.setattr(f, "polled_sectors", lambda: sectors)
    monkeypatch.setattr("backend.ticker_config.get_sectors", lambda: sectors)
    monkeypatch.setattr(f, "get_rolling_win_rate", lambda: None)
    _yahoo_without(monkeypatch, f, day=None)
    whole = {r["ticker"]: r for r in f.fetch_all_sectors()}
    assert alpaca.asked == [] and all((r["bars_put_back"], r["bars_lacking"]) == (0, 0) for r in whole.values())
    _yahoo_without(monkeypatch, f)
    again = {r["ticker"]: r for r in f.fetch_all_sectors()}
    assert set(again) == set(whole) and set(whole) and len(alpaca.asked) == 1
    for t, r in again.items():
        assert (r["bars_put_back"], r["bars_lacking"]) == (1, 0)
        for k in ("price", "ma20", "ma50", "rsi", "rs_score", "trend_score", "volume_score", "signal_score"):
            assert r[k] == pytest.approx(whole[t][k], abs=0.05 if k == "rsi" else 2e-3), (t, k)         # Yahoo's window begins a day earlier then
    db.forget()
    alpaca.down = True
    lacking = {r["ticker"]: r for r in f.fetch_all_sectors()}
    assert any(r["rs_score"] != whole[t]["rs_score"] for t, r in lacking.items()) and all((r["bars_put_back"], r["bars_lacking"]) == (0, 1) for r in lacking.values())


def test_an_empty_last_close_of_a_sectors_fund_is_not_read_as_a_fall(monkeypatch):
    from backend.data import fetcher_yahoo as f
    up = _yahoo([float(k) for k in range(1, 31)], [date(2026, 11, 2) + timedelta(days=k) for k in range(30)])
    up.loc[up.index[-1], "Close"] = float("nan")

    class T:
        def __init__(self, s):
            pass

        def history(self, **k):
            return up
    monkeypatch.setattr(f.yf, "Ticker", T)
    assert f._etf_regime("XLK") == 1.0


def test_the_stored_score_keeps_both_counts(tmp_path):
    from backend import db as store
    store.init_db()
    row = dict.fromkeys(("price", "ma20", "rsi", "volume", "volume_ratio", "signal_score", "momentum_score", "volume_score", "ev", "kelly_size", "atr_pct", "trend_score", "ma50", "rs_score"), 0.5)
    counted = {**row, "timestamp": TODAY.isoformat(), "ticker": "AAA", "sector": "Technology", "bars_put_back": 1, "bars_lacking": 2}
    store.insert_signals([counted, {**row, "timestamp": TODAY.isoformat(), "ticker": "AAA", "sector": "Technology"}])
    c = store.get_db()
    try:
        assert [tuple(r) for r in c.execute("SELECT bars_put_back, bars_lacking FROM signals ORDER BY id DESC LIMIT 2")] == [(None, None), (1, 2)]
    finally:
        c.close()


def test_a_polls_rows_are_one_write_and_all_or_none(tmp_path, monkeypatch):
    """Half a minute for 83 rows when each was its own commit (2026-12-23), and demo's list grows to 405."""
    import sqlite3

    from backend import db as store
    monkeypatch.setattr(store, "DB_PATH", tmp_path / "s.db")
    store.init_db()
    row = dict.fromkeys(("price", "ma20", "rsi", "volume", "volume_ratio", "signal_score", "momentum_score", "volume_score", "ev", "kelly_size", "atr_pct", "trend_score", "ma50", "rs_score"), 0.5)
    rows = [{**row, "timestamp": TODAY.isoformat(), "ticker": f"N{k}", "sector": "Technology", "bar_date": "2026-12-23", "excess_return": 0.1} for k in range(50)]
    opened = []
    real = store.get_db
    monkeypatch.setattr(store, "get_db", lambda: opened.append(1) or real())
    assert store.insert_signals(rows) == 50 and len(opened) == 1
    assert [(r["ticker"], r["bar_date"], r["bars_put_back"]) for r in sorted(store.latest_signals(limit=-1), key=lambda r: int(r["ticker"][1:]))[:2]] == [("N0", "2026-12-23", None), ("N1", "2026-12-23", None)]
    with pytest.raises(sqlite3.Error):
        store.insert_signals([{**rows[0], "ticker": "GOOD"}, {**rows[0], "ticker": None}])
    assert len(store.latest_signals(limit=-1)) == 50


def test_the_market_rule_reads_yesterday_and_not_the_day_before(alpaca, monkeypatch):
    from backend.data import yahoo_bars

    from backend.gate import l1_eligibility as l1
    monkeypatch.setattr(l1, "_market_today", lambda: date(2026, 12, 23))
    monkeypatch.setattr(yahoo_bars, "download", lambda *a, **k: _without(_year("SPY", None)))
    l1._trend_cache.clear()
    got = l1._get_market_trend()
    l1._trend_cache.clear()
    c = _year("SPY")["Close"]
    assert got["date"] == "2026-12-22" and got["close"] == pytest.approx(c.iloc[-2]) and got["sma"] == pytest.approx(c.iloc[-1 - l1.MARKET_TREND_SMA_DAYS:-1].mean())


def test_demos_order_gets_every_session_and_a_table_that_lacks_one_is_a_failed_download(alpaca, monkeypatch):
    from backend.data import yahoo_bars

    from backend import entry_order as eo
    names = ["AAA", "BBB", "XLK"]
    full = pd.concat({"Close": pd.DataFrame({t: _year(t, None)["Close"] for t in names})}, axis=1)
    monkeypatch.setattr(yahoo_bars, "download", lambda *a, **k: _without(full))
    got = eo._download(names, "2025-12-01")
    assert got.index[-2:].tolist() == ["2026-12-22", "2026-12-23"] and got["AAA"].tolist() == pytest.approx(full["Close"]["AAA"].tolist())
    db.forget()
    alpaca.down = True
    with pytest.raises(ValueError, match="lacks its close for 3 of 3"):
        eo._download(names, "2025-12-01")


def test_the_twenty_days_of_volume_hold_the_day_yahoo_left_out(alpaca, monkeypatch):
    from backend.gate import l5_positioning as l5
    full = _year("AAA", None).tail(30)
    monkeypatch.setattr(l5.yahoo_bars, "download", lambda *a, **k: full)
    want = l5._check_volume_accumulation("AAA")
    monkeypatch.setattr(l5.yahoo_bars, "download", lambda *a, **k: _without(full))
    assert l5._check_volume_accumulation("AAA") == want and "ratio" in want
    db.forget()
    alpaca.down = True
    assert l5._check_volume_accumulation("AAA") != want


@pytest.mark.parametrize("book", ["wallet", "live_trades_tracker"])
def test_the_days_down_are_counted_with_the_day_yahoo_left_out(alpaca, monkeypatch, book):
    import importlib
    m = importlib.import_module(f"backend.{book}")
    fall = _year("AAA")
    fall.iloc[-4:, fall.columns.get_loc("Close")] = [100.0, 101.0, 100.5, 100.0]    # down twice, after a day up that Yahoo leaves out
    fall.iloc[-5, fall.columns.get_loc("Close")] = 102.0
    monkeypatch.setattr(db, "bars", lambda symbols, start, **k: {"AAA": fall})
    up = date(2026, 12, 21)

    class T:
        def __init__(self, s):
            pass

        def history(self, **k):
            return _without(fall, up)
    monkeypatch.setattr(m.yf, "Ticker", T)
    assert m._ticker_consecutive_down_days("AAA", 2) is True and m._ticker_consecutive_down_days("AAA", 3) is False


@pytest.mark.parametrize("down", [False, True])
def test_the_regimes_evening_run_has_the_sessions_own_bar_or_none(alpaca, monkeypatch, down):
    from backend.data import yahoo_bars

    from backend import scheduler as sch
    from backend.regime import ipo_sentiment
    names = ["AAA", "BBB", "XLK"]
    monkeypatch.setattr("backend.ticker_config.get_sectors", lambda: {"Technology": {"etf": "XLK", "tickers": ["AAA", "BBB"]}})
    monkeypatch.setattr(ipo_sentiment, "IpoSentiment", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no EDGAR in tests")))
    raw = pd.concat({t: _year(t, None) for t in names}, axis=1)
    raw = raw[[d <= GONE for d in db.days(raw)]]
    monkeypatch.setattr(yahoo_bars, "download", lambda *a, **k: _without(raw))
    monkeypatch.setattr("backend.db.get_latest_sector_scores", lambda **k: [])
    alpaca.down = down
    got = sch._eod_inputs(GONE, live=False)
    if down:
        assert got is None                                                          # the last row is the day before: no input, and the failure is mailed
    else:
        assert db.days(got[0])[-1] == GONE and got[0]["AAA"]["Close"].tolist() == pytest.approx(raw["AAA"]["Close"].tolist())

