"""Demo's walk rehearsed on a copy of the database, with the values that wait for a day (R230.3, 2026-12-23; vault
2026-12-23-apex-demo-gets-the-packages-entries-scope.md, Rehearsed).

    venv/bin/python scripts/rehearse_walk.py [--day YYYY-MM-DD] [--db PATH] [--cycles N] [--poll]

Demo's file as data/config_book_differences.json will have made it by --day (every waiting row up to it), the real signals, closes and
options, and two stand-ins: sentiment and Claude say yes as often as they did on demo's rows from July to 2026-12-23, 72 and 57 of 100.
Run during a session. The database is copied and the original only read; nothing is paid for, mailed or bought, and a loaded key that
could do so stops it. --poll scores every name first, into the copy: needed when the list has names no poll has scored yet.
Prints each cycle's walk, its rows, what Claude was told and what the book then holds. exit 0; 2 on a loaded key.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import sqlite3
import sys
import tempfile
import time
from datetime import UTC, date, datetime
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

COSTLY = ("ANTHROPIC_API_KEY", "XAI_API_KEY", "ALERT_SMTP_USER")
SENTIMENT_YES = 0.72                    # demo's rows from 2026-07-07 to 2026-12-23
CLAUDE_YES = 0.57
SEED = 20261223


def values(day: date, listed: dict, demo: dict) -> dict:
    """Demo's file with every waiting value up to `day`, the latest of a key's rows last."""
    rows = sorted((r for r in listed.get("next", []) if r["in"] <= day.isoformat()), key=lambda r: r["in"])
    return {**demo, **{r["key"]: r["demo"] for r in rows}}


def copied(db: Path, to: Path) -> Path:
    """A whole copy of the database; the original is opened read only."""
    src, dst = sqlite3.connect(f"file:{db}?mode=ro", uri=True), sqlite3.connect(to)
    src.backup(dst)
    src.close()
    dst.close()
    return to


def stand_ins(asked: list, seed: int = SEED):
    """(sentiment, Claude): each says yes with its own chance; `asked` gets what Claude was told of the name's place."""
    from backend.gate.types import LockResult
    rng = random.Random(seed)

    def sentiment(ticker, **k):
        if rng.random() < SENTIMENT_YES:
            return LockResult.pass_(lock_id=4, score=0.6, reason="a stand-in", data={"score": 0.6})
        return LockResult.fail(lock_id=4, reason="a stand-in", data={"score": 0.1})

    def claude(ticker, sector, locks, context, **k):
        asked.append({"ticker": ticker, **{f: context.get(f) for f in ("order_place", "score_bar", "price_group", "already_held")}})
        if rng.random() < CLAUDE_YES:
            return LockResult.pass_(lock_id=6, score=0.8, reason="a stand-in", data={"decision": "BUY", "confidence": 0.8, "position_size_pct": 0.15, "reasoning": "a stand-in"})
        return LockResult.fail(lock_id=6, reason="a stand-in", data={"decision": "HOLD", "confidence": 0.4, "position_size_pct": 0.0, "reasoning": "a stand-in"})
    return sentiment, claude


def rehearse(cfg: dict, cycles: int, poll: bool = False, log=print) -> list[dict]:
    """The walk over `cycles` cycles on the database db.DB_PATH names, with `cfg` for demo's file: one summary a cycle."""
    from backend import db
    from backend.gate import gate_runner
    from backend.gate.cycle import run_recorded
    asked: list[dict] = []
    sentiment, claude = stand_ins(asked)
    out = []
    with patch("backend.demo_config.get_demo_config", lambda: dict(cfg)), patch("backend.demo_config.get_demo_exit_config", lambda: dict(cfg)), \
         patch.object(gate_runner.wallet, "get_demo_config", lambda: dict(cfg)), patch("backend.gate.chain.l4_sentiment_evaluate", sentiment), patch("backend.gate.l6_review.evaluate", claude):
        if poll:
            from backend import scheduler
            scheduler.poll_all_sectors(force=True)
        for n in range(1, cycles + 1):
            t0, conn = time.monotonic(), db.get_db()
            try:
                before = conn.execute("SELECT COALESCE(MAX(id), 0) FROM demo_gate_history").fetchone()[0]
            finally:
                conn.close()
            run_recorded("run_gate", "rehearsal", gate_runner.run)
            conn = db.get_db()
            try:
                c = dict(conn.execute("SELECT reason, outcome, l3_score_walk, held_at_start FROM gate_cycles ORDER BY id DESC LIMIT 1").fetchone())
                rows = [dict(r) for r in conn.execute("SELECT ticker, sector, signal_score, l3_score_place, gate_decision, stop_code FROM demo_gate_history WHERE id > ? ORDER BY id", (before,))]
            finally:
                conn.close()
            out.append({**c, "seconds": round(time.monotonic() - t0), "rows": rows, "bought": [r["ticker"] for r in rows if r["gate_decision"] == "TRADE_EXECUTED"]})
            log(f"cycle {n}: {out[-1]['seconds']} s, {c['reason']}, {c['outcome']}, held {c['held_at_start']} at the start, walk {c['l3_score_walk']}")
            for r in rows:
                log(f"  {r['ticker']:6s} {r['sector']:16s} score {r['signal_score'] or 0:.2f} place {r['l3_score_place']} {r['gate_decision']} {r['stop_code'] or ''}")
    log(f"Claude was asked of {len(asked)}: {asked[:3]}{' …' if len(asked) > 3 else ''}")
    conn = db.get_db()
    try:
        held = [(r["ticker"], round(r["amount"] or 0, 1)) for r in conn.execute("SELECT ticker, amount FROM trades WHERE outcome = 'OPEN' ORDER BY id")]
    finally:
        conn.close()
    log(f"held after: {held}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--day", type=date.fromisoformat, default=None, help="the list's values up to this day (default: today)")
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "apex.db")
    ap.add_argument("--cycles", type=int, default=2)
    ap.add_argument("--poll", action="store_true", help="score every name into the copy first")
    a = ap.parse_args(argv)
    if loaded := [k for k in COSTLY if os.getenv(k)]:
        print(f"REHEARSE: {', '.join(loaded)} is loaded, and a rehearsal pays for nothing and mails nobody")
        return 2
    from backend import db, demo_config
    cfg = values(a.day or datetime.now(UTC).date(), json.loads((ROOT / "data" / "config_book_differences.json").read_text(encoding="utf-8")), demo_config.get_demo_config())
    print(f"REHEARSE: the walk {'on' if not cfg['l3_score_threshold_on'] else 'off'}, {cfg['names_added_count']} names added, {cfg['starting_balance']:.0f} dollars, at {datetime.now(UTC).isoformat(timespec='seconds')}")
    with tempfile.TemporaryDirectory() as folder, patch.object(db, "DB_PATH", copied(a.db, Path(folder) / "rehearse.db")):
        db.init_db()
        rehearse(cfg, a.cycles, a.poll)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
