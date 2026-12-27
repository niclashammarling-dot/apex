"""What a rehearsal left behind, held to the books' files by arithmetic of its own: python rulings.py CLONE FIRST-DAY. Exit 1 when something does not hold.

The gate's own functions are not asked: each purchase is held to its share of the cash, the places, the sector's cap, the hours and the cool-off; each sale to its
level and its result; each row Claude judged to its kept answer."""
import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")


def _hours(a: str, b: str) -> float:
    return (datetime.fromisoformat(b) - datetime.fromisoformat(a)).total_seconds() / 3600


def read(clone: Path, since: str) -> tuple[list[str], list[str]]:
    """(what was seen, what did not hold)."""
    db = sqlite3.connect(f"file:{clone / 'data' / 'apex'}.db?mode=ro", uri=True)
    db.row_factory = sqlite3.Row

    def q(s, *a):
        return [dict(r) for r in db.execute(s, a)]
    demo, live = (json.loads((clone / f"data/{b}_config.json").read_text(encoding="utf-8")) for b in ("demo", "live"))
    seen, bad = [], []

    def holds(ok, what):
        if not ok:
            bad.append(what)

    def open_at(rows, at):
        return [r for r in rows if r["timestamp"] < at and (not r["exited_at"] or r["exited_at"] > at)]
    # ── demo's purchases ──
    trades = q("SELECT * FROM trades ORDER BY timestamp")
    new = [r for r in trades if r["timestamp"] >= since]
    bought = q("SELECT * FROM demo_gate_history WHERE timestamp >= ? AND gate_decision = 'TRADE_EXECUTED'", since)
    holds(len(new) == len(bought), f"demo has {len(new)} new trades and {len(bought)} rows that say bought")
    shares = Counter()
    for r in new:
        at, name = r["timestamp"], f"demo {r['ticker']} {r['timestamp'][:16]}"
        held = open_at(trades, at)
        cash = demo["starting_balance"] + sum(o["pnl"] or 0 for o in trades if o["exited_at"] and o["exited_at"] < at) - sum(o["amount"] for o in held)
        shares[round(r["amount"] / cash, 2)] += 1
        holds(r["amount"] / cash <= demo["max_position_size"] + 0.002, f"{name} took {r['amount'] / cash:.1%} of the cash")
        holds(len({o["ticker"] for o in held} | {r["ticker"]}) <= demo["l2_risk_max_positions_count"], f"{name} is one name over the places")
        same = [o for o in held if o["ticker"] == r["ticker"]]
        holds(len(same) < demo["l1_eligibility_position_open_count"], f"{name} is trade {len(same) + 1} of the name")
        for o in same:
            holds(datetime.fromisoformat(o["timestamp"]).astimezone(NY).date() < datetime.fromisoformat(at).astimezone(NY).date(), f"{name} bought again the same day")
            holds(r["price"] <= o["price"] + 1e-9 and r["added_to"] == o["id"], f"{name} added at {r['price']} to trade {r['added_to']}, the first at {o['price']}")
        sector = sum(o["amount"] for o in held if o["sector"] == r["sector"]) + r["amount"]
        holds(sector / demo["starting_balance"] <= demo["l2_risk_sector_cap_max"] + 1e-6, f"{name} takes {r['sector']} to {sector / demo['starting_balance']:.0%}")
        clock = datetime.fromisoformat(at).astimezone(NY)
        holds((9, 30) <= (clock.hour, clock.minute) < (16, 0), f"{name} bought outside the session")
        for o in trades:
            if o["ticker"] == r["ticker"] and o["exited_at"] and o["exited_at"] < at:
                rest = demo["l1_eligibility_exit_cooloff_win_hours" if o["exit_reason"] in ("TP", "TSL") else "l1_eligibility_exit_cooloff_hours"]
                holds(_hours(o["exited_at"], at) >= rest, f"{name} is back {_hours(o['exited_at'], at):.0f} hours after {o['exit_reason']}")
    for r in bought:
        holds(r["l4_sentiment_score"] is not None and r["l4_sentiment_score"] > demo["l4_sentiment_grok_min"] and r["l4_sentiment_conviction"] != "low"
              and r["l5_positioning_pass"] == 1 and r["l6_review_pass"] == 1, f"demo {r['ticker']} bought past a judge: {r['l4_sentiment_score']} {r['l4_sentiment_conviction']}")
    seen.append(f"demo bought {len(new)}, shares of the cash {dict(shares.most_common(4))}, twice in a name {sum(1 for r in new if r['added_to'])}")
    # ── live's purchases ──
    book = q("SELECT * FROM live_trades ORDER BY timestamp")
    ours = [r for r in book if r["timestamp"] >= since]
    worth = float(live["starting_balance"]) + sum(max(r["pnl"] or 0, 0) for r in book if r["timestamp"] >= live["live_account_since"])      # at most
    for r in ours:
        name, quote = f"live {r['ticker']} {r['timestamp'][:16]}", r["signal_price"]
        holds(abs(r["tp_price"] - quote * (1 + live["take_profit_pct"])) < 0.011 and abs(r["sl_price"] - quote * (1 - live["stop_loss_pct"])) < 0.011, f"{name}: its levels are not the file's")
        holds(r["ticker"] not in {o["ticker"] for o in open_at(book, r["timestamp"])}, f"{name} is held twice")
        holds(r["qty"] == int(r["qty"]) >= 1 and r["notional"] <= live["max_position_size"] * worth, f"{name}: {r['qty']} shares for {r['notional']}")
        holds(r["entry_filled_at"] is not None or r is ours[-1], f"{name} has no fill")
        holds(r["sector"] not in demo["sectors_opened"], f"{name} is of a sector only demo has open")
    seen.append(f"live bought {len(ours)}")
    # ── both books' sales ──
    for name, rows, cfg, cols in (("demo", trades, demo, ("price", "price_exit")), ("live", book, live, ("entry_price", "exit_price"))):
        sold = [r for r in rows if r["exited_at"] and r["exited_at"] >= since]
        for r in sold:
            a, b = r[cols[0]], r[cols[1]]
            gain, size = b / a - 1, r["amount"] / a if name == "demo" else r["qty"]
            holds(r["exit_reason"] != "SL" or r["timestamp"] < since or gain <= -cfg["stop_loss_pct"] + 0.004, f"{name} {r['ticker']} sold by its stop at {gain:+.1%}")
            holds(r["exit_reason"] != "TP" or gain >= cfg["take_profit_pct"] - 0.004, f"{name} {r['ticker']} sold by its target at {gain:+.1%}")
            holds(abs(r["pnl"] - size * (b - a)) < max(0.03, 0.0002 * size * a), f"{name} {r['ticker']}: a result of {r['pnl']}, by the prices {size * (b - a):.2f}")
        seen.append(f"{name} sold {len(sold)} {dict(Counter(r['exit_reason'] for r in sold))}")
    # ── the cycles, and what was kept ──
    for r in q("SELECT job, outcome, reason, COUNT(*) n FROM gate_cycles WHERE started_at >= ? GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC", since):
        holds(r["outcome"] == "ok", f"{r['n']} cycles of {r['job']} ended {r['outcome']}")
        seen.append(f"{r['job']} {r['reason']} {r['n']}")
    judged = sum(q(f"SELECT COUNT(*) n FROM {b}_gate_history WHERE timestamp >= ? AND l6_review_pass IS NOT NULL", since)[0]["n"] for b in ("demo", "live"))
    kept = q("SELECT COUNT(*) n FROM review_answers WHERE at >= ?", since)[0]["n"]
    holds(judged == kept, f"Claude judged {judged} rows, {kept} answers are kept")
    for b in ("demo", "live"):
        odd = q(f"SELECT COUNT(*) n FROM {b}_gate_history WHERE timestamp >= ? AND stop_code = 'FILTERED_UNKNOWN'", since)[0]["n"]
        holds(not odd, f"{odd} rows of {b} are stopped by no rule we know")
    db.close()
    return seen, bad


if __name__ == "__main__":
    said, wrong = read(Path(sys.argv[1]).resolve(), sys.argv[2])
    print("\n".join(said))
    print("ALL HELD" if not wrong else f"{len(wrong)} DID NOT HOLD")
    print("\n".join(f"  - {w}" for w in wrong[:60]))
    sys.exit(bool(wrong))
