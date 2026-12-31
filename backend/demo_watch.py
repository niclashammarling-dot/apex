"""The nightly watch over demo: does it sell as its test does, and does each change in it do what was to be counted (CHECK 119).

Demo has run on its tests' results since 2026-12-28 (vault raw/notes/2026-12/2026-12-22-apex-demo-runs-on-the-tests-results-scope.md, item 4;
Niclas 2026-12-22: "kan vi automatisera demo och basera strategin på riktig forskning"). A test's answer says nothing of whether the
build took. Two things tell:

1. Each closed trade is sold once more by the test's own exits, on the same purchase and the same five-minute prices. Live may follow when
   twenty have closed and behaved as the test said (R223 a). Twenty results beside the test's twenty cannot tell that: of builds that did
   not take 43 of 100 were caught. The same trade twice can. The bar was written down before the first replay and set on demo's 87 trades
   from 2026-07-07 (vault raw/notes/2026-12/2026-12-27-apex-each-demo-trade-walked-once-more-by-the-tests-exits.md): a trade is apart when
   the reason is another or the result differs by more than APART, and at most MAY_BE_APART of TWENTY may be. Of builds with one setting
   wrong it catches 54 to 97 of 100, but only 37 when the days held are wrong, which the reason TIME shows by itself
   (backend/backtest/demo_replay_bar_2026_12.py).
2. Each change demo's list holds (data/config_book_differences.json) says what should be countable. It is counted here, and one that had
   its chances and never acted is told, with what would take it out.

    venv/bin/python -m backend.demo_watch        # both, as they stand; fetches the prices of trades not read before

It reads prices of the quarter no test may read (backend/backtest/unread.py) as a control of the running system: it chooses nothing.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
LIST = ROOT / "data" / "config_book_differences.json"
KEPT = ROOT / "logs" / "demo_replays.json"          # what is settled of each trade: its prices are fetched once
NY = ZoneInfo("America/New_York")

# The exits demo's form was tested with (demo_forms_2026_12). Written out and not read from demo's file: a wrong number there would
# otherwise be wrong on both sides. tests/test_demo_watch.py holds them to the file, so a change by ruling is brought along here.
TESTED = {"take_profit_pct": 0.06, "stop_loss_pct": 0.08, "profit_lock_trigger_pct": 0.04, "profit_lock_trail_pct": 0.01, "max_hold_days": 25}
# And the change that lets a report hold a trade (R241 a, first_and_held_2026_12): so many sessions after the one that answers it, the stop
# loss alone in force. It counts from the day it went into demo's list; until then no trade is held here either. It fell before that day and is
# asked again after 2027-03-29 (R257 a, 2026-12-30): the value stands at 0 in both books and the code waits.
HOLD, HELD = "report_hold_days", 20
TWENTY = 20
APART = 0.0075
FAR = 99.0                                          # a target and a lock no share reaches: what a held trade is walked with
MAY_BE_APART = 6


# ── each closed trade sold once more ──────────────────────────────────────────

def five_minutes(ticker: str, start: datetime, end: datetime, client=None) -> list[tuple]:
    """(New York minute, open, high, low, close) of the regular session's five-minute bars, as the prices stood on the day."""
    from alpaca.data.enums import Adjustment, DataFeed
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

    from backend.backtest.path_exits import regular
    from backend.data.daily_bars import _client
    symbol = ticker.replace("-", ".")
    raw = (client or _client()).get_stock_bars(StockBarsRequest(symbol_or_symbols=symbol, timeframe=TimeFrame(5, TimeFrameUnit.Minute),
                                                                start=start, end=end, adjustment=Adjustment.RAW, feed=DataFeed.SIP))
    return regular(raw.get(symbol) or [])


