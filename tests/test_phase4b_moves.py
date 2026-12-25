"""Lock labels phase 4b-1 (2026-12-23; vault raw/notes/2026-12/2026-12-14-apex-lock-labels-phase4b-scope.md): the moves
where no entry can change. M7: the demo gate's verdicts are kept once, in demo_gate_history; until then a copy went to
the signal row, which a second evaluation of the same signal overwrote. M6 (R193 a): L3 SCORE's threshold stops a ticker
at the candidate query, on one bar, and its stops are counted; until then L3 read 0 stops in the funnel."""
import json
from contextlib import ExitStack, closing
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest

from backend import db
from backend.gate import chain, l2_risk, l3_score, lock_codes
from backend.gate.cycle import GateCycle, record_refused, run_recorded
from backend.gate.lock_codes import FAIL, PASS
from backend.gate.types import LockResult
from tests.book_cfg import live_cfg


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "m7.db")
    db.init_db()


def _row(ticker, stop, minutes_ago, signal_minutes_ago=None, **extra):
    now = datetime.now(timezone.utc)
    owner = "TRADE_EXECUTED" if stop == "TRADE_EXECUTED" else "_".join(stop.split("_")[:3])
    row = {"timestamp": (now - timedelta(minutes=minutes_ago)).isoformat(), "ticker": ticker, "sector": "Energy",
           "signal_ts": None if signal_minutes_ago is None else (now - timedelta(minutes=signal_minutes_ago)).isoformat(),
           "gate_decision": owner, "stop_code": stop, **extra}
    with closing(db.get_db()) as conn:
        conn.execute(f"INSERT INTO demo_gate_history ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        conn.commit()


# ── M7: the readers of the copy read the history ─────────────────────────────────────────────────────────────────

def test_m7_a_new_database_has_no_verdict_on_the_signal_row(fresh):
    with closing(db.get_db()) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(signals)")}
    assert {"signal_score", "momentum_score", "bar_date"} <= cols
    assert not cols & {"gate_decision", "stop_code", "rule_states", "decision_reason", "l3_score_pass", "l4_sentiment_pass",
                       "l5_positioning_pass", "l5_positioning_checks", "l6_review_pass", "l4_sentiment_summary", "l1_eligibility_reason"}
    assert not hasattr(db, "update_signal_gate")


def test_m7_a_signal_still_lands_in_the_production_table_with_the_old_columns(fresh):
    with closing(db.get_db()) as conn:                       # production keeps the copy's columns and their rows
        conn.execute("ALTER TABLE signals ADD COLUMN gate_decision TEXT")
        conn.execute("INSERT INTO signals (timestamp, ticker, sector, gate_decision) VALUES ('2026-05-01T15:00:00+00:00', 'OLD', 'Energy', 'FILTERED_L1')")
        conn.commit()
    keys = ("timestamp", "ticker", "sector", "price", "ma20", "rsi", "volume", "volume_ratio", "signal_score", "momentum_score", "volume_score",
            "ev", "kelly_size", "atr_pct", "trend_score", "ma50", "rs_score")
    db.insert_signals([{**dict.fromkeys(keys), "timestamp": "2026-12-23T15:00:00+00:00", "ticker": "NEW", "sector": "Energy", "signal_score": 0.7}])
    db.prune_signals(keep_per_ticker=0)                      # no history yet: both are undecided rows
    with closing(db.get_db()) as conn:
        assert conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0] == 0


def test_m7_the_cooloff_runs_from_the_signal_the_stop_was_decided_on(fresh):
    _row("INSIDE", "FILTERED_L4_SENTIMENT_GROK", minutes_ago=230, signal_minutes_ago=235)
    _row("PASSED", "FILTERED_L4_SENTIMENT_GROK", minutes_ago=230, signal_minutes_ago=245)      # its signal is older than four hours
    _row("NOTIME", "FILTERED_L6_REVIEW_CLAUDE", minutes_ago=230)                               # before signal_ts: the row's own time
    _row("NOCOOL", "FILTERED_L1_ELIGIBILITY_REGIME", minutes_ago=5, signal_minutes_ago=6)
    assert db.get_recently_failed_tickers(4) == {"INSIDE", "NOTIME"}


