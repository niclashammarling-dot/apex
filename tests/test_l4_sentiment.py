"""L4 SENTIMENT: Grok's answer against the book's own limit, and what counts as no answer (2026-12-25, its first tests).

The limit is an argument with no default since that day (M12); demo's constant 0.1 stood in for it before. An answer without its score or
its conviction is no answer: until then it read as a score of 0.0 and a low conviction, Grok's verdict on a name it had said nothing of."""
import hashlib
import json

import httpx
import pytest

import backend.db as db

from backend.gate import l4_sentiment as l4

SIGNALS = {"company_name": "Nvidia", "analyst_mean": 1.8, "analyst_label": "buy", "analyst_count": 40, "price_target_mean": 220.0,
           "current_price": 200.0, "upside_pct": 10.0, "short_pct_float": 0.16, "short_ratio": 1.5,
           "recent_analyst_actions": [{"date": "2026-12-22", "firm": "F", "from": None, "to": "Buy", "target": 230.0}]}


@pytest.fixture
def grok(monkeypatch):
    """What each call to Grok answers, in order; the last one again when they are out."""
    asked, answers, slept = [], [], []

    def post(url, headers, json, timeout):
        asked.append(json["messages"][0]["content"])
        a = answers[min(len(asked), len(answers)) - 1]
        if isinstance(a, Exception):
            raise a
        return httpx.Response(a if isinstance(a, int) else 200, request=httpx.Request("POST", url), text=json_text(a))

    def json_text(a):
        return json.dumps({"choices": [{"message": {"content": a if isinstance(a, str) else json.dumps(a)}}]})

    monkeypatch.setattr(l4, "XAI_API_KEY", "k")
    monkeypatch.setattr(l4.httpx, "post", post)
    monkeypatch.setattr(l4.time, "sleep", slept.append)
    monkeypatch.setattr(l4, "fetch_market_signals", lambda t: SIGNALS)
    monkeypatch.setattr(l4, "dated_titles", lambda feed, t: {"yahoo": ["2026-12-24 B", "2026-12-23 C"], "seeking_alpha": None}[feed])
    monkeypatch.setattr(l4, "company_news", lambda t: [("2026-12-24", "A", "what A says")])
    monkeypatch.setattr(l4, "_cache", {})
    monkeypatch.setattr(l4, "_cb_failures", 0)
    monkeypatch.setattr(l4, "_cb_open_until", 0.0)
    return type("Grok", (), {"asked": asked, "answers": answers, "slept": slept})


@pytest.mark.parametrize("score, conviction, limit, reason", [
    (0.25, "high", 0.1, "pass"), (0.25, "high", 0.3, "score 0.25 <= 0.3"), (0.3, "medium", 0.3, "score 0.30 <= 0.3"), (0.9, "low", 0.1, "conviction too low")])
def test_the_books_own_limit_judges_the_answer(grok, score, conviction, limit, reason):
    grok.answers.append({"sentiment": "positive", "score": score, "conviction": conviction, "key_themes": ["x"], "summary": "s"})
    r = l4.evaluate("NVDA", limit)
    assert (r.passed, r.reason, r.lock_id) == (reason == "pass", reason, 4)
    assert (r.data["score"], r.data["conviction"], r.data["summary"], r.data.get("unavailable")) == (score, conviction, "s", None)
    if r.passed:
        assert r.score == pytest.approx((score + 1) / 2)


def test_one_answer_serves_both_books_each_with_its_own_limit(grok):
    grok.answers.append({"score": 0.2, "conviction": "high"})
    assert l4.evaluate("NVDA", 0.1).passed and not l4.evaluate("NVDA", 0.3).passed
    assert len(grok.asked) == 1
    l4._cache["NVDA"]["expires_at"] = 0
    assert l4.evaluate("NVDA", 0.1).passed and len(grok.asked) == 2                              # an hour later it is asked again


