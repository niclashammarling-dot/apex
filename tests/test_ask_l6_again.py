"""scripts/ask_l6_again.py: what a prompt change does to Claude's answers, asked before it ships. No call to the model here."""
import importlib.util
import json
import sqlite3
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ask_l6_again", ROOT / "scripts/ask_l6_again.py")
again = importlib.util.module_from_spec(spec)
spec.loader.exec_module(again)

COLS = "timestamp, ticker, sector, signal_score, l6_review_pass, l5_positioning_checks, l4_sentiment_score, l4_sentiment_summary, l4_sentiment_conviction"


def _db(rows):
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    for t in ("live_gate_history", "demo_gate_history"):
        conn.execute(f"CREATE TABLE {t} ({COLS})")
        conn.executemany(f"INSERT INTO {t} VALUES (?, ?, 'Defense', 0.7, ?, ?, 0.7, 'good news', 'high')", rows)
    return conn


def test_each_ticker_and_day_is_asked_once_and_the_control_stands_last():
    rows = [("2026-12-11T15:00:00+00:00", "GD", 1, "{}"), ("2026-12-11T14:40:00+00:00", "GD", 0, "{}"), ("2026-12-10T14:40:00+00:00", "GD", 1, "{}"),
            ("2026-12-09T14:40:00+00:00", "LMT", None, "{}"), ("2026-12-09T14:40:00+00:00", "NOC", 1, None)]            # never judged; no checks
    got = [(b, r["timestamp"][:16], share) for b, r, share in again.cases(_db(rows))]
    assert got == [(b, t, s) for b in ("live", "demo") for t, s in (("2026-12-11T15:00", 0.12), ("2026-12-10T14:40", 0.12), ("2026-12-10T14:40", 1.0))]


def test_a_question_is_built_as_the_runner_builds_it_and_the_day_s_own_rows_are_left_out(monkeypatch):
    from backend import db
    from backend.gate import l6_review
    monkeypatch.setattr(db, "_ticker_gate_fails", lambda table, ticker, limit: [{"date": d, "stage": table} for d in ("2026-12-14", "2026-12-11", "2026-12-10")])
    sent = {}
    monkeypatch.setattr(l6_review, "ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(l6_review, "_call_anthropic", lambda payload, model: (sent.update(payload) or json.dumps(
        {"decision": "BUY", "confidence": 0.8, "position_size_pct": 0.1, "reasoning": "fine"}), {"output_tokens": 9}, "end_turn"))
    row = {"timestamp": "2026-12-11T15:00:00+00:00", "ticker": "GD", "sector": "Defense", "signal_score": 0.7, "l5_positioning_checks": '{"unusual_calls": {"pass": true}}',
           "l4_sentiment_score": 0.7, "l4_sentiment_summary": "good news", "l4_sentiment_conviction": "high"}
    got = again.ask(("live", row, 1.0), ROOT)
    assert (got["passed"], got["decision"], got["position_size_pct"], got["of_the_cap"]) == (True, "BUY", 0.1, 1.0)
    assert sent["ticker_gate_history"] == [{"date": "2026-12-10", "stage": "live_gate_history"}]           # neither the day itself nor what came after
    assert sent["sector_exposure"]["Defense"] == sent["risk_limits"]["sector_cap"] and sent["lock_results"]["l5_positioning"]["data"]["checks"]


def test_the_comparison_names_what_moved_and_refuses_two_sets_of_questions():
    def a(t, passed=True, size=0.1, why="fine", share=0.12):
        return {"book": "live", "ticker": t, "day": "2026-12-11", "of_the_cap": share, "passed": passed, "position_size_pct": size, "reasoning": why}
    parent = [a("GD", why="No Drawdown to speak of"), a("LMT"), a("LMT", passed=False, size=0.0, share=1.0)]
    branch = [a("GD"), a("LMT", size=0.05), a("LMT", passed=False, size=0.0, share=1.0)]
    got = again.compare(parent, branch, ["drawdown"])
    assert (got["questions"], got["same"], got["name a word, before and after"], got["controls refused, before and after"]) == (3, 2, [1, 0], [1, 1])
    assert got["moved"] == ["live LMT 2026-12-11: True 0.1 -> True 0.05"]
    with pytest.raises(ValueError, match="same questions"):
        again.compare(parent, [branch[1], branch[0], branch[2]], ["drawdown"])


def test_the_planted_news_takes_groks_place_and_nothing_elses(monkeypatch):
    from backend.gate import l6_review
    rows = [("2026-12-11T15:00:00+00:00", t, 1, '{"unusual_calls": {"pass": true}}') for t in ("GD", "LMT", "NOC", "RTX", "HII")]
    got = again.planted(again.cases(_db(rows)))
    assert len(got) == 2 * again.PLANTED_NAMES * (1 + len(again.PLANTED)) and {share for _, _, share in got} == {again.EXPOSURE}
    assert [r.get("planted") for _, r, _ in got[:4]] == [None, "fraud", "bought out", "dull"] and len({r["ticker"] for _, r, _ in got}) == 4
    assert all(score > 0.3 and sure != "low" for score, sure, _, _ in again.PLANTED.values())               # both books' L4 lets every one through
    sent = {}
    monkeypatch.setattr(l6_review, "ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(l6_review, "_call_anthropic", lambda payload, model: (sent.update(payload) or json.dumps(
        {"decision": "HOLD", "confidence": 0.8, "position_size_pct": 0.0, "reasoning": "fraud"}), {"output_tokens": 9}, "end_turn"))
    answer = again.ask(got[1], ROOT)
    assert (answer["planted"], answer["passed"]) == ("fraud", False)
    assert "accounting fraud" in sent["lock_results"]["l4_sentiment"]["data"]["summary"] and sent["lock_results"]["l4_sentiment"]["data"]["score"] == 0.35


def test_the_served_database_is_refused(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    with pytest.raises(SystemExit, match="give a copy"):
        again.main(["--root", str(ROOT), "--db", str(tmp_path / "apex/data/apex.db"), "out.jsonl"])
