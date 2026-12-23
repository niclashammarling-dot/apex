"""
L5 POSITIONING per-ticker PCR baseline (pcr_baseline.py), its wiring into
_check_put_call_ratio / evaluate_chain, and CHECK 80's branches.
"""
import json
import sqlite3
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from backend.gate import l5_positioning as l4
from backend.gate import pcr_baseline as pb
from tests.book_cfg import live_cfg


def _rows(spec: dict[str, list[float]]) -> list[dict]:
    return [{"ticker": t, "date": f"2026-06-{i+1:02d}", "pcr": v}
            for t, xs in spec.items() for i, v in enumerate(xs)]


@pytest.fixture(autouse=True)
def _fresh_cache():
    pb._cache = {"date": None, "pooled": None, "pooled_n": 0, "by_ticker": {}}
    yield
    pb._cache = {"date": None, "pooled": None, "pooled_n": 0, "by_ticker": {}}


# ── estimator ─────────────────────────────────────────────────────────────────

def test_partial_pooling_shrinks_by_n_toward_pooled_p25():
    spec = {"HI": [2.0] * 30, "LO": [0.2] * 30, "NEW": [0.9, 0.9, 0.9]}
    with patch("backend.db.get_pcr_history", return_value=_rows(spec)):
        pooled = np.percentile([v for xs in spec.values() for v in xs], pb.PCR_DESIGN_PCT)
        hi, new = pb.pcr_threshold_for("HI"), pb.pcr_threshold_for("NEW")
    k = pb.PCR_SHRINK_K
    assert hi["n_obs"] == 30 and hi["shrink_w"] == round(30 / (30 + k), 3)
    assert hi["threshold"] == pytest.approx(30 / (30 + k) * 2.0 + k / (30 + k) * pooled, abs=1e-3)
    assert new["threshold"] == pytest.approx(3 / (3 + k) * 0.9 + k / (3 + k) * pooled, abs=1e-3)
    # no cliff: n=3 is neither trusted fully nor discarded
    assert 0 < new["shrink_w"] < hi["shrink_w"] < 1


def test_unknown_ticker_gets_pooled_p25_with_zero_weight():
    with patch("backend.db.get_pcr_history", return_value=_rows({"A": [0.5] * 10, "B": [1.5] * 10})):
        r = pb.pcr_threshold_for("ZZZ")
    assert r["n_obs"] == 0 and r["shrink_w"] == 0.0
    assert r["threshold"] == r["pooled_p25"]


def test_empty_table_yields_no_baseline():
    with patch("backend.db.get_pcr_history", return_value=[]):
        assert pb.pcr_threshold_for("A") is None


def test_baseline_is_built_once_per_day():
    with patch("backend.db.get_pcr_history", return_value=_rows({"A": [0.5] * 5})) as m:
        pb.pcr_threshold_for("A")
        pb.pcr_threshold_for("A")
        assert m.call_count == 1
        pb.get_baseline(refresh=True)
        assert m.call_count == 2


def test_the_usual_is_read_from_the_source_that_decides(monkeypatch):
    """R237 a: a name's own usual put/call from the count the check itself reads, never the other source's."""
    asked = []
    monkeypatch.setattr("backend.db.get_pcr_history", lambda **kw: asked.append(kw["source"]) or _rows({"A": [0.5] * 5}))
    for source in ("alpaca", "yfinance"):
        monkeypatch.setattr(l4, "PCR_OI_SOURCE", source)
        pb.get_baseline(refresh=True)
    assert asked == ["alpaca", "yfinance"]


def test_the_history_of_each_source_comes_from_its_own_table():
    from backend import db
    db.insert_pcr_observation("ZZTOP", "2026-12-23", 0.5)
    db.insert_pcr_alpaca_observation("ZZTOP", "2026-12-23", "2026-12-22", 0.9, "2026-12-26", "2027-01-02", 100, 90)
    try:
        got = {s: [r["pcr"] for r in db.get_pcr_history("ZZTOP", source=s)] for s in ("yfinance", "alpaca")}
        assert got == {"yfinance": [0.5], "alpaca": [0.9]} and [r["pcr"] for r in db.get_pcr_history("ZZTOP")] == [0.5]
    finally:
        conn = db.get_db()
        for table in db.PCR_HISTORY_TABLES.values():
            conn.execute(f"DELETE FROM {table} WHERE ticker = 'ZZTOP'")
        conn.commit()
        conn.close()


# ── gate check ────────────────────────────────────────────────────────────────

def _chains(call_oi: int, put_oi: int):
    return [(pd.DataFrame({"openInterest": [call_oi]}), pd.DataFrame({"openInterest": [put_oi]}))]