@pytest.mark.parametrize("answer", [{"conviction": "high"}, {"score": None, "conviction": "high"}, {"score": 0.8}, "no json", ["score"], 500, httpx.ConnectError("down"),
                                    {"score": 85, "conviction": "high"}, {"score": float("nan"), "conviction": "high"},
                                    {"score": 0.8, "conviction": None}, {"score": 0.8, "conviction": ""}, {"score": 0.8, "conviction": "very low"}],
                         ids=["no score", "null score", "no conviction", "no json", "a list", "http 500", "no connection", "a score of 85", "no number",
                              "certainty null", "certainty empty", "a certainty of its own"])
def test_an_answer_without_its_score_is_no_answer(grok, answer):
    grok.answers.append(answer)
    r = l4.evaluate("NVDA", 0.1)
    assert not r.passed and r.data["unavailable"] is True and r.data["score"] is None and "failing closed" in r.reason
    assert len(grok.asked) == l4.MAX_ATTEMPTS and grok.slept == l4.RETRY_WAITS and l4._cache == {}


def test_a_low_certainty_stops_however_it_is_written(grok):
    """The lock stops at the word "low"; "Low" went by it, and by every count of the word."""
    grok.answers.append({"score": 0.9, "conviction": " Low"})
    r = l4.evaluate("NVDA", 0.1)
    assert not r.passed and (r.reason, r.data["conviction"]) == ("conviction too low", "low") and len(grok.asked) == 1


def test_a_sentence_that_comes_as_a_list_is_written_out(grok):
    """SQLite takes no list: one such answer ended the cycle at the row's insert, and every cycle after it that hour (2026-12-27)."""
    grok.answers.append({"score": 0.8, "conviction": "high", "sentiment": {"tone": "good"}, "summary": ["first", "second"]})
    r = l4.evaluate("NVDA", 0.1)
    assert r.passed and r.data["summary"] == '["first", "second"]' and r.data["sentiment"] == '{"tone": "good"}'


def test_an_answer_another_thread_has_taken_away_is_no_error(monkeypatch):
    """Up to ten names are judged at once, and each sweeps the same shelf."""
    class Shelf(dict):
        def items(self):
            got = list(super().items())
            self.clear()                                    # the other thread, between this one's look and its hand
            return got
    monkeypatch.setattr(l4, "_cache", Shelf(A={"expires_at": 0}, B={"expires_at": 0}))
    l4._cache_cleanup()
    assert l4._cache == {}


def test_a_good_answer_after_a_bad_one_is_taken(grok):
    grok.answers += [{"conviction": "high"}, {"score": "0.4", "conviction": "medium"}]
    r = l4.evaluate("NVDA", 0.3)
    assert r.passed and r.data["score"] == 0.4 and len(grok.asked) == 2 and l4._cb_failures == 0


def test_three_failures_open_the_breaker_and_nobody_is_asked(grok):
    grok.answers.append(500)
    for t in ("A", "B", "C"):
        l4.evaluate(t, 0.1)
    n = len(grok.asked)
    assert n == 3 * l4.MAX_ATTEMPTS and l4.evaluate("D", 0.1).data["unavailable"] and len(grok.asked) == n


def test_without_a_key_nobody_is_asked(grok, monkeypatch):
    monkeypatch.setattr(l4, "XAI_API_KEY", "")
    assert l4.evaluate("NVDA", 0.1).data["unavailable"] and grok.asked == []


def test_the_question_holds_what_was_fetched_and_says_what_was_not(grok):
    full, bare = l4.build_question("NVDA", SIGNALS, {"alpaca": ["2026-12-24 A"], "yahoo": ["2026-12-24 B", "2026-12-23 C"], "seeking_alpha": []}), l4.build_question("NVDA", {}, {})
    for part in ("Nvidia (NVDA)", "Consensus: 1.8 (buy; 1 is strong buy, 5 is sell) from 40", "+10.0% implied", "2026-12-22 F: ? → Buy @ $230", "16.0% of float short (high)",
                 "1.5 days to cover", "RECENT NEWS WHERE IT IS NAMED (Yahoo Finance), last 14 days:\n2026-12-24 B\n2026-12-23 C\n", "(Seeking Alpha), last 14 days:\nnothing written\n"):
        assert part in full, part
    assert "ANALYST SIGNALS" not in bare and "SHORT INTEREST" not in bare and bare.count("not available, the source did not answer") == 3