def by_the_test(bars: list[tuple], bought: datetime, price: float, seen_to: date, held: Callable[[date], date | None] | None = None) -> dict | None:
    """Reason, result and minute of the test's own sale of a trade bought at `bought`; None while it still holds it. `seen_to`: the last
    finished session the bars cover. `held`: the session a report holds the trade to when its own exit comes on the day given (held_past):
    it is sold there at the close, or by the stop loss on the way."""
    from backend.backtest.path_exits import replay
    own = _own_exit(bars, bought, price, seen_to)
    end = held(date.fromisoformat(own["at"][:10])) if held and own and own["reason"] != "SL" else None
    if end is None:
        return own
    way = [b for b in bars if b[0] > bought.astimezone(NY).strftime("%Y-%m-%d %H:%M") and b[0][:10] <= end.isoformat()]
    stopped = replay(way, price, [FAR, TESTED["profit_lock_trail_pct"]], FAR, TESTED["stop_loss_pct"])
    if stopped:
        return {"reason": stopped["reason"], "result": stopped["pnl"], "at": stopped["at"]}
    return {"reason": own["reason"], "result": way[-1][4] / price - 1, "at": way[-1][0]} if end <= seen_to else None


def held_past(trade: dict, answered: list[str], since: date | None) -> Callable[[date], date | None] | None:
    """For one trade: the day its own exit comes -> the session its company's reports hold it to, or None. `since`: the day the hold went
    into demo's list; None: it has not. The rule is wallet.held_to's; a report that comes while a trade is held holds it further."""
    if since is None or not answered:
        return None
    from backend.wallet import held_to

    def until(day: date) -> date | None:
        end = held_to(trade, answered, HELD, day) if day >= since else None
        while end and (later := held_to(trade, answered, HELD, end)) and later > end:
            end = later
        return end
    return until


def _reports(conn: sqlite3.Connection, ticker: str) -> list[str]:
    """The sessions that answered a name's reports; none before the tables are made at the backend's start."""
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'company_reports'").fetchone():
        return []
    return [r[0] for r in conn.execute("SELECT DISTINCT answered_on FROM company_reports WHERE ticker = ? ORDER BY 1", (ticker,))]


def _went_in(key: str, listed: dict | None = None) -> date | None:
    row = (listed or json.loads(LIST.read_text(encoding="utf-8")))["differences"].get(key)
    return date.fromisoformat(row["since"].removeprefix("demo ")[:10]) if row else None


def _own_exit(bars: list[tuple], bought: datetime, price: float, seen_to: date) -> dict | None:
    """The test's sale of a trade that no report holds."""
    from backend.backtest.path_exits import replay
    from backend.market_calendar import session_after
    at = bought.astimezone(NY)
    last = session_after(at.date(), TESTED["max_hold_days"])
    held = [b for b in bars if b[0] > at.strftime("%Y-%m-%d %H:%M") and b[0][:10] <= last.isoformat()]      # from the first whole bar
    sold = replay(held, price, [TESTED["profit_lock_trigger_pct"], TESTED["profit_lock_trail_pct"]], TESTED["take_profit_pct"], TESTED["stop_loss_pct"])
    if sold:
        return {"reason": sold["reason"], "result": sold["pnl"], "at": sold["at"]}
    if held and last <= seen_to:                                  # on time, at the last session's close (engine_fast)
        return {"reason": "TIME", "result": held[-1][4] / price - 1, "at": held[-1][0]}
    return None


def compare(trade: dict, test: dict | None) -> dict:
    """One closed trade beside the test's sale of it. `apart` is None while the test still holds it."""
    result = trade["price_exit"] / trade["price"] - 1
    apart = None if test is None else test["reason"] != trade["exit_reason"] or abs(result - test["result"]) > APART
    return {"id": trade["id"], "ticker": trade["ticker"], "bought": trade["timestamp"], "sold": trade["exited_at"], "reason": trade["exit_reason"],
            "result": round(result, 5), "test": test and {**test, "result": round(test["result"], 5)}, "apart": apart}


def closed_trades(conn: sqlite3.Connection, since: str) -> list[dict]:
    """Demo's trades bought from `since` on that are sold, in the order they were sold."""
    cur = conn.execute("SELECT id, ticker, timestamp, price, price_exit, exited_at, exit_reason FROM trades WHERE timestamp >= ? "
                       "AND exited_at IS NOT NULL AND price_exit IS NOT NULL ORDER BY exited_at, id", (since,))
    return [dict(zip([c[0] for c in cur.description], r)) for r in cur.fetchall()]


