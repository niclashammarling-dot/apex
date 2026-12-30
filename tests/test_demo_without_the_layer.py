"""Demo without the regime layer, half size under SPY's average, its own drawdown limit and two sectors of its own (R225 a,
R226 a, R220 b; vault 2026-12-22-apex-r225-demo-without-the-regime-layer-scope.md and 2026-12-23-apex-r220-demo-opens-
utilities-and-consumerstaples-scope.md). Each switch is a key of the book's own file: off the switch the book is as before,
and live never moves with demo."""
import json
import sqlite3
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from backend import db, demo_config, live_config, scheduler, ticker_config, wallet
from backend.config import EXCLUDED_SECTORS
from backend.gate import gate_runner, l0_portfolio
from backend.gate import l1_eligibility as l1
from backend.gate import l6_review as l6
from backend.gate.lock_codes import FAIL, NO_DATA, PASS
from tests.book_cfg import demo_cfg, live_cfg
from tests.test_gate_runners import _chain_pass, _demo_patches, _signal

OPENED = ["ConsumerStaples", "Utilities"]
MONDAY = {"l1_eligibility_regime_on": False, "l1_eligibility_market_trend_size": 0.5, "sectors_opened": OPENED}
UP = {"close": 700.0, "sma": 690.0, "date": "2026-12-24"}
UNDER = {"close": 680.0, "sma": 690.0, "date": "2026-12-24"}


# ── the first lock ────────────────────────────────────────────────────────────

@pytest.fixture
def market(monkeypatch):
    """A quiet market with one sector allocated; the test changes what it asks about."""
    board = [SimpleNamespace(sector="Technology", adjusted_score=0.6, allocation=0.4, rank=1),
             SimpleNamespace(sector="Energy", adjusted_score=0.2, allocation=0.0, rank=2)]
    m = SimpleNamespace(regime=SimpleNamespace(leaderboard=board, leader="Technology", date="2026-12-24"), vix=18.0, trend=UP, macro=(None, ""))
    monkeypatch.setattr(l1, "_get_regime_result", lambda: m.regime)
    monkeypatch.setattr(l1, "_get_vix", lambda: m.vix)
    monkeypatch.setattr(l1, "_get_market_trend", lambda: m.trend)
    monkeypatch.setattr(l1, "_macro_status", lambda *a: m.macro)
    return m


def test_without_the_layer_every_open_sector_enters_and_the_market_still_decides(market):
    on, off = demo_cfg(l1_eligibility_regime_on=True), demo_cfg(l1_eligibility_regime_on=False)
    assert l1.evaluate("XOM", "Energy", on).data["fail_type"] == "regime_floor"
    got = l1.evaluate("XOM", "Energy", off)
    assert got.passed and got.data["rule_states"] == {"regime": PASS, "vix": PASS, "market_trend": PASS, "macro_event": PASS}
    assert "no regime layer in this book" in got.reason and not {"allocation", "adjusted_score", "rank", "regime_leader"} & set(got.data)
    market.regime = None                                                    # a layer that has not run stops the book that uses it, only
    assert l1.evaluate("AAPL", "Technology", on).data["fail_type"] == "regime_unavailable" and l1.evaluate("AAPL", "Technology", off).passed
    market.vix = 31.0
    assert l1.evaluate("XOM", "Energy", off).data["fail_type"] == "vix"
    market.vix, market.macro = 18.0, ("hard_block", "FOMC")
    assert l1.evaluate("XOM", "Energy", off).data["fail_type"] == "macro_event"


@pytest.mark.parametrize("trend, size, passed, share", [
    (UP, 0, True, None), (UP, 0.5, True, None), (UNDER, 0, False, None), (UNDER, 0.5, True, 0.5), (None, 0, False, None), (None, 0.5, False, None)])
def test_a_weak_market_stops_or_halves_by_the_books_key_and_an_unread_one_stops(market, trend, size, passed, share):
    market.trend = trend
    got = l1.evaluate("AAPL", "Technology", live_cfg(l1_eligibility_market_trend_size=size))
    assert got.passed is passed and got.data.get("market_trend_size") == share
    assert got.data["rule_states"]["market_trend"] == (PASS if passed else FAIL)


def test_a_closed_sector_is_open_only_in_the_book_that_opens_it(market):
    off = {"l1_eligibility_regime_on": False}
    assert l1.evaluate("DUK", "Utilities", demo_cfg(sectors_opened=OPENED, **off)).passed
    for cfg, sector in ((live_cfg(sectors_opened=[], **off), "Utilities"), (demo_cfg(sectors_opened=OPENED, **off), "Financials")):
        assert l1.evaluate("X", sector, cfg).data["fail_type"] == "excluded_sector"


