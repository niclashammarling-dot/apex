"""What is written about a company, judged piece by piece, beside L4 SENTIMENT and stopping nothing.

Niclas 2026-12-25: "Varje nyhet eller samling nyheter måste bedömas och ge svar som kan användas till kedjans egna sammanfattning om vi ska handla
eller inte. Om yfinance inte ger något är det meningslöst att fråga." The lock's own question (l4_sentiment, R243 a) gives Grok the analysts and
the short interest beside the titles and asks for one score, and that score has been the analysts' mean by another name (−0.7 to −0.8 on
forty names). Here Grok is given only what is written, says of each piece whether it is about the company, which way it points and whether it
is a repetition, and the direction is counted from that by code. A company nothing is written of is not asked about, and has no score.

Every question the lock asks starts one of these, in a thread of its own: the gate waits for nothing and reads nothing here. Kept in
news_answers; read beside the lock's own on 2027-03-29 (vault INDEX "APEX the sentiment lock read again on its own questions").

    ask_beside(ticker, company, alpaca, titles)     what the lock itself has read: Alpaca's pieces with their sentences, and the feeds' titles
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

from backend.data.fetcher_rss import NEWS_DAYS
from backend.gate.types import as_text

FORM = "news 2026-12-28"         # new words take a new name, as the lock's own (tests/test_news_judged_beside.py holds it to them)
SOURCES = {"alpaca": "Alpaca", "yahoo": "Yahoo Finance", "seeking_alpha": "Seeking Alpha"}
MOST = 30                        # pieces in one question: all of Alpaca's, which are about the company, and the newest of the others
PATIENCE = 60                    # seconds; nobody waits for the answer


def pieces(alpaca: list[tuple[str, str, str]] | None, titles: dict[str, list[str] | None]) -> list[dict]:
    """Every source's pieces in one row, the newest first, a title that stands twice taken once. When they are too many the feeds' oldest go and
    never Alpaca's: a name much written about fills the feeds' fifteen titles in two days, half of them about somebody else."""
    rows = [{"source": "alpaca", "day": d, "title": t, "said": s} for d, t, s in alpaca or []]
    rows += [{"source": k, "day": x[:10], "title": x[11:], "said": ""} for k in ("yahoo", "seeking_alpha") for x in titles.get(k) or []]
    rows.sort(key=lambda r: r["day"], reverse=True)
    seen, out = set(), []
    for r in rows:
        key = re.sub(r"[^a-z0-9]+", " ", r["title"].lower()).strip()
        if key and key not in seen:
            seen.add(key)
            out.append(r)
    others = [r for r in out if r["source"] != "alpaca"][:max(0, MOST - sum(r["source"] == "alpaca" for r in out))]
    return [r for r in out if r["source"] == "alpaca" or any(r is o for o in others)]


def build_question(ticker: str, company: str, rows: list[dict]) -> str:
    listed = "\n".join(f"{n}. {r['day']} [{SOURCES[r['source']]}] {r['title']}" + (f" - {r['said']}" if r["said"] else "") for n, r in enumerate(rows, 1))
    return (f"Today is {datetime.now(ZoneInfo('America/New_York')).date().isoformat()}. Below is what has been written in the last {NEWS_DAYS} days where {company} ({ticker}) is named.\n\n{listed}\n\n"
            "Say of each numbered piece:\n"
            "about: true when it is about this company, false when it is about another, about many, or about the market;\n"
            "way: what it by itself means for the company's share over the coming weeks: 2 clearly good, 1 good, 0 neither, -1 bad, -2 clearly bad;\n"
            "again: true when it tells what a piece with a lower number has told.\n"
            "Judge only what is written here, not what you otherwise know of the company.\n"
            "Then say in one sentence what has happened to the company that somebody about to buy the share should know, or \"nothing\".\n"
            'Return only JSON: {"pieces": {"1": {"about": true, "way": 0, "again": false}}, "sentence": "..."} with every number.')


def judged(rows: list[dict], reply: dict) -> list[dict]:
    """The pieces with their verdicts; one without a verdict that can be read has none and is counted nowhere."""
    out, said = [], reply.get("pieces") or {}
    for n, r in enumerate(rows, 1):
        v = said.get(str(n)) or {}
        way = v.get("way") if isinstance(v, dict) else None
        ok = isinstance(way, (int, float)) and -2 <= way <= 2
        out.append({"source": r["source"], "day": r["day"], "title": r["title"], "about": bool(v["about"]) if ok and "about" in v else None, "way": int(way) if ok else None, "again": bool(v.get("again")) if ok else None})
    return out


def weighed(items: list[dict]) -> dict:
    """{"about": how many pieces are about the company and new, "score": their mean direction between −1 and 1, "bad": how many are clearly bad}.
    No such piece: no score."""
    mine = [i["way"] for i in items if i["about"] and not i["again"]]
    return {"about": len(mine), "score": round(sum(mine) / len(mine) / 2, 3) if mine else None, "bad": sum(w == -2 for w in mine)}


def _answer(question: str) -> tuple[dict, dict]:
    """Grok's reply and what it says of itself. Asked once: an answer that is not there is a row without one, and the lock's circuit breaker
    is not told of it."""
    from backend.config import XAI_API_KEY
    from backend.gate.l4_sentiment import GROK_MODEL, GROK_URL
    began = time.monotonic()
    r = httpx.post(GROK_URL, headers={"Authorization": f"Bearer {XAI_API_KEY}"}, timeout=PATIENCE, json={
        "model": GROK_MODEL, "messages": [{"role": "user", "content": question}], "response_format": {"type": "json_object"}, "temperature": 0.1})
    r.raise_for_status()
    d = r.json()
    u = d.get("usage") or {}
    return json.loads(d["choices"][0]["message"]["content"]), {"model": d.get("model"), "seconds": round(time.monotonic() - began, 1), "tokens_in": u.get("prompt_tokens"), "tokens_out": u.get("completion_tokens")}


def ask(ticker: str, company: str, alpaca: list[tuple[str, str, str]] | None, titles: dict[str, list[str] | None]) -> dict:
    """Ask, count and keep. Nothing here can stop a trade, so nothing here raises."""
    rows = pieces(alpaca, titles)
    row = {"at": datetime.now(UTC).isoformat(), "ticker": ticker, "form": FORM, "question": None, "alpaca": None if alpaca is None else len(alpaca),
           **{k: None if titles.get(k) is None else len(titles[k]) for k in ("yahoo", "seeking_alpha")}}
    try:
        if rows:
            row["question"] = build_question(ticker, company, rows)
            reply, itself = _answer(row["question"])
            items = judged(rows, reply)
            row |= {**weighed(items), "items": json.dumps(items), "sentence": as_text(reply.get("sentence")), **itself}
    except Exception as e:
        logger.warning(f"NEWS JUDGED [{ticker}]: no answer — {type(e).__name__}: {e}")
    try:
        from backend.db import insert_news_answer
        insert_news_answer(row)
    except Exception as e:
        logger.warning(f"NEWS JUDGED [{ticker}]: the answer was not kept — {type(e).__name__}: {e}")
    return row


def ask_beside(ticker: str, company: str, alpaca: list[tuple[str, str, str]] | None, titles: dict[str, list[str] | None]) -> threading.Thread:
    """`ask` in a thread of its own; the caller goes on at once."""
    t = threading.Thread(target=ask, args=(ticker, company, alpaca, titles), name=f"news-judged-{ticker}", daemon=True)
    t.start()
    return t


def beside_faults(asked: int, rows: list[dict]) -> list[str]:
    """What is wrong with what stands beside `asked` questions of the lock's: too few, a source that does not come, answers that cannot be read.
    For CHECK 17."""
    if len(rows) * 2 < asked:
        return [f"{len(rows)} of the lock's {asked} questions in seven days have the news judged beside them: the series the read in March needs is not collected"]
    out = [f"{SOURCES[k]} gave nothing to {n} of {len(rows)} questions judged piece by piece" for k in ("alpaca", "yahoo") if (n := sum(r[k] is None for r in rows)) * 2 > len(rows)]
    put = [r for r in rows if r["question"]]
    lost = sum(r["items"] is None for r in put)
    return out + ([f"{lost} of {len(put)} questions judged piece by piece got no answer that could be read"] if lost * 2 > len(put) else [])


def overview(days: int = 90, latest: int = 15) -> dict:
    """For the page: how many are kept, what each source gave, and the newest with every piece's verdict."""
    from datetime import timedelta

    from backend import db
    rows = db.get_news_answers((datetime.now(UTC) - timedelta(days=days)).isoformat())
    told = [r for r in rows if r["score"] is not None]
    return {"form": FORM, "questions": len(rows), "names": len({r["ticker"] for r in rows}), "without_a_piece": sum(r["about"] == 0 or not r["question"] for r in rows), "no_answer": sum(bool(r["question"]) and r["items"] is None for r in rows),
            "pieces": sum(r["about"] or 0 for r in rows), "good": sum(r["score"] > 0 for r in told), "bad": sum(r["score"] < 0 for r in told), "clearly_bad": sum(bool(r["bad"]) for r in told),
            "given": {SOURCES[k]: sum(r[k] is not None for r in rows) for k in SOURCES},
            "latest": [{**{k: r[k] for k in ("at", "ticker", "score", "about", "bad", "sentence")}, "items": json.loads(r["items"] or "[]")} for r in reversed(rows[-latest:])]}
