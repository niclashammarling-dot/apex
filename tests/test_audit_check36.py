"""CHECK 36 — L5 POSITIONING sub-check pass rates, per book, by ticker-day (rewritten 2026-12-09).

The 12-08 WARNING "put_call_ratio passed 9/196 (4.6 %)" read `signals` (demo only), named no book
or PCR mode and counted cycle rows: a candidate that fails L5 is evaluated again every cycle, so
failing ticker-days carried 5.5 rows each against 1 for passing ones. Each test below fails on
the parent (it read `signals`, which these fixtures do not create, and returned silently)."""
import json
import sqlite3
from datetime import date

from audit import _audit_core as core
from audit import checks_sector as cs

TODAY = date(2026, 12, 9)


def _db(tmp_path, live=(), demo=(), pcr=()):
    (tmp_path / "data").mkdir()
    conn = sqlite3.connect(tmp_path / "data" / "apex.db")
    for t in ("live_gate_history", "demo_gate_history"):
        conn.execute(f"CREATE TABLE {t} (timestamp TEXT, ticker TEXT, l5_positioning_checks TEXT)")
    conn.execute("CREATE TABLE lock4_pcr_history (ticker TEXT, date TEXT, pcr REAL, is_dislocation INTEGER)")
    conn.executemany("INSERT INTO live_gate_history VALUES (?,?,?)", live)
    conn.executemany("INSERT INTO demo_gate_history VALUES (?,?,?)", demo)
    conn.executemany("INSERT INTO lock4_pcr_history VALUES (?,?,?,0)", pcr)
    conn.commit()
    conn.close()
    return tmp_path


def _checks(pcr_pass, mode="per_ticker_p25", rs_pass=True):
    return json.dumps({
        "put_call_ratio": {"pass": pcr_pass, "pc_ratio": 0.5 if pcr_pass else 1.5, "threshold": 0.7,
                           **({"threshold_mode": mode} if mode else {})},
        "relative_strength": {"pass": rs_pass},
    })


def _run(monkeypatch, repo):
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cs, "flag", core.flag)
    monkeypatch.setattr(cs, "REPO", repo)
    cs.check36(today=TODAY)
    return [(f[2], f[3], f[4]) for f in core.findings if f[0] == 36]


def _day_rows(ticker, day, passes, n_rows, mode="per_ticker_p25"):
    """A ticker-day: first evaluation passes or fails; a failing candidate is evaluated n_rows times."""
    return [(f"{day}T{14 + i // 3:02d}:{(i % 3) * 20:02d}:00+00:00", ticker, _checks(passes, mode))
            for i in range(n_rows)]


def test_re_evaluated_failing_candidates_do_not_read_as_a_dead_sub_check(monkeypatch, tmp_path):
    # 3 ticker-days pass once and move on; 7 fail and are evaluated 20 times each.
    # Rows: 3 of 143 pass (2.1 %, the parent's WARNING); first evaluations: 3 of 10.
    demo = []
    for i in range(3):
        demo += _day_rows(f"P{i}", f"2026-12-0{i + 1}", True, 1)
    for i in range(7):
        demo += _day_rows(f"F{i}", f"2026-12-0{i + 1}", False, 20)
    out = _run(monkeypatch, _db(tmp_path, demo=demo))
    assert not [o for o in out if o[0] == "WARNING"]
    info = [o for o in out if o[1].endswith("demo_gate_history")]
    assert len(info) == 1 and "put_call_ratio 3/10 (30%)" in info[0][2] and "10 ticker-days, 143 rows" in info[0][2]


def test_a_dead_sub_check_warns_naming_book_and_mode(monkeypatch, tmp_path):
    demo = []
    for i in range(12):
        demo += _day_rows(f"T{i}", f"2026-11-{18 + i}", False, 2)
    out = _run(monkeypatch, _db(tmp_path, demo=demo))
    warn = [o for o in out if o[0] == "WARNING"]
    assert len(warn) == 1
    assert warn[0][2].startswith("demo, PCR mode per_ticker_p25 12: ")
    assert "'put_call_ratio' passed 0/12 ticker-days" in warn[0][2]


def test_each_book_is_read_from_its_own_history_and_labelled(monkeypatch, tmp_path):
    live = _day_rows("L", "2026-12-01", True, 1, mode="pooled_scalar")
    demo = _day_rows("D", "2026-12-01", False, 3)
    out = _run(monkeypatch, _db(tmp_path, live=live, demo=demo))
    by_where = {o[1]: o[2] for o in out if o[0] == "INFO"}
    assert by_where["data/apex.db:live_gate_history"].startswith("live (PCR mode by ticker-day: pooled_scalar 1)")
    assert by_where["data/apex.db:demo_gate_history"].startswith("demo (PCR mode by ticker-day: per_ticker_p25 1)")


def test_rows_before_the_mode_key_are_labelled_as_such(monkeypatch, tmp_path):
    out = _run(monkeypatch, _db(tmp_path, live=_day_rows("L", "2026-12-01", True, 1, mode=None)))
    assert "unlabelled (before 2026-09-17) 1" in [o for o in out if "live_gate" in o[1]][0][2]


def test_demo_pcr_sits_beside_the_universe_under_the_same_estimator(monkeypatch, tmp_path):
    # History before the window: X's 25th percentile is about 0.5 (4 obs; pooled the same).
    pcr = [("X", f"2026-11-0{d}", v) for d, v in zip(range(1, 5), (0.4, 0.5, 0.6, 0.7))]
    # In the window: two collector rows, one under the threshold, one over.
    pcr += [("X", "2026-12-01", 0.1), ("X", "2026-12-02", 2.0)]
    out = _run(monkeypatch, _db(tmp_path, demo=_day_rows("X", "2026-12-01", True, 1), pcr=pcr))
    demo = [o for o in out if "demo_gate" in o[1]][0][2]
    assert "PCR per-ticker P25: gate 1/1 (100%), universe 1/2 (50%) below the same estimator" in demo


def test_a_book_with_no_l5_row_says_nothing_to_judge(monkeypatch, tmp_path):
    out = _run(monkeypatch, _db(tmp_path))
    assert sorted(o[2] for o in out) == [
        "demo: no L5 POSITIONING evaluation since 2026-11-09, nothing to judge",
        "live: no L5 POSITIONING evaluation since 2026-11-09, nothing to judge",
    ]
    assert all(o[0] == "INFO" for o in out)


def test_rows_outside_the_window_are_not_read(monkeypatch, tmp_path):
    old = _day_rows("O", "2026-11-01", False, 5)
    out = _run(monkeypatch, _db(tmp_path, demo=old))
    assert [o[2] for o in out if "demo_gate" in o[1]] == [
        "demo: no L5 POSITIONING evaluation since 2026-11-09, nothing to judge"]


def test_a_missing_table_warns_did_not_evaluate(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    sqlite3.connect(tmp_path / "data" / "apex.db").execute("CREATE TABLE other (x)").connection.close()
    out = _run(monkeypatch, tmp_path)
    warn = [o for o in out if o[0] == "WARNING"]
    assert len(warn) == 2 and all("did not evaluate" in w[2] and "no such table" in w[2] for w in warn)


def test_a_file_that_is_not_a_database_warns_and_is_left_untouched(monkeypatch, tmp_path):
    (tmp_path / "data").mkdir()
    db = tmp_path / "data" / "apex.db"
    db.write_bytes(b"not a database" * 64)
    out = _run(monkeypatch, tmp_path)
    assert out and all(o[0] == "WARNING" for o in out)
    assert db.read_bytes() == b"not a database" * 64