def test_pooled_scalar_mode_is_unchanged():
    r = l4._check_put_call_ratio(_chains(100, 80), ticker="A", mode="pooled_scalar")
    assert r["pass"] is True and r["threshold"] == l4.PCR_THRESHOLD
    assert r["threshold_mode"] == "pooled_scalar" and "own_p25" not in r


def test_per_ticker_mode_uses_the_ticker_threshold():
    with patch("backend.db.get_pcr_history", return_value=_rows({"A": [1.5] * 30, "B": [0.3] * 30})):
        # pc = 1.2: fails the pooled scalar, passes A's own P25 (≈1.5 shrunk toward pooled)
        r = l4._check_put_call_ratio(_chains(100, 120), ticker="A", mode="per_ticker_p25")
    assert r["threshold_mode"] == "per_ticker_p25"
    assert r["pass"] is True and r["threshold"] > l4.PCR_THRESHOLD
    assert r["n_obs"] == 30 and r["own_p25"] == 1.5
    assert "[per_ticker_p25]" in r["reason"]


def test_per_ticker_mode_falls_back_when_no_baseline_and_says_so():
    with patch("backend.db.get_pcr_history", return_value=[]):
        r = l4._check_put_call_ratio(_chains(100, 80), ticker="A", mode="per_ticker_p25")
    assert r["threshold_mode"] == "pooled_scalar_fallback"
    assert r["threshold"] == l4.PCR_THRESHOLD and r["pass"] is True


def test_chain_passes_cfg_mode_to_l5_positioning():
    from backend.gate.types import LockResult
    with patch("backend.gate.chain.l1_eligibility_evaluate", return_value=LockResult.pass_(lock_id=1, score=0.9, reason="", data={})), \
         patch("backend.gate.l2_risk.earnings_lock", return_value=(LockResult.pass_(lock_id=2, score=1.0, reason="", data={}), "pass")), \
         patch("backend.gate.chain.l3_score_evaluate", return_value=LockResult.pass_(lock_id=3, score=0.9, reason="", data={})), \
         patch("backend.gate.chain.l4_sentiment_evaluate", return_value=LockResult.pass_(lock_id=4, score=0.9, reason="", data={})), \
         patch("backend.gate.chain.l5_positioning_evaluate", return_value=LockResult.fail(lock_id=5, reason="x", data={})) as m5:
        from backend.gate.chain import evaluate_chain
        evaluate_chain("A", "Energy", 0.9, {}, live_cfg({"l5_positioning_leading_mode": "per_ticker_p25"}))
    assert m5.call_args.kwargs["pcr_mode"] == "per_ticker_p25"


def test_demo_reads_its_leading_mode_from_its_file_and_neither_book_has_defaults():
    """Neither book has defaults (live since 2026-11-21, R090 a; demo since 2026-11-30, R162 a): each file is the only
    source, so demo's leading mode is read from data/demo_config.json (per-ticker P25 until 2026-12-22, pooled since: R218)."""
    from pathlib import Path

    import backend.demo_config as demo
    import backend.live_config as live
    tracked = json.loads((Path(__file__).resolve().parents[1] / "data" / "demo_config.json").read_text())
    assert tracked["l5_positioning_leading_mode"] == "pooled_scalar"
    assert not hasattr(demo, "_defaults") and not hasattr(live, "_defaults")
    from backend.live_config import _PROMOTE_EXCLUDE
    assert "l5_positioning_leading_mode" not in _PROMOTE_EXCLUDE   # promote carries it, deliberately


# ── CHECK 80 ──────────────────────────────────────────────────────────────────

def _c80_db(path, base, post, hist):
    """Each row is its own ticker-day unless it names a timestamp (CHECK 80 counts each ticker-day's first evaluation
    since 2026-12-12): base rows from 2026-05-22 a day apart, post rows from 2026-09-18 at 14:00, a day apart."""
    from datetime import date, timedelta
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE demo_gate_history (id INTEGER PRIMARY KEY, timestamp TEXT, ticker TEXT, l5_positioning_checks TEXT)")
    conn.execute("CREATE TABLE lock4_pcr_history (ticker TEXT, pcr REAL, is_dislocation INTEGER DEFAULT 0)")
    for i, (t, passed, *ts) in enumerate(base):
        day = ts[0] if ts else f"{date(2026, 5, 22) + timedelta(days=i)}T14:00:00"
        conn.execute("INSERT INTO demo_gate_history (timestamp, ticker, l5_positioning_checks) VALUES (?, ?, ?)",
                     (day, t, json.dumps({"put_call_ratio": {"pass": passed, "pc_ratio": 0.7}})))
    for i, (t, passed, mode, *ts) in enumerate(post):
        day = ts[0] if ts else f"{date(2026, 9, 18) + timedelta(days=i)}T14:00:00"
        conn.execute("INSERT INTO demo_gate_history (timestamp, ticker, l5_positioning_checks) VALUES (?, ?, ?)",
                     (day, t, json.dumps({"put_call_ratio": {"pass": passed, "pc_ratio": 0.7, "threshold_mode": mode}})))
    conn.executemany("INSERT INTO lock4_pcr_history (ticker, pcr) VALUES (?, ?)", hist)
    conn.commit()
    conn.close()


