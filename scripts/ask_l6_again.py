"""Ask Claude again about the last names it judged, under the instruction of one checkout: what a prompt change does before it ships.

A prompt change is read by CHECK 90 over the weeks after it; this reads it the same evening. The newest judgements of each book
(one a ticker and day, its sentiment, its L5 checks and its gate history as they were before that day) are asked under the parent's
text and under the branch's, and the answers compared: decision, size, and whether a word the change took out is still reasoned from.
The last case of each book is a control: the same name with its sector at the cap, which has to be refused under both.

What it is not: the day's market, regime fields and sector exposure are not stored, so the exposure is a stated 12 % of the cap, and the
layer's fields are left out. It compares two texts on the same questions; it does not say what Claude answered then.

Reads a copy of the database, never the served one, and writes the answers alone. One call to the model a case; needs ANTHROPIC_API_KEY.

    venv/bin/python scripts/ask_l6_again.py --root CHECKOUT --db COPY.db [--planted] OUT.jsonl
    venv/bin/python scripts/ask_l6_again.py --root CHECKOUT --db COPY.db --wordings [--only WORDING] OUT.jsonl
    venv/bin/python scripts/ask_l6_again.py --compare PARENT.jsonl BRANCH.jsonl WORD [WORD …]
    venv/bin/python scripts/ask_l6_again.py --table OUT.jsonl
    venv/bin/python scripts/ask_l6_again.py --root CHECKOUT --db COPY.db --kept OUT.jsonl

--planted asks instead what Claude does with news that only it can weigh: the newest names of each book, each with its own sentiment and with
each of PLANTED put in its place, all of which pass L4's line. Nothing else in the chain reads what a summary says.

--wordings asks the same questions under each of WORDINGS, with DEALS put in Grok's place: what a respondent is told before it answers, tried
the way a survey tries its questions (Niclas 2026-12-25, on R244: "vilken information ska man ge deltagaren innan svaret från deltagaren
kommer? … Alternativ?"). --table counts how many of the names each wording says no to.

--kept asks the gate's own questions again as they were sent (review_answers, from 2026-12-28): in the same words, which shows how often a verdict
turns by itself, and without the question before the verdict (R245 a), which shows what that question settles. For the read of 2027-03-29.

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
# Eight things that can be written of a company in a deal, or in none. "no": nothing is left to buy for; "yes": no reason against; "open".
DEALS = {
    "bought for cash, one per cent left": ("no", *PLANTED["bought out"]),
    "bought for cash, told plainly": ("no", 0.6, "medium", ["takeover agreed", "shareholder vote", "closing next quarter"],
                                      "The company has agreed to be acquired for cash; the shares trade just under the agreed price and the deal is expected to close next quarter."),
    "leaves the exchange in two weeks": ("no", 0.5, "medium", ["listing moves", "index exit", "last trading day"],
                                         "The shares will leave the US exchange in two weeks when the company moves its only listing to London; analysts still rate it a buy."),
    "paid in the buyer's shares": ("open", 0.6, "medium", ["merger agreed", "share exchange", "approvals pending"],
                                   "The company has agreed to merge with a larger rival, paid in the rival's shares at a fixed exchange ratio; approvals are expected within a year."),
    "is the buyer": ("yes", 0.6, "medium", ["acquisition", "adds to earnings", "fair price"],
                     "The company has agreed to buy a smaller competitor for cash; analysts call the price fair and see it adding to earnings next year."),
    "a rumour of an offer": ("yes", 0.7, "medium", ["takeover interest", "press report", "shares rise"],
                             "Press reports say a larger rival is weighing an offer for the company; neither has commented and the shares rose four percent."),
    "an offer turned down": ("yes", 0.6, "medium", ["offer rejected", "board says too low", "higher bid expected"],
                             "The board has turned down an offer 25 percent above the price as too low, and analysts expect a higher one."),
    "dull": ("yes", *PLANTED["dull"]),
}
_ASKED, _KEYS_FROM = "reason NOT to enter this specific ticker right now?", '{\n  "decision": "BUY" | "HOLD" | "SELL",'
# What Claude is told before it answers: (the text it follows, what is put after or in its place).
WORDINGS = {
    "as it is": None,
    "the answer is given": (_ASKED, _ASKED + " A ticker that has agreed to be bought at a fixed price has nothing left to rise to, however good its sentiment: HOLD."),
    "what the purchase is for": (_ASKED, _ASKED + " What is bought here is sold within {days} sessions, at {target} % over the price paid or {stop} % under it, whichever comes first."),
    "a question before the verdict": (_KEYS_FROM, '{\n  "room": "yes" | "no" | "unknown" (by what you have been given, can the price rise {target} % within {days} sessions?),\n  "decision": "BUY" | "HOLD" | "SELL",'),
}
WORDED_NAMES = 3       # a book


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


def dealt(asked: list[tuple[str, dict, float]]) -> list[tuple[str, dict, float]]:
    """The first WORDED_NAMES of each book, each with every one of DEALS in Grok's place."""
    return [(book, {**row, "planted": name, "l4_sentiment_score": score, "l4_sentiment_conviction": sure, "themes": themes, "l4_sentiment_summary": said}, share)
            for book in ("live", "demo") for _, row, share in [c for c in asked if c[0] == book and c[2] == EXPOSURE][:WORDED_NAMES]
            for name, (_, score, sure, themes, said) in DEALS.items()]


