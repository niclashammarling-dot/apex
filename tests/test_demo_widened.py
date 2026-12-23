"""Demo widened by whole sectors of the index (S35, Niclas 2026-12-23: "detta tycker jag är en accepterad risk"; vault
2026-12-23-apex-demo-widened-by-whole-sectors-of-the-index-scope.md): the names are demo's alone, and nothing live reads moves."""
import csv
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend import db, demo_config, live_config, scheduler, ticker_config
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.gate import gate_runner
from backend.gate.cycle import GateCycle
from scripts import index_names as script
from tests.book_cfg import demo_cfg, live_cfg

KEY = "sectors_widened"
WIDE = ["Industrials", "Defense"]


@pytest.fixture
def widened(monkeypatch):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: demo_cfg(**{KEY: WIDE}))
    monkeypatch.setattr(live_config, "get_live_config", lambda: live_cfg())


def _names(cfg: dict) -> dict[str, set[str]]:
    return {s: set(c["tickers"]) for s, c in ticker_config.open_sectors(cfg).items()}


def test_the_new_names_are_in_two_answers_and_never_in_the_one_live_decides_on(widened):
    more, ours = ticker_config.index_names(), _names(live_cfg())
    demo = _names(demo_cfg(**{KEY: WIDE}))
    assert {s for s in demo if demo[s] != ours[s]} == set(WIDE)
    assert all(demo[s] - ours[s] == set(more[s]) and ours[s] < demo[s] for s in WIDE) and len(more["Industrials"]) > 40
    assert {s: set(c["tickers"]) for s, c in ticker_config.polled_sectors().items()} == demo
    assert {s: set(c["tickers"]) for s, c in ticker_config.tradable_sectors().items()} == ours == _names(demo_cfg())
    assert demo_cfg()[KEY] == live_cfg()[KEY] == []                                                    # nothing is widened today


def test_a_file_that_cannot_be_read_widens_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(ticker_config, "_INDEX_PATH", tmp_path / "gone.json")
    assert ticker_config.index_names() == {} and _names(demo_cfg(**{KEY: WIDE})) == _names(demo_cfg())


def test_only_demo_may_be_widened_and_only_where_there_are_names(tmp_path, monkeypatch):
    from backend.config_types import ConfigTypeError
    for mod, name, cfg in ((demo_config, "demo", demo_cfg), (live_config, "live", live_cfg)):
        path = tmp_path / f"{name}_config.json"
        path.write_text(json.dumps(cfg()))
        monkeypatch.setattr(mod, "_CONFIG_PATH", path)
    monkeypatch.setattr(demo_config, "_LAST_GOOD_PATH", tmp_path / "last_good.json")
    with pytest.raises(ConfigTypeError, match="no names of the index stand there"):
        demo_config.set_demo_config({KEY: ["Industrial"]})
    assert demo_config.set_demo_config({KEY: WIDE})[KEY] == WIDE and demo_config.set_demo_config({KEY: []})[KEY] == []
    with pytest.raises(ConfigTypeError, match="live buys the roster's names"):
        live_config.set_live_config({KEY: WIDE})
    assert KEY not in live_config.demo_thresholds()


# ── live does not move ────────────────────────────────────────────────────────

