"""CHECK 113 and audit/shared_canon.json (vault INDEX "APEX canonical shared list for the three books", 2026-12-22; Niclas
2026-12-18: "parity mellan alla gemensamma uppgifter såsom namn, sektorer, moduler etc"). Founding faults, found by its
first run: Materials, excluded in config since 2026-07-07, stood as an active sector in App.jsx and RegimeBayes.jsx, and
SectorRotation.jsx had no colour for Homebuilders and Transportation."""
import json
import os
import re
import shutil
import sqlite3
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from audit import _audit_core as core
from audit import checks_config as cc

ROOT = Path(__file__).resolve().parents[1]
CANON = json.loads((ROOT / "audit/shared_canon.json").read_text(encoding="utf-8"))
TODAY = date(2026, 12, 22)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """The files the check reads, copied, and a database where both books hold one equal signal."""
    names = {"audit/shared_canon.json", "data/tickers.json", "backend/config.py", "data/config_book_differences.json",
             "data/live_config.json", "data/demo_config.json", "backend/gate/gate_runner.py", "backend/db.py"}      # db.py gives two sources on
    for i in CANON["shared"]:
        names |= {i["source"], *(r for r in i.get("readers", {}).values() if r), *(c["file"] for c in i.get("copies", []))}
    for n in names:
        (tmp_path / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / n, tmp_path / n)
    old = datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp()
    os.utime(tmp_path / "data/tickers.json", (old, old))
    conn = sqlite3.connect(tmp_path / "data/apex.db")
    for b in ("demo", "live"):
        conn.execute(f"CREATE TABLE {b}_gate_history (id INTEGER PRIMARY KEY, timestamp TEXT, ticker TEXT, sector TEXT, "
                     "signal_score REAL, ticker_signal TEXT, pre_rotation INTEGER, earnings_near INTEGER, "
                     "days_to_earnings INTEGER, l1_eligibility_reason TEXT, signal_ts TEXT, bar_date TEXT, "
                     "cycle_started_at TEXT)")
    conn.execute("CREATE TABLE gate_cycles (job TEXT, started_at TEXT, reason TEXT)")
    conn.execute("CREATE TABLE sector_snapshots (sector TEXT, timestamp TEXT)")
    conn.commit()
    conn.close()
    monkeypatch.setattr(cc, "REPO", tmp_path)
    monkeypatch.setattr(core, "REPO", tmp_path)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "idle", [])
    _row(tmp_path, "demo")
    _row(tmp_path, "live")
    return tmp_path


def _row(repo, book, ticker="AAPL", sector="Technology", score=0.71, ts="2026-12-21T15:00:00+00:00", earnings=0):
    conn = sqlite3.connect(repo / "data/apex.db")
    conn.execute(f"INSERT INTO {book}_gate_history (timestamp, ticker, sector, signal_score, earnings_near, signal_ts, "
                 "bar_date, cycle_started_at) VALUES (?, ?, ?, ?, ?, ?, '2026-12-21', ?)",
                 (ts, ticker, sector, score, earnings, ts, ts))
    conn.commit()
    conn.close()


def _edit(repo, rel, old, new):
    p = repo / rel
    s = p.read_text(encoding="utf-8")
    assert old in s, (rel, old)
    p.write_text(s.replace(old, new), encoding="utf-8")


def _out():
    core.findings.clear()
    cc.check113(today=TODAY)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 113]


def _bad():
    return [f for f in _out() if f[0] != "INFO"]


def test_the_repo_as_it_stands_holds_the_canon_and_says_what_it_read(repo):
    out = _out()
    assert [f for f in out if f[0] != "INFO"] == []
    assert len(out) == 1 and "14 shared items read; 1 signals held by both books" in out[0][2]
    listed = json.loads((ROOT / "data/config_book_differences.json").read_text(encoding="utf-8"))["differences"]
    assert f"config ({len(listed)} keys)" in out[0][2] and "real_behaviour" in out[0][2]


def test_the_canon_names_things_that_exist():
    active = {int(n) for n in re.findall(r"^\| (\d+) \|", (ROOT / "audit/CHECKS.md").read_text(), re.M)}
    for i in CANON["shared"]:
        assert (ROOT / i["source"]).exists() and i["what"], i["id"]
        assert set(i.get("readers", {"demo": 1, "live": 1, "real": 1})) == {"demo", "live", "real"}, i["id"]
        for book, r in i.get("readers", {}).items():
            assert r or i["missing"].get(book), f"{i['id']}: {book} has no reader and no reason"
        for h in i.get("held_by", []):
            assert int(h[6:]) in active if h.startswith("CHECK ") else (ROOT / h).exists(), (i["id"], h)
    for d in CANON["differs"]:
        assert d["why"] and (ROOT / d["where"]).exists(), d["id"]


