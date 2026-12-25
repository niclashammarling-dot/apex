"""One question to Grok in three forms, on the same names the same hour: as the gate asks it, without the search it cannot make, and with one.

    venv/bin/python -u scripts/grok_forms_2026_12.py OUT.jsonl DIS AXON ... [--times 2]      # asks; each answer is written as it comes
    venv/bin/python scripts/grok_forms_2026_12.py OUT.jsonl --read                           # the table

  today     the prompt of backend/gate/l4_sentiment.py as it stands: it tells Grok to search X and the web, and the call turns no search on
  honest    the same without that sentence, with the day's date
  searched  the honest one with xAI's web_search and x_search on (the Responses API)

Asked 2026-12-25 for the ruling on what the lock is to be (vault raw/notes/2026-12/2026-12-25-apex-the-data-layer-gone-through.md). Writes
nothing but OUT and reads the news text from data/apex.db read-only, whatever its age: the forms are compared with each other, not with the day."""
from __future__ import annotations

import json
import re
import sqlite3
import statistics
import sys
import time
from datetime import date
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
FORMS = ("today", "honest", "searched")
LIMITS = {"live": 0.1, "demo": 0.3}
ASK = re.compile(r"Also search X/Twitter.*?not captured above\.\n\n", re.S)


def honest(prompt: str, day: date) -> str:
    """The prompt without the two places that speak of a live search, and with its date."""
    out, n = ASK.subn("", prompt)
    out, m = re.subn(r"pre-fetched RSS content \(above\), and your live X/Twitter search", "and pre-fetched RSS content (above)", out)
    if (n, m) != (1, 1):
        raise ValueError(f"the prompt is not the one this was written for ({n}, {m})")
    return f"Today is {day.isoformat()}.\n{out}"


def searched(prompt: str) -> str:
    return prompt + "\n\nSearch X and the web for what is said of this ticker in the last days before you answer. Answer with the JSON object alone."


def answer_of(reply: dict) -> dict:
    """{score, conviction, summary, model, sources, usd} of either API's reply."""
    text = reply["choices"][0]["message"]["content"] if "choices" in reply else \
        "".join(c.get("text", "") for o in reply["output"] if o.get("type") == "message" for c in o["content"])
    a = json.loads(text[text.index("{"):text.rindex("}") + 1])
    u = reply.get("usage") or {}
    return {"score": float(a["score"]), "conviction": str(a["conviction"]), "summary": a.get("summary"), "model": reply.get("model"),
            "sources": u.get("num_sources_used"), "tools": u.get("num_server_side_tools_used"), "usd": (u.get("cost_in_usd_ticks") or 0) / 1e10}


def ask(client, key: str, form: str, prompt: str) -> dict:
    head = {"Authorization": f"Bearer {key}"}
    t = time.monotonic()
    if form == "searched":
        r = client.post("https://api.x.ai/v1/responses", headers=head, timeout=180, json={
            "model": "grok-4.3", "input": [{"role": "user", "content": prompt}], "tools": [{"type": "web_search"}, {"type": "x_search"}]})
    else:
        r = client.post("https://api.x.ai/v1/chat/completions", headers=head, timeout=60, json={
            "model": "grok-3", "messages": [{"role": "user", "content": prompt}], "response_format": {"type": "json_object"}, "temperature": 0.1})
    r.raise_for_status()
    return {**answer_of(r.json()), "seconds": round(time.monotonic() - t, 1)}


def read(rows: list[dict]) -> dict:
    """Per form: answers, the middle score, how many pass each book's limit, seconds and dollars; and how often a form turns today's verdict."""
    ok = [r for r in rows if "score" in r]

    def passes(r, limit):
        return r["score"] > limit and r["conviction"] != "low"
    out = {}
    for f in FORMS:
        mine = [r for r in ok if r["form"] == f]
        if not mine:
            continue
        out[f] = {"answers": len(mine), "failed": sum(r["form"] == f for r in rows) - len(mine), "score": round(statistics.median(r["score"] for r in mine), 2),
                  "low": sum(r["conviction"] == "low" for r in mine), "high": sum(r["conviction"] == "high" for r in mine),
                  **{f"pass_{b}": sum(passes(r, m) for r in mine) for b, m in LIMITS.items()},
                  "seconds": statistics.median(r["seconds"] for r in mine), "slowest": max(r["seconds"] for r in mine), "usd": round(statistics.mean(r["usd"] for r in mine), 4)}
        first = {r["ticker"]: r for r in ok if r["form"] == "today" and r["n"] == 0}
        pairs = [(first[r["ticker"]], r) for r in mine if r["ticker"] in first and not (f == "today" and r["n"] == 0)]
        out[f]["against_today"] = {"pairs": len(pairs), "mean_move": round(statistics.mean(abs(a["score"] - b["score"]) for a, b in pairs), 3) if pairs else None,
                                   **{f"turned_{b}": sum(passes(a, m) != passes(c, m) for a, c in pairs) for b, m in LIMITS.items()}}
    return out


def main(argv: list[str]) -> int:
    out = Path(argv[0])
    if "--read" in argv:
        rows = [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]
        print(json.dumps(read(rows), indent=1))
        return 0
    times = int(argv[argv.index("--times") + 1]) if "--times" in argv else 1
    names = [a for a in argv[1:] if a.isupper()]
    import httpx
    from dotenv import dotenv_values
    sys.path.insert(0, str(REPO))
    from backend.data.fetcher_sentiment import fetch_market_signals
    from backend.gate import l4_sentiment as l4
    key = dotenv_values("/home/promenix/apex/.env")["XAI_API_KEY"]
    con = sqlite3.connect("file:/home/promenix/apex/data/apex.db?mode=ro", uri=True)
    with httpx.Client() as client, open(out, "a", encoding="utf-8") as f:
        for t in names:
            row = con.execute("SELECT rss_raw, feed_count, fetched_at FROM sentiment_cache WHERE ticker = ?", (t,)).fetchone()
            text = f"=== RSS Feeds ({row[1]} sources) ===\n{row[0]}" if row and row[0] else ""
            p = l4._build_prompt(t, fetch_market_signals(t), l4._fetch_rss(t), text)
            h = honest(p, date.today())
            for form, prompt, k in (("today", p, times), ("honest", h, times), ("searched", searched(h), 1)):
                for n in range(k):
                    try:
                        got = ask(client, key, form, prompt)
                    except Exception as e:  # noqa: BLE001 — a failed question is a row of its own
                        got = {"error": f"{type(e).__name__}: {str(e)[:160]}"}
                    f.write(json.dumps({"ticker": t, "form": form, "n": n, "text_of": row[2][:10] if text else None, **got}) + "\n")
                    f.flush()
                    print(t, form, n, got.get("score"), got.get("conviction"), got.get("seconds"), got.get("sources"), got.get("tools"), got.get("error", ""), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
