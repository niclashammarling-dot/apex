"""What Grok was given, read by CHECK 17, the page and the script that asks again (2026-12-25)."""
import json
import sqlite3
import types
from datetime import UTC, datetime, timedelta

import pytest

import backend.db as db
from backend.gate import sentiment_answers as sa
from scripts import ask_grok_again as again

NOW = datetime(2026, 12, 30, 21, 0, tzinfo=UTC)


def _row(k=0, **o):
    return {"at": (NOW - timedelta(hours=k)).isoformat(), "ticker": f"N{k}", "form": "f", "question": f"Q{k}", "analysts": 20, "short_interest": 0.02, "alpaca": 7, "yahoo": 12, "seeking_alpha": 4,
            "score": 0.5, "conviction": "high", "summary": "s", "key_themes": '["a"]', "model": "grok-4.3", **o}


def _fill(rows, gate=(), beside=None):
    conn = db.get_db()
    for t in ("sentiment_answers", "news_answers", "live_gate_history", "demo_gate_history"):
        conn.execute(f"DELETE FROM {t}")
    conn.executemany("INSERT INTO live_gate_history (ticker, timestamp, sector, l4_sentiment_score) VALUES (?, ?, 'S', 0.5)", gate)
    conn.commit()
    conn.close()
    for r in rows:
        db.insert_sentiment_answer(r)
    for r in rows if beside is None else beside:
        db.insert_news_answer({"at": r["at"], "ticker": r["ticker"], "form": "n", "question": "q", "alpaca": 3, "yahoo": 9, "items": "[]", **{k: v for k, v in r.items() if beside is not None}})


@pytest.fixture
def check17(monkeypatch, tmp_path):
    from audit import _audit_core as core
    from audit import checks_data as cd
    (tmp_path / "data").mkdir()
    for name, v in (("findings", []), ("skipped", []), ("idle", []), ("triggered", set()), ("REPO", tmp_path)):
        monkeypatch.setattr(core, name, v)
    monkeypatch.setattr(cd, "REPO", tmp_path)
    monkeypatch.setattr(cd, "flag", core.flag)
    monkeypatch.setattr(cd, "nothing_to_judge", core.nothing_to_judge)

    def run(rows=None, gate=(), junk=False, beside=None):
        path = tmp_path / "data/apex.db"
        path.unlink(missing_ok=True)
        if junk:
            path.write_bytes(b"not a database" * 100)
        elif rows is None:
            sqlite3.connect(path).execute("CREATE TABLE x (a)").connection.close()
        else:
            _fill(rows, gate, beside)
            src, out = db.get_db(), sqlite3.connect(path)
            src.backup(out)
            out.close()
            src.close()
        core.findings.clear()
        core.idle.clear()
        cd.check17(NOW)
        return [f[4] for f in core.findings if f[0] == 17], [i[3] for i in core.idle if i[0] == 17]
    return run


def test_check17_flags_a_source_that_never_gives_a_title(check17):
    """yfinance's headlines, 0 of 486 questions, and nobody read it."""
    assert check17([_row(k) for k in range(12)]) == ([], [])
    found, _ = check17([_row(k, yahoo=0) for k in range(12)])
    assert found == ["of the last 12 questions to Grok: Yahoo Finance answered and had not one title for 12 questions"]


def test_check17_flags_a_source_that_does_not_answer_half_the_time(check17):
    found, _ = check17([_row(k, seeking_alpha=None if k < 4 else 3) for k in range(6)])
    assert found == ["of the last 6 questions to Grok: Seeking Alpha gave nothing to 4 of 6 questions"]


def test_check17_flags_the_day_yahoo_refused_one_question_in_five(check17):
    """2026-12-28: 19 of 93 questions lacked analysts and short interest, and a bar at half of them said nothing. One is enough since 2026-12-31."""
    noon = datetime(2026, 12, 30, 17, tzinfo=UTC)
    def rows(day, lacking, count=None):
        return [_row(1, at=(day + timedelta(minutes=k)).isoformat(), **({"analysts": count, "short_interest": None} if k < lacking else {})) for k in range(20)]
    found, _ = check17(rows(noon, 4))
    assert found == ["of the last 20 questions to Grok: Yahoo refused the analysts and the short interest three times in 4 of 20 questions of 2026-12-30 (N1)"]
    assert len(check17(rows(noon, 1))[0]) == 1
    assert check17(rows(noon - timedelta(days=1), 4) + rows(noon, 0)) == ([], [])                         # one whole day and it is silent again


