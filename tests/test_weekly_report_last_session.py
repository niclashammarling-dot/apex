"""The weekly report goes out on the week's last session, and a missed one at the next start (2026-12-25).

Founding case: Christmas Day and New Year's Day 2026 are Fridays. The job ran on Fridays, no window starts the backend on a closed day,
and the catch-up asked only on Friday evenings and at weekends, so neither week would have had a report. The Friday bundle, which goes
by the week's last session, had said it on Thursday evening: "weekly report not sent for 2026-W52"."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from backend import market_calendar as mc
from backend import scheduler as sch
from backend import weekly_report as wr

NY = ZoneInfo("America/New_York")


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=NY)


@pytest.mark.parametrize("day, last", [("2026-12-16", "2026-12-18"), ("2026-12-21", "2026-12-24"), ("2026-12-25", "2026-12-24"), ("2026-12-27", "2026-12-24"),
                                       ("2026-12-28", "2026-12-31"), ("2027-01-03", "2026-12-31"), ("2027-01-04", "2027-01-08"), ("2026-11-27", "2026-11-27")])
def test_the_weeks_last_session(day, last):
    assert mc.last_session_of_week(date.fromisoformat(day)) == date.fromisoformat(last)       # a half day, as 11-27, is a session


@pytest.mark.parametrize("now, at", [
    ("2026-12-24 16:04", "2026-12-18"), ("2026-12-24 16:05", "2026-12-24"), ("2026-12-28 08:15", "2026-12-24"),        # Monday's start: last week's
    ("2026-12-31 15:59", "2026-12-24"), ("2026-12-31 16:30", "2026-12-31"), ("2027-01-04 08:15", "2026-12-31"), ("2027-01-08 16:05", "2027-01-08")])
def test_which_report_is_due(now, at):
    assert wr.due(_at(now)) == _at(f"{at} 16:05")


def test_a_report_is_sent_when_the_marker_has_its_week_or_a_later_one(tmp_path, monkeypatch):
    marker = tmp_path / "sent.txt"
    monkeypatch.setattr(wr, "_SENT_MARKER", marker)
    assert not wr.was_sent(_at("2026-12-24 16:05"))
    for text, sent in (("2026-W51", False), ("2026-W52", True), ("2026-W53", True), ("2027-W01\n", True)):
        marker.write_text(text)
        assert wr.was_sent(_at("2026-12-24 16:05")) is sent, text


class _Clock(datetime):
    at = None

    @classmethod
    def now(cls, tz=None):
        return cls.at.astimezone(tz) if tz else cls.at.replace(tzinfo=None)


@pytest.fixture
def sent(tmp_path, monkeypatch):
    """The scheduler's two ways to a report on a set clock, and what each asks weekly_report to send."""
    calls = []
    monkeypatch.setattr(wr, "_SENT_MARKER", tmp_path / "sent.txt")
    monkeypatch.setattr(wr, "send_weekly_report", lambda as_of=None: calls.append(as_of))
    monkeypatch.setattr(sch, "datetime", _Clock)

    def run(job, now, marker="2026-W51"):
        _Clock.at = _Clock.fromtimestamp(_at(now).timestamp(), NY)
        (tmp_path / "sent.txt").write_text(marker)
        calls.clear()
        job()
        return list(calls)
    return run


def test_the_job_sends_on_the_last_session_and_on_no_other_day(sent):
    assert sent(sch.send_weekly_report, "2026-12-24 16:05") == [None]
    assert sent(sch.send_weekly_report, "2026-12-23 16:05") == [] and sent(sch.send_weekly_report, "2026-12-17 16:05") == []
    assert sent(sch.send_weekly_report, "2026-12-18 16:05") == [None]                  # an ordinary Friday


def test_a_start_sends_the_week_that_was_missed_once(sent):
    monday = "2026-12-28 08:15"
    assert sent(sch._check_missed_weekly_report, monday) == [_at("2026-12-24 16:05")]
    assert sent(sch._check_missed_weekly_report, monday, marker="2026-W52") == []
    assert sent(sch._check_missed_weekly_report, "2026-12-24 16:20") == [_at("2026-12-24 16:05")]           # the evening window's start after a stop
    assert sent(sch._check_missed_weekly_report, "2026-12-24 08:15") == []                                   # before it is due


def test_a_missed_week_is_told_as_itself(tmp_path, monkeypatch):
    """The label, the window and the marker are the missed week's, and the next report speaks of its own week again."""
    seen = {}
    monkeypatch.setattr(wr, "_SENT_MARKER", tmp_path / "sent.txt")
    monkeypatch.setattr(wr, "_threshold_status", lambda since, until: seen.update(since=since, until=until) or {"sectors": []})

    def build(recal_changes=None, capture=None, snapshot=None):
        seen.update(label=wr._this_week_label(), start=wr._week_start_iso())
        raise RuntimeError("far enough")
    monkeypatch.setattr(wr, "build_report", build)
    wr.send_weekly_report(as_of=_at("2026-12-24 16:05"))
    assert seen["since"][:10] == seen["start"][:10] == "2026-12-21" and seen["until"][:10] == "2026-12-28" and seen["label"] == "2026-W52"
    assert (tmp_path / "sent.txt").read_text() == "2026-W52" and wr._AS_OF is None


def test_the_job_is_asked_every_weekday():
    src = (wr.Path(sch.__file__)).read_text(encoding="utf-8")
    job = src[src.index('        send_weekly_report,\n        "cron",'):][:260]
    assert 'day_of_week="mon-fri"' in job and "hour=16" in job and 'id="weekly_report"' in src
