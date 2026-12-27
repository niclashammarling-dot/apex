"""CHECK 78's completion marker (2026-12-07, item 6b; prep raw/notes/2026-12/2026-12-03-apex-6b-broad-catch-places-prep.md
item 7). An absent data/pcr_collect_done.json means "not finished yet" and drops the newest session back; a corrupt one
fell into the same branch silently. Now it is named, and the drop-back is kept. The calendar is stubbed: three sessions,
all collected, so the marker is the only thing that can produce a finding."""
import json
import sqlite3
from datetime import date

import pytest

S = [date(2026, 12, 2), date(2026, 12, 3), date(2026, 12, 4)]


@pytest.fixture
def run78(tmp_path, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_data as cd
    (tmp_path / "data").mkdir()
    conn = sqlite3.connect(tmp_path / "data/apex.db")
    conn.execute("CREATE TABLE lock4_pcr_history (date TEXT, ticker TEXT, pcr REAL)")
    conn.executemany("INSERT INTO lock4_pcr_history VALUES (?, 'AAPL', 0.7)", [(d.isoformat(),) for d in S])
    conn.execute("CREATE TABLE pcr_history_alpaca (date TEXT, ticker TEXT, pcr REAL)")
    conn.executemany("INSERT INTO pcr_history_alpaca VALUES (?, 'AAPL', 0.7)", [(d.isoformat(),) for d in S])
    conn.commit()
    conn.close()
    monkeypatch.setattr(cd, "REPO", tmp_path)
    monkeypatch.setattr(core, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cd, "flag", core.flag)
    monkeypatch.setattr(cd, "last_due_session", lambda due, due_offset_sessions=0: S[-1 - due_offset_sessions])
    asked = []
    monkeypatch.setattr(cd, "_nyse_sessions", lambda a, b: asked.append(b) or [d for d in S if a <= d <= b])

    def go(marker: str | None, sql: str = ""):
        if sql:
            c = sqlite3.connect(tmp_path / "data/apex.db")
            c.executescript(sql)
            c.close()
        if marker is not None:
            (tmp_path / "data/pcr_collect_done.json").write_text(marker)
        core.findings.clear()
        asked.clear()
        cd.check78()
        return [(f[2], f[4]) for f in core.findings if f[0] == 78], asked[-1]
    return go


def test_a_corrupt_marker_is_named_and_keeps_the_drop_back(run78):
    out, last = run78("{ not json")
    assert out == [("WARNING", out[0][1])] and out[0][1].startswith(
        "data/pcr_collect_done.json unreadable (JSONDecodeError")
    assert last == S[-2]                                     # the newest session is judged unfinished


def test_an_absent_marker_drops_back_silently(run78):
    out, last = run78(None)
    assert out == [] and last == S[-2]


def test_a_marker_for_the_newest_session_reads_it(run78):
    out, last = run78(json.dumps({"date": S[-1].isoformat()}))
    assert out == [] and last == S[-1]


def test_the_standing_gap_says_whether_a_book_reads_the_history(run78, tmp_path):
    """2026-12-27: the line said that a calibration read a 70 % sample, in a week when no book used it."""
    from audit import checks_data as cd
    days = [date(2026, 11, 30), date(2026, 12, 1), *S]
    cd._nyse_sessions = lambda a, b: [d for d in days if a <= d <= b]                    # the fixture puts the real one back
    for mode, words in (("pooled_scalar", "no book reads a ticker's own history today"), ("per_ticker_p25", "calibration reads a")):
        for b in ("demo", "live"):
            (tmp_path / f"data/{b}_config.json").write_text(json.dumps({"l5_positioning_leading_mode": mode}))
        (tmp_path / "data/pcr_collect_done.json").write_text(json.dumps({"date": "2026-12-04"}))
        from audit import _audit_core as core
        core.findings.clear()
        cd._c78_gaps("PCR history gap count", "lock4_pcr_history", "yfinance", {"2026-11-30", "2026-12-02", "2026-12-03", "2026-12-04"}, S[-1])
        assert [(f[2], words in f[4]) for f in core.findings] == [("INFO", True)], core.findings


def test_the_source_that_decides_is_counted_too(run78):
    """R237 a: Alpaca's evening can fail for every name while yfinance's lands, and its count is the one L5 reads."""
    done = json.dumps({"date": S[-1].isoformat()})
    out, _ = run78(done, f"DELETE FROM pcr_history_alpaca WHERE date = '{S[-1]}'")
    assert [s for s, _t in out] == ["CRITICAL"] and out[0][1].startswith(f"no Alpaca PCR rows for {S[-1]}")
    out, _ = run78(done, "DELETE FROM pcr_history_alpaca")
    assert [s for s, _t in out] == ["WARNING"] and out[0][1].startswith("table empty")
    out, _ = run78(done, "DROP TABLE pcr_history_alpaca")
    assert [s for s, _t in out] == ["WARNING"] and out[0][1].startswith("could not query pcr_history_alpaca")


def test_a_source_that_began_later_is_counted_from_its_own_first_day(run78):
    out, _ = run78(json.dumps({"date": S[-1].isoformat()}), f"DELETE FROM pcr_history_alpaca WHERE date = '{S[0]}'")
    assert out == []
