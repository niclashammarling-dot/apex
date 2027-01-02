"""Affordability split probe (2026-12-09, vault OT-apex-120 and the 12-12 order § Item 6 rows 5-6): live's L1
notional_too_small stops split by cause, counted by ticker-day (its first stop that day). Read-only: the DB opened
mode=ro, the logs read, the paper account's daily equity read from Alpaca (or a JSON file).

Live refuses before the chain when the largest notional, min(equity, cash) x max_position_size
(`gate_runner_live.py:598`), is under LIVE_MIN_ORDER or cannot buy one whole share (bracket orders). The row stores
neither the notional nor the price; the log line written with it does (`gate_runner_live.py`, "before the chain
(largest notional $X, price P)"), at the row's timestamp in Europe/Stockholm. Causes:
  floor         the largest notional under LIVE_MIN_ORDER;
  account_size  one share costs more than max_position_size x equity: no cash level buys it;
  cash_deployed one share fits max_position_size x equity but not x the cash left after the open positions;
  execution     before the pre-chain check (10-28): L6 approved and the sized order could not buy one share
                (history_classify.QTY_ZERO rows; the sized notional was not logged).
A post-10-28 stop with no matching log line is reported as `no_log`, never assigned a cause.

Demo (row 6): its lowest cash since the first live stop, replayed from trades, against wallet.MIN_ORDER.

Usage: python scripts/affordability_split_probe.py [--db data/apex.db] [--logs logs] [--equity FILE.json]
       FILE.json: {"YYYY-MM-DD": equity, ...}; without it the paper account's 3-month daily history is read.
"""
import argparse
import json
import re
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
STOCKHOLM = ZoneInfo("Europe/Stockholm")
STOP = "FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL"
MATCH_S = 2.0
DEMO_BALANCE_FROM = "2026-12-28"      # demo's starting balance went from 2000 to 10000 dollars (apex 9387b54): no earlier day is replayed on today's
LOG_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}) .*Live gate \[([A-Z.\-]+)\]: notional_too_small "
                      r"before the chain \(largest notional \$([0-9.]+), price ([0-9.]+)\)")


def stops(conn: sqlite3.Connection) -> list[dict]:
    """The first notional_too_small stop of each live ticker-day."""
    rows = conn.execute(f"SELECT timestamp, ticker, l6_review_pass FROM live_gate_history WHERE stop_code = ? "
                        f"ORDER BY timestamp", (STOP,)).fetchall()
    first: dict[tuple[str, str], dict] = {}
    for ts, ticker, l6 in rows:
        first.setdefault((ts[:10], ticker), {"ts": ts, "day": ts[:10], "ticker": ticker, "l6_review_pass": l6})
    return list(first.values())