def test_m7_a_second_evaluation_of_the_same_signal_does_not_lift_the_cooloff(fresh):
    """The copy kept a signal's last verdict: Grok's stop at 10:20 was gone when the 10:40 cycle wrote its skip on the row."""
    _row("TWICE", "FILTERED_L4_SENTIMENT_UNAVAILABLE", minutes_ago=30, signal_minutes_ago=34)
    _row("TWICE", "FILTERED_L1_ELIGIBILITY_COOLOFF", minutes_ago=10, signal_minutes_ago=34)
    assert db.get_recently_failed_tickers(4) == {"TWICE"}


def test_m7_claude_reads_the_same_history_in_both_books(fresh):
    _row("HIST", "FILTERED_L4_SENTIMENT_GROK", minutes_ago=60, signal_minutes_ago=61, l3_score_pass=1, l4_sentiment_pass=0,
         l5_positioning_pass=None, l6_review_pass=None, decision_reason="Grok -0.2")
    _row("HIST", "FILTERED_L1_ELIGIBILITY_COOLOFF", minutes_ago=5, signal_minutes_ago=6, l3_score_pass=None, l4_sentiment_pass=None,
         l5_positioning_pass=None, l6_review_pass=None)                                        # a skip carries no judgement
    got = db.get_ticker_gate_fails("HIST")
    assert [(r["outcome"], r["detail"]) for r in got] == [("FILTERED_L4_SENTIMENT", "Grok -0.2")]


def test_m7_the_weekly_funnel_counts_both_evaluations(fresh):
    from backend import weekly_report as wr
    _row("TWICE", "FILTERED_L1_ELIGIBILITY_REGIME", minutes_ago=30, signal_minutes_ago=34)
    _row("TWICE", "FILTERED_L1_ELIGIBILITY_REGIME", minutes_ago=10, signal_minutes_ago=34)
    now = datetime.now(timezone.utc)
    f = wr._funnel("demo", (now - timedelta(hours=2)).isoformat(), now.isoformat())
    assert f["total"] == 2 and f["balanced"]


# ── M6: L3's threshold stops at the candidate query, on the chain's own bar ──────────────────────────────────────

NOW = datetime(2031, 3, 7, 15, 0, tzinfo=timezone.utc)          # a session, 10:00 in New York
FRESH, STALE = "2031-03-07T14:45:00+00:00", "2031-03-07T13:20:00+00:00"


@pytest.fixture
def names(fresh, monkeypatch):
    monkeypatch.setattr("backend.ticker_config.get_sectors", lambda: {
        "Technology": {"etf": "XLK", "tickers": ["TA", "TB", "TC", "TS"]}, "Energy": {"etf": "XLE", "tickers": ["EA", "EB"]}})
    for t, sector, score, ts in (("TA", "Technology", 0.71, FRESH), ("TB", "Technology", 0.60, FRESH), ("TC", "Technology", 0.40, FRESH),
                                 ("TS", "Technology", 0.40, STALE), ("EA", "Energy", 0.66, FRESH), ("EB", "Energy", 0.64, FRESH),
                                 ("GONE", "Energy", 0.10, FRESH)):
        with closing(db.get_db()) as conn:
            conn.execute("INSERT INTO signals (timestamp, ticker, sector, price, signal_score, bar_date) VALUES (?, ?, ?, 100.0, ?, '2031-03-07')",
                         (ts, t, sector, score))
            conn.commit()


def _ask(**kw):
    refused: list = []
    got = db.get_l3_score_candidates(threshold=0.65, sector_thresholds={"Technology": 0.70}, now=NOW, refused_out=refused, **kw)
    return {c["ticker"] for c in got}, {r["ticker"] for r in refused}


def test_m6_the_query_names_whom_it_stops(names):
    # Energy has no threshold of its own: the book's 0.65. A stale signal and a name outside the universe are not L3's stops.
    assert _ask() == ({"TA", "EA"}, {"TB", "TC", "EB"})


def test_m6_the_watchlist_bar_is_the_chains_discount(names):
    assert _ask(on_watchlist=True) == ({"TA", "TB", "EA", "EB"}, {"TC"})                 # 0.70 x 0.85 = 0.595


def test_m6_a_sectors_floor_holds_at_the_query_too(names, monkeypatch):
    monkeypatch.setattr(l3_score, "SECTOR_THRESHOLD_FLOORS", {"Technology": 0.75})       # until M6 only the chain read the floors
    assert _ask() == ({"EA"}, {"TA", "TB", "TC", "EB"})