def test_founding_an_excluded_sector_shown_as_active_and_a_sector_without_its_colour(repo):
    app, reg, rot = ("frontend/src/App.jsx", "frontend/src/components/RegimeBayes.jsx",
                     "frontend/src/components/SectorRotation.jsx")
    _edit(repo, app, 'displayName: "Materials",      excluded: true', 'displayName: "Materials",      excluded: false')
    _edit(repo, reg, '"Utilities", "Materials"]', '"Utilities"]')
    _edit(repo, reg, '"Communication","RealEstate"', '"Communication","Materials","RealEstate"')
    _edit(repo, rot, '  Homebuilders:    "#0aac23",\n', "")
    got = _bad()
    assert {f[0] for f in got} == {"WARNING"}
    assert [(f[1], f[2]) for f in got] == [
        (app, "sector_names: SECTOR_META.Materials: excluded False, config has True"),
        (rot, "sector_names: SECTOR_COLORS lacks Homebuilders"),
        (reg, "sector_names: ACTIVE_SECTORS holds Materials, not in the tradable set"),
        (reg, "sector_names: EXCLUDED_SECTORS lacks Materials")]


def test_python_copies_and_etfs_are_read(repo):
    _edit(repo, "backend/sector_regime.py", '"RealEstate"}', '"Real Estate"}')
    _edit(repo, "backend/gate/l5_positioning.py", '"ITB"', '"XHB"')
    _edit(repo, "frontend/src/App.jsx", "const SECTOR_META", "const META")
    got = {(f[0], f[2]) for f in _bad()}
    assert ("WARNING", "sector_names: CYCLICAL+DEFENSIVE lacks RealEstate") in got
    assert ("WARNING", "sector_names: _build_sector_etf.Homebuilders: ETF XHB, the roster has ITB") in got
    assert any(s == "WARNING" and "SECTOR_META not found" in t for s, t in got)          # moved copy: not read as clean


def test_a_book_with_its_own_definition_or_another_source_is_told(repo):
    live, demo = "backend/gate/gate_runner_live.py", "backend/gate/gate_runner.py"
    with (repo / live).open("a", encoding="utf-8") as f:
        f.write("\n\ndef compute_sector_regime(x):\n    return x\n")
    _edit(repo, demo, "from backend.sector_caps import compute_dynamic_caps", "from backend.wallet import compute_dynamic_caps")
    with (repo / demo).open("a", encoding="utf-8") as f:
        f.write('\n_ROSTER = "data/tickers.json"\n')
    got = [(f[0], f[1], f[2]) for f in _bad()]
    assert ("WARNING", live, "signal_definitions: the live book defines its own compute_sector_regime "
                              "(source backend/sector_regime.py)") in got
    assert ("WARNING", demo, "dynamic_caps: the demo book does not read compute_dynamic_caps from backend.sector_caps "
                              "(source backend/sector_caps.py)") in got
    assert any(p == demo and "opens tickers.json itself" in t for _, p, t in got) and len(got) == 3


def test_rows_that_differ_between_the_books_are_told_and_a_null_is_not(repo):
    ts = "2026-12-21T16:00:00+00:00"
    _row(repo, "demo", "MSFT", score=0.70, ts=ts)
    _row(repo, "live", "MSFT", score=0.66, ts=ts)
    _row(repo, "demo", "NVDA", score=None, ts=ts)
    _row(repo, "live", "NVDA", score=0.8, ts=ts)
    assert [f[2] for f in _bad()] == ["signal_score differs between the books on the same signal: 1 "
                                      "(MSFT 2026-12-21T16:00 demo 0.7 live 0.66)"]


def test_founding_an_earnings_window_that_differs_between_the_books_is_told(repo):
    """The parity defect of November 2026: demo's earnings window was 1 day, live's 2."""
    _row(repo, "demo", "MSFT", ts="2026-12-21T16:00:00+00:00", earnings=0)
    _row(repo, "live", "MSFT", ts="2026-12-21T16:00:00+00:00", earnings=1)
    assert [f[2] for f in _bad()] == ["earnings_near differs between the books on the same signal: 1 "
                                      "(MSFT 2026-12-21T16:00 demo 0 live 1)"]


def test_every_gate_column_is_placed_as_same_or_may_differ_with_its_reason():
    """Niclas 2026-12-22: "vilka som borde vara samma och vilka som kan skilja. Alltså medvetna val"."""
    from backend.db import get_db
    with get_db() as conn:
        have = {r[1] for b in ("demo", "live") for r in conn.execute(f"PRAGMA table_info({b}_gate_history)")}
    g = CANON["gate_columns"]
    assert not set(g["same"]) & set(g["may_differ"])
    assert have == set(g["same"]) | set(g["may_differ"]), "place the column in audit/shared_canon.json gate_columns"
    assert all(why for part in g.values() for why in part.values())


def test_a_row_off_the_roster_counts_only_after_the_roster_last_changed(repo):
    for b in ("demo", "live"):
        _row(repo, b, "MSFT", sector="Communication", ts="2026-12-21T16:00:00+00:00")
    assert sorted(f[2] for f in _bad()) == [
        f"{b} sector is not the roster's: 1 (MSFT Communication (roster Technology))" for b in ("demo", "live")]
    moved = datetime(2026, 12, 21, 20, tzinfo=timezone.utc).timestamp()                   # moved after that cycle
    os.utime(repo / "data/tickers.json", (moved, moved))
    assert _bad() == []


