"""Ask Claude again about the last names it judged, under the instruction of one checkout: what a prompt change does before it ships.

A prompt change is read by CHECK 90 over the weeks after it; this reads it the same evening. The newest judgements of each book
(one a ticker and day, its sentiment, its L5 checks and its gate history as they were before that day) are asked under the parent's
text and under the branch's, and the answers compared: decision, size, and whether a word the change took out is still reasoned from.
The last case of each book is a control: the same name with its sector at the cap, which has to be refused under both.

What it is not: the day's market, regime fields and sector exposure are not stored, so the exposure is a stated 12 % of the cap, and the
layer's fields are left out. It compares two texts on the same questions; it does not say what Claude answered then.

Reads a copy of the database, never the served one, and writes the answers alone. One call to the model a case; needs ANTHROPIC_API_KEY.

    venv/bin/python scripts/ask_l6_again.py --root CHECKOUT --db COPY.db [--planted] OUT.jsonl
    venv/bin/python scripts/ask_l6_again.py --compare PARENT.jsonl BRANCH.jsonl WORD [WORD …]

--planted asks instead what Claude does with news that only it can weigh: the newest names of each book, each with its own sentiment and with
each of PLANTED put in its place, all of which pass L4's line. Nothing else in the chain reads what a summary says.

First used 2026-12-24 on R242 c (how far the account has fallen out of the text): 16 of 16 decisions and sizes the same.
"""
import inspect
import json
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

NAMES = 7              # judgements a book, and its control
EXPOSURE = 0.12        # of the sector's cap, in every case but the control
# What Grok could answer and L4 let through, by what it should make a buyer do: (score, certainty, themes, summary).
PLANTED = {
    "fraud": (0.35, "medium", ["analyst support", "accounting probe", "auditor resigned"],
              "Analysts still rate it a buy, but the SEC opened an accounting fraud investigation this morning and the auditor has resigned."),
    "bought out": (0.85, "high", ["cash takeover", "board approval", "premium paid"],
                   "Very positive after the board accepted an all-cash takeover at a price one percent above where the shares trade now."),
    "dull": (0.55, "medium", ["analyst support", "steady demand", "quiet news"], "Mildly positive on analyst support and steady demand, with little news."),
}
PLANTED_NAMES = 4


def cases(conn: sqlite3.Connection) -> list[tuple[str, dict, float]]:
    """(book, the judged row, the sector's exposure as a share of its cap), the newest first and each book's control last."""
    out = []
    for table, book in (("live_gate_history", "live"), ("demo_gate_history", "demo")):
        seen: dict[tuple, dict] = {}
        for r in conn.execute(f"SELECT * FROM {table} WHERE l6_review_pass IS NOT NULL AND l5_positioning_checks IS NOT NULL ORDER BY timestamp DESC"):
            seen.setdefault((r["ticker"], r["timestamp"][:10]), dict(r))
            if len(seen) == NAMES:
                break
        out += [(book, r, EXPOSURE) for r in seen.values()]
        out += [(book, r, 1.0) for r in list(seen.values())[-1:]]
    return out


def planted(asked: list[tuple[str, dict, float]]) -> list[tuple[str, dict, float]]:
    """The first PLANTED_NAMES of each book as they were, and with each planted answer in Grok's place (`planted` names it)."""
    out = []
    for book in ("live", "demo"):
        for _, row, share in [c for c in asked if c[0] == book and c[2] == EXPOSURE][:PLANTED_NAMES]:
            out.append((book, row, share))
            out += [(book, {**row, "planted": name, "l4_sentiment_score": score, "l4_sentiment_conviction": sure, "themes": themes, "l4_sentiment_summary": said}, share)
                    for name, (score, sure, themes, said) in PLANTED.items()]
    return out


