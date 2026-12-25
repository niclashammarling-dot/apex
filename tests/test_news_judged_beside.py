"""What is written about a name, judged piece by piece beside the sentiment lock (backend/gate/news_judged.py; Niclas 2026-12-25)."""
import hashlib
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

import backend.db as db
from backend.data import fetcher_alpaca_news as fan
from backend.gate import l4_sentiment as l4
from backend.gate import news_judged as nj

BESIDE = nj.ask_beside                                                       # the real one: conftest puts it out of every test's way
NEWS = [("2026-12-24", "Nike cuts jobs", "1,400 go."), ("2026-12-20", "Nike opens a lab", "")]
TITLES = {"yahoo": ["2026-12-24 Nike Cuts Jobs!", "2026-12-23 Ten shares to watch"], "seeking_alpha": None}


class _Reply:
    def __init__(self, body, code=200):
        self.body, self.status_code = body, code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("no", request=None, response=None)

    def json(self):
        return self.body


def _grok(said, usage=None):
    return _Reply({"model": "grok-4.3", "choices": [{"message": {"content": said if isinstance(said, str) else json.dumps(said)}}], "usage": usage or {"prompt_tokens": 9, "completion_tokens": 3}})


@pytest.fixture(autouse=True)
def empty():
    conn = db.get_db()
    conn.execute("DELETE FROM news_answers")
    conn.commit()
    conn.close()


def test_the_words_have_a_name_of_their_own():
    """If this falls the question was reworded: give news_judged.FORM the day it ships and write the new digest here."""
    text = nj.build_question("NKE", "Nike", nj.pieces(NEWS, TITLES)).split("\n", 1)[1]
    assert (nj.FORM, hashlib.sha256(text.encode()).hexdigest()[:12]) == ("news 2026-12-28", "1bc069eca124")


def test_the_pieces_stand_once_newest_first_with_their_source():
    rows = nj.pieces(NEWS, TITLES)
    assert [(r["source"], r["title"]) for r in rows] == [("alpaca", "Nike cuts jobs"), ("yahoo", "Ten shares to watch"), ("alpaca", "Nike opens a lab")]
    many = nj.pieces([("2026-12-01", f"own {k}", "") for k in range(15)], {"yahoo": [f"2026-12-24 feed {k}" for k in range(40)]})
    assert nj.pieces(None, {"yahoo": None}) == [] and len(many) == nj.MOST and sum(r["source"] == "alpaca" for r in many) == 15 and many[0]["title"] == "feed 0"
    q = nj.build_question("NKE", "Nike", rows)
    assert "1. 2026-12-24 [Alpaca] Nike cuts jobs - 1,400 go.\n2. 2026-12-23 [Yahoo Finance] Ten shares to watch\n" in q and "analyst" not in q.lower()


def test_the_direction_is_counted_from_what_is_about_the_company_and_new():
    rows = nj.pieces(NEWS, TITLES)
    items = nj.judged(rows, {"pieces": {"1": {"about": True, "way": -2, "again": False}, "2": {"about": False, "way": 2, "again": False}, "3": {"about": True, "way": 1, "again": False}}})
    assert nj.weighed(items) == {"about": 2, "score": -0.25, "bad": 1}
    odd = nj.judged(rows, {"pieces": {"1": {"about": True, "way": 9}, "2": "good", "3": {"about": True, "way": 2, "again": True}}})
    assert [i["way"] for i in odd] == [None, None, 2] and nj.weighed(odd) == {"about": 0, "score": None, "bad": 0} and nj.weighed(nj.judged(rows, {})) == {"about": 0, "score": None, "bad": 0}


def test_a_question_is_asked_once_and_kept_whatever_comes_back(monkeypatch):
    sent = []
    said = {"pieces": {str(n): {"about": True, "way": 1, "again": False} for n in (1, 2, 3)}, "sentence": "Jobs go."}
    monkeypatch.setattr(httpx, "post", lambda url, **k: sent.append(k["json"]["messages"][0]["content"]) or _grok(said))
    nj.ask("NKE", "Nike", NEWS, TITLES)
    monkeypatch.setattr(httpx, "post", lambda url, **k: sent.append("x") or _Reply({}, 500))
    nj.ask("DUK", "Duke Energy", NEWS, TITLES)
    nj.ask("O", "Realty Income", None, {"yahoo": [], "seeking_alpha": None})                                     # nothing is written: nobody is asked
    a, b, c = db.get_news_answers()
    assert len(sent) == 2 and sent[0] == a["question"] and (a["score"], a["about"], a["bad"], a["sentence"], a["model"], a["tokens_in"]) == (0.5, 3, 0, "Jobs go.", "grok-4.3", 9)
    assert (a["alpaca"], a["yahoo"], a["seeking_alpha"]) == (2, 2, None) and len(json.loads(a["items"])) == 3
    assert b["question"] and b["items"] is None and b["score"] is None and c["question"] is None and c["alpaca"] is None and c["yahoo"] == 0
    monkeypatch.setattr(db, "insert_news_answer", lambda row: 1 / 0)
    assert nj.ask("O", "Realty Income", [], {})["ticker"] == "O"                                               # a row that cannot be written stops nothing