def test_what_live_reads_has_not_moved(market):
    """The first lock's answer for live's file, whole, as it stood before the switches (2026-12-23, b328441)."""
    got = l1.evaluate("AAPL", "Technology", live_cfg())
    assert got.reason == "Sector 'Technology' qualifies — adjusted score 0.600 (rank #1, allocation 40.0%)"
    assert got.data == {"regime_available": True, "sector": "Technology", "adjusted_score": 0.6, "allocation": 0.4, "rank": 1,
                        "entry_threshold": l1.ALLOCATION_ENTRY_THRESHOLD, "exit_threshold": l1.ALLOCATION_EXIT_THRESHOLD, "regime_leader": "Technology",
                        "regime_date": "2026-12-24", "vix": 18.0, "market_trend": UP,
                        "rule_states": {"regime": PASS, "vix": PASS, "market_trend": PASS, "macro_event": PASS}}
    market.trend = UNDER
    got = l1.evaluate("AAPL", "Technology", live_cfg())
    assert got.data == {"regime_available": True, "adjusted_score": 0.6, "fail_type": "market_trend", "market_trend": UNDER, "vix": 18.0,
                        "rule_states": {"regime": PASS, "vix": PASS, "market_trend": FAIL}}
    market.vix = None
    assert l1.evaluate("AAPL", "Technology", live_cfg()).data["rule_states"]["vix"] == NO_DATA


# ── the cycle ─────────────────────────────────────────────────────────────────

def _cycle(cfg: dict, chain=None, **watch):
    """One demo cycle on one candidate; the mocks by name."""
    names = {"caps": "backend.sector_caps.compute_dynamic_caps", "watchlist": "backend.sector_transitions.get_rotation_forecast"}
    result = SimpleNamespace(allocation={"Technology": 0.4}, leaderboard=[], leader="Technology")
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in _demo_patches([_signal("NVDA"), _signal("MSFT", score=0.9, sid=2)], chain_result=chain, cfg_overrides=cfg)]
        st.enter_context(patch(names["caps"], return_value={"Technology": 0.42})) if watch.get("caps") else None
        rotation = st.enter_context(patch(names["watchlist"], return_value={"available": True, "watching": [{"sector": "Energy"}], "likely_next": []}))
        caps = st.enter_context(patch(names["caps"], return_value={"Technology": 0.42}))
        st.enter_context(patch("backend.scheduler._get_regime_bayes", return_value=MagicMock(last_result=MagicMock(return_value=result))))
        out = gate_runner.run()
        return out, SimpleNamespace(caps=caps, rotation=rotation, query=mocks[4], trade=mocks[10], chain=mocks[9])


def test_a_cycle_with_the_layer_reads_it_and_one_without_does_not():
    out, m = _cycle({"l1_eligibility_regime_on": True})
    assert m.caps.called and m.query.call_count == 2                        # the watchlist's lower bar asks a second time
    assert m.trade.call_args.kwargs["dynamic_caps"] == {"Technology": 0.42}
    sizes = {r["ticker"]: r["l6_review"]["position_size_pct"] for r in out}
    assert sizes["MSFT"] > sizes["NVDA"]                                    # sized by the score within the sector

    out, m = _cycle({"l1_eligibility_regime_on": False})
    assert not m.caps.called and m.query.call_count == 1 and not m.trade.call_args.kwargs["dynamic_caps"]
    assert {r["l6_review"]["position_size_pct"] for r in out} == {0.10}
    ctx = m.chain.call_args.args[3]
    assert ctx["regime_layer"] == "off" and ctx["risk_limits"]["sector_cap_source"] == "flat"
    assert not [k for k in ctx if k.startswith(("regime_bayes", "rotation", "sector_signal", "sector_velocity", "market_leader", "leader_breadth"))]


def test_the_book_is_asked_for_its_own_sectors():
    _, m = _cycle({"l1_eligibility_regime_on": False, "sectors_opened": OPENED})
    asked = set(m.query.call_args.kwargs["sectors"])
    assert set(OPENED) <= asked and not {"Financials", "Materials"} & asked
    _, m = _cycle({"l1_eligibility_regime_on": True, "sectors_opened": []})
    assert all(not set(EXCLUDED_SECTORS) & set(c.kwargs["sectors"]) for c in m.query.call_args_list)