def test_m6_no_candidate_is_let_in_or_out_by_the_move():
    """The query's old test, written out, against the bar on every score to four decimals around it: thresholds as the
    calibration stores them, plain and at the pre-rotation discount."""
    for t in (0.55, 0.5805, 0.5984, 0.6012, 0.65, 0.6933, 0.7):
        for on_watchlist, old in ((False, t), (True, t * 0.85)):
            bar = l3_score.bar("Technology", {"Technology": t}, 0.65, on_watchlist)
            scores = [round(old + k / 10_000, 4) for k in range(-30, 31)]
            assert [s >= old for s in scores] == [s >= bar for s in scores]
    assert l3_score.bar("NewSector", {"Technology": 0.7}, 0.65) == 0.65


def _chain(score, macro_penalty=0.0, on_watchlist=False):
    l1 = LockResult.pass_(lock_id=1, score=1.0, reason="", data={"rule_states": {"regime": PASS}, "l1_eligibility_macro_pre_event_penalty": macro_penalty})
    l2 = LockResult.pass_(lock_id=2, score=1.0, reason="", data={})
    with ExitStack() as st:
        st.enter_context(patch("backend.gate.chain.l1_eligibility_evaluate", return_value=l1))
        st.enter_context(patch.object(l2_risk, "earnings_lock", return_value=(l2, PASS)))
        st.enter_context(patch("backend.gate.chain.l4_sentiment_evaluate", return_value=LockResult.fail(lock_id=4, reason="stop here")))
        return chain.evaluate_chain("AAPL", "Technology", score, {}, live_cfg(), on_watchlist=on_watchlist, sector_thresholds={"Technology": 0.70})


def test_m6_a_score_under_its_bar_in_the_chain_is_a_fault_not_a_verdict():
    with pytest.raises(l3_score.ScoreUnderBar, match="AAPL: score 0.6900 is under Technology's bar 0.7000"):
        _chain(0.69)
    assert _chain(0.70).stop == (4, "grok")
    assert _chain(0.60, on_watchlist=True).stop == (4, "grok")                          # the bar a pre-rotation candidate came in on


def test_m6_a_penalty_still_bites_at_the_chains_test():
    cr = _chain(0.72, macro_penalty=0.05)
    assert cr.stop == (1, "macro_pre_event") and cr.rule_states[lock_codes.rule_key(3, "threshold")] == PASS


@pytest.mark.parametrize("book", ["demo", "live"])
def test_m6_the_fault_becomes_an_unknown_row_and_a_mail(book):
    from backend.gate import gate_runner, gate_runner_live
    from tests.test_gate_runners import _demo_patches, _live_patches, _signal
    patches, runner = (_demo_patches, gate_runner) if book == "demo" else (_live_patches, gate_runner_live)
    with ExitStack() as st:
        mocks = [st.enter_context(p) for p in patches(candidates=[_signal()])]
        st.enter_context(patch.object(runner, "evaluate_chain", side_effect=l3_score.ScoreUnderBar("NVDA: score 0.1 is under the bar")))
        mail = st.enter_context(patch("backend.alerts.alert_gate_unknown"))
        runner.run()
    row = (mocks[8] if book == "demo" else mocks[9]).call_args.args[0]
    assert row["stop_code"] == "FILTERED_UNKNOWN" and "ScoreUnderBar" in row["outcome_reason"]
    mail.assert_called_once()


def test_m6_a_ticker_the_pre_rotation_path_lets_in_is_not_counted_as_stopped():
    c = GateCycle.unrecorded()
    refused = [{"ticker": "TB", "sector": "Technology"}, {"ticker": "TC", "sector": "Technology"}, {"ticker": "EB", "sector": "Energy"}]
    record_refused(c, refused)
    assert c.l3_refused == {"Technology": 2, "Energy": 1}
    record_refused(c, refused, admitted={"TB"})
    assert c.l3_refused == {"Technology": 1, "Energy": 1}