def test_the_lock_starts_it_and_does_not_wait(monkeypatch):
    import threading
    hold, asked = threading.Event(), []
    monkeypatch.setattr(nj, "ask_beside", BESIDE)
    monkeypatch.setattr(l4, "fetch_market_signals", lambda t: {"company_name": "Nike, Inc."})
    monkeypatch.setattr(l4, "dated_titles", lambda feed, t: ["2026-12-24 A"] if feed == "yahoo" else None)
    monkeypatch.setattr(l4, "company_news", lambda t: NEWS)
    monkeypatch.setattr(l4, "_call_grok", lambda t, q: {"score": 0.5, "conviction": "high"})
    monkeypatch.setattr(nj, "ask", lambda *a: hold.wait(5) and asked.append(a))
    l4._cache.clear()
    assert l4.evaluate("NKE", 0.1).passed and asked == []
    assert l4.evaluate("NKE", 0.1).passed                                                                 # from the cache: nothing new is asked
    running = [t for t in threading.enumerate() if t.name == "news-judged-NKE"]
    assert len(running) == 1 and running[0].daemon
    hold.set()
    running[0].join(5)
    assert asked == [("NKE", "Nike, Inc.", NEWS, {"alpaca": ["2026-12-24 Nike cuts jobs", "2026-12-20 Nike opens a lab"], "yahoo": ["2026-12-24 A"], "seeking_alpha": None})]
    l4._cache.clear()


def test_the_broker_accounts_news_are_read_by_new_yorks_day(monkeypatch):
    sent = {}
    monkeypatch.setattr(httpx, "get", lambda url, **k: sent.update(k["params"]) or _Reply({"news": [{"created_at": "2026-12-24T02:30:00Z", "headline": "Berkshire  buys", "summary": None}]}))
    assert fan.company_news("BRK-B", datetime(2026, 12, 25, tzinfo=UTC)) == [("2026-12-23", "Berkshire buys", "")] and (sent["symbols"], sent["start"]) == ("BRK.B", "2026-12-11T00:00:00Z")
    monkeypatch.setattr(httpx, "get", lambda url, **k: _Reply({}, 401))
    assert fan.company_news("NKE") is None


def _row(k=0, **o):
    return {"at": (datetime.now(UTC) - timedelta(hours=20 - k)).isoformat(), "ticker": f"N{k}", "form": nj.FORM, "question": "q", "alpaca": 3, "yahoo": 9, "seeking_alpha": 1,
            "items": json.dumps([{"way": 1, "about": True, "again": False, "title": "t", "day": "2026-12-28", "source": "alpaca"}]), "about": 1, "score": 0.5, "bad": 0, "sentence": "s", **o}


def test_the_page_gets_the_counts_and_every_pieces_verdict():
    from backend.routers.signals_router import get_sentiment_answers
    for r in (_row(0), _row(1, score=-0.6, bad=1), _row(2, items=None, about=None, score=None, bad=None), _row(3, question=None, items=None, about=None, score=None, alpaca=None)):
        db.insert_news_answer(r)
    b = get_sentiment_answers()["beside"]
    assert (b["questions"], b["good"], b["bad"], b["clearly_bad"], b["no_answer"], b["without_a_piece"], b["pieces"]) == (4, 1, 1, 1, 1, 1, 2)
    assert b["given"]["Alpaca"] == 3 and b["latest"][0]["ticker"] == "N3" and b["latest"][-1]["items"][0]["title"] == "t"


def test_a_series_that_is_not_collected_is_told():
    assert nj.beside_faults(10, []) == ["0 of the lock's 10 questions in seven days have the news judged beside them: the series the read in March needs is not collected"]
    well = [_row(k) for k in range(8)]
    assert nj.beside_faults(10, well) == []
    assert nj.beside_faults(10, [_row(k, alpaca=None, items=None) for k in range(8)]) == ["Alpaca gave nothing to 8 of 8 questions judged piece by piece", "8 of 8 questions judged piece by piece got no answer that could be read"]