@pytest.fixture
def polled(tmp_path, monkeypatch):
    """Two databases with the same sixty sessions polled through the poll's own writers; the second poll holds the new names too, with
    scores far from the roster's."""
    def build(name: str, wide: list[str]):
        path = tmp_path / name
        monkeypatch.setattr(db, "DB_PATH", path)
        db.init_db()
        now = datetime.now(timezone.utc).replace(hour=20, minute=0, second=0, microsecond=0)
        rows: list[dict] = []
        monkeypatch.setattr(scheduler, "insert_sector_snapshots", rows.extend)
        history: list[dict] = []
        monkeypatch.setattr(scheduler, "insert_ticker_history", history.extend)
        ours = {t for c in ticker_config.get_sectors().values() for t in c["tickers"]}
        book = ticker_config.open_sectors(demo_cfg(**{KEY: wide}))
        for back in range(60):
            at = (now - timedelta(days=back)).isoformat()
            signals = [{"ticker": t, "sector": s, "signal_score": 0.35 + 0.02 * k + 0.05 * ((back // 7 + k) % 3) + 0.01 * (j % 4) if t in ours else 0.95}
                       for k, s in enumerate(sorted(book)) for j, t in enumerate(book[s]["tickers"])]
            n, m = len(rows), len(history)
            scheduler._snapshot_sectors(signals)
            scheduler._record_ticker_history(signals)
            for r in rows[n:]:
                r["timestamp"] = at
            for r in history[m:]:
                r["day"] = at[:10]
        db.insert_sector_snapshots(rows)
        db.insert_ticker_history(history)
        return path
    return build("roster.db", []), build("widened.db", WIDE)


def test_lives_scores_signals_forecast_and_bars_are_the_same_with_the_new_names_polled(polled, monkeypatch):
    from backend import sector_caps, sector_regime, sector_transitions
    from backend import ticker_threshold_calibration as cal
    got = []
    for path in polled:
        monkeypatch.setattr(db, "DB_PATH", path)
        for mod in (sector_regime, sector_transitions):
            for cache in [v for k, v in vars(mod).items() if k.startswith("_") and k.endswith("cache") and isinstance(v, dict)]:
                cache.clear()
        regime = SimpleNamespace(allocation={"Technology": 0.4, "Industrials": 0.2})
        got.append((db.get_latest_sector_scores(), sector_caps.compute_dynamic_caps(0.3, regime_result=regime), sector_regime.compute_ticker_signals(),
                    {k: v for k, v in sector_regime.compute_sector_regime().items() if k != "computed_at"}, sector_transitions.get_rotation_forecast(),
                    cal._distribution_thresholds(30)))
    alone, wide = got
    assert len(alone[0]) == 11 and alone[2] and alone[3]["available"] and alone[5]["Industrials"] < 0.7, "the control reads nothing"
    for a, b, what in zip(alone, wide, ("scores", "caps", "signals", "sector regime", "forecast", "bars")):
        assert a == b, what


def test_the_new_names_are_candidates_in_demo_and_outside_the_universe_in_live(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "c.db")
    db.init_db()
    now = datetime(2031, 3, 7, 15, 0, tzinfo=timezone.utc)
    conn = sqlite3.connect(tmp_path / "c.db")
    for t, s in (("ROK", "Industrials"), ("AAPL", "Technology")):
        conn.execute("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, bar_date) VALUES (?, ?, ?, 100.0, 0.9, '2031-03-07')", (now.replace(minute=0).isoformat(), t, s))
    conn.commit()
    conn.close()

    def ask(cfg):
        out: list = []
        return {c["ticker"] for c in db.get_l3_score_candidates(threshold=0.6, now=now, stale_out=out, sectors=ticker_config.open_sectors(cfg))}, [(o["ticker"], o["reason"]) for o in out]
    assert ask(demo_cfg(**{KEY: WIDE})) == ({"ROK", "AAPL"}, [])
    assert ask(live_cfg()) == ({"AAPL"}, [("ROK", "not_in_universe")]) == ask(demo_cfg())


def test_the_order_gives_a_new_name_a_place(monkeypatch):
    seen = {}

    def order(signals, of, etf):
        seen.update(of=of, etf=etf)
        return {"ROK": 1.0, "CAT": 0.5}
    monkeypatch.setattr(gate_runner.entry_order, "order", order)
    candidates = [{"ticker": t, "sector": "Industrials", "signal_score": 0.5} for t in ("CAT", "ROK")]
    got = gate_runner._in_order(GateCycle.unrecorded(), candidates, set(), set(), 0, 14)
    assert [c["ticker"] for c in got] == ["ROK", "CAT"] and seen["of"] == {"CAT": "Industrials", "ROK": "Industrials"} and seen["etf"]["Industrials"] == "XLI"


# ── the file and the check ────────────────────────────────────────────────────

def test_the_script_takes_each_company_once_and_none_the_roster_has(tmp_path):
    head = ["Symbol", "Security", "GICS Sector", "GICS Sub-Industry", "CIK"]
    rows = [("GOOGL", "a", "Communication Services", "x", "1"), ("GOOG", "a", "Communication Services", "x", "1"), ("FOX", "b", "Communication Services", "x", "2"),
            ("FOXA", "b", "Communication Services", "x", "2"), ("BRK.B", "c", "Financials", "x", "3"), ("LHX", "d", "Industrials", "Aerospace & Defense", "4")]
    with (tmp_path / "current.csv").open("w", newline="") as f:
        csv.writer(f).writerows([head, *rows])
    (tmp_path / "members.csv").write_text('date,tickers\n2026-01-02,"GOOGL"\n2026-12-04,"GOOGL,GOOG"\n')
    (tmp_path / "source_commit.txt").write_text("abc\n")
    roster = {s: {"tickers": t} for s, t in (("Communication", ["GOOGL"]), ("Financials", ["JPM"]), ("Defense", ["LMT"]))}
    got = script.names(tmp_path, roster)
    assert got["names"] == {"Communication": ["FOXA"], "Financials": ["BRK-B"], "Defense": ["LHX"]} and (got["members at"], got["source"][-3:]) == ("2026-12-04", "abc")
    with pytest.raises(ValueError, match="sectors the roster does not have"):
        script.names(tmp_path, {"Communication": {"tickers": ["GOOGL"]}})


def test_the_file_holds_no_name_of_the_roster_and_only_its_sectors():
    d = json.loads(ticker_config._INDEX_PATH.read_text())
    roster = ticker_config.get_sectors()
    every = [t for names in d["names"].values() for t in names]
    assert set(d["names"]) == set(roster) and len(every) == len(set(every)) > 350 and not set(every) & {t for c in roster.values() for t in c["tickers"]}
    assert d["members at"] >= "2026-12-04" and "." not in "".join(every) and set(ia.SECTOR.values()) <= {*roster, "Industrials"}


def test_check_113_knows_a_new_name_in_demo_and_not_in_live(tmp_path):
    from audit import checks_config as cc
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    for book, ticker, sector in (("demo", "ROK", "Industrials"), ("live", "ROK", "Industrials"), ("demo", "AME", "Energy")):
        conn.execute(f"CREATE TABLE IF NOT EXISTS {book}_gate_history (id INTEGER PRIMARY KEY, ticker, signal_ts, bar_date, cycle_started_at, timestamp, sector)")
        conn.execute(f"INSERT INTO {book}_gate_history (ticker, cycle_started_at, timestamp, sector) VALUES (?, '2026-12-29T15:00:00+00:00', '2026-12-29T15:00:00+00:00', ?)", (ticker, sector))
    wide = {"Industrials": ["ROK", "AME"]}
    _, faults = cc._c113_rows(conn, ["sector"], "2026-12-01", {"Industrials": {"tickers": ["CAT"]}}, datetime(2026, 12, 1, tzinfo=timezone.utc), wide)
    assert faults == ["demo sector is not the roster's: 1 (AME Energy (roster Industrials))", "live sector is not the roster's: 1 (ROK Industrials (roster None))"]
