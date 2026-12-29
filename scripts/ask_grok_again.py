"""Ask Grok a question of the gate's again: the same words, other words, or with a search of X, and lay the answers beside each other.

    venv/bin/python scripts/ask_grok_again.py write Q.jsonl HII DUK ...            the gate's question on each name as it would be asked now; nothing is asked
    venv/bin/python scripts/ask_grok_again.py stored Q.jsonl --since 2026-12-28    the questions the gate has asked (sentiment_answers), with the answers it got
    venv/bin/python -u scripts/ask_grok_again.py ask Q.jsonl OUT.jsonl [--times 2] [--search]     one call a question; each answer is written as it comes
    venv/bin/python scripts/ask_grok_again.py read OUT.json A.jsonl B.jsonl ...    the first file is what the others are held against
    venv/bin/python scripts/ask_grok_again.py gaps DIR --day 2026-12-28            what a refused Yahoo call costs: the day's whole questions as they were
                                                                                    (full), without the figures (silent), and told of the gap (named)

--search turns xAI's x_search on, from a week before the question's day up to that day and not into it (`to_date` is not included), so a
stored question can be asked long after and be told nothing of what came later. The web cannot be bounded so and is left out. What the model
itself has learnt since is not bounded either: it has to be the one that answered then (`model` in each row).

Q.jsonl: one {"ticker", "day", "question"} a line; a file of another form's questions is written the same way. Needs XAI_API_KEY; about half
a cent a question, eight with the search (measured 2026-12-25). Reads data/apex.db mode=ro. For the read on 2027-03-29 (R243)."""
from __future__ import annotations

import json
import sqlite3
import statistics
import sys
import time
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WHY = "raw/notes/2026-12/2026-12-25-apex-what-the-sentiment-lock-was-really-asked.md"
SEARCH_DAYS = 7
LIMITS = {"live": 0.1, "demo": 0.3}
SEARCH = "\n\nSearch X for what is said of this ticker in the last days before you answer. Answer with the JSON object alone."


def written(names: list[str], day: date) -> list[dict]:
    from backend.data.fetcher_sentiment import fetch_market_signals
    from backend.gate import l4_sentiment as l4
    out = []
    for t in names:
        signals, (news, _) = fetch_market_signals(t), l4.written_of(t)
        out.append({"ticker": t, "day": day.isoformat(), "form": l4.FORM, "analysts": signals.get("analyst_count"),
                    **{feed: None if x is None else len(x) for feed, x in news.items()}, "question": l4.build_question(t, signals, news)})
    return out


def stored(db: Path, since: str) -> list[dict]:
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return [{**dict(r), "day": r["at"][:10]} for r in con.execute("SELECT id, at, ticker, form, question, model, score, conviction, analysts, alpaca, yahoo, seeking_alpha "
                                                                  "FROM sentiment_answers WHERE at >= ? ORDER BY id", (since,))]


def without_figures(question: str, say: str | None = None) -> str:
    """The gate's question as Grok gets it when Yahoo refuses the analysts and the short interest; with `say`, that is said in their place."""
    top, rest = question.split("NEWS OF THE COMPANY", 1)
    gap = "".join(f"{head}:\n{say}\n\n" for head in ("ANALYST SIGNALS", "SHORT INTEREST")) if say else ""
    return top.split("\n\n")[0] + "\n\n" + gap + "NEWS OF THE COMPANY" + rest


def gaps(rows: list[dict]) -> dict[str, list[dict]]:
    """Each name's first question that had both figures, in three wordings, and the answer it got (stored)."""
    first = {r["ticker"]: r for r in reversed(rows) if r["analysts"] and "SHORT INTEREST" in r["question"]}
    q = {"full": lambda x: x, "silent": without_figures, "named": lambda x: without_figures(x, "not available, the source did not answer")}
    day = sorted(first.values(), key=lambda r: r["id"])
    return {"stored": [{k: r[k] for k in ("ticker", "day", "score", "conviction")} for r in day],
            **{name: [{"ticker": r["ticker"], "day": r["day"], "question": words(r["question"])} for r in day] for name, words in q.items()}}


def answer_of(reply: dict) -> dict:
    """{score, conviction, summary, model, tools, usd} of either API's reply."""
    text = reply["choices"][0]["message"]["content"] if "choices" in reply else \
        "".join(c.get("text", "") for o in reply["output"] if o.get("type") == "message" for c in o["content"])
    a = json.loads(text[text.index("{"):text.rindex("}") + 1])
    u = reply.get("usage") or {}
    return {"score": float(a["score"]), "conviction": str(a["conviction"]), "summary": a.get("summary"), "model": reply.get("model"),
            "tools": u.get("num_server_side_tools_used"), "usd": (u.get("cost_in_usd_ticks") or 0) / 1e10}


