"""Whether the two outside judges answer at all, asked before the exchange opens (vault Sunday 2026-12-27 order, Inkommet 14).

L4 SENTIMENT asks Grok and L6 REVIEW asks Claude about every purchase, and both fail closed: a judge that cannot answer is a no. On
2026-12-26 a test emptied the account Claude is asked through. Every purchase in both books would have been refused from the next session
on, and the first to say so was CHECK 81, the evening after.

So each is asked one short question with the key, the address and the model its lock uses: when the server starts (about 08:20 ET on a
session) and once more at 09:20 ET if it has not said ok that day. A no is a CRITICAL mail that names the cause and what it stops, once a
day and judge; a judge that answers again before the open is told too. The outcome stands in job_runs (`judge_claude`, `judge_grok`),
which the market-window panel shows and CHECK 86 reads.
"""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from loguru import logger

NY = ZoneInfo("America/New_York")
TRIES, WAIT_S = 3, 10
PASSING = ("connection", "rate_limit", "http_5")      # may be over in seconds, so asked again before it is told


def ask_claude() -> str:
    """"ok", or the cause L6 REVIEW would fail closed with."""
    from backend.gate import l6_review
    if not l6_review.ANTHROPIC_API_KEY:
        return "no_api_key"
    try:
        client = l6_review._get_anthropic().with_options(timeout=20, max_retries=0)      # its own default waits ten minutes
        client.messages.create(model=l6_review._SONNET_MODEL, max_tokens=1, messages=[{"role": "user", "content": "Say yes."}])
    except Exception as e:
        return l6_review._classify_api_error(e)
    return "ok"


def ask_grok() -> str:
    """"ok", or why L4 SENTIMENT would get no answer. The question has the shape the lock's own has."""
    from backend.gate import l4_sentiment as l4
    if not l4.XAI_API_KEY:
        return "no_api_key"
    try:
        r = httpx.post(l4.GROK_URL, headers={"Authorization": f"Bearer {l4.XAI_API_KEY}", "Content-Type": "application/json"}, timeout=20,
                       json={"model": l4.GROK_MODEL, "messages": [{"role": "user", "content": 'Answer with the JSON object {"ok": true}.'}],
                             "response_format": {"type": "json_object"}, "temperature": 0.1})
    except httpx.RequestError:
        return "connection"
    if r.is_success:
        return "ok"
    if r.status_code == 402 or "credit" in r.text.lower() or "spending limit" in r.text.lower():
        return "credit_exhausted"
    return {401: "auth", 403: "auth", 429: "rate_limit"}.get(r.status_code, f"http_{r.status_code}")


JUDGES = {"judge_claude": ("Claude", "L6 REVIEW", ask_claude), "judge_grok": ("Grok", "L4 SENTIMENT", ask_grok)}


def _today(row: dict | None, now: datetime) -> str | None:
    """The outcome the judge gave today (ET), or None when it has not been asked."""
    if not row or not row["finished_at"]:
        return None
    return row["outcome"] if datetime.fromisoformat(row["finished_at"]).astimezone(NY).date() == now.date() else None


def ask_judges(now: datetime | None = None) -> dict[str, str]:
    """Ask each judge that has not said ok today. {job: outcome} for those asked."""
    from backend.alerts import alert_judge_answers_again, alert_judge_silent
    from backend.db import get_job_runs, set_alert_latch, stamp_job_run
    now, out = now or datetime.now(NY), {}
    before = {r["job"]: _today(r, now) for r in get_job_runs() if r["job"] in JUDGES}
    for job, (judge, lock, ask) in JUDGES.items():
        if before.get(job) == "ok":
            continue
        stamp_job_run(job, "start")
        for attempt in range(1, TRIES + 1):
            outcome = ask()
            if not outcome.startswith(PASSING) or attempt == TRIES:
                break
            time.sleep(WAIT_S)
        stamp_job_run(job, "end", outcome)
        out[job] = outcome
        if outcome != "ok":
            logger.error(f"{lock}: {judge} does not answer before the session ({outcome}); every purchase that reaches it is refused")
            if set_alert_latch(f"{job}:{now.date().isoformat()}"):
                alert_judge_silent(judge, lock, outcome)
        else:
            logger.info(f"{lock}: {judge} answers")
            if before.get(job):
                alert_judge_answers_again(judge, lock)
    return out