def test_under_the_average_the_position_is_half_after_every_other_size():
    chain = _chain_pass()
    chain.lock_results[1].data["market_trend_size"] = 0.5
    out, _ = _cycle({"l1_eligibility_regime_on": False, "l1_eligibility_market_trend_size": 0.5}, chain=chain)
    assert {r["l6_review"]["position_size_pct"] for r in out} == {0.05} and {r["l6_review"]["raw_position_size_pct"] for r in out} == {0.10}


def test_both_runners_size_a_weak_market_with_the_same_step():
    from backend.gate import gate_runner_live
    assert gate_runner_live._size_in_a_weak_market is gate_runner._size_in_a_weak_market
    r = {"market_trend_size": None, "l6_review": {"position_size_pct": 0.12}}
    gate_runner._size_in_a_weak_market("X", r, 0.15)
    assert r["l6_review"]["position_size_pct"] == 0.12


def test_a_figure_of_claudes_over_the_largest_position_is_brought_down_before_it_is_halved():
    r = {"market_trend_size": 0.5, "l6_review": {"position_size_pct": 0.20}}
    gate_runner._size_in_a_weak_market("X", r, 0.15)
    assert r["l6_review"]["position_size_pct"] == 0.075


# ── the exit, the halt, what Claude is told ───────────────────────────────────

def test_a_layer_that_lets_nobody_in_sells_nobody(monkeypatch):
    held = [{"id": 1, "ticker": "DUK", "sector": "Utilities", "price": 100.0, "amount": 100.0, "timestamp": "2026-12-28T15:00:00+00:00"}]
    today = datetime.now(timezone.utc).date().isoformat()
    result = SimpleNamespace(date=today, leaderboard=[SimpleNamespace(sector="Technology")])
    monkeypatch.setattr("backend.scheduler._get_regime_bayes", lambda: MagicMock(last_result=MagicMock(return_value=result)))
    monkeypatch.setattr("backend.market_calendar.sessions_since", lambda d: 0)
    monkeypatch.setattr(wallet, "get_open_trades", lambda: held)
    monkeypatch.setattr(wallet, "_ticker_consecutive_down_days", lambda t, n: True)
    monkeypatch.setattr(wallet, "_batch_prices", lambda t: {"DUK": 90.0})
    monkeypatch.setattr(wallet, "get_sector_score", lambda s: None)
    closed = []
    monkeypatch.setattr(wallet, "close_trade", lambda **kw: closed.append(kw))
    monkeypatch.setattr(wallet, "get_demo_exit_config", lambda: demo_cfg(l1_eligibility_regime_on=False))
    assert wallet.check_regime_exits() == [] and closed == []
    monkeypatch.setattr(wallet, "get_demo_exit_config", lambda: demo_cfg(l1_eligibility_regime_on=True))
    assert len(wallet.check_regime_exits()) == 1 and closed[0]["exit_reason"] == "REGIME"

    def gone():
        raise demo_config.DemoConfigUnavailable("file gone")
    monkeypatch.setattr(wallet, "get_demo_exit_config", gone)
    assert wallet.check_regime_exits() == []


@pytest.mark.parametrize("on, sold", [(True, ["DUK"]), (False, []), (None, ["DUK"])])
def test_lives_regime_exit_reads_the_same_switch_and_a_gone_file_stops_no_exit(monkeypatch, on, sold):
    from backend import live_trades_tracker as lt
    asked = []
    result = SimpleNamespace(date="2026-12-24", leaderboard=[SimpleNamespace(sector="Technology")])
    monkeypatch.setattr(lt, "LIVE_ENABLED", True)
    monkeypatch.setattr("backend.scheduler._get_regime_bayes", lambda: MagicMock(last_result=MagicMock(return_value=result)))
    monkeypatch.setattr("backend.market_calendar.sessions_since", lambda d: 0)
    monkeypatch.setattr(lt, "get_open_live_trades", lambda: [{"id": 1, "ticker": "DUK", "sector": "Utilities"}])
    monkeypatch.setattr(lt, "_ticker_consecutive_down_days", lambda t, n: asked.append(t))          # asked of a flagged name; None: nobody is sold here

    def read():
        if on is None:
            raise live_config.LiveConfigUnavailable("file gone")
        return live_cfg(l1_eligibility_regime_on=on)
    monkeypatch.setattr(live_config, "get_live_config", read)
    assert lt.check_live_regime_exits() == [] and asked == sold


