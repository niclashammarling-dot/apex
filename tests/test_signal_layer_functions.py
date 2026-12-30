"""The signal layer's last functions without a test (the apex Friday 2027-01-01 order, item 2; R021's rounds): what L1 is told of the market and
the regime, the thresholds' week, the days a backfill already has, and the rate of winners stored with a score."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pandas as pd
import pytest

from backend import db
from backend import ticker_threshold_calibration as tc
from backend.gate import l1_eligibility as l1
from backend.gate import l6_review


@pytest.fixture
def rows():
    """put(table, **columns) writes a row in the test's own database, and every row is taken out afterwards."""
    tables = ("trades", "trade_annotations", "sector_snapshots", "ticker_history", "signals")

    def clear():
        conn = db.get_db()
        try:
            for t in tables:
                conn.execute(f"DELETE FROM {t}")
            conn.commit()
        finally:
            conn.close()

    def put(table, **row):
        conn = db.get_db()
        try:
            cur = conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
            conn.commit()
            return cur.lastrowid
        finally:
            conn.close()
    clear()
    yield put
    clear()


def trade(put, outcome, day):
    return put("trades", timestamp=f"2026-08-{day:02d}T14:00:00+00:00", ticker="AAPL", sector="Technology", action="BUY", price=100.0, shares=1.0, amount=100.0,
               outcome=outcome, exited_at=f"2026-09-{day:02d}T14:00:00+00:00")


def test_the_rate_of_winners_waits_for_twenty_and_leaves_out_what_is_no_sample(rows):
    for d in range(1, 20):
        trade(rows, "WIN" if d <= 9 else "LOSS", d)
    trade(rows, "EXPIRED", 20)                                               # sold on time: neither won nor lost here
    assert db.get_rolling_win_rate() is None                                 # nineteen
    last = trade(rows, "WIN", 21)
    assert db.get_rolling_win_rate() == pytest.approx(10 / 20)
    rows("trade_annotations", trade_table="trades", trade_id=last, tag=db.OUTCOME_EXCLUDED_TAGS[0], created_at="2026-09-22")
    assert db.get_rolling_win_rate() is None


def test_the_rate_is_of_the_newest_fifty(rows):
    for d in range(1, 29):
        trade(rows, "LOSS", d)
    for i in range(50):
        rows("trades", timestamp="2026-10-01T14:00:00+00:00", ticker="AAPL", sector="Technology", action="BUY", price=100.0, shares=1.0, amount=100.0, outcome="WIN",
             exited_at=f"2026-10-02T14:{i:02d}:00+00:00")
    assert db.get_rolling_win_rate() == 1.0


def test_the_days_a_backfill_already_has_are_read_from_both_tables(rows):
    for ts in ("2026-08-31T20:00:00+00:00", "2026-09-01T14:00:00+00:00", "2026-09-01T20:00:00+00:00", "2026-09-03T23:10:00+00:00", "2026-09-04T00:10:00+00:00"):
        rows("sector_snapshots", timestamp=ts, sector="Energy", avg_score=0.5)
    assert db.get_existing_snapshot_dates("2026-09-01", "2026-09-03") == {"2026-09-01", "2026-09-03"}          # the whole last day, no more
    for day in ("2026-08-31", "2026-09-01", "2026-09-03", "2026-09-04"):
        rows("ticker_history", ticker="XOM", sector="Energy", day=day, signal_score=0.5)
    assert db.get_existing_ticker_history_dates("2026-09-01", "2026-09-03") == {"2026-09-01", "2026-09-03"}


def test_a_day_score_is_the_history_s_and_the_polls_mean_where_the_history_has_none(rows):
    """What velocity, rotation and breadth are reckoned from. Written with the faster question of 2026-12-30: one name's history must not answer for another's."""
    def day(ago):
        return (datetime.now(timezone.utc) - timedelta(days=ago)).strftime("%Y-%m-%d")
    rows("ticker_history", ticker="QXA", sector="Energy", day=day(2), signal_score=0.9)
    rows("ticker_history", ticker="QXA", sector="Energy", day=day(400), signal_score=0.1)              # older than what is asked for
    for name, ago, score in (("QXA", 2, 0.1), ("QXA", 1, 0.4), ("QXA", 1, 0.6), ("QXB", 2, 0.2), ("QXB", 2, 0.4), ("QXB", 200, 0.7)):
        rows("signals", timestamp=f"{day(ago)}T15:00:00+00:00", ticker=name, sector="Energy", price=1.0, signal_score=score)
    got = [(r["ticker"], r["day"], round(r["avg_score"], 6)) for r in db.get_ticker_daily_scores(days=180) if r["ticker"] in ("QXA", "QXB")]
    assert got == [("QXA", day(2), 0.9), ("QXA", day(1), 0.5), ("QXB", day(2), 0.3)]


