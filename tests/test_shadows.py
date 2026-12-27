"""What runs beside the trading and decides nothing stands in one list (backend/shadows.py; Niclas 2026-12-12: "Jag har ingen överblick över vad och hur
shadow mode fungerar idag"). The list is held to the code both ways, and each line's count to planted rows."""
import ast
import json
import re
from itertools import product
from pathlib import Path

import pytest

from backend import db, l3_shadow, shadows
from backend.demo_config import get_demo_config
from backend.gate import l5_positioning
from backend.live_config import get_live_config

REPO = Path(__file__).resolve().parents[1]
NAMED = re.compile(r"\w*shadow\w*", re.IGNORECASE)
TABLE = re.compile(r"CREATE TABLE IF NOT EXISTS (\w*shadow\w*)", re.IGNORECASE)
# What a writer that only observes has said of itself in this code. A file that says it writes a shadow, or is named below with the reason it says so.
SAYS_SO = re.compile(r"observe only|recorded_only|stopping nothing|stops nothing|nothing trades on it", re.IGNORECASE)
SPEAKS_OF = {"backend/gate/l4_sentiment.py": "it starts the news alone", "backend/routers/signals_router.py": "it serves the cap's second opinion",
             "backend/shadows.py": "the list itself", "backend/demo_watch.py": "the night's reading of demo itself, no rule beside it"}


def _names(root: Path) -> set[str]:
    """What the code under backend/ names a shadow: files, tables, keys of rows and settings. The research says it only in its files' names."""
    found = set()
    for p in sorted((root / "backend").rglob("*.py")):
        if p.name != "shadows.py" and NAMED.fullmatch(p.stem):
            found.add(p.stem)
        if "backtest" in p.parts or p.name == "shadows.py":
            continue
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                found |= set(TABLE.findall(n.value)) | ({n.value} if NAMED.fullmatch(n.value) else set())
            elif isinstance(n, ast.Assign):
                found |= {t.id for t in n.targets if isinstance(t, ast.Name) and t.id.isupper() and NAMED.fullmatch(t.id)}
    return found


def _that_say_so(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in (root / "backend").rglob("*.py") if "backtest" not in p.parts and SAYS_SO.search(p.read_text(encoding="utf-8"))}


def _unlisted(root: Path) -> list[str]:
    listed = {k for s in shadows.SHADOWS for k in s.goes_by} | set(shadows.RESTING)
    return sorted(_names(root) - listed) + sorted(_that_say_so(root) - {s.runs_in for s in shadows.SHADOWS} - set(SPEAKS_OF))


def _said(name: str) -> tuple[list[str], str | None]:
    s = next(s for s in shadows.SHADOWS if s.name == name)
    conn = db.get_db()
    try:
        return s.said(conn, s.since)
    finally:
        conn.close()


def _put(table: str, **row) -> None:
    row = {"sector": "Energy", **row}
    conn = db.get_db()
    try:
        conn.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        conn.commit()
    finally:
        conn.close()


@pytest.fixture(autouse=True)
def empty(tmp_path, monkeypatch):
    conn = db.get_db()
    conn.execute(l3_shadow._DDL_ROWS)
    for t in ("live_gate_history", "demo_gate_history", "l3_shadow", "news_answers", "price_polls", "live_trades"):
        conn.execute(f"DELETE FROM {t}")
    conn.commit()
    conn.close()
    monkeypatch.setattr(shadows, "T7_READS", tmp_path)


# ── the list and the code ─────────────────────────────────────────────────────

def test_nothing_the_code_calls_a_shadow_is_missing_from_the_list():
    assert _unlisted(REPO) == []


def test_a_shadow_nobody_listed_is_found(tmp_path):
    for name, text in {"config.py": "NEW_RULE_SHADOW = True\n", "gate/l9_new.py": '"""A rule beside the others. Observe only."""\nROW = {"new_shadow": 1}\n',
                       "db.py": 'DDL = """CREATE TABLE IF NOT EXISTS l9_shadow (id INTEGER)"""\n', "backtest/x_shadow_2027.py": "", "wallet.py": "shadowed = 'a sentence with shadow in it'\n"}.items():
        p = tmp_path / "backend" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    assert _unlisted(tmp_path) == ["NEW_RULE_SHADOW", "l9_shadow", "new_shadow", "x_shadow_2027", "backend/gate/l9_new.py"]


