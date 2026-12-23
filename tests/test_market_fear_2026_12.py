"""The options market's own word on the whole market (backend/backtest/market_fear_2026_12.py; vault 2026-12-24-apex-s41-… and …-s43-…)."""
import json

import pytest

from backend.backtest import market_fear_2026_12 as mf

COUNTS = "a disclaimer, long\nEquity P/C Ratios,,,,\nDate,Calls,Puts,Total,P/C Ratio\n10/17/2003,1000,460,1460,0.46\n10/31/2006, 200, 100, 300, 0.5\n"
RATIOS = "words\nDATE,TOTAL VOLUME P/C RATIO,INDEX P/C RATIO,EQUITY P/C RATIO,\"more words\n\"\n9/27/1995,0.79,,,\n10/16/2003,0.65,,\n12/31/2003,1.25,2.96,0.95\n"


def _day(call=200, put=130):
    v = [{"name": "VOLUME", "call": call, "put": put, "total": call + put}, {"name": "OPEN INTEREST", "call": 1, "put": 9, "total": 10}]
    return json.dumps({"ratios": [], "EQUITY OPTIONS": v, "SUM OF ALL PRODUCTS": [{**v[0], "put": 2 * put}]})


def test_a_row_is_its_two_counts_or_the_total_ratio_where_there_is_nothing_else():
    assert mf.archive_rows(COUNTS).to_dict() == {"2003-10-17": 0.46, "2006-10-31": 0.5}
    assert mf.archive_rows(RATIOS).to_dict() == {"1995-09-27": 0.79, "2003-10-16": 0.65, "2003-12-31": 1.25}
    assert mf.a_session(_day(), "2020-01-02") == {"single stocks": 0.65, "all options": 1.3}
    assert mf.fed_rows("observation_date,VXVCLS\n2007-12-04,24.65\n2007-12-25,\n2007-12-26,.\n").to_dict() == {"2007-12-04": 24.65}
    for wrong in (lambda: mf.archive_rows("<html>"), lambda: mf.fed_rows("<html>,x"), lambda: mf.a_session(_day(call=0), "2020-01-02")):
        with pytest.raises(ValueError):
            wrong()


def test_the_series_is_one_and_goes_on_where_the_fetch_stopped(tmp_path, monkeypatch):
    monkeypatch.setattr(mf, "sessions", lambda: ["2019-10-07", "2019-10-08"])
    asked = []

    def get(url):
        asked.append(url)
        if "daily/" in url:
            return _day()
        return "observation_date,VXVCLS\n2007-12-04,24.65\n" if "VXVCLS" in url else RATIOS if "pcratioarchive" in url else COUNTS if "archive" in url else COUNTS.replace("10/31/2006", "11/1/2006")
    assert mf.fetch(tmp_path, ["2019-10-07"], get, 0, print) == 1 and len(asked) == 7
    with pytest.raises(FileNotFoundError, match="1 sessions are not stored, the first 2019-10-08"):
        mf.put_call(tmp_path, "single stocks")
    assert mf.fetch(tmp_path, mf.sessions(), get, 0, print) == 1 and len(asked) == 8                # the archives and the first session are there
    s = mf.put_call(tmp_path, "single stocks")
    assert s.to_dict() == {"2003-10-17": 0.46, "2006-10-31": 0.5, "2006-11-01": 0.5, "2019-10-07": 0.65, "2019-10-08": 0.65}
    t = mf.put_call(tmp_path, "all options")                                                     # each archive up to the day the next begins
    assert list(t.index) == ["1995-09-27", "2003-10-16", "2003-10-17", "2006-10-31", "2006-11-01", "2019-10-07", "2019-10-08"] and t["2019-10-08"] == 1.3
    assert mf.three_months(tmp_path).to_dict() == {"2007-12-04": 24.65}


def test_the_sessions_begin_with_the_first_file_and_end_with_the_trades():
    s = mf.sessions()
    assert s[0] == mf.FIRST and s[-1] == mf.LAST and len(s) > 1700
