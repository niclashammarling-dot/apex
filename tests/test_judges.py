"""The outside judges are asked before the open whether they answer (2026-12-27, vault Sunday 12-27 order, Inkommet 14). Founding case:
on 2026-12-26 the account Claude is asked through was emptied, and L6 REVIEW fails closed."""
from datetime import datetime
from zoneinfo import ZoneInfo

import anthropic
import httpx
import pytest

import backend.alerts as alerts
import backend.db as db
import backend.judges as judges
import backend.scheduler as sched
from backend.gate import l4_sentiment as l4
from backend.gate import l6_review

NY = ZoneInfo("America/New_York")
START, BEFORE_OPEN = datetime(2026, 12, 28, 8, 21, tzinfo=NY), datetime(2026, 12, 28, 9, 20, tzinfo=NY)


@pytest.fixture
def asked(monkeypatch):
    """The two judges with planned answers, a clock that stamps by the time given, and the mails sent."""
    plan, said, mails = {"judge_claude": ["ok"], "judge_grok": ["ok"]}, [], []

    def judge(job):
        def answer():
            said.append(job)
            return plan[job].pop(0) if len(plan[job]) > 1 else plan[job][0]
        return answer
    monkeypatch.setattr(judges, "JUDGES", {j: (n, lock, judge(j)) for j, (n, lock, _) in judges.JUDGES.items()})
    monkeypatch.setattr(judges.time, "sleep", lambda s: said.append(s))
    monkeypatch.setattr(alerts, "_dispatch", lambda title, body: mails.append((title, body)) or True)
    conn = db.get_db()
    conn.execute("DELETE FROM job_runs WHERE job LIKE 'judge_%'")
    conn.execute("DELETE FROM alert_latches WHERE key LIKE 'judge_%'")
    conn.commit()
    conn.close()

    def run(now, **answers):
        plan.update({k: list(v) for k, v in answers.items()})
        said.clear(), mails.clear()
        out = judges.ask_judges(now)
        c = db.get_db()                      # the stamp is written by the real clock; it is set to the one of the case
        c.execute("UPDATE job_runs SET finished_at = ? WHERE job LIKE 'judge_%'", (now.isoformat(),))
        c.commit()
        c.close()
        return out, list(said), list(mails)
    return run


def test_an_empty_account_is_mailed_before_the_open_once_and_told_when_it_is_filled(asked):
    out, said, mails = asked(START, judge_claude=["credit_exhausted"])
    assert out == {"judge_claude": "credit_exhausted", "judge_grok": "ok"} and said == ["judge_claude", "judge_grok"]
    assert [t for t, _ in mails] == ["[APEX] CRITICAL — Claude does not answer: credit_exhausted"]
    assert "no money left" in mails[0][1] and "L6 REVIEW refuses every purchase that reaches it, in both books" in mails[0][1]
    assert {r["job"]: r["outcome"] for r in db.get_job_runs() if r["job"].startswith("judge_")} == out
    out, said, mails = asked(BEFORE_OPEN, judge_claude=["credit_exhausted"])
    assert out == {"judge_claude": "credit_exhausted"} and mails == [], "the one that said ok is not asked again, and a cause is mailed once"
    out, _, mails = asked(BEFORE_OPEN, judge_claude=["ok"])
    assert out == {"judge_claude": "ok"} and [t for t, _ in mails] == ["[APEX] Claude answers again"]
    assert asked(BEFORE_OPEN) == ({}, [], []), "both have said ok today"


def test_two_that_answer_send_nothing_and_are_asked_anew_the_next_day(asked):
    assert asked(START)[2] == []
    assert asked(START.replace(day=29))[1] == ["judge_claude", "judge_grok"]


