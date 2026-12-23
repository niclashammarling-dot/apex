"""Daily bars from Alpaca, and the sessions another source leaves out (vault 2026-12-23-apex-where-the-prices-come-from-when-the-list-grows-scope.md)."""
from datetime import UTC, date, datetime, timedelta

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