def _kept(path: Path) -> dict[str, dict]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _keep(path: Path, rows: dict[str, dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    os.replace(part, path)


def summary(rows: list[dict], since: str) -> dict:
    """The last twenty read against the bar. A trade the test still holds is no trade apart yet."""
    last = rows[-TWENTY:]
    apart = [r for r in last if r.get("apart")]
    return {"since": since, "of": TWENTY, "may_be_apart": MAY_BE_APART, "closed": len(rows), "apart": apart, "still_held": sum(r.get("apart") is None and not r.get("unread") for r in last),
            "unread": [{"ticker": r["ticker"], "why": r["unread"]} for r in last if r.get("unread")], "wrong": len(apart) > MAY_BE_APART}


def sold_again(conn: sqlite3.Connection, since: str, now: datetime | None = None, client=None, kept: Path = KEPT, listed: dict | None = None) -> dict:
    """Every closed trade of the series sold once more. What is settled is kept, so its prices are asked for once."""
    from backend.data.daily_bars import DELAY, last_finished
    now = now or datetime.now(UTC)
    seen_to, known, rows, holds = last_finished(now), _kept(kept), [], _went_in(HOLD, listed)
    for t in closed_trades(conn, since):
        row = known.get(str(t["id"]))
        if row is None or row["apart"] is None:
            try:
                bought = datetime.fromisoformat(t["timestamp"])
                bars = five_minutes(t["ticker"], bought, now - DELAY, client)
                row = compare(t, by_the_test(bars, bought, t["price"], seen_to, held_past(t, _reports(conn, t["ticker"]), holds))) if bars else {**compare(t, None), "unread": "no prices"}
            except Exception as e:  # noqa: BLE001 — a name that does not answer is told, and is asked again the next night
                row = {**compare(t, None), "unread": f"{type(e).__name__}: {e}"[:200]}
        rows.append(row)
    _keep(kept, {str(r["id"]): r for r in rows if not r.get("unread")})
    return summary(rows, since)


def page(conn: sqlite3.Connection, since: str, kept: Path = KEPT) -> dict | None:
    """What the night has read, for the cockpit: no prices are fetched. None before the first trade has closed."""
    trades, known = closed_trades(conn, since), _kept(kept)
    if not trades:
        return None
    return summary([known.get(str(t["id"])) or {**compare(t, None), "unread": "waits for the night"} for t in trades], since)


# ── each change counted ───────────────────────────────────────────────────────

@dataclass(frozen=True)
class Seen:
    acted: int
    chances: int
    words: str


@dataclass(frozen=True)
class Counter:
    """How a change is counted, and after how many chances one that has never acted is told: about three times the chances it takes to act
    once, so a change that works is told wrongly in one case of twenty. None: it may rest as long as it likes."""
    count: Callable[[sqlite3.Connection, str, object, object], Seen]
    by: int | None = None


def _bought(conn: sqlite3.Connection, since: str) -> list[sqlite3.Row]:
    conn.row_factory = sqlite3.Row
    return conn.execute("SELECT id, ticker, sector, timestamp, amount, exited_at, added_to FROM trades WHERE timestamp >= ? ORDER BY timestamp", (since,)).fetchall()


def _over_lives_cap(conn, since, live, demo) -> Seen:
    from backend.demo_config import starting_balance
    every, buys, over = _bought(conn, "0"), _bought(conn, since), 0
    for t in buys:
        held = sum(o["amount"] for o in every if o["sector"] == t["sector"] and o["timestamp"] < t["timestamp"] and (not o["exited_at"] or o["exited_at"] > t["timestamp"]))
        over += (held + t["amount"]) / starting_balance() > live
    return Seen(over, len(buys), f"{over} of {len(buys)} purchases took a sector over live's {live:.0%}")


def _more_than_lives_places(conn, since, live, demo) -> Seen:
    from backend.market_calendar import session_after
    days, d, today = [], date.fromisoformat(since[:10]), datetime.now(NY).date()
    if d > today:
        return Seen(0, 0, "no session yet")
    d = session_after(date.fromordinal(d.toordinal() - 1), 1)
    every = _bought(conn, "0")
    while d <= today:
        day = d.isoformat()
        days.append(len({t["ticker"] for t in every if t["timestamp"][:10] <= day and (not t["exited_at"] or t["exited_at"][:10] > day)}))
        d = session_after(d, 1)
    over = sum(n > live for n in days)
    return Seen(over, len(days), f"more than live's {live} names on {over} of {len(days)} days, {days[-1] if days else 0} on the last")


def _between_the_minimums(conn, since, live, demo) -> Seen:
    q = "SELECT COUNT(DISTINCT ticker || substr(timestamp, 1, 10)) FROM demo_gate_history WHERE timestamp >= ? AND l4_sentiment_score IS NOT NULL"
    asked = conn.execute(q, (since,)).fetchone()[0]
    stopped = conn.execute(q + " AND l4_sentiment_score >= ? AND l4_sentiment_score < ?", (since, live, demo)).fetchone()[0]
    return Seen(stopped, asked, f"{stopped} of {asked} judged fell between live's {live} and demo's {demo}")


def _under_the_average(conn, since, live, demo) -> Seen:
    days = {r[0] for r in conn.execute("SELECT DISTINCT substr(timestamp, 1, 10) FROM live_gate_history WHERE timestamp >= ? AND stop_code = 'FILTERED_L1_ELIGIBILITY_MARKET_TREND'", (since,))}
    n = sum(t["timestamp"][:10] in days for t in _bought(conn, since))
    return Seen(n, len(days), f"{n} purchases at half size on {len(days)} days with SPY under its average")


def _in_the_opened(conn, since, live, demo) -> Seen:
    buys, opened = _bought(conn, since), set(demo) - set(live)
    n = sum(t["sector"] in opened for t in buys)
    return Seen(n, len(buys), f"{n} of {len(buys)} purchases in {' and '.join(sorted(opened))}")


def _once_more(conn, since, live, demo) -> Seen:
    from backend.market_calendar import count_sessions
    n, first = sum(t["added_to"] is not None for t in _bought(conn, since)), date.fromisoformat(since[:10])
    sessions = max(count_sessions(date.fromordinal(first.toordinal() - 1), datetime.now(NY).date()), 0)
    return Seen(n, sessions, f"{n} bought once more in {sessions} sessions")


def _under_the_old_bar(conn, since, live, demo) -> Seen:
    from backend.db import get_ticker_thresholds
    from backend.demo_config import get_demo_exit_config
    from backend.gate.l3_score import bar
    bars, own = get_ticker_thresholds(), get_demo_exit_config()["l3_score_threshold_min"]
    rows = conn.execute("SELECT sector, signal_score FROM demo_gate_history WHERE timestamp >= ? AND gate_decision = 'TRADE_EXECUTED' AND l3_score_place IS NOT NULL", (since,)).fetchall()
    n = sum(r[1] < bar(r[0], bars, own) for r in rows)
    return Seen(n, len(rows), f"{n} of {len(rows)} purchases from under the old bar")


def _both_price_checks_no(conn, since, live, demo) -> Seen:
    from backend.shadows import price_checks_pass
    rows = conn.execute("SELECT l5_positioning_checks FROM demo_gate_history WHERE timestamp >= ? AND gate_decision = 'TRADE_EXECUTED' AND l5_positioning_checks LIKE '%recorded_only%'", (since,)).fetchall()
    n = sum(not price_checks_pass(json.loads(r[0])) for r in rows)
    return Seen(n, len(rows), f"{n} of {len(rows)} purchases that the price checks would have stopped")


def _buys_beside_live(conn, since, live, demo) -> Seen:
    d, v = (conn.execute(f"SELECT COUNT(*) FROM {t} WHERE timestamp >= ?", (since,)).fetchone()[0] for t in ("trades", "live_trades"))
    return Seen(max(d - v, 0), 0, f"demo has bought {d}, live {v}")         # its mark after 21 sessions stands in cockpit.SERIES


def _added_names_bought(conn, since, live, demo) -> Seen:
    """The list is longer to be bought from. Until 2026-12-31 the prices were counted here, and names never bought would have read as at work."""
    from backend.data.two_sources import came
    from backend.ticker_config import index_names
    buys, added, w = _bought(conn, since), {t for names in index_names().values() for t in names}, came()
    n = sum(t["ticker"] in added for t in buys)
    return Seen(n, len(buys), f"{n} of {len(buys)} purchases were of added names, {w['scored']} of {w['asked']} of their prices came over {w['sessions']} session(s)")


def _held_past_its_exit(conn, since, live, demo) -> Seen:
    q = "FROM trades WHERE COALESCE(exit_due_at, exited_at) >= ?"
    chances = conn.execute(f"SELECT COUNT(*) {q}", (since,)).fetchone()[0]                      # an own exit came, held or not
    rows = conn.execute(f"SELECT price, price_exit, exit_due_price {q} AND exit_due IS NOT NULL", (since,)).fetchall()
    sold = [r[1] / r[2] - 1 for r in rows if r[1] and r[2]]
    gave = f", {len(sold)} sold since at {sum(sold) / len(sold):+.1%} on average against the price when it came" if sold else ""
    return Seen(len(rows), chances, f"{len(rows)} of {chances} trades held past their own exit by a report{gave}")


COUNTERS = {
    "l2_risk_sector_cap_max": Counter(_over_lives_cap),
    "l2_risk_max_positions_count": Counter(_more_than_lives_places, by=42),
    "l4_sentiment_grok_min": Counter(_between_the_minimums, by=52),
    "l1_eligibility_regime_on": Counter(_buys_beside_live),
    "l1_eligibility_market_trend_size": Counter(_under_the_average, by=10),
    "sectors_opened": Counter(_in_the_opened, by=60),
    "l1_eligibility_position_open_count": Counter(_once_more, by=42),
    "l3_score_threshold_on": Counter(_under_the_old_bar, by=10),
    "l5_positioning_leading_price": Counter(_both_price_checks_no, by=10),
    "names_added_count": Counter(_added_names_bought, by=10),                                      # two in five in the rehearsal of 12-31: none in ten, 1 case in 165
    HOLD: Counter(_held_past_its_exit, by=21),                                                    # the tests held 844 of 5,912, one in seven
}


def changes(conn: sqlite3.Connection, since: str, listed: dict | None = None) -> list[dict]:
    """[{key, words, never, out}] for every change in demo's list that says what is to be counted, from the later of `since` and the day it
    went in. `never`: it has had its chances and has not acted once."""
    listed, out = listed or json.loads(LIST.read_text(encoding="utf-8")), []
    for key, row in listed["differences"].items():
        if not row.get("counts") or key not in COUNTERS:
            continue
        went_in = row["since"].removeprefix("demo ")[:10]
        c = COUNTERS[key]
        seen = c.count(conn, max(since, went_in), row["live"], row["demo"])
        out.append({"key": key, "words": seen.words, "never": c.by is not None and seen.acted == 0 and seen.chances >= c.by, "out": row["out"]})
    return out


def main() -> int:
    from backend.cockpit import SERIES
    conn = sqlite3.connect(f"file:{ROOT / 'data/apex.db'}?mode=ro", uri=True)
    try:
        r = sold_again(conn, SERIES["since"])
        for c in changes(conn, SERIES["since"]):
            print(f"  {'NEVER ACTED ' if c['never'] else ''}{c['key']}: {c['words']}")
    finally:
        conn.close()
    for x in r["apart"]:
        print("  " + said(x))
    print(f"DEMO-WATCH: {r['closed']} closed since {r['since']}, {len(r['apart'])} of the last {min(r['closed'], TWENTY)} apart from the test ({MAY_BE_APART} may be), "
          f"{r['still_held']} the test still holds, {len(r['unread'])} unread")
    return 1 if r["wrong"] else 0


def said(row: dict) -> str:
    """One trade apart, in words."""
    t = row["test"]
    return (f"{row['ticker']} bought {row['bought'][:10]}: demo sold by {row['reason']} at {100 * row['result']:+.1f} % on "
            f"{datetime.fromisoformat(row['sold']).astimezone(NY):%m-%d %H:%M}, the test by {t['reason']} at {100 * t['result']:+.1f} % on {t['at'][5:]}")


if __name__ == "__main__":
    sys.exit(main())