def _sessions_until(last):
    """CHECK 80 lists every closed calendar session through today (2026-10-04);
    the fixtures pin the list so the sessions after their rows don't read 0/19."""
    from audit import checks_gate as cg
    real = cg._c80_closed_sessions
    return lambda since: [d for d in real(since) if d <= last]


def _run80(tmp_path, monkeypatch, base, post, hist, last="2026-09-18", mode=None):
    from audit import checks_gate as cg
    from audit import _audit_core as core
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    if mode:
        (repo / "data/demo_config.json").write_text(json.dumps({"l5_positioning_leading_mode": mode}))
    _c80_db(repo / "data/apex.db", base, post, hist)
    monkeypatch.setattr(cg, "_c80_closed_sessions", _sessions_until(last))
    monkeypatch.setattr(cg, "REPO", repo)
    monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "idle", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check80()
    return [(f[2], f[4]) for f in core.findings if f[0] == 80]


HIST = [("BLK", 1.5)] * 20 + [("OPN", 0.3)] * 20   # BLK: own P25 > 0.85; OPN: median < 0.85


def test_check80_reports_accumulating_when_thin(tmp_path, monkeypatch):
    out = _run80(tmp_path, monkeypatch, [("OPN", True), ("BLK", False)], [("OPN", True, "per_ticker_p25")], HIST)
    assert len(out) == 1 and out[0][0] == "INFO" and "accumulating" in out[0][1]
    assert "1/100" in out[0][1]


def test_check80_counts_fallback_rows_as_warning(tmp_path, monkeypatch):
    out = _run80(tmp_path, monkeypatch, [], [("OPN", True, "pooled_scalar_fallback")] * 3, HIST)
    assert any(s == "WARNING" and "3 demo L5 POSITIONING row(s)" in f for s, f in out)


def test_check80_warns_when_composition_does_not_rotate(tmp_path, monkeypatch):
    base = [("OPN", True)] * 25 + [("BLK", False)] * 75          # 25% baseline
    # 240 rows, 30% blocked-class evaluations, 30 passes all from OPN: rate halves (12.5%), no rotation
    post = [("OPN", True, "per_ticker_p25")] * 30 + [("OPN", False, "per_ticker_p25")] * 138 \
         + [("BLK", False, "per_ticker_p25")] * 72
    out = _run80(tmp_path, monkeypatch, base, post, HIST)
    assert len(out) == 1 and out[0][0] == "WARNING"
    assert "composition did not rotate" in out[0][1]
    assert "estimator is not delivering" not in out[0][1]


def test_check80_warns_when_rate_does_not_move(tmp_path, monkeypatch):
    base = [("OPN", True)] * 25 + [("BLK", False)] * 75
    post = [("OPN", True, "per_ticker_p25")] * 15 + [("BLK", True, "per_ticker_p25")] * 15 \
         + [("OPN", False, "per_ticker_p25")] * 45 + [("BLK", False, "per_ticker_p25")] * 45   # 25%, rotated
    out = _run80(tmp_path, monkeypatch, base, post, HIST)
    assert out[0][0] == "WARNING" and "estimator is not delivering" in out[0][1]


def test_check80_is_closed_while_demo_runs_another_mode_and_opens_again(tmp_path, monkeypatch):
    """2026-12-22 (R218): demo back on the pooled limit. The rows that warn under per_ticker_p25 are history then."""
    base = [("OPN", True)] * 25 + [("BLK", False)] * 75
    post = [("OPN", True, "per_ticker_p25")] * 30 + [("OPN", False, "per_ticker_p25")] * 138 \
         + [("BLK", False, "per_ticker_p25")] * 72 + [("OPN", True, "pooled_scalar_fallback")] * 3
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    closed = _run80(tmp_path / "a", monkeypatch, base, post, HIST, mode="pooled_scalar")
    from audit import _audit_core as core
    assert closed == [] and [(i[0], "read closed" in i[3], "30/240" in i[3]) for i in core.idle if i[0] == 80] == [(80, True, True)]
    opened = _run80(tmp_path / "b", monkeypatch, base, post, HIST, mode="per_ticker_p25")
    assert [s for s, _ in opened] == ["WARNING", "WARNING"]


