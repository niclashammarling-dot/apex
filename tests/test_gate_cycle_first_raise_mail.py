"""First-raise mail (2026-12-07, riktning Niclas: "bygg det idag … Med högst ett mejl per bok och dag räcker det").
CHECK 105 read raised gate cycles only at the evening audit; a live runner raising from the session's start went
unmailed until then. The real writer (run_recorded) with the failure R176 a made explicit (RosterUnavailable)."""
import pytest

from backend import alerts
from backend import db as db_module
from backend import ticker_config as tc
from backend.gate import cycle as cy
from backend.gate.cycle import run_recorded


def _raise_roster(cycle):
    raise tc.RosterUnavailable("tickers.json unreadable: induced; tickers.last_good.json missing")


@pytest.fixture
def mails(monkeypatch):
    with db_module.get_db() as conn:
        conn.execute("DELETE FROM gate_cycles")
        conn.commit()
    sent = []
    monkeypatch.setattr(alerts, "_dispatch", lambda title, body: sent.append((title, body)) or True)
    return sent


def _raises(job, trigger="scheduler", n=1):
    for _ in range(n):
        with pytest.raises(tc.RosterUnavailable):
            run_recorded(job, trigger, _raise_roster)


def test_one_mail_per_book_and_day(mails):
    # Fails on the parent: no mail until the evening audit.
    _raises("run_live_gate", n=3)
    _raises("run_gate", n=2)
    assert len(mails) == 2
    live, demo = mails
    assert "LIVE gate cycle raised" in live[0] and "RosterUnavailable" in live[1]
    assert "DEMO gate cycle raised" in demo[0]


def test_a_manual_run_does_not_mail(mails):
    _raises("run_live_gate", trigger="manual")
    assert mails == []


def test_an_unreadable_latch_mails_anyway_and_says_so(mails, monkeypatch):
    def broken(*a):
        raise db_module.sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(db_module, "earlier_cycle_errors", broken)
    _raises("run_live_gate", n=2)
    assert len(mails) == 2 and "latch could not be read" in mails[0][1]


def test_a_failing_mail_never_masks_the_cycles_exception(mails, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("smtp down")
    monkeypatch.setattr(alerts, "alert_gate_cycle_raised", boom)
    _raises("run_live_gate")                      # still RosterUnavailable, not RuntimeError


def test_a_clean_cycle_does_not_mail(mails):
    run_recorded("run_live_gate", "scheduler", lambda cycle: [])
    assert mails == []
