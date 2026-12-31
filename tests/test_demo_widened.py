"""Demo with names of the index beside our own (S35 and S37, Niclas 2026-12-23: "detta tycker jag är en accepterad risk"; vault
2026-12-23-apex-demo-widened-by-whole-sectors-of-the-index-scope.md): as many as its file says, by one lot over its open sectors. They are
demo's alone, their prices come from Alpaca, and nothing live reads moves."""
import csv
import json
import sqlite3
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from types import SimpleNamespace

import pytest

from backend import db, demo_config, live_config, scheduler, ticker_config
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.gate import gate_runner
from backend.gate.cycle import GateCycle
from scripts import index_names as script
from tests.book_cfg import demo_cfg, live_cfg

KEY = "names_added_count"
WIDE = 200
OPEN = 259                                 # the index's names outside the roster in live's eleven sectors, counted below


@pytest.fixture
def widened(monkeypatch):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: _wide(WIDE))
    monkeypatch.setattr(live_config, "get_live_config", lambda: live_cfg())


def _names(cfg: dict) -> dict[str, set[str]]:
    return {s: set(c["tickers"]) for s, c in ticker_config.open_sectors(cfg).items()}


def _wide(n: int, **o) -> dict:
    """Demo's file with `n` names added, in live's eleven sectors unless the test opens more (the file has opened two since 2026-12-25)."""
    return demo_cfg(**{"sectors_opened": [], KEY: n, **o})


def _new(n: int, **o) -> set[str]:
    ours = {t for c in ticker_config.get_sectors().values() for t in c["tickers"]}
    return set().union(*_names(_wide(n, **o)).values()) - ours


def test_the_new_names_are_in_two_answers_and_never_in_the_one_live_decides_on(widened):
    more, ours = ticker_config.index_names(), _names(live_cfg())
    demo = _names(_wide(WIDE))
    assert all(ours[s] <= demo[s] and demo[s] - ours[s] <= set(more[s]) for s in demo) and len(_new(WIDE)) == WIDE
    assert {s: set(c["tickers"]) for s, c in ticker_config.polled_sectors().items()} == demo
    assert {s: set(c["tickers"]) for s, c in ticker_config.tradable_sectors().items()} == ours == _names(_wide(0))
    assert live_cfg()[KEY] == 0 and demo_cfg()[KEY] % 78 == 0                                       # live has none of them; demo a step more a week


def test_each_step_holds_the_one_before_it_and_is_a_slice_across_the_sectors():
    more = ticker_config.index_names()
    steps = [_new(n) for n in (0, 78, 156, 234, OPEN)]
    assert [len(s) for s in steps] == [0, 78, 156, 234, OPEN] and all(a < b for a, b in pairwise(steps))
    assert _new(402) == steps[-1] == {t for s in ticker_config.tradable_sectors() for t in more[s]}      # no more than the open sectors have
    of = {t: s for s, names in more.items() for t in names}
    share = {s: sum(of[t] == s for t in steps[2]) / len(more[s]) for s in ("Technology", "Industrials", "Healthcare", "ConsumerDisc")}
    assert all(0.3 < v < 0.85 for v in share.values()), share                                            # 156 of them: about three in five of every large sector


def test_a_member_that_leaves_the_index_moves_no_other_name(monkeypatch):
    more, before = ticker_config.index_names(), _new(100)
    gone = min(before)
    monkeypatch.setattr(ticker_config, "index_names", lambda: {s: [t for t in n if t != gone] for s, n in more.items()})
    after = _new(100)
    assert before - after == {gone} and len(after - before) == 1


def test_a_sector_demo_alone_has_open_gives_names_too_and_both_books_are_polled(monkeypatch):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: demo_cfg(**{KEY: 402, "sectors_opened": ["Utilities"]}))
    monkeypatch.setattr(live_config, "get_live_config", lambda: live_cfg())
    polled = {s: set(c["tickers"]) for s, c in ticker_config.polled_sectors().items()}
    assert set(ticker_config.index_names()["Utilities"]) < polled["Utilities"] and "Financials" not in polled
    assert list(polled) == [s for s in ticker_config.get_sectors() if s in polled] and all(len(c["tickers"]) == len(set(c["tickers"])) for c in ticker_config.polled_sectors().values())


