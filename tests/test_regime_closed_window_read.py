"""scripts/regime_closed_window_read.py: protocol v1's dates by rule and the pure measures (built 2026-12-17, before
episode 1's read; vault raw/notes/2026-11/2026-11-23-apex-regime-closed-window-protocol.md)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("rcw", ROOT / "scripts/regime_closed_window_read.py")
rcw = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(rcw)

# The logged series 10-30..12-16 (logs/market_window_*.log, read 2026-12-17), qualifiers by D.
SERIES = {"2026-10-29": 2, "2026-10-30": 2, "2026-11-02": 3, "2026-11-03": 3, "2026-11-04": 3, "2026-11-05": 3,
          "2026-11-06": 3, "2026-11-09": 3, "2026-11-10": 3, "2026-11-11": 3, "2026-11-12": 2, "2026-11-13": 2,
          "2026-11-16": 1, "2026-11-17": 1, "2026-11-18": 0, "2026-11-19": 0, "2026-11-20": 0, "2026-11-23": 0,
          "2026-11-24": 0, "2026-11-25": 0, "2026-11-27": 0, "2026-11-30": 1, "2026-12-01": 1, "2026-12-02": 3}
SESSIONS = sorted(SERIES) + ["2026-12-03"]


def test_episode_1_dates_by_rule():
    # Sealed 11-23 from the logged series: narrowing start 11-12, close 11-18; reopen 11-30 (first D with >= 1).
    # 10-30 (2) -> 11-02 (3) is a rise, so the non-rising run ending at the close starts 11-02.
    eps = rcw.detect(SERIES)
    assert [(e["narrowing_start"], e["close"], e["reopen"]) for e in eps] == [("2026-11-12", "2026-11-18", "2026-11-30")]


def test_the_narrowing_start_is_the_first_drop_of_the_run():
    # Without the 11-02 rise the run reaches back to 10-29, and its first drop (4 -> 3 on 10-30) is the start.
    eps = rcw.detect({**SERIES, "2026-10-29": 4, "2026-10-30": 3})
    assert eps[0]["narrowing_start"] == "2026-10-30"


def test_parse_series_keeps_the_last_line_of_a_d():
    text = ("2026-11-18 x | INFO | Regime [2026-11-17] leader=Energy (0.41) | 1 qualifiers | p\n"
            "2026-11-18 y | INFO | Regime [2026-11-17] leader=Energy (0.40) | 2 qualifiers | p\n")
    assert rcw.parse_series([text]) == {"2026-11-17": 2}


def test_phases_follow_the_governing_rule():
    ep = {"narrowing_start": "2026-11-12", "close": "2026-11-18", "reopen": "2026-11-30"}
    ph = rcw.phases(ep, SESSIONS, "2026-12-17")
    assert ph["phase_a"] == ["2026-11-13", "2026-11-16", "2026-11-17", "2026-11-18"]       # protocol: 4 sessions
    assert ph["phase_b"][0] == "2026-11-19" and ph["phase_b"][-1] == "2026-11-30" and len(ph["phase_b"]) == 7
    open_ep = {**ep, "reopen": None}
    assert rcw.phases(open_ep, SESSIONS, "2026-12-01")["phase_b"][-1] == "2026-12-01"


def test_path_stats_and_pool():
    s = rcw.path_stats([100, 110, 99, 105])
    assert round(s["return"], 4) == 0.05 and round(s["max_drawdown"], 4) == -0.1
    assert rcw.path_stats([100])["return"] is None
    idx, used = rcw.pool_path({"A": {"d0": 10, "d1": 11}, "B": {"d0": 20, "d1": 18}, "C": {"d1": 5}}, ["d0", "d1"])
    assert used == {"d1": 2} and round(idx[-1], 4) == 1.0      # +10 % and -10 %, equal weight; C has no prior close


def test_turn_is_the_first_d_of_the_run_ending_at_the_close():
    flags = {"d1": True, "d2": False, "d3": True, "d4": True, "d5": True}
    assert rcw.turn_of(flags, "d5") == "d3"
    assert rcw.turn_of({**flags, "d5": False}, "d5") is None


def test_amendment_2_lists_only_positions_the_old_rule_closed_before_the_reopen():
    sessions = [f"2026-12-{d:02d}" for d in range(1, 31)]
    pos = [{"ticker": "EARLY", "entry_session": "2026-12-01"}, {"ticker": "LATE", "entry_session": "2026-12-10"}]
    out = rcw.old_rule_exits(pos, 5, "2026-12-12", sessions)
    assert [(p["ticker"], p["old_rule_exit_session"]) for p in out] == [("EARLY", "2026-12-06")]


# ── end to end: main() over a fixture repo, offline and with the Alpaca reads stubbed ─────────────────────────────

import json
import shutil
import sqlite3
from types import SimpleNamespace


def _fixture_repo(tmp_path):
    from backend import db
    db.init_db()
    db.save_ticker_thresholds({"Energy": 0.60, "Technology": 0.60})
    root = tmp_path / "repo"
    (root / "data").mkdir(parents=True)
    (root / "logs").mkdir()
    shutil.copy(db.DB_PATH, root / "data/apex.db")
    c = sqlite3.connect(root / "data/apex.db")
    c.execute("DELETE FROM live_trades")
    c.execute("DELETE FROM demo_gate_history")
    c.execute("DELETE FROM config_changes")
    c.execute("DELETE FROM sector_posterior_history")
    lt = ("INSERT INTO live_trades (timestamp, ticker, sector, alpaca_order_id, entry_price, qty, notional, outcome, "
          "exit_price, pnl, exited_at, exit_reason) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)")
    c.execute(lt, ("2026-11-12T15:00:00+00:00", "MRNA", "Healthcare", "o1", 100, 1, 100, "LOSS", 90, -39.83,
                   "2026-11-13T15:00:00+00:00", "SL"))
    c.execute(lt, ("2026-11-17T15:00:00+00:00", "DLR", "RealEstate", "o2", 100, 1, 100, "LOSS", 90, -49.55,
                   "2026-11-20T15:00:00+00:00", "SL"))
    c.execute("INSERT INTO demo_gate_history (timestamp, signal_ts, ticker, sector, signal_score, l1_eligibility_reason) "
              "VALUES (?,?,?,?,?,?)", ("2026-11-19T15:06:00+00:00", "2026-11-19T15:00:00+00:00", "XOM", "Energy", 0.65,
                                       "Sector 'Energy' has no allocation"))
    c.execute("INSERT INTO demo_gate_history (timestamp, signal_ts, ticker, sector, signal_score, l1_eligibility_reason) "
              "VALUES (?,?,?,?,?,?)", ("2026-11-19T15:06:00+00:00", "2026-11-19T15:00:00+00:00", "LOW", "Energy", 0.50,
                                       "Sector 'Energy' has no allocation"))       # under the threshold: not counted
    for d, p in (("2026-11-11", 0.40), ("2026-11-12", 0.38), ("2026-11-13", 0.36), ("2026-11-16", 0.35),
                 ("2026-11-17", 0.34), ("2026-11-18", 0.30)):
        c.execute("INSERT INTO sector_posterior_history (date, sector, posterior, written_at) VALUES (?,?,?,?)",
                  (d, "Energy", p, "x"))
    c.commit()
    c.close()
    (root / "data/live_config.json").write_text(json.dumps({"live_account_since": "2026-07-07"}))
    (root / "data/tickers.json").write_text(json.dumps({"Energy": {"etf": "XLE", "tickers": ["XOM", "CVX"]}}))
    (root / "logs/market_window_x.log").write_text("".join(
        f"x | INFO | Regime [{k}] leader=Energy (0.40) | {v} qualifiers | p\n" for k, v in SERIES.items()))
    return root


def test_main_offline_reproduces_the_realised_control(tmp_path, monkeypatch):
    root = _fixture_repo(tmp_path)
    monkeypatch.setattr(rcw, "ROOT", root)
    out = tmp_path / "out.json"
    assert rcw.main([str(out), "--offline"]) == 0
    e = json.loads(out.read_text())["episodes"][0]
    assert (e["narrowing_start"], e["close"], e["reopen"]) == ("2026-11-12", "2026-11-18", "2026-11-30")
    assert e["m4_realised_change"] == -89.38 and [c["phase"] for c in e["m4_closes"]] == ["A", "B"]
    assert [r["ticker"] for r in e["m4_phase_a_entries"]] == ["DLR"]
    assert e["m3"]["n"] == 1 and e["m3"]["refusals"][0]["ticker"] == "XOM"
    assert e["m5"]["b_mean_posterior_falling"]["turn"] == "2026-11-12"
    assert e["m1"] == "not read (--offline)"


def test_main_online_with_the_alpaca_reads_stubbed(tmp_path, monkeypatch):
    import alpaca.data.historical as hist
    from backend.brokers import alpaca as broker
    root = _fixture_repo(tmp_path)
    monkeypatch.setattr(rcw, "ROOT", root)
    days = [d for d in rcw.nyse_sessions("2026-07-01", "2026-12-10")]

    def bars(t, i0):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        return [SimpleNamespace(timestamp=datetime.fromisoformat(d + "T05:00:00").replace(tzinfo=ZoneInfo("UTC")),
                                close=100.0 + (i0 - i) * 0.1) for i, d in enumerate(days)]

    class Client:
        def __init__(self, *a): pass

        def get_stock_bars(self, req):
            syms = req.symbol_or_symbols
            return SimpleNamespace(data={s: bars(s, 50) for s in syms})
    monkeypatch.setattr(hist, "StockHistoricalDataClient", Client)
    from datetime import datetime, timezone
    stamps = [int(datetime(2026, 11, 13, 1, tzinfo=timezone.utc).timestamp()),    # 20:00 ET 11-12: the 11-12 close
              int(datetime(2026, 12, 1, 1, tzinfo=timezone.utc).timestamp())]     # the 11-30 close
    monkeypatch.setattr(broker, "_client", lambda: SimpleNamespace(
        get_portfolio_history=lambda history_filter: SimpleNamespace(timestamp=stamps, equity=[10701.32, 10585.65])))
    out = tmp_path / "out.json"
    assert rcw.main([str(out)]) == 0
    e = json.loads(out.read_text())["episodes"][0]
    assert e["m4_broker"]["start"] == 10701.32 and e["m4_broker"]["end"] == 10585.65   # stamps mapped to NY sessions
    assert e["m1"]["n_closes"] == 8 and e["m1"]["return"] < 0                         # falling fixture path
    assert e["m2"]["universe"]["n"] == 2 and e["m3"]["n_h1"] == 1
    assert e["m5"]["a_spy_under_50d"]["turn"] is not None


def test_main_without_an_episode_says_so(tmp_path, monkeypatch, capsys):
    root = _fixture_repo(tmp_path)
    (root / "logs/market_window_x.log").write_text("x | Regime [2026-11-11] leader=E (0.4) | 3 qualifiers | p\n")
    monkeypatch.setattr(rcw, "ROOT", root)
    assert rcw.main([str(tmp_path / "o.json"), "--offline"]) == 2
    assert rcw.main([]) == 1