def test_every_line_names_something_that_is_there():
    code = "\n".join(p.read_text(encoding="utf-8") for p in (REPO / "backend").rglob("*.py") if p.name != "shadows.py") + (REPO / "data/demo_config.json").read_text(encoding="utf-8")
    for s in shadows.SHADOWS:
        assert (REPO / s.runs_in).is_file(), s.runs_in
        assert [k for k in s.goes_by if not re.search(rf"\b{k}\b", code) and not list((REPO / "backend").rglob(f"{k}.py"))] == [], s.name
    assert len({s.name for s in shadows.SHADOWS}) == len(shadows.SHADOWS)


def test_every_rule_demo_has_switched_off_is_told_of():
    live, demo = get_live_config(), get_demo_config()
    off = {r["key"]: r["shadow"] for r in shadows.switched_off()}
    assert set(off) == {k for k, v in live.items() if v is True and demo.get(k) is False}
    assert off["l5_positioning_leading_price"] == "Price checks in demo" and off["l1_eligibility_regime_on"] is None


# ── what each has said ────────────────────────────────────────────────────────

def test_close_to_a_report_is_counted_by_name_and_day():
    asked = json.dumps({"L2_RISK_EARNINGS": "pass"})
    for ticker, hour, ahead, states in (("AAA", 15, 2, asked), ("AAA", 16, 2, asked), ("BBB", 15, 9, asked), ("CCC", 15, None, asked), ("DDD", 15, None, json.dumps({"L2_RISK_EARNINGS": "no_data"})),
                                        ("EEE", 15, None, json.dumps({"L1_ELIGIBILITY_VIX": "fail"}))):
        _put("live_gate_history", timestamp=f"2026-12-28T{hour}:00:00+00:00", ticker=ticker, days_to_earnings=ahead, rule_states=states)
    lines, last = _said("Close to a report")
    assert lines == ["live: 3 asked about, 1 it would have stopped, 1 it would have marked down", "demo: 0 asked about, 0 it would have stopped, 0 it would have marked down"]
    assert last == "2026-12-28T16:00:00+00:00"


def test_the_bars_from_july_are_counted_by_name_and_day():
    row = {"signal_score": 0.6, "threshold_current": 0.7, "threshold_shadow": 0.5, "shadow_fallback": 0}
    for day, hour, ticker, verdict in (("28", 15, "AAA", "added"), ("28", 16, "AAA", "added"), ("29", 15, "AAA", "added"), ("29", 15, "BBB", "removed")):
        _put("l3_shadow", cycle_started_at=f"2026-12-{day}T{hour}:00:00+00:00", book="live", ticker=ticker, verdict=verdict, **row)
    assert _said("Score bars from 7 July") == (["live: 2 it would have let in, 1 it would have kept out, over 2 sessions"], "2026-12-29")


def test_the_price_checks_are_judged_as_the_lock_judges_them(monkeypatch):
    """Every pair of answers, put to the lock itself with the price deciding and to the list's own reading."""
    states = ({"pass": True, "reason": "yes"}, {"pass": False, "reason": "no"}, {"pass": False, "error": True, "reason": "Yahoo 429"})
    yes = states[0]
    monkeypatch.setattr(l5_positioning, "_fetch_options", lambda t: ([], [], {}))
    monkeypatch.setattr(l5_positioning, "_check_put_call_ratio", lambda *a, **k: yes)
    monkeypatch.setattr(l5_positioning, "_check_unusual_call_volume", lambda *a, **k: yes)
    for rs, va in product(states, states):
        monkeypatch.setattr(l5_positioning, "_check_relative_strength", lambda t, s, got=rs: got)
        monkeypatch.setattr(l5_positioning, "_check_volume_accumulation", lambda t, got=va: got)
        lock = l5_positioning.evaluate("NVDA", "Technology", price_on=True)
        assert shadows.price_checks_pass(lock.data["checks"]) is lock.passed, (rs, va)


def test_the_price_checks_count_what_the_options_let_through():
    def checks(rs, **o):
        return json.dumps({"relative_strength": {"pass": rs, **o}, "volume_accumulation": {"pass": False, **o}, "put_call_ratio": {"pass": True}, "unusual_calls": {"pass": False}})
    for ticker, passed, text, decision in (("AAA", 1, checks(True, recorded_only=True), "TRADE_EXECUTED"), ("BBB", 1, checks(False, recorded_only=True), "TRADE_EXECUTED"),
                                           ("CCC", 1, checks(False, recorded_only=True), "FILTERED_L6_REVIEW"), ("DDD", 0, checks(False, recorded_only=True), "FILTERED_L5_POSITIONING"),
                                           ("EEE", 1, checks(False), "TRADE_EXECUTED")):
        _put("demo_gate_history", timestamp="2026-12-28T15:00:00+00:00", ticker=ticker, l5_positioning_pass=passed, l5_positioning_checks=text, gate_decision=decision)
    assert _said("Price checks in demo") == (["demo: 3 let through by the options, 2 it would have stopped, 1 of those bought"], "2026-12-28T15:00:00+00:00")