def test_without_either_books_file_the_poll_reads_the_tradable_sectors(monkeypatch):
    def gone():
        raise demo_config.DemoConfigUnavailable("x")
    monkeypatch.setattr(demo_config, "get_demo_exit_config", gone)
    monkeypatch.setattr(live_config, "get_live_config", lambda: (_ for _ in ()).throw(live_config.LiveConfigUnavailable("x")))
    assert ticker_config.polled_sectors() == ticker_config.tradable_sectors()


def test_a_file_that_cannot_be_read_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(ticker_config, "_INDEX_PATH", tmp_path / "gone.json")
    assert ticker_config.index_names() == {} and _names(demo_cfg(**{KEY: WIDE})) == _names(demo_cfg())


def test_only_demo_may_have_more_names_and_no_more_than_there_are(tmp_path, monkeypatch):
    from backend.config_types import ConfigTypeError
    for mod, name, cfg in ((demo_config, "demo", demo_cfg), (live_config, "live", live_cfg)):
        path = tmp_path / f"{name}_config.json"
        path.write_text(json.dumps(cfg()))
        monkeypatch.setattr(mod, "_CONFIG_PATH", path)
    monkeypatch.setattr(demo_config, "_LAST_GOOD_PATH", tmp_path / "last_good.json")
    for wrong in (403, -1, 7.5):
        with pytest.raises(ConfigTypeError, match="a whole number of names, at most the 402"):
            demo_config.set_demo_config({KEY: wrong})
    assert demo_config.set_demo_config({KEY: WIDE})[KEY] == WIDE and demo_config.set_demo_config({KEY: 0})[KEY] == 0
    with pytest.raises(ConfigTypeError, match="live buys the roster's names"):
        live_config.set_live_config({KEY: WIDE})
    assert KEY not in live_config.demo_thresholds()


# ── live does not move ────────────────────────────────────────────────────────

@pytest.fixture
def polled(tmp_path, monkeypatch):
    """Two databases with the same sixty-three days polled through the poll's own writers; the second poll holds the new names too, with
    scores far from the roster's."""
    def build(name: str, wide: int):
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
        for back in range(63):                                       # three calendar months, whatever day it is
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
    return build("roster.db", 0), build("widened.db", WIDE)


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
    assert ask(demo_cfg(**{KEY: OPEN})) == ({"ROK", "AAPL"}, [])
    assert ask(live_cfg()) == ({"AAPL"}, [("ROK", "not_in_universe")]) == ask(demo_cfg(**{KEY: 0}))


def test_the_order_gives_a_new_name_a_place(monkeypatch):
    seen = {}

    def order(signals, of, etf):
        seen.update(of=of, etf=etf)
        return {"ROK": 1.0, "CAT": 0.5}
    monkeypatch.setattr(gate_runner.entry_order, "order", order)
    candidates = [{"ticker": t, "sector": "Industrials", "signal_score": 0.5} for t in ("CAT", "ROK")]
    got = gate_runner._in_order(GateCycle.unrecorded(), candidates, set(), set(), 0, 14)
    assert [c["ticker"] for c in got] == ["ROK", "CAT"] and seen["of"] == {"CAT": "Industrials", "ROK": "Industrials"} and seen["etf"]["Industrials"] == "XLI"


# ── their prices come from Alpaca, and Yahoo is asked for our own alone ────────