def test_each_book_halts_at_its_own_drawdown():
    demo = replace(l0_portfolio.DEMO, drawdown_max=0.16)
    live = replace(l0_portfolio.LIVE, drawdown_max=0.06)                 # two limits; the books' own agree since R238 c
    rows = [{"exit_price": 1.0, "exited_at": "2026-12-28", "pnl": -200.0}]                         # 10 % under a start of 2,000
    acct = {"equity": 1800.0, "day_pnl": 0.0}
    with patch.dict(l0_portfolio.BOOKS, demo=demo, live=live):
        v = l0_portfolio.evaluate(acct, rows, 2000.0, demo, guard_max=0.2)
        assert v["reason"] is None and l0_portfolio.rule_verdicts(v)[l0_portfolio.HALT_DRAWDOWN] == PASS
        v = l0_portfolio.evaluate(acct, rows, 2000.0, live, guard_max=0.2)
        assert v["reason"] == l0_portfolio.HALT_DRAWDOWN and l0_portfolio.rule_verdicts(v)[l0_portfolio.HALT_DRAWDOWN] == FAIL


def test_claude_is_told_nothing_of_a_layer_that_did_not_act():
    full, without = l6.instruction({}), l6.instruction({"regime_layer": "off"})
    assert full is l6.SYSTEM_PROMPT
    for word in ("regime_bayes", "Bayesian", "allocation", "dynamic", "market_leader", "rotation"):
        assert word in full and word not in without, word
    assert "every open sector may enter" in without and "halves your size while SPY is under its 50-day average" in without
    for kept in ("L0 portfolio stops the\nwhole book on it", "Reject if at or near risk_limits.sector_cap", "Return ONLY valid JSON"):
        assert kept in full and kept in without


def test_the_variant_breaks_when_the_instruction_changes_under_it():
    with pytest.raises(ValueError, match="stands 0 times"):
        l6._replaced("another text", l6._WITHOUT_THE_LAYER)


# ── the sectors ───────────────────────────────────────────────────────────────

def test_three_questions_about_the_sectors_have_three_answers(monkeypatch):
    monkeypatch.setattr(demo_config, "get_demo_exit_config", lambda: demo_cfg(sectors_opened=OPENED))
    monkeypatch.setattr(live_config, "get_live_config", lambda: live_cfg(sectors_opened=[]))
    shared = set(ticker_config.tradable_sectors())
    assert not shared & set(EXCLUDED_SECTORS)                                                       # what decides for live, whatever demo tries
    assert set(ticker_config.open_sectors(live_cfg(sectors_opened=[]))) == shared
    assert set(ticker_config.open_sectors(demo_cfg(sectors_opened=OPENED))) == shared | set(OPENED) == set(ticker_config.polled_sectors())

    def gone():
        raise demo_config.DemoConfigUnavailable("file gone")
    monkeypatch.setattr(demo_config, "get_demo_exit_config", gone)
    assert set(ticker_config.polled_sectors()) == shared                                            # a book without a config opens nothing


@pytest.mark.parametrize("setter, cfg", [(demo_config.set_demo_config, demo_cfg), (live_config.set_live_config, live_cfg)])
def test_a_name_that_is_not_a_closed_sector_is_refused_at_the_write(setter, cfg, tmp_path, monkeypatch):
    from backend.config_types import ConfigTypeError
    mod = demo_config if setter is demo_config.set_demo_config else live_config
    path = tmp_path / f"{'demo' if mod is demo_config else 'live'}_config.json"
    path.write_text(json.dumps(cfg()))
    monkeypatch.setattr(mod, "_CONFIG_PATH", path)
    if mod is demo_config:
        monkeypatch.setattr(mod, "_LAST_GOOD_PATH", tmp_path / "last_good.json")
    before = path.read_text()
    for wrong in (["Utilites"], ["Technology"], "Utilities"):
        with pytest.raises(ConfigTypeError, match="sectors_opened"):
            setter({"sectors_opened": wrong})
    assert path.read_text() == before
    assert setter({"sectors_opened": OPENED})["sectors_opened"] == OPENED


def test_promote_leaves_demos_experiments_in_demo():
    with patch("backend.demo_config.get_demo_config", return_value=demo_cfg(**MONDAY)):
        assert not set(MONDAY) & set(live_config.demo_thresholds())


# ── live does not move when two more sectors are scored ───────────────────────