def test_the_flat_cap_counts_what_the_moving_one_let_in():
    for ticker, cap, flat, decision in (("AAA", False, True, "TRADE_EXECUTED"), ("BBB", False, True, "FILTERED_L6_REVIEW"), ("CCC", True, True, "FILTERED_L2_RISK"), ("DDD", False, False, "TRADE_EXECUTED")):
        _put("live_gate_history", timestamp="2026-12-28T15:00:00+00:00", ticker=ticker, cap_check=json.dumps({"over_cap": cap, "over_flat": flat}), gate_decision=decision)
    assert _said("The flat sector cap") == (["live: 4 came as far, 2 it would have stopped, 1 of those bought"], "2026-12-28T15:00:00+00:00")


def test_the_news_the_two_sources_and_the_purchases_are_counted():
    for i, score in enumerate((0.5, -0.5, 0.0, None)):
        db.insert_news_answer({"at": f"2026-12-28T15:0{i}:00+00:00", "ticker": "AAA" if i < 2 else "BBB", "form": "f", "score": score})
    assert _said("The news alone") == (["4 questions on 2 names: 1 with good news, 1 with bad, 1 with neither, 1 with nothing about the company"], "2026-12-28T15:03:00+00:00")
    poll = {"at": "2026-12-28T15:00:00+00:00", "source": "yahoo", "names": 83, "scored": 83, "added": 0, "added_scored": 0, "put_back": 0, "lacking": 0, "beside": 83, "other_side": 2}
    db.insert_price_poll(poll)
    assert _said("Prices from Alpaca")[0] == ["1 polls: 2 of 83 names on the other side of their bar; demo's first fourteen not laid beside each other yet"]
    db.insert_price_poll({**poll, "at": "2026-12-28T15:15:00+00:00", "other_side": 0, "first_same": 13})
    assert _said("Prices from Alpaca") == (["2 polls: 2 of 166 names on the other side of their bar; demo's first 14 the same but for one in 1 of 1 polls"], "2026-12-28T15:15:00+00:00")
    for day, out in (("2026-10-23", 1.0), ("2026-12-01", 101.0), ("2026-12-02", None)):
        _put("live_trades", timestamp=f"{day}T15:00:00+00:00", ticker=f"T{day[-2:]}", alpaca_order_id=day, entry_price=100.0, exit_price=out)
    assert _said("Sold after ten days") == (["live: 2 purchases to try it on, 1 of them sold"], "2026-12-02T15:00:00+00:00")


def test_what_the_locks_refused_is_the_newest_reading(tmp_path):
    for month, mean in (("2026-12", 0.0), ("2027-01", -0.01)):
        (tmp_path / f"{month}.json").write_text(json.dumps({"window_end": f"{month}-17", "read_date": f"{month}-20", "groups": {
            "entered": {"n": 10, "mean": 0.002}, "l5": {"n": 30, "mean": mean}, "sentiment": {"n": 10, "mean": 0.03}, "capacity": {"n": 0, "mean": None}}}), encoding="utf-8")
    assert _said("What the locks refused") == (["live: 40 refused names followed to 2027-01-17, +0.0 % each on average; the 10 bought +0.2 %"], "2027-01-20")


def test_before_the_first_row_every_line_says_so():
    conn = db.get_db()
    conn.execute("DROP TABLE l3_shadow")
    conn.commit()
    conn.close()
    rows = {r["name"]: r for r in shadows.overview()["shadows"]}
    assert all(r["error"] is None and r["last"] is None for r in rows.values())
    assert {n for n, r in rows.items() if r["said"] != [shadows.NOTHING]} == {"Close to a report"}


def test_a_line_that_cannot_be_read_says_so_and_the_others_stand(monkeypatch):
    def broken(conn, since):
        raise ValueError("no such column")
    monkeypatch.setattr(shadows, "SHADOWS", (shadows.SHADOWS[0], shadows.Shadow("X", "w", "2026-12-28", "backend/db.py", (), broken, "", "", "")))
    from backend.routers.signals_router import get_shadows
    got = get_shadows()
    assert [r["error"] for r in got["shadows"]] == [None, "ValueError: no such column"] and got["shadows"][0]["said"]
