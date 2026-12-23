#!/usr/bin/env python3
"""Regime closed-window producer: every episode in which the allocation reaches 0 qualifiers, read by protocol v1.

    venv/bin/python -u scripts/regime_closed_window_read.py OUT.json [--episode CLOSE_DATE] [--offline]

Protocol: vault raw/notes/2026-11/2026-11-23-apex-regime-closed-window-protocol.md (v1 with Amendments 1 and 2).
Ruled 2026-11-23 (riktning, Niclas: "Skriptet: ja ... före läsningen av episod 1 ... annars skrivs koden efter att
siffrorna setts"); built 2026-12-17, before episode 1's read.

Input: the `Regime [D] leader=… | N qualifiers` lines in logs/*.log (the EOD of D governs the next session). Dates by
rule (detect()): close, narrowing start, reopen, phases A and B. Measures:
  1 SPY over phase B: return and maximum drawdown, close of the close day to close of the reopen day.
  2 Pool over phase B: the tradable universe (data/tickers.json less config.EXCLUDED_SECTORS), equal weight,
    rebalanced daily, return and maximum drawdown; the universe in force recorded.
  3 The layer's refusals in phases A and B: first `signals` row per ticker whose l1_eligibility_reason reads
    "Sector '…' has no allocation" with signal_score at or above the sector's L3 threshold (ticker_thresholds as
    stored when this runs: the table keeps no history, said in the output); forward return h=1 and h=5 from the
    refusal day's close minus the pool over the same days. Descriptive, n stated.
  4 Phase A's cost: live entries in phase A (canonical sample, db.live_sample_predicate) with sector and outcome;
    equity change from the close of the narrowing start day to the reopen, (i) realised from closes in exit order,
    (ii) broker (Alpaca portfolio history 1D, each point mapped to the New York date of its stamp, the session it
    closes), and (ii) - (i). Amendment 2: a live exit key changed in config_changes inside the window is named; for
    max_hold_days, the positions the old rule would have closed before the reopen are listed.
  5 Lag, until M15 names one series: two market-state turns before the close, each the first D of the unbroken run
    ending at the close in which the state holds: (a) SPY's close under its 50-day average (the series M15's L1
    market_trend rule reads since 12-16), (b) the mean tradable-sector posterior falling day over day
    (sector_posterior_history; the breadth measure of the 12-10 episode 1 read). Sessions from each turn to the close.

Reads only: logs, apex.db opened mode=ro, data/tickers.json, Alpaca market data and portfolio history (GET).
--offline skips every network read and reports those measures as not read. Exit 0 with episodes, 2 with none.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
NY = ZoneInfo("America/New_York")
LINE = re.compile(r"Regime \[(\d{4}-\d{2}-\d{2})\] leader=[^|]*\| (\d+) qualifiers")
PROTOCOL = "vault raw/notes/2026-11/2026-11-23-apex-regime-closed-window-protocol.md (v1, amendments 1 and 2)"
EXIT_KEYS = ("max_hold_days", "stop_loss_pct", "take_profit_pct", "profit_lock_trigger_pct", "profit_lock_trail_pct")
NO_ALLOC = "has no allocation"


# ── dates by rule ─────────────────────────────────────────────────────────────

def parse_series(texts) -> dict[str, int]:
    """{D: qualifiers} from log text; a D logged more than once keeps its last line (a re-run of the same EOD)."""
    out: dict[str, int] = {}
    for text in texts:
        for m in LINE.finditer(text):
            out[m.group(1)] = int(m.group(2))
    return dict(sorted(out.items()))


def detect(series: dict[str, int]) -> list[dict]:
    """Episodes by protocol v1's rules. A close is the first D at 0 whose previous D had more than 0; the narrowing
    start is the first D inside the unbroken non-rising run ending at the close whose count is below the previous D's;
    the reopen is the first D after the close with at least 1 (None while closed)."""
    ds = list(series)
    eps = []
    for i in range(1, len(ds)):
        if series[ds[i]] != 0 or series[ds[i - 1]] == 0:
            continue
        j = i
        while j > 0 and series[ds[j - 1]] >= series[ds[j]]:
            j -= 1
        start = next(ds[k] for k in range(j + 1, i + 1) if series[ds[k]] < series[ds[k - 1]])
        reopen = next((ds[k] for k in range(i + 1, len(ds)) if series[ds[k]] >= 1), None)
        eps.append({"narrowing_start": start, "close": ds[i], "reopen": reopen})
    return eps


def sessions_between(after: str, through: str, sessions: list[str]) -> list[str]:
    return [s for s in sessions if after < s <= through]


def phases(ep: dict, sessions: list[str], today: str) -> dict:
    """Phase A: sessions governed by narrowing start..close-1 (the session after the start to the close's own);
    phase B: governed by close..reopen-1 (the session after the close to the reopen's own; to today while open)."""
    a = sessions_between(ep["narrowing_start"], ep["close"], sessions)
    b = sessions_between(ep["close"], ep["reopen"] or today, sessions)
    return {"phase_a": a, "phase_b": b}


# ── measures on series (pure) ─────────────────────────────────────────────────

def path_stats(closes: list[float]) -> dict:
    """Return and maximum drawdown over a close-to-close path (first value is the base)."""
    if len(closes) < 2:
        return {"return": None, "max_drawdown": None, "n_closes": len(closes)}
    peak, mdd = closes[0], 0.0
    for c in closes:
        peak = max(peak, c)
        mdd = min(mdd, c / peak - 1)
    return {"return": closes[-1] / closes[0] - 1, "max_drawdown": mdd, "n_closes": len(closes)}


def pool_path(bars: dict[str, dict[str, float]], days: list[str]) -> tuple[list[float], dict[str, int]]:
    """Equal weight, rebalanced daily: each day's mean return over tickers with both closes. Returns the index path
    (base 1.0 on days[0]) and per day how many tickers it averaged."""
    idx, used = [1.0], {}
    for prev, d in zip(days, days[1:]):
        rets = [bars[t][d] / bars[t][prev] - 1 for t in bars if prev in bars[t] and d in bars[t]]
        used[d] = len(rets)
        idx.append(idx[-1] * (1 + (sum(rets) / len(rets) if rets else 0.0)))
    return idx, used


def turn_of(flags: dict[str, bool], close: str) -> str | None:
    """First D of the unbroken run of True ending at the close (D <= close); None if the close day is not True."""
    ds = [d for d in sorted(flags) if d <= close]
    if not ds or not flags[ds[-1]]:
        return None
    k = len(ds) - 1
    while k > 0 and flags[ds[k - 1]]:
        k -= 1
    return ds[k]


def old_rule_exits(positions: list[dict], old_days: int, before: str, sessions: list[str]) -> list[dict]:
    """Amendment 2: positions whose old max_hold_days session falls on or before `before`."""
    out = []
    for p in positions:
        after = [s for s in sessions if s > p["entry_session"]]
        if len(after) >= old_days and after[old_days - 1] <= before:
            out.append({**p, "old_rule_exit_session": after[old_days - 1]})
    return out


# ── reads ─────────────────────────────────────────────────────────────────────

def _db() -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{ROOT / 'data/apex.db'}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def nyse_sessions(start: str, end: str) -> list[str]:
    import pandas_market_calendars as mcal
    return [d.strftime("%Y-%m-%d") for d in mcal.get_calendar("NYSE").valid_days(start, end)]


def daily_closes(tickers: list[str], start: str, end: str) -> dict[str, dict[str, float]]:
    """Alpaca daily SIP closes by New York date, ending 16 min back (the free plan's recent-SIP limit)."""
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
    client = StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
    end_dt = min(datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1),
                 datetime.now(timezone.utc) - timedelta(minutes=16))
    out: dict[str, dict[str, float]] = {}
    for k in range(0, len(tickers), 50):
        chunk = tickers[k:k + 50]
        bars = client.get_stock_bars(StockBarsRequest(symbol_or_symbols=chunk, timeframe=TimeFrame.Day,
                                                      start=datetime.fromisoformat(start).replace(tzinfo=timezone.utc),
                                                      end=end_dt))
        for t in chunk:
            out[t] = {b.timestamp.astimezone(NY).strftime("%Y-%m-%d"): float(b.close) for b in bars.data.get(t, [])}
    return out


def broker_equity() -> dict[str, float]:
    """Alpaca portfolio history 1D, each point keyed by the New York date of its stamp (01:00 UTC is 20:00 ET of the
    session it closes; backend/brokers/alpaca.get_portfolio_history labels by UTC date, one day late)."""
    from alpaca.trading.requests import GetPortfolioHistoryRequest
    from backend.brokers.alpaca import _client
    h = _client().get_portfolio_history(history_filter=GetPortfolioHistoryRequest(period="1A", timeframe="1D"))
    return {datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(NY).strftime("%Y-%m-%d"): float(eq)
            for ts, eq in zip(h.timestamp or [], h.equity or []) if eq}


def universe() -> tuple[list[str], dict]:
    from backend.config import EXCLUDED_SECTORS
    raw = json.loads((ROOT / "data/tickers.json").read_text())
    bad = [s for s, v in raw.items() if not (isinstance(v, dict) and isinstance(v.get("tickers"), list))]
    if bad:
        raise ValueError(f"data/tickers.json: sectors without a 'tickers' list: {bad}")   # never a silent small pool
    tickers = sorted({t for s, v in raw.items() if s not in EXCLUDED_SECTORS for t in v["tickers"]})
    commit = subprocess.run(["git", "log", "-1", "--format=%h %ad", "--date=short", "--", "data/tickers.json"],
                            cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return tickers, {"source": "data/tickers.json less config.EXCLUDED_SECTORS, as of this run",
                     "last_commit": commit, "excluded": sorted(EXCLUDED_SECTORS), "n": len(tickers)}


def refusals(conn, since: str, through: str) -> tuple[list[dict], dict]:
    """First qualifying refusal per ticker in (since, through] by New York date of the signal row. Read from
    demo_gate_history since 2026-12-23 (lock labels phase 4b M7 retired the copy on `signals`); a row before
    2026-10-12 has no signal_ts, so its evaluation time stands in."""
    thr = {r["sector"]: float(r["threshold"]) for r in conn.execute("SELECT sector, threshold FROM ticker_thresholds")}
    upd = conn.execute("SELECT MAX(updated_at) FROM ticker_thresholds").fetchone()[0]
    rows = conn.execute(
        "SELECT COALESCE(signal_ts, timestamp) AS timestamp, ticker, sector, signal_score FROM demo_gate_history "
        "WHERE l1_eligibility_reason LIKE ? AND COALESCE(signal_ts, timestamp) >= ? ORDER BY 1",
        (f"%{NO_ALLOC}%", since)).fetchall()
    first: dict[str, dict] = {}
    for r in rows:
        d = datetime.fromisoformat(r["timestamp"]).astimezone(NY).strftime("%Y-%m-%d")
        t = thr.get(r["sector"])
        if not (since < d <= through) or r["ticker"] in first or t is None or (r["signal_score"] or 0) < t:
            continue
        first[r["ticker"]] = {"ticker": r["ticker"], "sector": r["sector"], "day": d,
                              "signal_score": r["signal_score"], "threshold": t}
    return list(first.values()), {"thresholds": "ticker_thresholds as stored at this run (no history kept)",
                                   "thresholds_updated_at": upd}


def live_rows(conn) -> list[dict]:
    from backend.db import live_sample_predicate
    since = json.loads((ROOT / "data/live_config.json").read_text())["live_account_since"]
    return [dict(r) for r in conn.execute(
        f"SELECT * FROM live_trades WHERE timestamp >= ? AND {live_sample_predicate()} ORDER BY exited_at", (since,))]


def _ny(ts: str) -> str:
    return datetime.fromisoformat(ts).astimezone(NY).strftime("%Y-%m-%d")


# ── one episode ───────────────────────────────────────────────────────────────

def read_episode(ep: dict, series: dict, sessions: list[str], today: str, offline: bool) -> dict:
    ph = phases(ep, sessions, today)
    end = ep["reopen"] or today
    out: dict = {**ep, **ph, "open": ep["reopen"] is None,
                 "n_phase_a": len(ph["phase_a"]), "n_phase_b": len(ph["phase_b"])}
    conn = _db()
    try:
        # 4 (i) realised, and phase A's entries, from the canonical live sample
        rows = live_rows(conn)
        closes = [r for r in rows if r["exited_at"] and ep["narrowing_start"] < _ny(r["exited_at"]) <= end]
        out["m4_closes"] = [{"ticker": r["ticker"], "sector": r["sector"], "session": _ny(r["exited_at"]),
                             "entered": _ny(r["timestamp"]), "pnl": r["pnl"], "outcome": r["outcome"],
                             "phase": "A" if _ny(r["exited_at"]) <= ep["close"] else "B"} for r in closes]
        out["m4_realised_change"] = round(sum(r["pnl"] or 0 for r in closes), 2)
        all_entries = [dict(r) for r in conn.execute("SELECT ticker, sector, timestamp, outcome, pnl FROM live_trades "
                                                     "ORDER BY timestamp")]
        out["m4_phase_a_entries"] = [{"ticker": r["ticker"], "sector": r["sector"], "entered": _ny(r["timestamp"]),
                                      "outcome": r["outcome"], "pnl": r["pnl"]}
                                     for r in all_entries if _ny(r["timestamp"]) in ph["phase_a"]]
        # Amendment 2
        changes = [dict(r) for r in conn.execute(
            "SELECT ts, file, source, key, old, new FROM config_changes WHERE file = 'live_config.json' "
            "AND key IN (%s) ORDER BY ts" % ",".join("?" * len(EXIT_KEYS)), EXIT_KEYS)]
        out["amendment_2"] = []
        for c in changes:
            if not (ep["narrowing_start"] < _ny(c["ts"]) <= end):
                continue
            item = {"change": c, "positions_old_rule_closed_before_reopen": None}
            if c["key"] == "max_hold_days":
                held = [{"ticker": r["ticker"], "entry_session": _ny(r["timestamp"])} for r in conn.execute(
                    "SELECT ticker, timestamp FROM live_trades WHERE timestamp <= ? AND "
                    "(exited_at IS NULL OR exited_at >= ?)", (c["ts"], c["ts"]))]
                item["positions_old_rule_closed_before_reopen"] = old_rule_exits(held, int(float(c["old"])), end,
                                                                                 sessions)
            out["amendment_2"].append(item)
        refs, ref_src = refusals(conn, ep["narrowing_start"], end)
        # 5 (b) mean tradable posterior falling day over day
        from backend.config import EXCLUDED_SECTORS
        post: dict[str, list[float]] = {}
        for r in conn.execute("SELECT date, sector, posterior FROM sector_posterior_history WHERE date <= ?",
                              (ep["close"],)):
            if r["sector"] not in EXCLUDED_SECTORS:
                post.setdefault(r["date"], []).append(float(r["posterior"]))
    finally:
        conn.close()
    means = {d: sum(v) / len(v) for d, v in sorted(post.items())}
    md = list(means)
    falling = {d: means[d] < means[md[i - 1]] for i, d in enumerate(md) if i > 0}
    t_b = turn_of(falling, ep["close"])
    out["m5"] = {"b_mean_posterior_falling": {"turn": t_b, "sessions_to_close":
                                              len(sessions_between(t_b, ep["close"], sessions)) if t_b else None}}
    if offline:
        out["m1"] = out["m2"] = out["m4_broker"] = "not read (--offline)"
        out["m3"] = {"n": len(refs), "refusals": refs, **ref_src, "forward": "not read (--offline)"}
        out["m5"]["a_spy_under_50d"] = "not read (--offline)"
        return out
    # network reads
    tickers, uni = universe()
    start = (datetime.fromisoformat(ep["narrowing_start"]) - timedelta(days=110)).strftime("%Y-%m-%d")
    fwd_end = sessions[-1] if sessions else end
    bars = daily_closes(sorted(set(tickers) | {"SPY"}), start, fwd_end)
    spy = bars.get("SPY", {})
    b_days = [ep["close"]] + ph["phase_b"]
    out["m1"] = path_stats([spy[d] for d in b_days if d in spy]) | {"missing_days": [d for d in b_days if d not in spy]}
    pool_bars = {t: bars[t] for t in tickers if t in bars}
    idx, used = pool_path(pool_bars, b_days)
    out["m2"] = path_stats(idx) | {"universe": uni, "tickers_per_day": used}
    # 3 forward returns minus the pool, h = 1 and 5 sessions from the refusal day's close
    for r in refs:
        later = [s for s in sessions if s >= r["day"]]
        for h in (1, 5):
            key = f"h{h}"
            if len(later) <= h or r["ticker"] not in bars or later[h] not in bars[r["ticker"]] \
                    or r["day"] not in bars[r["ticker"]]:
                r[key] = None
                continue
            tr = bars[r["ticker"]][later[h]] / bars[r["ticker"]][r["day"]] - 1
            pidx, _ = pool_path(pool_bars, later[:h + 1])
            r[key] = {"ticker": tr, "pool": pidx[-1] - 1, "excess": tr - (pidx[-1] - 1)}
    out["m3"] = {"n": len(refs), "refusals": refs, **ref_src,
                 "n_h1": sum(1 for r in refs if r.get("h1")), "n_h5": sum(1 for r in refs if r.get("h5"))}
    # 4 (ii) broker
    eq = broker_equity()
    b0, b1 = eq.get(ep["narrowing_start"]), eq.get(end)
    win = {d: v for d, v in eq.items() if ep["narrowing_start"] <= d <= end}
    out["m4_broker"] = {"start": b0, "end": b1, "change": round(b1 - b0, 2) if b0 and b1 else None,
                        "lowest": min(win.items(), key=lambda kv: kv[1]) if win else None,
                        "minus_realised": round(b1 - b0 - out["m4_realised_change"], 2) if b0 and b1 else None}
    # 5 (a) SPY under its 50-day average, by D
    sd = sorted(spy)
    under = {}
    for i, d in enumerate(sd):
        if i >= 49:
            under[d] = spy[d] < sum(spy[x] for x in sd[i - 49:i + 1]) / 50
    t_a = turn_of(under, ep["close"])
    out["m5"]["a_spy_under_50d"] = {"turn": t_a, "sessions_to_close":
                                    len(sessions_between(t_a, ep["close"], sessions)) if t_a else None}
    return out


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 1
    out_path, offline = argv[0], "--offline" in argv
    only = argv[argv.index("--episode") + 1] if "--episode" in argv else None
    texts = [p.read_text(errors="replace") for p in sorted((ROOT / "logs").glob("*.log"))]
    series = parse_series(texts)
    eps = [e for e in detect(series) if only is None or e["close"] == only]
    today = datetime.now(NY).strftime("%Y-%m-%d")
    if not eps:
        print(f"no episode in the logged series ({min(series, default='-')}..{max(series, default='-')})")
        return 2
    sessions = nyse_sessions(min(series), (date.today() + timedelta(days=1)).isoformat())
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True,
                            text=True).stdout.strip()
    result = {"producer": {"repo": "apex", "commit": commit, "script": "scripts/regime_closed_window_read.py",
                           "run": " ".join(["venv/bin/python", "-u", "scripts/regime_closed_window_read.py", *argv]),
                           "run_at": datetime.now(timezone.utc).isoformat(), "protocol": PROTOCOL,
                           "series": f"{len(series)} D from logs/*.log, {min(series)}..{max(series)}",
                           "source": "logs (Regime lines), apex.db mode=ro, data/tickers.json; Alpaca daily SIP bars "
                                     "and portfolio history 1D (GET) unless --offline"},
              "episodes": [read_episode(e, series, sessions, today, offline) for e in eps]}
    Path(out_path).write_text(json.dumps(result, indent=1, default=str))
    for e in result["episodes"]:
        print(f"episode close {e['close']}: narrowing {e['narrowing_start']}, reopen {e['reopen'] or 'open'}; "
              f"phase A {e['n_phase_a']} sessions, phase B {e['n_phase_b']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