@pytest.fixture
def sources(monkeypatch):
    """Two names of our own and two added; what each source was asked for, and what Alpaca answers."""
    from datetime import date

    import numpy as np
    import pandas as pd

    from backend.data import daily_bars, fetcher_yahoo
    from backend.market_calendar import _nyse_year
    due = date(2026, 12, 23)
    days = [d for y in (2025, 2026) for d in _nyse_year(y) if d <= due][-120:]

    def series(t, last=due):
        c = 50 * np.exp(np.cumsum(np.random.default_rng(sum(map(ord, t))).normal(0, 0.02, len(days))))
        df = pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1e6}, index=pd.DatetimeIndex([pd.Timestamp(d) for d in days]).tz_localize("America/New_York"))
        return df[[d <= last for d in days]]
    s = SimpleNamespace(yahoo=[], alpaca=[], down=False, late=set(), series=series)

    class T:
        def __init__(self, t):
            self.t = t

        def history(self, period="90d", **k):
            s.yahoo.append(self.t)
            return series(self.t).iloc[-int(period[:-1]):]

    def bars(names, start, **k):
        s.alpaca.append((sorted(names), start))
        if s.down:
            raise ConnectionError("down")
        return {t: series(t, days[-2] if t in s.late else due) for t in names if t != "GONE"}
    roster = {"Technology": {"etf": "XLK", "tickers": ["AAA", "BBB"]}}
    monkeypatch.setattr(fetcher_yahoo.yf, "Ticker", T)
    monkeypatch.setattr(daily_bars, "bars", bars)
    monkeypatch.setattr(daily_bars, "newest_due", lambda now=None: due)
    monkeypatch.setattr(daily_bars, "last_finished", lambda now=None: days[-2])
    monkeypatch.setattr(ticker_config, "get_sectors", lambda: roster)
    monkeypatch.setattr(fetcher_yahoo, "polled_sectors", lambda: {"Technology": {"etf": "XLK", "tickers": ["AAA", "BBB", "CCC", "DDD"]}})
    monkeypatch.setattr(fetcher_yahoo, "get_rolling_win_rate", lambda: None)
    return s


def test_the_added_names_are_one_question_to_alpaca_and_yahoo_is_asked_for_ours(sources):
    from backend.data import fetcher_yahoo
    got = {r["ticker"]: r for r in fetcher_yahoo.fetch_all_sectors()}
    assert set(got) == {"AAA", "BBB", "CCC", "DDD"} and sorted(sources.yahoo) == ["AAA", "BBB", "SPY", "XLK"]
    assert [n for n, _ in sources.alpaca] == [["CCC", "DDD"]] and got["CCC"]["bar_date"] == "2026-12-23" and got["CCC"]["bars_lacking"] == 0


def test_when_alpaca_is_down_ours_are_scored_as_before_and_no_added_name_goes_to_yahoo(sources):
    from backend.data import fetcher_yahoo
    sources.down = True
    assert {r["ticker"] for r in fetcher_yahoo.fetch_all_sectors()} == {"AAA", "BBB"} and "CCC" not in sources.yahoo


def test_an_added_name_listed_this_quarter_gets_no_score_and_no_mail(sources, monkeypatch):
    from backend.data import daily_bars, fetcher_yahoo
    asked = daily_bars.bars
    monkeypatch.setattr(daily_bars, "bars", lambda names, start, **k: {t: df.iloc[-30:] if t == "DDD" else df for t, df in asked(names, start).items()})
    monkeypatch.setattr("backend.alerts.alert_ticker_data_gap", lambda *a: pytest.fail("mailed"))
    for _ in range(4):
        assert {r["ticker"] for r in fetcher_yahoo.fetch_all_sectors()} == {"AAA", "BBB", "CCC"}
    assert "DDD" not in fetcher_yahoo._history_fail_count


