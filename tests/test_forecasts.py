"""The analysts' forecasts, kept once a week (backend/data/forecasts.py, CHECK 118; 2026-12-26). Yahoo is never asked here."""
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from backend import db_backup
from backend.data import forecasts

REPO = Path(__file__).resolve().parents[1]
SATURDAY = date(2026, 12, 26)


def _period(name="0q", eps=2.5, **o):
    """One period as Yahoo gives it: some figures in a box with their text, some bare, one not at all."""
    return {"period": name, "endDate": "2027-01-31", "earningsEstimate": {"avg": {"raw": eps, "fmt": "2.50"}, "low": 2.0, "high": {"raw": 3.0}, "yearAgoEps": {"raw": 1.5}, "numberOfAnalysts": {"raw": 44}, "earningsCurrency": "USD"},
            "epsTrend": {"7daysAgo": {"raw": 2.4}, "30daysAgo": {"raw": 2.3}, "60daysAgo": {"raw": 2.2}, "90daysAgo": {}}, "epsRevisions": {"upLast7days": {"raw": 3}, "downLast7Days": {"raw": 1}},
            "revenueEstimate": {"avg": {"raw": 100.0}}, **o}


@pytest.fixture(autouse=True)
def elsewhere(tmp_path, monkeypatch):
    monkeypatch.setattr(forecasts, "FOLDER", tmp_path / "data" / "forecasts")
    monkeypatch.setattr(forecasts, "_asked", lambda t: pytest.fail(f"Yahoo asked about {t}"))
    return tmp_path


def test_a_period_becomes_a_row_and_one_without_a_mean_does_not():
    rows = forecasts.rows_of("NVDA", [_period(), _period("+1y", eps=None)])
    assert len(rows) == 1
    r = rows[0]
    assert (r["ticker"], r["period"], r["ends"], r["currency"]) == ("NVDA", "0q", "2027-01-31", "USD")
    assert (r["eps"], r["eps_low"], r["eps_year_ago"], r["eps_analysts"], r["eps_7"], r["eps_90"], r["up_7"], r["down_7"], r["revenue"]) == (2.5, 2.0, 1.5, 44, 2.4, None, 3, 1, 100.0)
    assert set(r) == {"ticker", "period", "ends", "currency", *forecasts.FIELDS}


def test_the_library_still_keeps_the_whole_answer(monkeypatch):
    """The day the periods end is in Yahoo's answer and in none of the library's tables, so its own keeping place is read."""
    import yfinance as yf
    from yfinance.scrapers.analysis import Analysis
    monkeypatch.setattr(Analysis, "_fetch", lambda self, modules: {"quoteSummary": {"result": [{"earningsTrend": {"trend": [_period()]}}]}})
    monkeypatch.undo()                                       # the fixture's guard off, for the real function
    monkeypatch.setattr(Analysis, "_fetch", lambda self, modules: {"quoteSummary": {"result": [{"earningsTrend": {"trend": [_period()]}}]}})
    assert forecasts._asked("NVDA")[0]["endDate"] == "2027-01-31" and yf.__version__


def test_what_failed_is_asked_once_more_and_nobodys_forecast_is_an_answer():
    asked, slept = [], []

    def ask(t):
        asked.append(t)
        if t == "BAD" or (t == "LATE" and asked.count("LATE") == 1):
            raise ConnectionError("429")
        return [] if t == "NONE" else [_period()]
    rows, lacking = forecasts.fetch(["AAA", "BAD", "LATE", "NONE"], ask, slept.append)
    assert [r["ticker"] for r in rows] == ["AAA", "LATE"] and lacking == {"BAD": "ConnectionError: 429", "NONE": forecasts.NOBODY}
    assert asked == ["AAA", "BAD", "LATE", "NONE", "BAD", "LATE"] and slept.count(forecasts.REST) == 1
    slept.clear()
    assert forecasts.fetch(["NONE"], ask, slept.append)[1] == {"NONE": forecasts.NOBODY} and forecasts.REST not in slept


def test_when_yahoo_has_stopped_answering_the_rest_are_left_for_the_second_round():
    asked = []

    def ask(t):
        asked.append(t)
        raise ConnectionError("429")
    rows, lacking = forecasts.fetch([f"T{i}" for i in range(50)], ask, lambda s: None)
    assert rows == [] and len(asked) == 2 * forecasts.REFUSED and list(lacking.values()).count("not asked") == 50 - forecasts.REFUSED


@pytest.mark.parametrize("today, kept, due", [
    (date(2026, 12, 26), [], True), (date(2026, 12, 26), [date(2026, 12, 19)], True), (date(2026, 12, 26), [date(2026, 12, 26)], False),
    (date(2026, 12, 25), [date(2026, 12, 19)], False), (date(2026, 12, 28), [date(2026, 12, 19)], True), (date(2027, 1, 1), [date(2026, 12, 28)], False), (date(2027, 1, 2), [date(2026, 12, 28)], True)])
def test_it_is_due_on_saturday_and_until_it_has_come(monkeypatch, today, kept, due):
    monkeypatch.setattr(forecasts, "kept", lambda folder=None: kept)
    assert forecasts.due(today) is due


def _run(monkeypatch, capsys, *argv, names=("AAA", "BBB"), without=()):
    monkeypatch.setattr(forecasts, "names", lambda: list(names))
    monkeypatch.setattr(forecasts, "fetch", lambda t: ([{**forecasts.rows_of(n, [_period()])[0]} for n in names if n not in without], dict.fromkeys(without, "ConnectionError: 429")))
    rc = forecasts.main(list(argv))
    return rc, capsys.readouterr().out