def test_another_models_answer_is_mailed_once_and_the_gate_goes_on(monkeypatch, grok):
    """xAI has served the name grok-3 with grok-4.3 since 2026-05-15 and said so in the reply alone; it was read on 2026-12-25."""
    from backend import alerts
    sent = []
    monkeypatch.setattr(alerts, "_dispatch", lambda title, body: sent.append((title, body)) or True)
    signed = {"model": l4.GROK_SERVED}

    def post(url, headers, json, timeout):
        return httpx.Response(200, request=httpx.Request("POST", url), json={**signed, "choices": [{"message": {"content": '{"score": 0.5, "conviction": "high"}'}}]})
    monkeypatch.setattr(l4.httpx, "post", post)

    def ask():
        l4._cache.clear()
        return l4.evaluate("NVDA", 0.1).passed
    assert ask() and not sent
    signed["model"] = "grok-9"
    assert ask() and ask() and len(sent) == 1 and "grok-9" in sent[0][0] and l4.GROK_SERVED in sent[0][1]
    signed.clear()                                                                             # an unsigned reply says nothing of a change
    assert ask() and len(sent) == 1
    signed["model"] = "grok-10"
    monkeypatch.setattr(alerts, "_dispatch", lambda *a: 1 / 0)
    assert ask()                                                                               # a mail that fails stops no answer


def test_the_question_asks_for_nothing_the_call_cannot_give(grok):
    """R243 a: until 2026-12-25 it asked for a search of X and the web, and the call has never turned one on."""
    from zoneinfo import ZoneInfo
    grok.answers.append({"score": 0.5, "conviction": "high"})
    l4.evaluate("NVDA", 0.1)
    p = grok.asked[0]
    assert p.startswith(f"Today is {l4.datetime.now(ZoneInfo('America/New_York')).date().isoformat()}.\nSentiment evaluation for Nvidia (NVDA).")
    assert "Twitter" not in p and "search" not in p.lower() and "social" not in p.lower()


def test_new_words_take_a_new_name():
    """Answers to two wordings are not one sample. If this falls, the question was reworded: give l4_sentiment.FORM the day it ships and write the
    new digest here, and say in the vault what the change is (the read of 2027-03-29 rests on one form)."""
    import re
    q = re.sub(r"^Today is \S+", "Today is DAY", l4.build_question("NVDA", SIGNALS, {"alpaca": ["N"], "yahoo": ["T"], "seeking_alpha": None}))
    assert (l4.FORM, hashlib.sha256(q.encode()).hexdigest()[:12]) == ("2026-12-28", "c9a118f2fa38")


def test_every_question_is_kept_with_its_answer_and_so_is_one_without(grok, monkeypatch):
    conn = db.get_db()
    conn.execute("DELETE FROM sentiment_answers")
    conn.commit()
    conn.close()
    grok.answers += [{"score": 0.4, "conviction": "medium", "sentiment": "positive", "summary": "s", "key_themes": ["x"]}, 500]
    l4.evaluate("NVDA", 0.1)
    l4.evaluate("NVDA", 0.3)                                                                    # the hour's answer again: no new question
    l4.evaluate("GD", 0.1)
    a, b = db.get_sentiment_answers()
    assert (a["ticker"], a["form"], a["score"], a["conviction"], a["key_themes"], a["analysts"], a["short_interest"], a["alpaca"], a["yahoo"], a["seeking_alpha"]) == \
        ("NVDA", l4.FORM, 0.4, "medium", '["x"]', 40, 0.16, 1, 2, None)
    assert "NEWS OF THE COMPANY (Alpaca), last 14 days:\n2026-12-24 A\n" in a["question"] and "what A says" not in a["question"]
    assert a["question"] == grok.asked[0] and a["seconds"] is not None
    assert (b["ticker"], b["score"], b["question"][:9]) == ("GD", None, "Today is ")
    monkeypatch.setattr(db, "insert_sentiment_answer", lambda row: 1 / 0)
    l4._cache.clear()
    grok.answers[:] = [{"score": 0.4, "conviction": "medium"}]
    assert l4.evaluate("NVDA", 0.1).passed                                                      # a row that cannot be written stops no trade
