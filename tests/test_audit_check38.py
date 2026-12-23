"""CHECK 38 (live entry absence-of-activity) counts tickers assessed per day, not rows (2026-12-14, probe T7; the class
CHECK 36, 80 and 90 were fixed for). Until then M=5 rows a day confirmed an active day, which one ticker evaluated five
cycles met; the filter breakdown counted rows too."""
import sqlite3

import pytest

from backend.gate.lock_codes import FLAG_RULES


@pytest.fixture
def run38(tmp_path, monkeypatch):
    import audit.checks_gate as cg
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "apex.db"
    c = sqlite3.connect(db)
    for table in ("live_gate_history", "demo_gate_history"):      # both books since 2026-12-18
        c.execute(f"CREATE TABLE {table} (id INTEGER PRIMARY KEY, timestamp TEXT, ticker TEXT, gate_decision TEXT, "
                  "stop_code TEXT, " + ", ".join(f"{k} INTEGER" for k in FLAG_RULES) + ")")
    c.commit()
    c.close()
    monkeypatch.setattr(cg, "REPO", tmp_path)
    found = []
    monkeypatch.setattr(cg, "flag", lambda num, name, sev, where, msg: found.append((sev, msg)))

    def add(day, ticker, n, decision="FILTERED_L3_SCORE", stop="FILTERED_L3_SCORE", book="live"):
        c = sqlite3.connect(db)
        for i in range(n):
            c.execute(f"INSERT INTO {book}_gate_history (timestamp, ticker, gate_decision, stop_code) VALUES (?, ?, ?, ?)",
                      (f"{day}T15:{i:02d}:00+00:00", ticker, decision, stop))
        c.commit()
        c.close()

    def run():
        found.clear()
        cg.check38()
        return list(found)
    return add, run


DAYS = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07"]


def test_one_ticker_evaluated_many_cycles_is_not_an_active_day(run38):
    add, run = run38
    for d in DAYS:
        add(d, "AAPL", 10)
    assert run() == []


def test_several_tickers_a_day_without_an_entry_warn_with_rows_beside(run38):
    add, run = run38
    for d in DAYS:
        for t in ("AAPL", "MSFT", "NVDA"):
            add(d, t, 4)
    out = run()
    assert len(out) == 1 and out[0][0] == "WARNING", out
    assert "avg 3 tickers assessed/day (12 rows)" in out[0][1] and "FILTERED_L3_SCORE 100%" in out[0][1], out


@pytest.mark.parametrize("read_on, spy_on, sev, says", [
    ("2026-12-04", "2026-12-04", "INFO", "the regime's allocation as of 2026-12-04; SPY against its average as of 2026-12-04"),
    ("2026-12-03", "2026-12-04", "WARNING", "the regime's allocation was read as of 2026-12-03, not the session before (2026-12-04)"),
    ("2026-12-04", "2026-12-02", "WARNING", "SPY against its average was read as of 2026-12-02")])
def test_a_silence_the_closing_rules_explain_is_info_only_on_fresh_data(run38, tmp_path, read_on, spy_on, sev, says):
    """2026-12-23: the books had been closed by rule since 12-14 and the check warned every night. A regime or a trend read on
    old data closes the gate just the same, and that is the fault this check is for."""
    add, run = run38
    c = sqlite3.connect(tmp_path / "data/apex.db")
    c.execute("CREATE TABLE sector_posterior_history (date TEXT, sector TEXT)")
    c.execute("INSERT INTO sector_posterior_history VALUES (?, 'Energy')", (read_on,))
    for table in ("live_gate_history", "demo_gate_history"):
        c.execute(f"ALTER TABLE {table} ADD COLUMN decision_reason TEXT")
    c.commit()
    c.close()
    for d in DAYS:
        for t in ("AAPL", "MSFT"):
            add(d, t, 3, "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_REGIME")
        add(d, "NVDA", 3, "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_MARKET_TREND")
    c = sqlite3.connect(tmp_path / "data/apex.db")
    c.execute("UPDATE live_gate_history SET decision_reason = ? WHERE stop_code LIKE '%MARKET_TREND'",
              (f"Market falling: SPY 731.48 on {spy_on} under its 50-day average 738.74 (-1.0%)",))
    c.commit()
    c.close()
    (got, text), = run()
    assert got == sev and says in text, text


def test_a_silence_from_the_later_locks_stays_a_warning(run38, tmp_path):
    add, run = run38
    c = sqlite3.connect(tmp_path / "data/apex.db")
    c.execute("ALTER TABLE live_gate_history ADD COLUMN decision_reason TEXT")
    c.commit()
    c.close()
    for d in DAYS:
        add(d, "AAPL", 3, "FILTERED_L1_ELIGIBILITY", "FILTERED_L1_ELIGIBILITY_REGIME")
        for t in ("MSFT", "NVDA"):
            add(d, t, 3, "FILTERED_L5_POSITIONING", "FILTERED_L5_POSITIONING_LEADING")
    (got, text), = run()
    assert got == "WARNING" and "5 of 15 ticker-days closed by a market or sector rule" in text, text


def test_each_book_is_judged_on_its_own_rows(run38):
    # The three-book rule (2026-12-18): demo silent five active days warns as demo; live's one entry keeps it clean.
    add, run = run38
    for d in DAYS:
        for t in ("AAPL", "MSFT", "NVDA"):
            add(d, t, 2, book="demo")
            add(d, t, 2, book="live")
    add(DAYS[-1], "AAPL", 1, decision="TRADE_EXECUTED", stop=None, book="live")
    out = run()
    assert len(out) == 1 and out[0][1].startswith("demo: 5 active trading days"), out