def test_the_regime_is_the_scheduler_s_last_and_none_when_it_cannot_be_had(monkeypatch):
    from backend import scheduler
    monkeypatch.setattr(scheduler, "_get_regime_bayes", lambda: SimpleNamespace(last_result=lambda: "the last"))
    assert l1._get_regime_result() == "the last"
    monkeypatch.setattr(scheduler, "_get_regime_bayes", lambda: None)
    assert l1._get_regime_result() is None

    def broken():
        raise RuntimeError("no cache")
    monkeypatch.setattr(scheduler, "_get_regime_bayes", broken)
    assert l1._get_regime_result() is None


@pytest.fixture
def vix(monkeypatch):
    """vix(answer) sets what the source says and empties the cache; vix.asked counts the questions."""
    asked = []

    def set_to(answer):
        l1._vix_cache.clear()
        asked.clear()

        def download(*a, **k):
            asked.append(a)
            if isinstance(answer, Exception):
                raise answer
            return pd.DataFrame({"Close": answer})
        monkeypatch.setattr("backend.data.yahoo_bars.download", download)
        return l1._get_vix
    set_to.asked = asked
    yield set_to
    l1._vix_cache.clear()


def test_vix_is_the_last_close_and_is_asked_for_once_a_while(vix):
    get = vix([17.0, 18.25])
    assert get() == 18.25 and get() == 18.25 and len(vix.asked) == 1
    l1._vix_cache["expires_at"] = 0
    assert get() == 18.25 and len(vix.asked) == 2


def test_a_vix_nobody_answers_for_is_asked_once_and_not_by_every_candidate(vix):
    """The clock ends the question after half a minute: a cycle of ninety names must not wait it out ninety times (2026-12-29)."""
    get = vix(TimeoutError("no answer"))
    assert get() is None and get() is None and len(vix.asked) == 1
    l1._vix_cache["expires_at"] = 0
    assert get() is None and len(vix.asked) == 2
    get = vix(RuntimeError("refused"))                                       # any other failure is asked again at once, as before
    assert get() is None and get() is None and len(vix.asked) == 2


def test_a_vix_that_cannot_be_is_no_reading(vix):
    assert vix([l1._VIX_SANITY_CEILING + 1])() is None                       # a data error is not a market at 400
    assert vix([])() is None
    assert vix(OSError("no line"))() is None


def test_the_l6_client_is_made_once(monkeypatch):
    made = []
    monkeypatch.setattr(l6_review, "_anthropic_client", None)
    monkeypatch.setattr(l6_review.anthropic, "Anthropic", lambda api_key, timeout: made.append(api_key) or object())
    assert l6_review._get_anthropic() is l6_review._get_anthropic() and len(made) == 1


def test_the_thresholds_are_calibrated_once_a_week(tmp_path, monkeypatch):
    class Clock(datetime):
        day = 27
        @classmethod
        def now(cls, tz=None): return datetime(2026, 12, cls.day, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(tc, "datetime", Clock)
    monkeypatch.setattr(tc, "_CALIBRATION_MARKER", tmp_path / "done.txt")
    assert tc._this_week_label() == "2026-W52" and tc.was_calibrated_this_week() is False
    tc._mark_calibrated()
    assert (tmp_path / "done.txt").read_text() == "2026-W52" and tc.was_calibrated_this_week() is True
    Clock.day = 28                                                           # Monday: another week, and the year's own last
    assert tc._this_week_label() == "2026-W53" and tc.was_calibrated_this_week() is False


def test_the_report_by_hand_shows_each_sector_with_ten_days_or_more(rows, capsys):
    for i in range(20):
        rows("ticker_history", ticker="XOM", sector="Energy", day=f"2026-09-{i + 1:02d}", signal_score=i / 20)
    rows("ticker_history", ticker="DUK", sector="Utilities", day="2026-09-01", signal_score=0.9)
    tc.print_calibration_report()
    out = capsys.readouterr().out
    line, = [ln for ln in out.splitlines() if "Energy" in ln]
    assert line.split() == ["Energy", "20", "0.5000", "0.7500", "0.8000", "0.8500", "0.9000", "0.4750"] and "Utilities" not in out