def log_index(lines) -> dict[tuple[str, str], tuple[float, float]]:
    """(UTC timestamp to the millisecond, ticker) -> (largest notional, price). Duplicate lines collapse."""
    out = {}
    for line in lines:
        m = LOG_LINE.match(line)
        if m:
            local = datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S.%f").replace(tzinfo=STOCKHOLM)
            key = (local.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%S.%f")[:23], m.group(2))
            out[key] = (float(m.group(3)), float(m.group(4)))
    return out


def classify(stop: dict, logged: dict, equity: dict[str, float], max_position_size: float,
             min_order: float) -> dict:
    """One ticker-day's cause, with the numbers it rests on. The log line is written just before the row's
    timestamp is taken (11-04 EQIX: log .600, row .601110), so it is the ticker's latest line within MATCH_S before
    the row. Equity is the latest point dated on or before the day: Alpaca dates a daily point 01:00 UTC the
    calendar day after the close it holds, so that point is the equity at the day's open."""
    row_t = datetime.fromisoformat(stop["ts"])
    hit = None
    for (key_ts, ticker), val in logged.items():
        if ticker == stop["ticker"]:
            lag = (row_t - datetime.fromisoformat(key_ts + "+00:00")).total_seconds()
            if 0 <= lag <= MATCH_S:
                hit = val
    if hit is None:
        cause = "execution" if stop["l6_review_pass"] == 1 else "no_log"
        return {**stop, "cause": cause, "notional": None, "price": None, "equity_cap": None}
    notional, price = hit
    dated = [d for d in equity if d <= stop["day"]]
    eq = equity[max(dated)] if dated else None
    if eq is None:
        cause = "no_equity"
    elif notional < min_order:
        cause = "floor"
    elif price > max_position_size * eq:
        cause = "account_size"
    else:
        cause = "cash_deployed"
    return {**stop, "cause": cause, "notional": notional, "price": price,
            "equity_cap": None if eq is None else round(max_position_size * eq, 2)}


def demo_since(since: str) -> str:
    """The first day demo's cash can be replayed from with the starting balance its file has today."""
    return max(since, DEMO_BALANCE_FROM)


def demo_low(conn: sqlite3.Connection, start: float, since: str) -> tuple[float, str] | None:
    """Demo's lowest cash at any entry or exit since `since`, as db.get_portfolio_summary computes it (starting
    balance, minus open amounts, plus realised P&L), replayed over trades. Demo refuses on cash x max_position_size
    under wallet.MIN_ORDER with fractional shares, so this is how close its floor came to binding."""
    rows = conn.execute("SELECT timestamp, amount, pnl, exited_at, outcome FROM trades WHERE action = 'BUY'").fetchall()
    low = None
    for t in sorted({r[0] for r in rows} | {r[3] for r in rows if r[3]}):
        if t < since:
            continue
        invested = sum(r[1] for r in rows if r[0] <= t and (r[3] is None or r[3] > t))
        realised = sum(r[2] or 0 for r in rows if r[3] and r[3] <= t and r[4] in ("WIN", "LOSS", "EXPIRED"))
        cash = start - invested + realised
        if low is None or cash < low[0]:
            low = (cash, t)
    return low


def paper_equity() -> dict[str, float]:
    """The paper account's daily equity, last 3 months (a read; the same account the live runner reads each cycle)."""
    from datetime import timezone

    from alpaca.trading.requests import GetPortfolioHistoryRequest

    from backend.brokers.alpaca import _client
    h = _client().get_portfolio_history(GetPortfolioHistoryRequest(period="3M", timeframe="1D"))
    return {datetime.fromtimestamp(t, timezone.utc).date().isoformat(): e
            for t, e in zip(h.timestamp, h.equity) if e}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(ROOT / "data" / "apex.db"))
    ap.add_argument("--logs", default=str(ROOT / "logs"))
    ap.add_argument("--equity", default=None)
    a = ap.parse_args(argv)

    from backend.gate.gate_runner_live import LIVE_MIN_ORDER
    cfg = json.loads((ROOT / "data" / "live_config.json").read_text())
    conn = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    lines = (ln for p in sorted(Path(a.logs).glob("apex_*.log")) for ln in p.open(errors="replace"))
    logged = log_index(lines)
    equity = json.loads(Path(a.equity).read_text()) if a.equity else paper_equity()
    out = [classify(s, logged, equity, cfg["max_position_size"], LIVE_MIN_ORDER) for s in stops(conn)]

    print(f"max_position_size {cfg['max_position_size']}, LIVE_MIN_ORDER {LIVE_MIN_ORDER}")
    for r in out:
        print(f"{r['day']} {r['ticker']:5} {r['cause']:14} notional {r['notional']} price {r['price']} "
              f"cap {r['equity_cap']}")
    counts = Counter(r["cause"] for r in out)
    print(f"ticker-days {len(out)}: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))
    margin = [r["notional"] - LIVE_MIN_ORDER for r in out if r["notional"] is not None]
    if margin:
        print(f"smallest logged largest-notional above the floor: ${min(margin):.2f}")

    from backend import wallet
    demo = json.loads((ROOT / "data" / "demo_config.json").read_text())
    since = min((r["day"] for r in out), default="2026-10-12")
    since = demo_since(since)
    low = demo_low(conn, float(demo["starting_balance"]), since)
    if low is None:
        print("demo: no entry or exit since", since)
    else:
        largest = low[0] * demo["max_position_size"]
        print(f"demo since {since}: lowest cash ${low[0]:.2f} at {low[1]}, largest notional ${largest:.2f}, "
              f"MIN_ORDER {wallet.MIN_ORDER}, margin ${largest - wallet.MIN_ORDER:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