def ask(client, key: str, q: dict, search: bool) -> dict:
    from backend.gate import l4_sentiment as l4
    head, t = {"Authorization": f"Bearer {key}"}, time.monotonic()
    if search:
        day = date.fromisoformat(q["day"])
        r = client.post("https://api.x.ai/v1/responses", headers=head, timeout=180, json={
            "model": q.get("model") or l4.GROK_SERVED, "input": [{"role": "user", "content": q["question"] + SEARCH}],
            "tools": [{"type": "x_search", "from_date": (day - timedelta(days=SEARCH_DAYS)).isoformat(), "to_date": day.isoformat()}]})
    else:
        r = client.post(l4.GROK_URL, headers=head, timeout=60, json={
            "model": l4.GROK_MODEL, "messages": [{"role": "user", "content": q["question"]}], "response_format": {"type": "json_object"}, "temperature": 0.1})
    r.raise_for_status()
    return {**answer_of(r.json()), "seconds": round(time.monotonic() - t, 1)}


def passes(r: dict, limit: float) -> bool:
    return r["score"] > limit and r["conviction"] != "low"


def table(files: dict[str, list[dict]]) -> dict:
    """Per file: answers, the middle score, certainties, how many pass each book's line, cost; and against the first file's first answers how far
    a score moves, which way, and how often a verdict turns. The first file against itself: its second answers against its first."""
    out, base = {}, None
    for name, rows in files.items():
        ok = [r for r in rows if r.get("score") is not None]
        first = {(r["ticker"], r["day"]): r for r in reversed(ok)}
        base = base or (name, first)
        pairs = [(base[1][k], r) for r in ok if (k := (r["ticker"], r["day"])) in base[1] and r is not base[1][k]]
        moves = [b["score"] - a["score"] for a, b in pairs]
        out[name] = {"answers": len(ok), "failed": len(rows) - len(ok), "names": len(first), "score": round(statistics.median(r["score"] for r in ok), 2) if ok else None,
                     **{c: sum(r["conviction"] == c for r in ok) for c in ("high", "medium", "low")}, **{f"pass_{b}": sum(passes(r, m) for r in ok) for b, m in LIMITS.items()},
                     "usd": round(sum(r.get("usd") or 0 for r in ok), 3), f"against {base[0]}": {
                         "pairs": len(pairs), "moves": round(statistics.mean(map(abs, moves)), 3) if moves else None, "mean": round(statistics.mean(moves), 3) if moves else None,
                         **{f"{b}: to a pass": sum(passes(y, m) and not passes(x, m) for x, y in pairs) for b, m in LIMITS.items()},
                         **{f"{b}: to a stop": sum(passes(x, m) and not passes(y, m) for x, y in pairs) for b, m in LIMITS.items()}}}
    return out


def _rows(path: str | Path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]


def main(argv: list[str]) -> int:
    sys.path.insert(0, str(REPO))
    what, out = argv[0], Path(argv[1])
    if what in ("write", "stored"):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        rows = written(argv[2:], datetime.now(ZoneInfo("America/New_York")).date()) if what == "write" else stored(Path.home() / "apex/data/apex.db", argv[argv.index("--since") + 1])
        out.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        print(f"{len(rows)} questions in {out}")
    elif what == "gaps":
        day = argv[argv.index("--day") + 1]
        out.mkdir(parents=True, exist_ok=True)
        for name, rows in gaps([r for r in stored(Path.home() / "apex/data/apex.db", day) if r["day"] == day]).items():
            (out / f"{name}.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
            print(f"{len(rows)} in {out / name}.jsonl")
    elif what == "read":
        from backend.backtest import archive
        files = {Path(p).stem: _rows(p) for p in argv[2:]}
        archive.write(out, {"table": table(files), "answers": files}, why=WHY)
        print(json.dumps(table(files), indent=1))
    elif what == "ask":
        import httpx
        from dotenv import dotenv_values
        key, times = dotenv_values("/home/promenix/apex/.env")["XAI_API_KEY"], int(argv[argv.index("--times") + 1]) if "--times" in argv else 1
        with httpx.Client() as client, open(argv[2], "a", encoding="utf-8") as f:
            for q in _rows(out):
                for n in range(times):
                    try:
                        got = ask(client, key, q, "--search" in argv)
                    except Exception as e:  # noqa: BLE001 — a failed question is a row of its own
                        got = {"score": None, "error": f"{type(e).__name__}: {str(e)[:160]}"}
                    f.write(json.dumps({"ticker": q["ticker"], "day": q["day"], "n": n, **got}) + "\n")
                    f.flush()
                    print(q["ticker"], n, got.get("score"), got.get("conviction"), got.get("seconds"), got.get("tools"), got.get("error", ""), flush=True)
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
