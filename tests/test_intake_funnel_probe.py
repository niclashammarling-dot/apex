"""Intake funnel probe (2026-12-03): each cycle class on a fixture with a known answer, the trace read before the
session, and both trace controls. A temporary DB only; production is never opened."""
import json
import sqlite3

import pytest

from scripts import intake_funnel_probe as ifp


def _db(path, cycles, rows, trades=()):
    c = sqlite3.connect(path)
    c.execute("CREATE TABLE gate_cycles (id INTEGER PRIMARY KEY, job TEXT, trigger TEXT, started_at TEXT, finished_at TEXT,"
              " outcome TEXT, reason TEXT, stale_excluded INTEGER, held_at_start INTEGER,"
              " l2_risk_max_positions_count INTEGER)")
    c.execute("CREATE TABLE live_gate_history (id INTEGER PRIMARY KEY, timestamp TEXT, cycle_started_at TEXT, ticker TEXT,"
              " sector TEXT, stop_code TEXT, gate_decision TEXT)")
    c.execute("CREATE TABLE live_trades (id INTEGER PRIMARY KEY, timestamp TEXT, exited_at TEXT, outcome TEXT)")
    for t, x, o in trades:
        c.execute("INSERT INTO live_trades (timestamp, exited_at, outcome) VALUES (?, ?, ?)", (t, x, o))
    for started, held, mx in cycles:
        c.execute("INSERT INTO gate_cycles (job, started_at, reason, stale_excluded, held_at_start,"
                  " l2_risk_max_positions_count) VALUES ('run_live_gate', ?, 'evaluated', 0, ?, ?)", (started, held, mx))
    c.execute("INSERT INTO gate_cycles (job, started_at, held_at_start, l2_risk_max_positions_count)"
              " VALUES ('run_gate', '2026-11-03T15:00:00+00:00', 0, 9)")             # demo: never read
    for started, ticker, sector, code in rows:
        c.execute("INSERT INTO live_gate_history (timestamp, cycle_started_at, ticker, sector, stop_code, gate_decision)"
                  " VALUES (?, ?, ?, ?, ?, 'X')", (started, started, ticker, sector, code))
    c.commit()
    c.close()


def _trace(path, records):
    path.write_text("\n".join(json.dumps({"date": d, "sector": s, "allocation": a}) for d, s, a in records) + "\n")


UNIVERSE = {"Energy": 2, "RealEstate": 3, "Technology": 1}
T = "2026-11-0{}T15:{:02d}:00+00:00"


def test_stage_maps_every_kind_of_code():
    assert ifp.stage("FILTERED_L1_ELIGIBILITY_POSITION_OPEN") == "held"
    assert ifp.stage("FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL") == "price"
    assert ifp.stage("FILTERED_L1_ELIGIBILITY_MACRO_EVENT") == "calendar"
    assert ifp.stage("FILTERED_L0_PORTFOLIO_HALT_M4_DRAWDOWN") == "portfolio"
    assert ifp.stage("FILTERED_L5_POSITIONING_LEADING") == "later"
    assert ifp.stage("FILTERED_L2_RISK_SECTOR_CAP") == "later"
    assert ifp.stage("TRADE_EXECUTED") == "entered"
    assert ifp.stage(None) == "unknown" and ifp.stage("FILTERED_UNKNOWN") == "unknown"


def test_trace_is_read_from_the_last_close_before_the_session(tmp_path):
    _trace(tmp_path / "t.jsonl", [("2026-11-02", "Energy", 0.5), ("2026-11-02", "RealEstate", 0.0),
                                  ("2026-11-03", "Energy", 0.0), ("2026-11-03", "Energy", 0.4)])   # a replay wins
    tr = ifp.read_trace(tmp_path / "t.jsonl")
    assert tr == {"2026-11-02": {"Energy"}, "2026-11-03": {"Energy"}}
    assert ifp.open_sectors(tr, "2026-11-03") == {"Energy"}            # 11-02's close, not 11-03's own
    assert ifp.open_sectors(tr, "2026-11-02") is None
    assert ifp.ny_date("2026-11-04T02:30:00+00:00") == "2026-11-03"