def test_a_run_writes_the_week_and_its_copy_and_then_says_not_due(monkeypatch, capsys, tmp_path):
    synced = tmp_path / "offhost"
    synced.mkdir()
    monkeypatch.setattr(db_backup, "offhost_dir", lambda: synced)
    rc, said = _run(monkeypatch, capsys, "--if-due")
    file = forecasts.FOLDER / f"{forecasts.kept()[0]}.parquet"
    assert rc == 0 and "2 of 2 names, 2 rows" in said and "copied off the computer" in said
    table = pd.read_parquet(file)
    assert list(table["ticker"]) == ["AAA", "BBB"] and datetime.fromisoformat(table["at"][0]).date() == forecasts.kept()[0]
    assert pd.read_parquet(synced / "forecasts" / file.name).equals(table) and not list(forecasts.FOLDER.glob("*.partial")) and not list(synced.glob("*.parquet"))
    rc, said = _run(monkeypatch, capsys, "--if-due")
    assert (rc, said) == (0, f"forecasts: not due, 1 weeks kept, the newest {forecasts.kept()[0]}\n")
    monkeypatch.setattr(db_backup, "offhost_dir", lambda: None)
    assert "NOT copied off the computer" in _run(monkeypatch, capsys, "--fetch")[1]


def test_too_few_names_write_nothing(monkeypatch, capsys):
    names = [f"T{i}" for i in range(20)]
    assert _run(monkeypatch, capsys, "--fetch", names=names, without=names[:2])[0] == 1 and forecasts.kept() == []
    rc, said = _run(monkeypatch, capsys, "--fetch", names=names, without=names[:1])
    assert rc == 0 and "19 of 20 names" in said and "without: T0 (1 ConnectionError: 429)" in said


def test_every_name_a_book_may_buy_is_asked_about():
    from backend.ticker_config import get_sectors, index_names
    names = forecasts.names()
    assert {t for c in get_sectors().values() for t in c["tickers"]} | {t for s in index_names().values() for t in s} == set(names) and len(names) > 450


# ── CHECK 118 and the noon run ────────────────────────────────────────────────

def _check(monkeypatch, folder, today, copies):
    from audit import _audit_core as core
    from audit import checks_data as cd
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [], raising=False)
    cd.check118(today=today, folder=folder, copies=copies)
    return [(f[2], f[4]) for f in core.findings if f[0] == 118]


def test_a_week_nobody_kept_is_told_from_monday(monkeypatch, tmp_path):
    folder, away = tmp_path / "forecasts", tmp_path / "no-such-folder"
    assert _check(monkeypatch, folder, SATURDAY, away) == []                                   # never run here: skipped by name
    folder.mkdir()
    assert _check(monkeypatch, folder, SATURDAY, away) == []                                   # the first Saturday: nothing to judge yet
    assert "no forecasts kept since Saturday 2026-12-26: " in _check(monkeypatch, folder, date(2026, 12, 28), away)[0][1]
    monkeypatch.setattr(forecasts, "FOLDER", folder)
    forecasts.keep(forecasts.rows_of("AAA", [_period()]), date(2026, 12, 19), datetime(2026, 12, 19, 12, tzinfo=UTC))
    kept = [("INFO", "1 week(s) kept, the newest 2026-12-19 with 1 names")]
    assert _check(monkeypatch, folder, SATURDAY, away) == kept and _check(monkeypatch, folder, date(2026, 12, 27), away) == kept
    monday = _check(monkeypatch, folder, date(2026, 12, 28), away)
    assert monday[0][0] == "WARNING" and "since Saturday 2026-12-26, the newest are of 2026-12-19" in monday[0][1] and monday[1:] == kept


def test_a_week_on_one_disk_alone_and_one_that_cannot_be_read(monkeypatch, tmp_path):
    folder, synced = tmp_path / "forecasts", tmp_path / "offhost"
    folder.mkdir()
    synced.mkdir()
    monkeypatch.setattr(forecasts, "FOLDER", folder)
    file = forecasts.keep(forecasts.rows_of("AAA", [_period()]), SATURDAY, datetime(2026, 12, 26, 12, tzinfo=UTC))
    assert [s for s, _ in _check(monkeypatch, folder, SATURDAY, synced)] == ["WARNING", "INFO"]
    (synced / "forecasts").mkdir()
    (synced / "forecasts" / file.name).write_bytes(b"x")
    assert [s for s, _ in _check(monkeypatch, folder, SATURDAY, synced)] == ["INFO"]
    file.write_bytes(b"not a table")
    got = _check(monkeypatch, folder, SATURDAY, synced)
    assert [s for s, _ in got] == ["WARNING"] and "could not be read" in got[0][1]


@pytest.mark.parametrize("audit, fetch", [(0, 1), (3, 0)])
def test_the_noon_run_asks_after_the_audit_and_keeps_its_answer(tmp_path, audit, fetch):
    """The script itself, with a Python that only says what it was asked: the forecasts come last, and never turn the audit's answer."""
    (tmp_path / "logs").mkdir()
    py = tmp_path / "py"
    py.write_text(f'#!/bin/bash\necho "asked: $*"\ncase "$*" in *publish_state*) exit {audit};; *forecasts*) exit {fetch};; esac\n')
    py.chmod(0o755)
    r = subprocess.run(["bash", str(REPO / "scripts/audit_publish.sh")], env={"APEX_ROOT": str(tmp_path), "APEX_PYTHON": str(py), "PATH": "/usr/bin:/bin"}, check=False)
    log = next((tmp_path / "logs").glob("audit_publish_*.log")).read_text()
    assert r.returncode == audit and f"end: rc={audit}" in log and f"forecasts: rc={fetch}" in log
    assert log.index("asked: -u -m audit.publish_state --midday") < log.index(f"end: rc={audit}") < log.index("asked: -u -m backend.data.forecasts --if-due")
