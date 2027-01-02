"""scripts/affordability_split_probe.py: each cause from a fixture, ticker-day counting, log matching across the
Stockholm/UTC offset, and the missing inputs reported rather than assigned a cause."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import affordability_split_probe as p  # noqa: E402

STOP = p.STOP


def _db(rows):
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE live_gate_history (timestamp TEXT, ticker TEXT, l6_review_pass INT, stop_code TEXT)")
    conn.executemany("INSERT INTO live_gate_history VALUES (?,?,?,?)", rows)
    return conn


def _line(local, ticker, notional, price):
    return (f"{local} | INFO     | backend.gate.gate_runner_live:_run:576 - Live gate [{ticker}]: notional_too_small "
            f"before the chain (largest notional ${notional:.2f}, price {price})\n")


def test_stops_counts_first_stop_per_ticker_day():
    conn = _db([("2026-11-04T15:13:28.570821+00:00", "LLY", None, STOP),
                ("2026-11-04T14:53:24.445972+00:00", "LLY", None, STOP),
                ("2026-11-05T14:53:24.000000+00:00", "LLY", None, STOP),
                ("2026-11-04T14:53:24.445972+00:00", "AAA", None, "FILTERED_L5_POSITIONING")])
    out = p.stops(conn)
    assert [(s["day"], s["ticker"], s["ts"][:19]) for s in out] == [
        ("2026-11-04", "LLY", "2026-11-04T14:53:24"), ("2026-11-05", "LLY", "2026-11-05T14:53:24")]


def test_log_index_converts_stockholm_to_utc_and_collapses_duplicates():
    line = _line("2026-11-04 15:53:24.445", "LLY", 981.2, 1422.015)
    idx = p.log_index([line, line, "noise\n"])
    assert idx == {("2026-11-04T14:53:24.445", "LLY"): (981.2, 1422.015)}
    # summer time: +2 h
    idx = p.log_index([_line("2026-10-15 16:53:24.445", "LLY", 1.0, 2.0)])
    assert ("2026-10-15T14:53:24.445", "LLY") in idx


def _stop(ts, ticker, l6=None):
    return {"ts": ts, "day": ts[:10], "ticker": ticker, "l6_review_pass": l6}


def test_classify_each_cause():
    ts = "2026-11-04T14:53:24.445972+00:00"
    eq = {"2026-11-04": 10_000.0}  # cap 1500
    def c(notional, price, l6=None, logged=True, equity=eq):
        lg = {(ts[:23], "X"): (notional, price)} if logged else {}
        return p.classify(_stop(ts, "X", l6), lg, equity, 0.15, 10.0)["cause"]
    assert c(5.0, 4.0) == "floor"
    assert c(981.2, 6400.0) == "account_size"
    assert c(981.2, 1422.0) == "cash_deployed"
    assert c(1500.0, 1500.0) == "cash_deployed"  # boundary: exactly the cap is buyable at full cash
    assert c(0, 0, l6=1, logged=False) == "execution"
    assert c(0, 0, logged=False) == "no_log"
    assert c(981.2, 1422.0, equity={}) == "no_equity"
    assert c(981.2, 1422.0, equity={"2026-11-05": 10_000.0}) == "no_equity"  # only a later point


def test_classify_matches_log_written_just_before_the_row_and_forward_fills_equity():
    # 11-04 EQIX: log .600, row .601110; a Monday reads Saturday's point (Friday's close)
    st = _stop("2026-11-04T14:53:24.601110+00:00", "EQIX")
    lg = {("2026-11-04T14:53:24.600", "EQIX"): (981.2, 1022.55), ("2026-11-04T14:53:24.600", "LLY"): (1.0, 9.0)}
    r = p.classify(st, lg, {"2026-10-31": 10_000.0}, 0.15, 10.0)
    assert (r["cause"], r["price"], r["equity_cap"]) == ("cash_deployed", 1022.55, 1500.0)
    late = {("2026-11-04T14:53:27.000", "EQIX"): (981.2, 1022.55)}  # after the row: not its line
    assert p.classify(st, late, {"2026-11-04": 1e4}, 0.15, 10.0)["cause"] == "no_log"


def test_main_end_to_end_on_fixture(tmp_path, capsys):
    db = tmp_path / "apex.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE live_gate_history (timestamp TEXT, ticker TEXT, l6_review_pass INT, stop_code TEXT)")
    conn.executemany("INSERT INTO live_gate_history VALUES (?,?,?,?)", [
        ("2026-11-04T14:53:24.445972+00:00", "LLY", None, STOP),
        ("2026-11-04T14:53:24.600000+00:00", "NVR", None, STOP),
        ("2026-10-15T14:53:23.755641+00:00", "LLY", 1, STOP)])
    conn.execute("CREATE TABLE trades (timestamp TEXT, action TEXT, amount REAL, pnl REAL, exited_at TEXT, outcome TEXT)")
    conn.commit()
    conn.close()
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "apex_2026-11-04.log").write_text(_line("2026-11-04 15:53:24.445", "LLY", 981.2, 1422.015)
                                              + _line("2026-11-04 15:53:24.600", "NVR", 981.2, 6427.05))
    eq = tmp_path / "eq.json"
    eq.write_text('{"2026-11-04": 10434.61, "2026-10-15": 10387.19}')
    assert p.main(["--db", str(db), "--logs", str(logs), "--equity", str(eq)]) == 0
    out = capsys.readouterr().out
    assert "ticker-days 3: " in out
    assert "cash_deployed 1" in out and "account_size 1" in out and "execution 1" in out
    assert "smallest logged largest-notional above the floor: $971.20" in out
    assert "demo: no entry or exit since 2026-12-28" in out          # not from 10-15: demo_since


def test_demo_low_replays_cash_over_entries_and_exits():
    conn = sqlite3.connect(":memory:")
    conn.execute("CREATE TABLE trades (timestamp TEXT, action TEXT, amount REAL, pnl REAL, exited_at TEXT, outcome TEXT)")
    conn.executemany("INSERT INTO trades VALUES (?,?,?,?,?,?)", [
        ("2026-10-01T10:00", "BUY", 900.0, 50.0, "2026-10-02T10:00", "WIN"),   # before since: its exit still counts
        ("2026-10-13T10:00", "BUY", 400.0, -40.0, "2026-10-14T10:00", "LOSS"),
        ("2026-10-13T11:00", "BUY", 1000.0, None, None, "OPEN"),
    ])
    # 10-13 11:00: 2000 - 1400 + 50 = 650 (the low); 10-14: 2000 - 1000 + 10 = 1010
    assert demo_low_rounded(conn) == (650.0, "2026-10-13T11:00")


def demo_low_rounded(conn):
    cash, t = p.demo_low(conn, 2000.0, "2026-10-12")
    return round(cash, 2), t


def test_demo_is_not_replayed_on_a_balance_it_did_not_have():
    # 2027-01-02: October to December read on the 10000 dollars of 12-28 gave a low of 1393; on the 2000 demo had, it was 406
    assert p.demo_since("2026-10-12") == "2026-12-28"
    assert p.demo_since("2027-02-01") == "2027-02-01"