@pytest.fixture
def scored(tmp_path, monkeypatch):
    """Two databases with the same sixty-three days of scores for live's sectors; in the second the poll has scored the two demo
    opens as well, through the poll's own writers."""
    def build(name: str, sectors: list[str]):
        path = tmp_path / name
        monkeypatch.setattr(db, "DB_PATH", path)
        db.init_db()
        now = datetime.now(timezone.utc).replace(hour=20, minute=0, second=0, microsecond=0)
        polled: dict[str, list[dict]] = {}
        conn = sqlite3.connect(path)
        every = ticker_config.get_sectors()
        for k, s in enumerate(sorted(every)):                                # a sector's own scores, whoever stands beside it
            if s not in sectors:
                continue
            for back in range(63):                                       # three calendar months, whatever day it is
                at = (now - timedelta(days=back)).isoformat()
                score = 0.35 + 0.02 * k + 0.05 * ((back // 7 + k) % 3)
                polled.setdefault(at, []).extend({"ticker": t, "sector": s, "signal_score": score} for t in every[s]["tickers"])
                for j, t in enumerate(every[s]["tickers"]):
                    conn.execute("INSERT INTO ticker_history (ticker, sector, day, signal_score) VALUES (?, ?, ?, ?)", (t, s, at[:10], score + 0.01 * (j % 4)))
        conn.commit()
        conn.close()
        rows: list[dict] = []
        monkeypatch.setattr(scheduler, "insert_sector_snapshots", rows.extend)
        for at, signals in polled.items():
            n = len(rows)
            scheduler._snapshot_sectors(signals)
            for r in rows[n:]:
                r["timestamp"] = at
        db.insert_sector_snapshots(rows)
        return path
    shared = list(ticker_config.tradable_sectors())
    return build("alone.db", shared), build("with_two.db", shared + OPENED)


def test_lives_scores_caps_signals_and_forecast_are_the_same_with_the_two_scored(scored, monkeypatch):
    """Found by this control before the build was merged: the sector state and the transitions read every sector's snapshots, so
    two more rows a poll would have given live another leader and another market state."""
    from backend import sector_caps, sector_regime, sector_transitions
    got = []
    for path in scored:
        monkeypatch.setattr(db, "DB_PATH", path)
        for mod in (sector_regime, sector_transitions):
            for cache in [v for k, v in vars(mod).items() if k.startswith("_") and k.endswith("cache") and isinstance(v, dict)]:
                cache.clear()
        regime = SimpleNamespace(allocation={"Technology": 0.4, "Energy": 0.2})
        got.append((db.get_latest_sector_scores(), sector_caps.compute_dynamic_caps(0.3, regime_result=regime), sector_regime.compute_ticker_signals(),
                    {k: v for k, v in sector_regime.compute_sector_regime().items() if k != "computed_at"}, sector_transitions.get_rotation_forecast()))
    alone, both = got
    assert len(alone[0]) == 11 and len(alone[1]) == 11 and alone[2] and alone[3]["available"], "the control reads nothing"
    with sqlite3.connect(scored[1]) as conn:
        assert {r[0] for r in conn.execute("SELECT DISTINCT sector FROM ticker_history")} >= set(OPENED)      # the two are scored
        assert not {r[0] for r in conn.execute("SELECT DISTINCT sector FROM sector_snapshots")} & set(OPENED)
    for a, b, what in zip(alone, both, ("scores", "caps", "signals", "sector regime", "forecast")):
        assert a == b, what


def test_the_two_are_candidates_in_demo_and_outside_the_universe_in_live(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "c.db")
    db.init_db()
    now = datetime(2031, 3, 7, 15, 0, tzinfo=timezone.utc)
    conn = sqlite3.connect(tmp_path / "c.db")
    for t, s in (("DUK", "Utilities"), ("AAPL", "Technology")):
        conn.execute("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, bar_date) VALUES ('2031-03-07T14:45:00+00:00', ?, ?, 100.0, 0.9, '2031-03-07')", (t, s))
    conn.commit()
    conn.close()

    def ask(cfg):
        out: list = []
        return {c["ticker"] for c in db.get_l3_score_candidates(threshold=0.6, now=now, stale_out=out, sectors=ticker_config.open_sectors(cfg))}, [(o["ticker"], o["reason"]) for o in out]
    assert ask(demo_cfg(sectors_opened=OPENED)) == ({"DUK", "AAPL"}, [])
    assert ask(live_cfg(sectors_opened=[])) == ({"AAPL"}, [("DUK", "not_in_universe")])