def test_check17_is_silent_on_companies_that_have_no_analysts_and_no_short_interest(check17):
    """Four questions of twenty on such a company: Yahoo answered, and there was nothing to give (ERIE, L, VYLR; 2026-12-31)."""
    noon = datetime(2026, 12, 30, 17, tzinfo=UTC)
    rows = [_row(1, at=(noon + timedelta(minutes=k)).isoformat(), **({"analysts": 0, "short_interest": None} if k < 4 else {})) for k in range(20)]
    assert check17(rows) == ([], [])


def test_check17_asks_for_the_answers_the_gate_acted_on(check17):
    at = (NOW - timedelta(hours=1)).isoformat()
    rows = [_row(k) for k in range(6)]
    assert check17(rows, [("N1", at), ("LOST", (NOW - timedelta(days=5)).isoformat())]) == ([], [])       # before the first kept question nothing is lost
    found, _ = check17(rows, [("N1", at), ("LOST", at)])
    assert len(found) == 1 and found[0].startswith("1 answers the gate acted on are not kept (LOST 2026-12-30)")
    found, _ = check17([], [("N1", at), ("BEFORE", "2026-12-24T15:00:00+00:00")])                         # none has ever been kept: until 2026-12-26 that was silence
    assert len(found) == 1 and found[0].startswith("1 answers the gate acted on are not kept (N1 2026-12-30)")


def test_check17_says_when_nothing_is_judged_beside_the_lock(check17):
    """It stops nothing, so nobody would miss it before the read in March."""
    rows = [_row(k) for k in range(6)]
    found, _ = check17(rows, beside=rows[:1])
    assert found == ["1 of the lock's 6 questions in seven days have the news judged beside them: the series the read in March needs is not collected"]


def test_check17_says_when_there_is_nothing_to_judge_and_when_it_could_not(check17):
    assert check17([_row(1)])[1] == ["1 questions in seven days, 5 needed"]
    assert check17([_row(24 * 9 + k) for k in range(8)])[1] == ["0 questions in seven days, 5 needed"]
    assert "has not started since" in check17(None)[1][0]
    assert check17(junk=True)[0][0].startswith("did not evaluate: DatabaseError")


def test_the_page_gets_the_counts_and_the_newest_first():
    from backend.routers.signals_router import get_sentiment_answers
    now = datetime.now(UTC)
    _fill([])
    empty = get_sentiment_answers()
    assert (empty["questions"], empty["since"], empty["score"], empty["latest"]) == (0, None, None, [])
    _fill([_row(k, at=(now - timedelta(hours=20 - k)).isoformat(), score=None if k == 3 else 0.5, conviction=None if k == 3 else "high") for k in range(18)])
    got = get_sentiment_answers()
    assert (got["questions"], got["no_answer"], got["names"], got["certainty"], got["score"]) == (18, 1, 18, {"high": 17}, 0.5)
    assert got["given"]["Yahoo Finance"] == {"answered": 18, "titles": 12} and got["faults"] == []
    assert [r["ticker"] for r in got["latest"]][:2] == ["N17", "N16"] and len(got["latest"]) == 15 and got["latest"][0]["question"] == "Q17" and got["latest"][0]["themes"] == ["a"]


# ── asked again ──────────────────────────────────────────────────────────────

SAID = '{"score": 0.4, "conviction": "medium", "summary": "s"}'
CHAT = {"model": "grok-4.3", "choices": [{"message": {"content": SAID}}], "usage": {"cost_in_usd_ticks": 50_000_000}}
RESPONSE = {"model": "grok-4.3", "output": [{"type": "reasoning"}, {"type": "message", "content": [{"text": f"Here: {SAID}"}]}], "usage": {"num_server_side_tools_used": 3}}


