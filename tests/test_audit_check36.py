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


# ── Fail reasons (R053 a, 2026-12-18) ────────────────────────────────────────
# VA's short-history return ("only 8 trading days", pass False, no error) silenced the leg on 62 % / 75 % of rows in
# July / August 2026 while CHECK 36 read a 22 % pass rate, above its floor. On the real history (12-18 replay, by first
# evaluation of each ticker-day): July live 37/42, demo 37/46; August live 50/52, demo 51/52; September-December none.

def _va(passes, reason=None, ratio=None):
    r = {"pass": passes}
    if reason:
        r["reason"] = reason
    if ratio is not None:
        r["ratio"] = ratio
    return r


def _va_rows(ticker, day, va):
    return [(f"{day}T14:00:00+00:00", ticker, json.dumps({"volume_accumulation": va, "relative_strength": {"pass": True}}))]


def test_a_sub_check_failing_on_short_data_warns_though_its_pass_rate_is_above_the_floor(monkeypatch, tmp_path):
    # The founding shape: 4 of 16 pass (25 %, above 5 %), 11 of the 12 fails are "only 8 trading days".
    demo = []
    for i in range(4):
        demo += _va_rows(f"P{i}", "2026-12-01", _va(True, "up/down vol ratio 1.4 over 20d", 1.4))
    for i in range(11):
        demo += _va_rows(f"S{i}", "2026-12-02", _va(False, "only 8 trading days"))
    demo += _va_rows("M", "2026-12-03", _va(False, "up/down vol ratio 0.9 over 20d (distribution/neutral)", 0.9))
    out = _run(monkeypatch, _db(tmp_path, demo=demo))
    warn = [o for o in out if o[0] == "WARNING"]
    assert len(warn) == 1, out
    assert warn[0][2].startswith("demo: L5 POSITIONING sub-check 'volume_accumulation' failed on a data shortfall on 11 of its 12")


def test_measured_fails_and_error_fails_are_not_a_shortfall(monkeypatch, tmp_path):
    demo = []
    for i in range(12):
        demo += _va_rows(f"M{i}", "2026-12-02", _va(False, "up/down vol ratio 0.9 over 20d", 0.9))
    for i in range(12):
        demo += _va_rows(f"E{i}", "2026-12-03", {"pass": False, "error": "download error: timeout"})
    out = _run(monkeypatch, _db(tmp_path, demo=demo))
    assert not [o for o in out if o[0] == "WARNING" and "shortfall" in o[2]], out


def test_a_fail_without_its_measure_is_a_shortfall_whatever_its_reason_says():
    rows = [(f"2026-12-0{d}T14:00:00", "T", json.dumps({"unusual_calls": {"pass": False, "reason": "odd"}}))
            for d in range(1, 4)]
    rows += [("2026-12-04T14:00:00", "T", json.dumps({"unusual_calls": {"pass": False, "cv_ratio": 0.7}}))]
    assert cs._c36_shortfalls(rows) == {"unusual_calls": [4, 3]}


def test_a_replay_at_a_past_day_reads_only_its_window(monkeypatch, tmp_path):
    # Until 12-18 the query had no upper bound: a replay at a past `today` read through to the present.
    later = []
    for i in range(30):
        later += _va_rows(f"L{i}", "2026-12-20", _va(False, "ratio 0.9", 0.9))
    early = []
    for i in range(11):
        early += _va_rows(f"S{i}", "2026-12-02", _va(False, "only 8 trading days"))
    out = _run(monkeypatch, _db(tmp_path, demo=early + later))
    assert any("shortfall on 11 of its 11" in o[2] for o in out if o[0] == "WARNING"), out


def test_the_real_history_fires_in_july_and_august_and_not_september_to_november(monkeypatch):
    # The ruled control (R053 a): the founding months on the real rows, read-only; skipped without the database (CI).
    from pathlib import Path
    import pytest
    if not (Path(cs.REPO) / "data" / "apex.db").is_file():
        pytest.skip("needs data/apex.db")
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(cs, "flag", core.flag)
    fired = {}
    for day in (date(2026, 7, 31), date(2026, 8, 31), date(2026, 9, 30), date(2026, 10, 31), date(2026, 11, 30)):
        core.findings.clear()
        cs.check36(today=day)
        fired[day.month] = sorted(f[4].split(":")[0] for f in core.findings if f[0] == 36 and "data shortfall" in f[4])
    assert fired == {7: ["demo", "live"], 8: ["demo", "live"], 9: [], 10: [], 11: []}, fired


def test_unusual_calls_before_the_options_market_traded_is_not_a_shortfall():
    # Saturday 12-19 Inkommet 8: every demo "no volume today" fail sat 6-26 minutes after the open, the session's first
    # cycle; later cycles read real volume. Fails on the parent: [3, 3].
    nv = {"unusual_calls": {"pass": False, "reason": "no volume today", "call_vol": 0, "n_contracts_today": 0}}
    rows = [(f"2026-12-0{d}T14:36:31+00:00", "T", json.dumps(nv)) for d in (1, 2, 3)]          # 09:36 ET
    assert cs._c36_shortfalls(rows) == {}
    late = [("2026-12-04T17:36:00+00:00", "T", json.dumps(nv))]                                 # 12:36 ET: no volume all morning
    assert cs._c36_shortfalls(rows + late) == {"unusual_calls": [1, 1]}
    traded = {"unusual_calls": {"pass": False, "reason": "no volume today", "n_contracts_today": 4}}
    assert cs._c36_shortfalls([("2026-12-07T14:36:00+00:00", "T", json.dumps(traded))]) == {"unusual_calls": [1, 1]}


def test_the_universe_is_read_from_the_table_of_the_source_that_decided(monkeypatch, tmp_path):
    """R237 a: from 2026-12-28 a per-ticker row is decided on Alpaca's count, so the universe beside it is Alpaca's too."""
    rows = [("2026-12-08T15:00:00+00:00", "A", json.dumps({"put_call_ratio": {"pass": True, "pc_ratio": 0.5, "threshold_mode": "per_ticker_p25", **o}})) for o in ({}, {"source": "alpaca"})]
    assert cs._c36_pcr_table(rows[:1]) == "lock4_pcr_history" and cs._c36_pcr_table(rows) == "pcr_history_alpaca"
    assert cs._c36_pcr_table([("t", "A", "not json"), ("t", "A", json.dumps({"put_call_ratio": {"threshold_mode": "pooled_scalar", "source": "alpaca"}}))]) == "lock4_pcr_history"
    repo = _db(tmp_path, demo=[rows[1]])
    conn = sqlite3.connect(repo / "data" / "apex.db")
    conn.execute("CREATE TABLE pcr_history_alpaca (ticker TEXT, date TEXT, pcr REAL, is_dislocation INTEGER)")
    conn.executemany("INSERT INTO pcr_history_alpaca VALUES (?,?,?,0)", [("A", "2026-10-01", 1.0), ("B", "2026-10-01", 1.0), ("A", "2026-12-08", 0.2), ("B", "2026-12-08", 2.0)])
    conn.commit()
    conn.close()
    demo = next(t for s, _w, t in _run(monkeypatch, repo) if s == "INFO" and t.startswith("demo"))
    assert "universe 1/2 (50%) below the same estimator (pcr_history_alpaca)" in demo