def test_a_broken_connection_is_asked_again_before_it_is_told(asked):
    out, said, mails = asked(START, judge_grok=["connection", "http_503", "ok"])
    assert out["judge_grok"] == "ok" and mails == [] and said.count("judge_grok") == 3 and said.count(judges.WAIT_S) == 2
    out, said, mails = asked(START.replace(day=29), judge_grok=["connection"])
    assert said.count("judge_grok") == judges.TRIES and [t for t, _ in mails] == ["[APEX] CRITICAL — Grok does not answer: connection"]
    out, said, _ = asked(START.replace(day=30), judge_claude=["auth"])
    assert said.count("judge_claude") == 1, "a refused key is refused the next second too"


def test_claude_is_asked_as_its_lock_asks_and_says_why_not(monkeypatch):
    sent = []

    class Client:
        def __init__(self, answer):
            self.messages, self.answer = self, answer

        def with_options(self, **kw):
            sent.append(kw)
            return self

        def create(self, **kw):
            sent.append(kw)
            if self.answer:
                raise self.answer
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    low = anthropic.BadRequestError("Your credit balance is too low to access the Anthropic API.", response=httpx.Response(400, request=req), body=None)
    refused = anthropic.AuthenticationError("invalid x-api-key", response=httpx.Response(401, request=req), body=None)
    monkeypatch.setattr(l6_review, "ANTHROPIC_API_KEY", "k")
    for answer, says in ((None, "ok"), (low, "credit_exhausted"), (refused, "auth"), (anthropic.APIConnectionError(request=req), "connection")):
        monkeypatch.setattr(l6_review, "_get_anthropic", lambda answer=answer: Client(answer))
        assert judges.ask_claude() == says
    assert sent[0]["timeout"] == 20 and sent[1]["model"] == l6_review._SONNET_MODEL and sent[1]["max_tokens"] == 1
    monkeypatch.setattr(l6_review, "ANTHROPIC_API_KEY", "")
    assert judges.ask_claude() == "no_api_key"


@pytest.mark.parametrize("status, text, says", [
    (200, "{}", "ok"), (401, "", "auth"), (403, "Your team has no credits left", "credit_exhausted"), (403, "", "auth"),
    (429, "monthly spending limit reached", "credit_exhausted"), (429, "slow down", "rate_limit"), (503, "", "http_503")])
def test_groks_refusals_have_names(monkeypatch, status, text, says):
    sent = []
    monkeypatch.setattr(l4, "XAI_API_KEY", "k")
    monkeypatch.setattr(judges.httpx, "post", lambda url, **kw: sent.append((url, kw["json"])) or httpx.Response(status, text=text))
    assert judges.ask_grok() == says
    assert sent[0][0] == l4.GROK_URL and sent[0][1]["model"] == l4.GROK_MODEL


def test_grok_without_a_key_or_a_line(monkeypatch):
    monkeypatch.setattr(l4, "XAI_API_KEY", "")
    assert judges.ask_grok() == "no_api_key"

    def broken(url, **kw):
        raise httpx.ConnectError("no route")
    monkeypatch.setattr(l4, "XAI_API_KEY", "k")
    monkeypatch.setattr(judges.httpx, "post", broken)
    assert judges.ask_grok() == "connection"


def test_they_are_asked_at_the_start_of_a_session_and_on_no_other_day(monkeypatch):
    asked = []
    monkeypatch.setattr(judges, "ask_judges", lambda: asked.append(1))

    class At(datetime):
        hour_ = 8

        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 28, cls.hour_, 21, tzinfo=tz)
    monkeypatch.setattr(sched, "datetime", At)
    monkeypatch.setattr(sched, "is_session_today", lambda what: False)
    sched._check_missed_judges()
    monkeypatch.setattr(sched, "is_session_today", lambda what: True)
    At.hour_ = 16
    sched._check_missed_judges()
    assert asked == [], "a holiday, and a start after the close"
    At.hour_ = 8
    sched._check_missed_judges()
    assert asked == [1]
    assert sched.STARTUP_CATCHUPS.index("_check_missed_judges") == 1 and sched.CATCHUP_FOR["ask_judges"] == "_check_missed_judges"