def _client(asked):
    return types.SimpleNamespace(post=lambda url, **k: asked.append((url, k["json"])) or types.SimpleNamespace(
        raise_for_status=lambda: None, json=lambda: RESPONSE if "responses" in url else CHAT))


def test_a_stored_question_is_asked_with_a_search_that_ends_before_its_day():
    asked = []
    q = {"ticker": "HII", "day": "2026-12-28", "question": "Today is 2026-12-28.", "model": "grok-4.3"}
    a, b = again.ask(_client(asked), "k", q, False), again.ask(_client(asked), "k", q, True)
    assert (a["score"], a["usd"], a["tools"], b["tools"]) == (0.4, 0.005, None, 3)
    assert asked[0][1]["messages"][0]["content"] == q["question"] and "tools" not in asked[0][1]
    assert asked[1][1]["tools"] == [{"type": "x_search", "from_date": "2026-12-21", "to_date": "2026-12-28"}]            # to_date is not included
    assert asked[1][1]["model"] == "grok-4.3" and asked[1][1]["input"][0]["content"].startswith(q["question"])


def test_answers_are_held_against_the_first_file():
    def r(t, score, sure="high", n=0):
        return {"ticker": t, "day": "d", "n": n, "score": score, "conviction": sure, "usd": 0.005}
    got = again.table({"gate": [r("A", 0.35), r("B", 0.05), r("A", 0.25, n=1)], "with_x": [r("A", 0.2), r("B", 0.4, "low"), {"ticker": "C", "day": "d", "score": None}]})
    assert got["gate"]["against gate"] == {"pairs": 1, "moves": 0.1, "mean": -0.1, "live: to a pass": 0, "demo: to a pass": 0, "live: to a stop": 0, "demo: to a stop": 1}
    s = got["with_x"]
    assert (s["answers"], s["failed"], s["low"], s["pass_live"], s["pass_demo"], s["usd"]) == (2, 1, 1, 1, 0, 0.01)
    assert s["against gate"] == {"pairs": 2, "moves": 0.25, "mean": 0.1, "live: to a pass": 0, "demo: to a pass": 0, "live: to a stop": 0, "demo: to a stop": 1}


def test_the_script_from_the_question_to_the_table(monkeypatch, tmp_path, capsys):
    import httpx

    from backend.backtest import archive
    from backend.data import fetcher_sentiment
    from backend.gate import l4_sentiment
    monkeypatch.setattr(fetcher_sentiment, "fetch_market_signals", lambda t: {"company_name": t, "analyst_count": 7})
    monkeypatch.setattr(l4_sentiment, "dated_titles", lambda feed, t: ["2026-12-24 B"] if feed == "yahoo" else None)
    monkeypatch.setattr(l4_sentiment, "company_news", lambda t: [("2026-12-24", "A", "")])
    q, a, b = tmp_path / "q.jsonl", tmp_path / "a.jsonl", tmp_path / "o.json"
    assert again.main(["write", str(q), "HII", "GD"]) == 0
    first = json.loads(q.read_text().splitlines()[0])
    assert (first["ticker"], first["analysts"], first["alpaca"], first["yahoo"], first["seeking_alpha"]) == ("HII", 7, 1, 1, None) and "2026-12-24 A" in first["question"] and "2026-12-24 B" in first["question"]

    class Client:
        def __enter__(self):
            return types.SimpleNamespace(post=lambda url, **k: 1 / 0 if "(GD)" in k["json"]["messages"][0]["content"] else _client([]).post(url, **k))

        def __exit__(self, *a):
            return False
    monkeypatch.setattr(httpx, "Client", Client)
    monkeypatch.setattr("dotenv.dotenv_values", lambda p: {"XAI_API_KEY": "k"})
    assert again.main(["ask", str(q), str(a), "--times", "2"]) == 0
    rows = [json.loads(x) for x in a.read_text().splitlines()]
    assert [(r["ticker"], r["n"], r["score"]) for r in rows] == [("HII", 0, 0.4), ("HII", 1, 0.4), ("GD", 0, None), ("GD", 1, None)] and "ZeroDivisionError" in rows[2]["error"]
    kept = {}
    monkeypatch.setattr(archive, "write", lambda path, result, why: kept.update(result, why=why))
    assert again.main(["read", str(b), str(a)]) == 0
    assert kept["table"]["a"]["failed"] == 2 and kept["why"] == again.WHY
    with pytest.raises(SystemExit):
        again.main(["what", "x"])