def test_each_cycle_class_and_the_controls(tmp_path):
    _trace(tmp_path / "t.jsonl", [("2026-11-02", "Energy", 0.6), ("2026-11-02", "RealEstate", 0.0),
                                  ("2026-11-03", "Energy", 0.0), ("2026-11-03", "RealEstate", 0.0)])
    cycles = [(T.format(3, m), 2, 9) for m in range(7)] + [(T.format(3, 7), 9, 9), (T.format(4, 0), 1, 9)]
    rows = [
        (T.format(3, 0), "XOM", "Energy", "TRADE_EXECUTED"),                         # entered
        (T.format(3, 1), "XOM", "Energy", "FILTERED_L1_ELIGIBILITY_POSITION_OPEN"),  # held
        (T.format(3, 2), "XOM", "Energy", "FILTERED_L1_ELIGIBILITY_POSITION_OPEN"),  # price reaches further
        (T.format(3, 2), "CVX", "Energy", "FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL"),
        (T.format(3, 3), "CVX", "Energy", "FILTERED_L5_POSITIONING_LEADING"),        # a later lock
        (T.format(3, 4), "O", "RealEstate", "FILTERED_L1_ELIGIBILITY_REGIME"),       # only a closed sector: score
        (T.format(3, 5), "CVX", "Energy", "FILTERED_L1_ELIGIBILITY_MACRO_EVENT"),    # calendar
        (T.format(3, 6), "O", "RealEstate", "FILTERED_L4_SENTIMENT_GROK"),           # past regime in a closed sector
        (T.format(3, 6), "XOM", "Energy", "FILTERED_L1_ELIGIBILITY_REGIME"),         # regime stop in an open sector
        (T.format(3, 7), "CVX", "Energy", "FILTERED_L5_POSITIONING_LEADING"),        # slots full
    ]
    _db(tmp_path / "a.db", cycles, rows)
    cyc, rw, tr = ifp.load(tmp_path / "a.db", "2026-11-03", "2026-11-05")
    assert len(cyc) == 9 and tr == []
    out = ifp.funnel(cyc, rw, ifp.read_trace(tmp_path / "t.jsonl"), UNIVERSE, tr)
    by = out["by_session"]["2026-11-03"]
    assert by == {"entered": 1, "held: open-sector names held or cooling": 1, "price above the largest notional": 1,
                  "a later lock": 1, "score: no open-sector name cleared it": 1, "calendar": 1, "slots full": 1,
                  "regime stop in an open sector (trace disagrees)": 1}
    assert out["by_session"]["2026-11-04"] == {"regime: no sector open": 1}
    assert out["ticker_cycles"] == 6 * 9 and out["score_or_stale"] == 6 * 9 - len(rows)
    assert out["control_regime_rows_in_open_sectors"] == 1
    assert out["control_rows_past_regime_in_closed_sectors"] == 1
    assert out["per_sector"]["Energy"]["open cycles"] == 8
    assert out["per_sector"]["Energy"]["open cycles with no candidate"] == 1            # cycle :04
    assert "RealEstate" not in out["per_sector"]
    assert out["held_source"] == {"gate_cycles": 9} and out["control_recount_equals_held_at_start"] == [0, 9]


def test_a_cycle_without_held_at_start_is_recounted_from_live_trades(tmp_path):
    _trace(tmp_path / "t.jsonl", [("2026-11-02", "Energy", 0.6)])
    s0, s1, s2 = T.format(3, 0), T.format(3, 1), T.format(3, 2)
    trades = [("2026-11-01T15:00:00+00:00", None, "OPEN")] * 9 + [
        ("2026-11-01T15:00:00+00:00", "2026-11-03T15:00:30+00:00", "WIN"),     # exits between s0 and s1
        ("2026-11-03T15:01:30+00:00", None, "OPEN"),                            # enters between s1 and s2
        ("2026-11-01T15:00:00+00:00", None, "CANCELLED")]                       # never held
    _db(tmp_path / "a.db", [(s0, None, None), (s1, 9, 9), (s2, None, None)],
        [(s, "XOM", "Energy", "FILTERED_L5_POSITIONING_LEADING") for s in (s0, s1, s2)], trades)
    cyc, rw, tr = ifp.load(tmp_path / "a.db", "2026-11-03", "2026-11-04")
    assert ifp.open_at(tr, s0) == 10 and ifp.open_at(tr, s1) == 9 and ifp.open_at(tr, s2) == 10
    out = ifp.funnel(cyc, rw, ifp.read_trace(tmp_path / "t.jsonl"), UNIVERSE, tr)
    assert out["cycle_class"] == {"slots full": 3}
    assert out["held_source"] == {"recount, max assumed": 2, "gate_cycles": 1} and out["assumed_max_positions"] == 9
    assert out["control_recount_equals_held_at_start"] == [1, 1] and out["held_range"] == [9, 10]


def test_main_writes_the_archive_and_refuses_an_empty_window(tmp_path):
    _trace(tmp_path / "t.jsonl", [("2026-11-02", "Energy", 0.6)])
    _db(tmp_path / "a.db", [(T.format(3, 0), 0, 9)], [(T.format(3, 0), "XOM", "Energy", "TRADE_EXECUTED")])
    args = ["--db", str(tmp_path / "a.db"), "--trace", str(tmp_path / "t.jsonl"), "--since", "2026-11-03",
            "--until", "2026-11-04", "--out", str(tmp_path / "out")]
    assert ifp.main(args, universe=UNIVERSE) == 0
    got = json.loads((tmp_path / "out" / "intake_funnel.json").read_text())
    assert got["cycle_class"] == {"entered": 1} and got["window"] == ["2026-11-03", "2026-11-04"]
    with pytest.raises(SystemExit, match="no live gate cycle"):
        ifp.main(args[:4] + ["--since", "2026-12-01", "--until", "2026-12-02"], universe=UNIVERSE)