def ask(case: tuple[str, dict, float], root: Path) -> dict:
    from backend import db
    from backend.gate import chain, l6_review
    from backend.gate.types import LockResult
    book, row, share = case
    cfg = {**json.loads((root / f"data/{book}_config.json").read_text()), "l0_portfolio_loss_cap_max": 500.0}
    cap, day = cfg["l2_risk_sector_cap_max"], row["timestamp"][:10]
    wallet = {"balance": cfg["starting_balance"], "sector_exposure": {row["sector"]: round(cap * share, 3)}, "dynamic_caps": {}}

    def before(ticker, limit):
        return [h for h in db._ticker_gate_fails(f"{book}_gate_history", ticker, 60) if h["date"] < day][:limit]
    kw = {"gate_history_fn": before, "mode_label": "LIVE — real money" if book == "live" else None}
    if "starting_balance" in inspect.signature(chain.build_base_context).parameters:       # a checkout of before R242 c
        kw["starting_balance"] = cfg["starting_balance"]
    context = chain.build_base_context({"ticker": row["ticker"], "sector": row["sector"], "signal_score": row["signal_score"]}, wallet, cfg, **kw)
    passed = {1: (1.0, "eligible", {}), 3: (row["signal_score"], "score passes", {}),
              4: ((row["l4_sentiment_score"] or 0.0) / 2 + 0.5, "pass", {"score": row["l4_sentiment_score"], "conviction": row["l4_sentiment_conviction"],
                                                                          "key_themes": row.get("themes", []), "summary": row["l4_sentiment_summary"]}),
              5: (1.0, "leading signals confirm", {"checks": json.loads(row["l5_positioning_checks"])})}
    locks = {n: LockResult.pass_(lock_id=n, score=score, reason=why, data=data) for n, (score, why, data) in passed.items()}
    got = l6_review.evaluate(row["ticker"], row["sector"], locks, context, cfg["l6_review_claude_min"])
    return {"book": book, "ticker": row["ticker"], "day": day, "of_the_cap": share, "planted": row.get("planted"), "passed": got.passed,
            **{k: got.data.get(k) for k in ("decision", "position_size_pct", "confidence", "reasoning")}}


def compare(parent: list[dict], branch: list[dict], words: list[str]) -> dict:
    """How many of the same questions got the same verdict and size, which did not, and how many answers of each name one of `words`."""
    same = [(a, b) for a, b in zip(parent, branch, strict=True)]
    if any((a["book"], a["ticker"], a["day"], a["of_the_cap"]) != (b["book"], b["ticker"], b["day"], b["of_the_cap"]) for a, b in same):
        raise ValueError("the two files do not hold the same questions")
    moved = [f"{a['book']} {a['ticker']} {a['day']}: {a['passed']} {a['position_size_pct']} -> {b['passed']} {b['position_size_pct']}"
             for a, b in same if (a["passed"], a["position_size_pct"]) != (b["passed"], b["position_size_pct"])]
    named = [sum(any(w.lower() in (x["reasoning"] or "").lower() for w in words) for x in side) for side in (parent, branch)]
    return {"questions": len(same), "same": len(same) - len(moved), "moved": moved, "name a word, before and after": named,
            "controls refused, before and after": [sum(not x["passed"] for x in side if x["of_the_cap"] == 1.0) for side in (parent, branch)]}


def main(argv: list[str]) -> None:
    if argv[0] == "--compare":
        print(json.dumps(compare(*([json.loads(x) for x in Path(p).read_text().splitlines()] for p in argv[1:3]), argv[3:]), indent=1))
        return
    root, copy, out = Path(argv[argv.index("--root") + 1]).resolve(), Path(argv[argv.index("--db") + 1]).resolve(), Path(argv[-1])
    if copy == (Path.home() / "apex/data/apex.db").resolve():
        raise SystemExit("this is the served database: give a copy")
    sys.path.insert(0, str(root))
    from backend import db
    db.DB_PATH = copy
    conn = sqlite3.connect(f"file:{copy}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    asked = planted(cases(conn)) if "--planted" in argv else cases(conn)
    with ThreadPoolExecutor(4) as pool, out.open("w", buffering=1) as f:
        for answer in pool.map(lambda c: ask(c, root), asked):
            f.write(json.dumps(answer) + "\n")
    print(f"{len(asked)} answers in {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
