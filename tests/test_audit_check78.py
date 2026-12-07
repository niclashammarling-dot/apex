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
    conn.commit()
    conn.close()
    monkeypatch.setattr(cd, "REPO", tmp_path)
    monkeypatch.setattr(core, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cd, "flag", core.flag)
    monkeypatch.setattr(cd, "last_due_session", lambda due, due_offset_sessions=0: S[-1 - due_offset_sessions])
    asked = []
    monkeypatch.setattr(cd, "_nyse_sessions", lambda a, b: asked.append(b) or [d for d in S if a <= d <= b])

    def go(marker: str | None):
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