def test_config_drift_and_a_new_real_module_are_warnings(repo):
    cfg = json.loads((repo / "data/demo_config.json").read_text())
    (repo / "data/demo_config.json").write_text(json.dumps({**cfg, "take_profit_pct": 0.5}))
    (repo / "backend/gate/gate_runner_real.py").write_text("def run():\n    pass\n")
    (repo / "backend/backtest").mkdir(parents=True, exist_ok=True)
    (repo / "backend/backtest/real_book_2026_12.py").write_text("def one_run():\n    pass\n")      # research: no book of its own
    got = _bad()
    assert [f[0] for f in got] == ["WARNING", "WARNING"]
    assert "backend/gate/gate_runner_real.py" in got[0][2] and "sector_roster" in got[0][2] and "backtest" not in got[0][2]
    assert "take_profit_pct" in got[1][2] and "not listed" in got[1][2]


def test_nothing_compared_is_never_clean(repo):
    conn = sqlite3.connect(repo / "data/apex.db")
    conn.execute("DELETE FROM demo_gate_history")
    conn.commit()
    conn.close()
    assert [f[2] for f in _out()] == ["did not evaluate: no signal held by both books since 2026-12-15"]
    (repo / "data/apex.db").write_text("not a database, only a text file long enough to be read as a header" * 3)
    assert [f[0] for f in _out()] == ["WARNING"]
    (repo / "audit/shared_canon.json").write_text("{")
    assert [(f[0], f[2][:16]) for f in _out()] == [("WARNING", "did not evaluate")]


@pytest.mark.parametrize("ended, said", [
    (["book_full", "book_full", "loss_cap"], ["demo has asked about nobody since 2026-12-15; its cycles ended book_full 2, loss_cap 1"]),
    (["drawdown_guard"], ["demo has asked about nobody since 2026-12-15; its cycles ended drawdown_guard 1"]),      # the last stop, R242
    (["book_full", "data_unreachable"], None),             # a book that could not ask is not a book that had no reason to
    ([], None),                                            # no cycle at all: the scheduler stood still
])
def test_a_book_with_nobody_to_ask_about_leaves_nothing_to_compare(repo, ended, said):
    # 2026-12-27, found in the rehearsal of a fall over New Year: demo full, or live with nobody over the bar, for seven days wrote
    # no row, and the check said "did not evaluate" every evening as it would for a join that had stopped matching.
    conn = sqlite3.connect(repo / "data/apex.db")
    conn.execute("DELETE FROM demo_gate_history")
    conn.executemany("INSERT INTO gate_cycles VALUES (?, ?, ?)",
                     [("run_gate", "2026-12-21T15:00:00+00:00", why) for why in ended] + [("run_gate", "2026-12-01T15:00:00+00:00", "evaluated")])
    conn.commit()
    conn.close()
    out = _out()
    assert ([f[2] for f in out], [i[3] for i in core.idle]) == (
        ([], said) if said else (["did not evaluate: no signal held by both books since 2026-12-15"], []))


@pytest.mark.parametrize("read_at, quiet", [
    ("2026-12-21T15:42:00+00:00", True),        # demo's one cycle, then a reading of the scores, then live's first: 2026-12-28 as it was
    ("2026-12-21T15:30:00+00:00", False),       # one reading for both, and still no signal in common: the join has failed
])
def test_two_books_that_asked_on_different_readings_leave_nothing_to_compare(repo, read_at, quiet):
    """Found in the rehearsal of 2027-01-04: demo had filled its places in one cycle a week before and asked nobody since, and every evening from
    New Year's Day would have said "did not evaluate"."""
    conn = sqlite3.connect(repo / "data/apex.db")
    for book, at in (("demo", "2026-12-21T15:36:00+00:00"), ("live", "2026-12-21T15:48:00+00:00")):
        conn.execute(f"UPDATE {book}_gate_history SET signal_ts = ?, cycle_started_at = ?, timestamp = ?", (at, at, at))
    conn.execute("INSERT INTO sector_snapshots VALUES ('Technology', ?)", (read_at,))
    conn.commit()
    conn.close()
    out = [f[2] for f in _out()]
    assert ([i[3] for i in core.idle], out) == (
        (["the books have not asked about one name on one reading of the scores since 2026-12-15"], []) if quiet
        else ([], ["did not evaluate: no signal held by both books since 2026-12-15"]))


def test_the_nightly_run_reaches_the_check(repo, monkeypatch):
    called = []
    for n in (4, 9, 11, 13, 21, 37, 40):
        monkeypatch.setattr(cc, f"check{n}", lambda n=n: called.append(n))
    real = cc.check113
    monkeypatch.setattr(cc, "check113", lambda: (called.append(113), real(today=TODAY)))
    cc.run()
    assert called == [4, 9, 11, 13, 21, 37, 40, 113]
    assert [f[2] for f in core.findings] == ["INFO"]