@pytest.mark.parametrize("book", ["demo", "live"])
def test_m6_both_runners_count_the_cycles_refusals_once(book):
    """The main query refuses TB and TC; TB's sector is watched, so TB comes in at the lower bar and only TC was stopped."""
    from backend.gate import gate_runner, gate_runner_live
    from tests.test_gate_runners import _demo_patches, _live_patches, _signal
    patches, runner = (_demo_patches, gate_runner) if book == "demo" else (_live_patches, gate_runner_live)
    tb = {**_signal("TB", sid=2), "sector": "Technology"}

    def query(threshold=None, sector_thresholds=None, stale_out=None, refused_out=None, on_watchlist=False, **kw):
        if on_watchlist:
            assert sector_thresholds == {"Technology": threshold}                       # the sector's own bar; the query takes the discount
            return [tb]
        refused_out += [{"ticker": "TB", "sector": "Technology"}, {"ticker": "TC", "sector": "Technology"}]
        return [_signal("NVDA", sid=1)]
    c = GateCycle.unrecorded()
    with ExitStack() as st:
        for p in patches(candidates=[]):
            st.enter_context(p)
        st.enter_context(patch.object(runner, "get_l3_score_candidates", side_effect=query))
        st.enter_context(patch("backend.sector_transitions.get_rotation_forecast",
                               return_value={"available": True, "watching": [{"sector": "Technology"}], "likely_next": []}))
        runner.run(cycle=c)
    assert c.l3_refused == {"Technology": 1}


def test_m6_the_count_is_stored_and_a_cycle_that_never_asked_stores_nothing(fresh):
    def asked(cycle):
        record_refused(cycle, [{"ticker": "TC", "sector": "Technology"}, {"ticker": "EB", "sector": "Energy"}])
        return []
    run_recorded("run_gate", "scheduler", asked)
    run_recorded("run_gate", "scheduler", lambda cycle: record_refused(cycle, []) or [])          # asked, nobody under the bar
    run_recorded("run_gate", "scheduler", lambda cycle: [])                                        # halted before the query
    with closing(db.get_db()) as conn:
        got = [r[0] for r in conn.execute("SELECT l3_score_threshold_refused FROM gate_cycles ORDER BY id")]
    assert [None if g is None else json.loads(g) for g in got] == [{"Energy": 1, "Technology": 1}, {}, None]
    out = db.l3_refused("demo_gate_history")
    assert (out["refused"], out["cycles"], out["sectors"], out["last"]) == (2, 2, {"Energy": 1, "Technology": 1}, {})
    assert db.l3_refused("live_gate_history")["cycles"] == 0 and db.l3_refused("demo_gate_history", since="2099")["first"] is None


def test_m6_the_newest_cycle_is_the_one_that_ran_last_whatever_the_clock_said(fresh):
    """2026-12-23: the machine's clock stepped back about a second between two cycles in 2 of 60 tries, and the newest
    count was read as the older one's."""
    run_recorded("run_gate", "scheduler", lambda cycle: record_refused(cycle, [{"ticker": "EB", "sector": "Energy"}]) or [])
    run_recorded("run_gate", "scheduler", lambda cycle: record_refused(cycle, [{"ticker": "TC", "sector": "Technology"}]) or [])
    with closing(db.get_db()) as conn:
        conn.execute("UPDATE gate_cycles SET started_at = '2026-12-23T14:00:01' WHERE id = 1")
        conn.execute("UPDATE gate_cycles SET started_at = '2026-12-23T14:00:00' WHERE id = 2")
        conn.commit()
    assert db.l3_refused("demo_gate_history")["last"] == {"Technology": 1}


def test_m6_the_funnel_and_the_mail_read_the_count(fresh):
    from backend import weekly_report as wr
    _row("XOM", "FILTERED_L1_ELIGIBILITY_REGIME", minutes_ago=10)
    for refused in (["TB", "TC", "TA"], ["TC"]):
        run_recorded("run_gate", "scheduler", lambda cycle, r=refused: record_refused(cycle, [{"ticker": t, "sector": "Technology"} for t in r]) or [])
    f = db.get_demo_gate_funnel_counts()
    stage = next(s for s in f["stages"] if s["lock"] == 3)
    assert (stage["count"], stage["rules"][0]["rule"], f["total_candidates"]) == (4, "threshold", 5) and f["l3_counted_since"]
    assert db.get_live_gate_funnel_counts()["l3_counted_since"] is None
    now = datetime.now(timezone.utc)
    w = wr._funnel("demo", (now - timedelta(hours=1)).isoformat(), (now + timedelta(minutes=1)).isoformat())
    assert w["total"] == 1 and w["balanced"] and w["under_bar"]["refused"] == 4                    # beside the candidates, not among them
    assert "L3 · Score         0 stopped; 2 a cycle under the score's bar, before they were candidates (4 looks, 2 cycles)" in wr._plain_funnel("Demo", w)
    assert "under the score's bar" not in wr._plain_funnel("Live", {**w, "under_bar": {"cycles": 0}})
