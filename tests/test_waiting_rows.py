"""A row that waits says for what, and is told when it has come (audit/waits.py, CHECK 115, 2026-12-25)."""
import sqlite3
from pathlib import Path

import pytest

from audit import waits

ROOT = Path(__file__).resolve().parent.parent
STATES = {"GAP-8": False, "GAP-9": True, "S41": True, "M5": False}


@pytest.fixture
def world(tmp_path, monkeypatch):
    """An apex tree with a roster and a database, and a vault beside it."""
    (tmp_path / "apex/data").mkdir(parents=True)
    (tmp_path / "vault/notes").mkdir(parents=True)
    (tmp_path / "apex/config.py").write_text("PAUSED = True\n")
    (tmp_path / "apex/backend").mkdir()
    (tmp_path / "apex/backend/db_schema.py").write_text("            CREATE TABLE IF NOT EXISTS new_ (\n                passed INTEGER);")
    (tmp_path / "vault/notes/x.md").write_text("## Result\n")
    con = sqlite3.connect(tmp_path / "apex/data/apex.db")
    con.execute("CREATE TABLE rows_ (code TEXT)")
    con.executemany("INSERT INTO rows_ VALUES (?)", [("CLAUDE",)] * 5 + [("OTHER",)] * 9)
    con.commit()
    con.close()
    monkeypatch.setattr(waits, "REPO", tmp_path / "apex")
    return {"db": tmp_path / "apex/data/apex.db", "vault": tmp_path / "vault", "states": STATES, "titles": {"APEX the promotion of demo's new form to live"}}


@pytest.mark.parametrize("text, state, how", [
    ("wakes(rows GAP-9)", "woken", "GAP-9 answered"),
    ("wakes(rows GAP-8, GAP-9)", "waiting", "1 of 2 answered, left: GAP-8"),
    ("wakes(rows GAP-9, M5)", "waiting", "left: M5"),
    ("wakes(rows GAP-9, M12)", "woken", "GAP-9, M12 answered"),                       # M12 has left the map: its own register row took over
    ("wakes(rows GAP-80)", "unreadable", "GAP-80 stand(s) nowhere"),
    ("wakes(count rows_ code='CLAUDE' >= 30)", "waiting", "5 of 30"),
    ("wakes(count rows_ code='CLAUDE' >= 5)", "woken", "5 of 5"),
    ("wakes(count gone code='CLAUDE' >= 5)", "unreadable", "no such table"),
    ("wakes(count new_ passed = 0 AND settled = 1 >= 30)", "waiting", "0 of 30, and no table before the backend's next start"),
    ("wakes(count rows_)", "unreadable", "is not"),
    ("wakes(files data/*.db >= 1)", "woken", "1 of 1 files"),
    ("wakes(files data/*.db >= 26)", "waiting", "1 of 26 files"),
    ("wakes(files data/weeks/*.parquet >= 26)", "waiting", "0 of 26 files"),
    ("wakes(files data/*.db)", "unreadable", "is not `<glob> >= N`"),
    ("wakes(file apex:config.py:^PAUSED = False)", "waiting", "does not stand in config.py"),
    ("wakes(file vault:notes/x.md:^## Result)", "woken", "stands in notes/x.md"),
    ("wakes(file apex:gone.py:x)", "unreadable", "is not there"),
    ("wakes(absent apex:config.py:PAUSED)", "waiting", "stands"),
    ("wakes(absent apex:gone.py:x)", "woken", "does not stand"),
    ("wakes(file other:config.py:x)", "unreadable", "KeyError"),
    ('wakes(date "APEX the promotion")', "waiting", "a day on INDEX"),
    ('wakes(date "APEX a row that is gone")', "unreadable", "no INDEX row"),
    ("wakes(words the season turns)", "waiting", "the season turns"),
    ("wakes(rows GAP-9) and wakes(count rows_ code='CLAUDE' >= 30)", "waiting", "5 of 30"),      # every part must hold
    ("parked by a ruling, no date", "asleep", "wakes(")])
def test_each_form_waits_wakes_or_says_it_cannot_be_read(world, text, state, how):
    s, said = waits.state(text, **world)
    assert s == state and how in said, (s, said)


REGISTER = """| S1 | open thing | x | have | open — read |
| S2 | waits | x | have | parked — `wakes(rows GAP-9)` by a ruling |
| S3 | waits, says nothing | x | have | parked by a ruling |
| S4 | gated | x | have | open, **gated**: `wakes(rows GAP-8)` |
| S5 | done | x | have | adopted — was parked |
"""
INDEX = """- **APEX a card** [layer: Q-SIG] `[gate: parked (was [blocked:]); wakes(rows GAP-8, GAP-9)]`
- **APEX woke once** `[gate: wakes(rows GAP-9) → woke 2026-12-23: done]`
- **Teaching: a plan** `[gate: the spring]`
- **APEX open work** `[ready: build; review 2026-12-30]`
"""


def test_the_rows_that_wait_are_the_parked_the_gated_and_apexs_open_gates():
    assert [(r[1]) for r in waits.waiting_rows(REGISTER, INDEX)] == ["S2", "S3", "S4", "APEX a card"]


def test_the_check_tells_a_woken_row_and_one_that_names_nothing(tmp_path, monkeypatch):
    from audit import _audit_core as core
    from audit import checks_code as cc
    (tmp_path / "repo/backend/backtest").mkdir(parents=True)
    (tmp_path / "vault/wiki/_index").mkdir(parents=True)
    (tmp_path / "repo" / waits.REGISTER).write_text(REGISTER)
    index = tmp_path / "vault/wiki/_index/INDEX.md"
    monkeypatch.setattr(cc, "REPO", tmp_path / "repo")

    def run(states=STATES):
        monkeypatch.setattr(core, "findings", [])
        monkeypatch.setattr(core, "skipped", [])
        monkeypatch.setattr(cc, "flag", core.flag)
        cc.check115(vault=tmp_path / "vault", states=states)
        return [(f[2], f[4]) for f in core.findings if f[0] == 115]

    assert run() == [] and core.skipped                                          # no vault: SKIPPED by name, never clean
    index.write_text(INDEX)
    out = run()
    assert [s for s, _ in out] == ["WARNING", "WARNING", "INFO"]
    assert out[0][1] == "S2 has what it waited for: GAP-9 answered" and out[1][1].startswith("S3 waits for nothing it names")
    assert out[2][1].startswith("4 row(s) wait, 2 still: S4: 0 of 1 answered, left: GAP-8; APEX a card: 1 of 2 answered")
    monkeypatch.setattr(waits, "read", lambda *a: (_ for _ in ()).throw(RuntimeError("broken")))
    assert run()[0][0] == "WARNING" and "did not evaluate: RuntimeError" in run()[0][1]


def test_every_waiting_row_of_the_register_says_for_what():
    """Read without the vault, so a row parked without its form fails here before it sleeps."""
    text = (ROOT / waits.REGISTER).read_text(encoding="utf-8")
    rows = waits.waiting_rows(text, "")
    assert len(rows) >= 5 and [n for _, n, t in rows if not waits.FORM.search(t)] == []


def test_the_map_tells_which_rows_are_answered():
    s = waits.map_states()
    assert len(s) > 300 and set(s.values()) == {True, False} and "S7" in s