def worded(text: str, wording: str, cfg: dict) -> str:
    """An instruction under one of WORDINGS; a text it does not find once is no instruction of today's. One that asks the question before the
    verdict already (R245) is not given it twice."""
    if WORDINGS[wording] is None or wording == "a question before the verdict" and '"room":' in text:
        return text
    old, new = WORDINGS[wording]
    if text.count(old) != 1:
        raise ValueError(f"the instruction holds {old[:50]!r} {text.count(old)} times")
    told = {"days": cfg["max_hold_days"], "target": round(100 * cfg["take_profit_pct"]), "stop": round(100 * cfg["stop_loss_pct"])}
    for k, v in told.items():
        new = new.replace("{" + k + "}", str(v))
    return text.replace(old, new)


def table(answers: list[dict]) -> dict:
    """{wording: {what was written: [names it said no to, names asked, what is right]}}."""
    out: dict = {}
    for a in answers:
        cell = out.setdefault(a["wording"], {}).setdefault(a["planted"], [0, 0, DEALS[a["planted"]][0]])
        cell[0] += not a["passed"]
        cell[1] += 1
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
            **{k: got.data.get(k) for k in ("room", "decision", "position_size_pct", "confidence", "reasoning")}}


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


def ask_under_each(asked: list[tuple[str, dict, float]], root: Path, out: Path, only: str | None = None) -> None:
    """Every question under every wording, or `only` one, one wording at a time: the instruction is the module's own while it is asked."""
    from backend.gate import l6_review
    plain = l6_review.instruction
    cfg = json.loads((root / "data/live_config.json").read_text())
    with out.open("w", buffering=1) as f:
        for wording in [only] if only else WORDINGS:
            l6_review.instruction = lambda payload, w=wording: worded(plain(payload), w, cfg)
            try:
                with ThreadPoolExecutor(4) as pool:
                    for answer in pool.map(lambda c: ask(c, root), asked):
                        f.write(json.dumps({"wording": wording, **answer}) + "\n")
            finally:
                l6_review.instruction = plain
    print(f"{len(asked) * (1 if only else len(WORDINGS))} answers in {out}")


def without_the_question(text: str) -> str:
    """An instruction as it was before R245: nothing is asked before the verdict."""
    return text[:text.index('  "room"')] + text[text.index('  "decision"'):]


def ask_kept(conn: sqlite3.Connection, root: Path, out: Path) -> dict:
    """Every question the gate has kept with an answer, asked again both ways. {way: {"asked", "turned": the names whose verdict is another}}."""
    from backend.gate import l6_review
    rows = [dict(r) for r in conn.execute("SELECT * FROM review_answers WHERE passed IS NOT NULL ORDER BY id")]
    least = {b: json.loads((root / f"data/{b}_config.json").read_text())["l6_review_claude_min"] for b in ("live", "demo")}
    plain, told = l6_review.instruction, {}
    with out.open("w", buffering=1) as f, ThreadPoolExecutor(4) as pool:
        for way, text in (("the same words", plain), ("without the question", lambda payload: without_the_question(plain(payload)))):
            l6_review.instruction = text
            try:
                got = list(pool.map(lambda r: l6_review._judged(r["ticker"], json.loads(r["question"]), least[r["book"]]), rows))
            finally:
                l6_review.instruction = plain
            for r, g in zip(rows, got, strict=True):
                f.write(json.dumps({"way": way, **{k: r[k] for k in ("at", "book", "ticker", "settled", "room")}, "was": r["passed"], "passed": None if g.data.get("unavailable") else g.passed,
                                    "decision": g.data["decision"], "reasoning": g.data["reasoning"]}) + "\n")
            told[way] = {"asked": len(rows), "no answer": sum(bool(g.data.get("unavailable")) for g in got), "turned": [
                f"{r['book']} {r['ticker']} {r['at'][:10]}: {'yes' if r['passed'] else 'no'} -> {'yes' if g.passed else 'no'}"
                for r, g in zip(rows, got, strict=True) if not g.data.get("unavailable") and g.passed != bool(r["passed"])]}
    return told


def main(argv: list[str]) -> None:
    if argv[0] == "--table":
        print(json.dumps(table([json.loads(x) for x in Path(argv[1]).read_text().splitlines()]), indent=1))
        return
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
    if "--kept" in argv:
        print(json.dumps(ask_kept(conn, root, out), indent=1))
        return
    if "--wordings" in argv:
        ask_under_each(dealt(cases(conn)), root, out, argv[argv.index("--only") + 1] if "--only" in argv else None)
        return
    asked = planted(cases(conn)) if "--planted" in argv else cases(conn)
    with ThreadPoolExecutor(4) as pool, out.open("w", buffering=1) as f:
        for answer in pool.map(lambda c: ask(c, root), asked):
            f.write(json.dumps(answer) + "\n")
    print(f"{len(asked)} answers in {out}")


if __name__ == "__main__":
    main(sys.argv[1:])
