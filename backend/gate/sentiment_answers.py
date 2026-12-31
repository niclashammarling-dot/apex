"""The questions L4 SENTIMENT has asked and what each source gave them, for the page (GET /api/ops/sentiment, SentimentPanel.jsx) and CHECK 17.

The table (sentiment_answers) exists since 2026-12-25, when it turned out that nobody had read what Grok was given: yfinance's headlines had
not come once in 486 questions, and the text beside them was eleven days old in the middle case and seldom about the name.
"""
from __future__ import annotations

import json
import statistics
from collections import Counter

# Source -> has it given this question anything? None for a source that answered and had nothing written.
SOURCES = {"analysts": lambda r: bool(r["analysts"]), "short interest": lambda r: r["short_interest"] is not None,
           "Alpaca": lambda r: r["alpaca"] is not None, "Yahoo Finance": lambda r: r["yahoo"] is not None, "Seeking Alpha": lambda r: r["seeking_alpha"] is not None}
TITLES = {"Alpaca": "alpaca", "Yahoo Finance": "yahoo", "Seeking Alpha": "seeking_alpha"}
FIRST = "2026-12-28"       # the first session whose questions are kept
FEWEST = 5                 # questions before a share of them says anything
NEVER_A_TITLE = 10         # as many questions in a row without one title from a source that answers: no such market has been seen


def given(rows: list[dict]) -> dict[str, dict]:
    """Per source how many of the questions it answered, and the middle count of titles where it gives titles."""
    return {name: {"answered": sum(map(has, rows)), **({"titles": statistics.median([r[TITLES[name]] or 0 for r in rows])} if name in TITLES and rows else {})}
            for name, has in SOURCES.items()}


def faults(rows: list[dict]) -> list[str]:
    """What is wrong with what the questions were given; nothing under FEWEST questions."""
    if len(rows) < FEWEST:
        return []
    out = [f"{name} gave nothing to {len(rows) - g['answered']} of {len(rows)} questions" for name, g in given(rows).items() if g["answered"] * 2 < len(rows)]
    # Refused, not lacking: NULL is a call Yahoo refused three times, 0 a company nobody follows (counted alike until 2026-12-31, with one in ten
    # let be). One is enough: none in 81 since a refused call is asked again (2026-12-28), and without the figures the lock says no to one name in five.
    day = [r for r in rows if r["at"][:10] == rows[-1]["at"][:10]]
    if refused := [r["ticker"] for r in day if r["analysts"] is None]:
        out.append(f"Yahoo refused the analysts and the short interest three times in {len(refused)} of {len(day)} questions of {day[-1]['at'][:10]} ({', '.join(dict.fromkeys(refused))})")
    return out + [f"{name} answered and had not one title for {len(rows)} questions" for name, col in TITLES.items()
                  if len(rows) >= NEVER_A_TITLE and all(r[col] == 0 for r in rows)]


def overview(days: int = 90, latest: int = 15) -> dict:
    from datetime import UTC, datetime, timedelta

    from backend import db
    from backend.gate.l4_sentiment import FORM, GROK_SERVED
    now = datetime.now(UTC)
    rows = db.get_sentiment_answers((now - timedelta(days=days)).isoformat())
    said = [r for r in rows if r["score"] is not None]
    return {"as_of": now.isoformat(), "days": days, "form": FORM, "model": GROK_SERVED, "questions": len(rows), "no_answer": len(rows) - len(said), "names": len({r["ticker"] for r in rows}),
            "since": rows[0]["at"] if rows else None, "certainty": dict(Counter(r["conviction"] for r in said)),
            "score": statistics.median(r["score"] for r in said) if said else None, "given": given(rows), "faults": faults(rows[-20:]),
            "latest": [{**{k: r[k] for k in ("at", "ticker", "score", "conviction", "summary", "analysts", "alpaca", "yahoo", "seeking_alpha", "question")}, "themes": json.loads(r["key_themes"] or "[]")}
                       for r in reversed(rows[-latest:])]}