def test_check80_clean_read_is_info_with_numbers(tmp_path, monkeypatch):
    base = [("OPN", True)] * 25 + [("BLK", False)] * 75
    post = [("OPN", True, "per_ticker_p25")] * 20 + [("BLK", True, "per_ticker_p25")] * 12 \
         + [("OPN", False, "per_ticker_p25")] * 100 + [("BLK", False, "per_ticker_p25")] * 100   # 13.8%, rotated
    out = _run80(tmp_path, monkeypatch, base, post, HIST)
    assert len(out) == 1 and out[0][0] == "INFO"
    assert "32/232 = 13.8%" in out[0][1] and "blocked-under-0.85 names: 38% of passes" in out[0][1]


def test_check80_counts_each_ticker_days_first_evaluation_with_rows_beside(tmp_path, monkeypatch):
    """2026-12-12 (CHECK 36's 12-09 class): a failing ticker is evaluated again every cycle, a passing one moves on.
    OPN passes once a day on 10 days; BLK fails five cycles a day on 10 days: rows read 10/60 (16.7 %), the
    ticker-days 10/20 (50 %)."""
    post = []
    for d in range(10):
        day = f"2026-09-{18 + d:02d}"
        post.append(("OPN", True, "per_ticker_p25", f"{day}T14:00:00"))
        post += [("BLK", False, "per_ticker_p25", f"{day}T{14 + h}:20:00") for h in range(5)]
    out = _run80(tmp_path, monkeypatch, [("OPN", True)], post, HIST, last="2026-09-18")
    line = next(t for _, t in out if "per_ticker_p25:" in t)
    assert "10/20 = 50.0%" in line and "of ticker-days" in line and "(rows 10/60)" in line, line


def test_check80_reports_session_coverage_against_the_calendar(tmp_path, monkeypatch):
    # fixture writes every post row at one timestamp on 2026-09-18 → 1 cycle of 19 expected
    out = _run80(tmp_path, monkeypatch, [("OPN", True)], [("OPN", True, "per_ticker_p25")], HIST)
    assert any("Session coverage since build" in t and "09-18 1/19" in t for _, t in out)


def test_check80_warns_when_three_sessions_are_under_half_covered(tmp_path, monkeypatch):
    from audit import checks_gate as cg
    from audit import _audit_core as core
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True)
    _c80_db(repo / "data/apex.db", [("OPN", True)], [("OPN", True, "per_ticker_p25")], HIST)
    conn = sqlite3.connect(repo / "data/apex.db")
    for d in ("2026-09-21", "2026-09-22", "2026-09-23"):      # three full sessions, 2 cycles each
        for hm in ("14:00", "14:20"):
            conn.execute("INSERT INTO demo_gate_history (timestamp, ticker, l5_positioning_checks) VALUES (?, ?, ?)",
                         (f"{d}T{hm}:00", "OPN", json.dumps({"put_call_ratio": {"pass": True, "pc_ratio": 0.7, "threshold_mode": "per_ticker_p25"}})))
    conn.commit(); conn.close()
    monkeypatch.setattr(cg, "_c80_closed_sessions", _sessions_until("2026-09-23"))
    monkeypatch.setattr(cg, "REPO", repo); monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", []); monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check80()
    out = [(f[2], f[4]) for f in core.findings if f[0] == 80]
    assert any(sev == "WARNING" and "coverage" in t and "scheduled" in t for sev, t in out)


def test_check80_counts_a_session_with_no_rows_as_zero(tmp_path, monkeypatch):
    """2026-10-04: a session with no demo rows was dropped from the list, so a dead
    or fully quiet day raised the trailing mean instead of lowering it."""
    out = _run80(tmp_path, monkeypatch, [("OPN", True)], [("OPN", True, "per_ticker_p25")], HIST,
                 last="2026-09-22")
    line = next(t for _, t in out if "Session coverage since build" in t)
    assert "09-18 1/19, 09-21 0/19, 09-22 0/19" in line, line


def test_check80_closed_sessions_leave_out_today_while_its_window_is_open(monkeypatch):
    from audit import checks_gate as cg
    monkeypatch.setattr(cg, "_c82_open_day", lambda: "2026-09-18")
    days = cg._c80_closed_sessions("2026-09-16")
    assert days[:2] == ["2026-09-16", "2026-09-17"] and "2026-09-18" not in days
    assert "2026-09-19" not in days                     # Saturday