def test_the_gates_own_questions_are_read_back(monkeypatch, tmp_path):
    _fill([_row(1), _row(0)])
    path = tmp_path / "apex/data"
    path.mkdir(parents=True)
    src, out = db.get_db(), sqlite3.connect(path / "apex.db")
    src.backup(out)
    out.close()
    src.close()
    monkeypatch.setattr(again.Path, "home", lambda: tmp_path)
    assert again.main(["stored", str(tmp_path / "q.jsonl"), "--since", "2026-12-28"]) == 0
    got = [json.loads(x) for x in (tmp_path / "q.jsonl").read_text().splitlines()]
    assert [(r["ticker"], r["day"], r["question"], r["model"]) for r in got] == [("N1", "2026-12-30", "Q1", "grok-4.3"), ("N0", "2026-12-30", "Q0", "grok-4.3")]


def test_the_question_without_its_figures_is_the_one_the_gate_asks_when_yahoo_refuses():
    from backend.gate import l4_sentiment as l4
    news = {"alpaca": ["2026-12-24 A"], "yahoo": [], "seeking_alpha": None}
    signals = {"company_name": "Nvidia", "analyst_mean": 1.8, "analyst_label": "Buy", "analyst_count": 40, "short_pct_float": 0.16, "short_ratio": 1.5}
    whole, bare = l4.build_question("NVDA", signals, news), l4.build_question("NVDA", {"company_name": "Nvidia"}, news)
    assert again.without_figures(whole) == bare != whole
    gap = "ANALYST SIGNALS:\ngone\n\nSHORT INTEREST:\ngone\n\n"
    told = again.without_figures(whole, "gone")
    assert gap + "NEWS OF THE COMPANY" in told and told.replace(gap, "") == bare


def test_the_gaps_are_made_of_each_names_first_whole_question():
    q = "Today is D.\nN.\n\nANALYST SIGNALS:\na\n\nSHORT INTEREST:\ns\n\nNEWS OF THE COMPANY x"
    row = {"day": "2026-12-28", "score": 0.5, "conviction": "high", "analysts": 9, "question": q}
    g = again.gaps([{**row, "id": 1, "ticker": "B", "analysts": 0}, {**row, "id": 2, "ticker": "B"}, {**row, "id": 3, "ticker": "A"}, {**row, "id": 4, "ticker": "B", "score": 0.9},
                    {**row, "id": 5, "ticker": "C", "question": q.replace("SHORT INTEREST", "")}])
    assert [(r["ticker"], r["score"]) for r in g["stored"]] == [("B", 0.5), ("A", 0.5)] and [r["question"] for r in g["full"]] == [q, q]
    assert g["silent"][0]["question"] == "Today is D.\nN.\n\nNEWS OF THE COMPANY x" and "did not answer" in g["named"][0]["question"]


def test_gaps_writes_its_four_files(monkeypatch, tmp_path):
    row = {"id": 1, "ticker": "A", "day": "2026-12-28", "score": 0.5, "conviction": "high", "analysts": 9, "question": "D\n\nSHORT INTEREST:\ns\n\nNEWS OF THE COMPANY x"}
    monkeypatch.setattr(again, "stored", lambda db, since: [row, {**row, "id": 2, "ticker": "B", "day": "2026-12-29"}])
    assert again.main(["gaps", str(tmp_path / "w"), "--day", "2026-12-28"]) == 0
    assert {p.stem: len(p.read_text().splitlines()) for p in (tmp_path / "w").iterdir()} == {"stored": 1, "full": 1, "silent": 1, "named": 1}