def test_an_added_name_whose_prices_came_is_counted_though_a_rule_gives_it_no_score(sources, monkeypatch):
    """Found in the rehearsal of a rising day (2026-12-31): one of the 78 stood over RSI 80, was counted as a price that had not come, and 77 of 78
    is under the 99 of 100 that the next step of the list asks for (R233 a)."""
    from backend import db, scheduler
    from backend.data import daily_bars, fetcher_yahoo, two_sources
    asked, given = daily_bars.bars, []
    up = lambda df: df.assign(Close=[*df["Close"].iloc[:-20], *(float(df["Close"].iloc[-21]) * 1.02 ** k for k in range(1, 21))])  # noqa: E731
    monkeypatch.setattr(daily_bars, "bars", lambda names, start, **k: {t: up(df) if t == "DDD" else df for t, df in asked(names, start).items()})
    monkeypatch.setattr(scheduler, "is_market_open", lambda: True)
    for step in ("_snapshot_sectors", "_record_ticker_history"):
        monkeypatch.setattr(scheduler, step, lambda rows: None)
    monkeypatch.setattr(scheduler, "_sync_watchlist", lambda: None)
    monkeypatch.setattr(scheduler, "insert_signals", lambda rows: given.append({r["ticker"] for r in rows}))
    monkeypatch.setattr(db, "insert_price_poll", given.append)
    monkeypatch.setattr(two_sources, "apart", lambda *a: {})
    scheduler.poll_all_sectors()
    assert given[0] == {"AAA", "BBB", "CCC"} and (given[1]["added"], given[1]["added_scored"]) == (2, 2)
    sources.late = {"DDD"}                                                # and a name whose bar of today has not come is not counted
    came: set[str] = set()
    fetcher_yahoo.fetch_all_sectors(came)
    assert came == {"CCC"}


def test_an_added_name_without_todays_bar_gets_no_score(sources):
    from backend.data import fetcher_yahoo
    sources.late = {"DDD"}
    assert {r["ticker"] for r in fetcher_yahoo.fetch_all_sectors()} == {"AAA", "BBB", "CCC"}


@pytest.mark.parametrize("down", [False, True])
def test_the_order_takes_the_added_names_closes_from_alpaca_and_ours_keep_their_places_without_it(sources, monkeypatch, tmp_path, down):
    from backend import entry_order as eo
    sources.down, asked = down, []

    def download(symbols, **k):
        import pandas as pd
        asked.append(list(symbols))
        got = pd.concat({"Close": pd.DataFrame({t: sources.series(t)["Close"] for t in symbols})}, axis=1)
        got.index = got.index.tz_localize(None)
        return got
    monkeypatch.setattr("backend.data.yahoo_bars.download", download)
    monkeypatch.setattr(eo, "CLOSES_PATH", tmp_path / "closes.parquet")
    monkeypatch.setattr(eo, "YEAR", 100)
    monkeypatch.setattr(eo, "LOOKS", {k: (min(a, 90), b if b < 90 else 40, less) for k, (a, b, less) in eo.LOOKS.items()})
    names = ["AAA", "BBB", "CCC", "GONE"]
    signals = [{"ticker": t, "momentum_score": 0.1 * k, "volume_score": 0.2, "trend_score": 0.3, "rs_score": 0.4} for k, t in enumerate(names)]
    place = eo.order(signals, dict.fromkeys(names, "Technology"), {"Technology": "XLK"}, datetime(2026, 12, 23, 16, tzinfo=timezone.utc))
    assert asked == [["AAA", "BBB", "XLK"]] and set(place) == ({"AAA", "BBB"} if down else {"AAA", "BBB", "CCC"})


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


def test_the_file_is_written_only_when_asked_with_each_company_in_words(tmp_path, monkeypatch, capsys):
    with (tmp_path / "current.csv").open("w", newline="") as f:
        csv.writer(f).writerows([["Symbol", "Security", "GICS Sector", "GICS Sub-Industry", "CIK"], ("WST", "West Pharmaceutical Services", "Health Care", "x", "1"),
                                 ("BRK.B", "Berkshire Hathaway", "Financials", "x", "2")])
    (tmp_path / "members.csv").write_text('date,tickers\n2026-12-04,"WST,BRK.B"\n')
    (tmp_path / "source_commit.txt").write_text("abc\n")
    monkeypatch.setattr(ticker_config, "_INDEX_PATH", tmp_path / "index_names.json")
    assert script.main([str(tmp_path)]) == 0 and not (tmp_path / "index_names.json").exists() and "nothing written" in capsys.readouterr().out
    assert script.main([str(tmp_path), "--write"]) == 0 and "2 names" in capsys.readouterr().out
    d = json.loads((tmp_path / "index_names.json").read_text())
    assert d["companies"] == {"BRK-B": "Berkshire Hathaway", "WST": "West Pharmaceutical Services"} and d["names"]["Healthcare"] == ["WST"]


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
