"""The package's rules, read once on the index as it was: the members of the S&P 500 on each day since 2017 that are not in today's
roster, the names that left it included (R223 a item 3, M5 (B'), R194 a; Niclas 2026-12-23: "visa ärliga odds och risk").

    venv/bin/python -m backend.backtest.index_as_it_was_2026_12 OUTDIR --fetch [--threads 6]                    # daily bars, Alpaca
    venv/bin/python -u -m backend.backtest.index_as_it_was_2026_12 OUTDIR --s30 S30DIR --run [--workers 4]      # every member's trade, every day
    venv/bin/python -m backend.backtest.index_as_it_was_2026_12 OUTDIR --s30 S30DIR --read                      # index_as_it_was.json

Pre-registered before any price of these names was fetched for it: vault raw/notes/2026-12/2026-12-23-apex-s29-the-rules-read-once-on-
the-index-as-it-was-preregistration.md. OUTDIR holds members.csv and current.csv (fja05680/sp500, MIT) and source_commit.txt.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from bisect import bisect_right
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-s29-the-rules-read-once-on-the-index-as-it-was-preregistration.md"
SECTORS_LEFT = Path(__file__).with_name("departed_sectors_2026_12.csv")
FROM = "2017-01-03"                                         # Alpaca begins 2016-01-04 and a name needs a year behind it
SECTOR = {"Information Technology": "Technology", "Health Care": "Healthcare", "Consumer Discretionary": "ConsumerDisc", "Consumer Staples": "ConsumerStaples",
          "Communication Services": "Communication", "Real Estate": "RealEstate"}
SUB = {"Semiconductors": "Semiconductors", "Semiconductor Materials & Equipment": "Semiconductors", "Aerospace & Defense": "Defense", "Homebuilding": "Homebuilders",
       "Air Freight & Logistics": "Transportation", "Rail Transportation": "Transportation", "Passenger Airlines": "Transportation",
       "Cargo Ground Transportation": "Transportation", "Passenger Ground Transportation": "Transportation"}
# A roster name's own earlier symbol, or its other share class: its prices have been read before.
SAME = {"FB", "HCN", "PCLN", "UTX", "ARNC", "AA", "GOOG", "PX"}
STOPPED = {"SIVB", "SBNY"}                                  # trading was stopped while they were in the index: a trade still open is lost whole
HELD_WITHIN = 25                                            # sessions back a running first trade was bought
CHUNK = 20                                                  # names a worker takes at a time
FIELDS = {"o": "Open", "h": "High", "l": "Low", "c": "Close", "v": "Volume"}

_SHARED: dict = {}


# ── who was in the index, and what they did ───────────────────────────────────

def members(path: Path) -> list[tuple[str, frozenset[str]]]:
    csv.field_size_limit(10 ** 9)
    with path.open(encoding="utf-8") as f:
        return sorted((r["date"], frozenset(r["tickers"].split(","))) for r in csv.DictReader(f))


def on(rows: list[tuple[str, frozenset[str]]], day: str) -> frozenset[str]:
    """The members on a day: the last row at or before it."""
    k = bisect_right([d for d, _ in rows], day) - 1
    return rows[k][1] if k >= 0 else frozenset()


def sectors(current: Path, left: Path = SECTORS_LEFT) -> dict[str, str]:
    """{symbol: APEX sector}: today's members by their GICS industry, the others by hand."""
    with current.open(encoding="utf-8") as f:
        out = {r["Symbol"]: SUB.get(r["GICS Sub-Industry"], SECTOR.get(r["GICS Sector"], r["GICS Sector"])) for r in csv.DictReader(f)}
    with left.open(encoding="utf-8") as f:
        out.update({r["ticker"]: r["sector"] for r in csv.DictReader(x for x in f if not x.startswith("#"))})
    return out


def outside(rows: list[tuple[str, frozenset[str]]], roster: set[str]) -> list[str]:
    """Every member since FROM that no test has read: not in the roster, under any symbol."""
    since = frozenset().union(on(rows, FROM), *(m for d, m in rows if d >= FROM))
    return sorted(since - SAME - {t.replace("-", ".") for t in roster})


# ── the prices ────────────────────────────────────────────────────────────────

def _bars(symbol: str, headers: dict, pace: lp.Pace) -> list[dict]:
    out, token = [], None
    while True:
        q = {"timeframe": "1Day", "start": lp.FIRST, "end": unread.until(), "limit": 10000, "adjustment": "all", "feed": "sip", **({"page_token": token} if token else {})}
        url = f"https://data.alpaca.markets/v2/stocks/{urllib.parse.quote(symbol)}/bars?{urllib.parse.urlencode(q)}"
        for attempt in range(5):
            pace.wait()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                    d = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500 or attempt == 4:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 4:
                    raise
            time.sleep(15 * (attempt + 1))
        out += d.get("bars") or []
        token = d.get("next_page_token")
        if not token:
            return out


def fetch(outdir: Path, roster: set[str], threads: int, log, get=_bars) -> None:
    names = outside(members(outdir / "members.csv"), roster)
    headers, pace = lp._keys(), lp.Pace(lp.CALLS_A_MINUTE)

    def one(s: str) -> pd.DataFrame:
        b = pd.DataFrame(get(s, headers, pace))
        if b.empty:
            return pd.DataFrame(columns=["ticker", "date", *FIELDS.values()])
        return b.assign(ticker=s, date=b["t"].str[:10]).rename(columns=FIELDS)[["ticker", "date", *FIELDS.values()]]
    with ThreadPoolExecutor(threads) as pool:
        got = list(pool.map(one, names))
    pd.concat([g for g in got if len(g)], ignore_index=True).to_parquet(outdir / "bars.parquet", index=False)
    none = [n for n, g in zip(names, got) if not len(g)]
    (outdir / "bars.json").write_text(json.dumps({**archive.producer(WHY), "names": len(names), "without bars": none, "members at": (outdir / "source_commit.txt").read_text().strip()}))
    log(f"{len(names)} names outside the roster, {len(none)} without bars: {none}")


# ── every member's trade on every day ─────────────────────────────────────────

def frame(bars: pd.DataFrame, names: list[str], market: pd.DataFrame) -> pd.DataFrame:
    """The names' bars beside the funds, SPY and VIX of the engine's own download, in the engine's form."""
    own = bars[bars["ticker"].isin(names)].pivot(index="date", columns="ticker", values=list(FIELDS.values())).swaplevel(axis=1)
    own.index = pd.DatetimeIndex(own.index)
    out = own.join(market, how="outer").sort_index(axis=1)
    return out[~out.index.duplicated()]


def signals(raw: pd.DataFrame, of: dict[str, str], etfs: dict[str, str], spy: dict, etf: dict, days: list, on: dict[str, set[str]] | None) -> dict:
    """The names' signal rows. With `on` (day -> its members) each name is asked about on the days it is one alone: a day's row reads nothing
    of another's, and on a list that changes every quarter two days in three are never read."""
    from backend.backtest import engine_fast as ef
    if on is None:
        return ef._build_signal_cache(raw, of, etfs, spy, etf, days)
    out: dict = {}
    for n, sector in of.items():
        out |= ef._build_signal_cache(raw, {n: sector}, etfs, spy, etf, [d for d in days if n in on[d.isoformat()]])
    return out


def _chunk_job(names: list[str]) -> list[tuple]:
    """(name, day, score, its four parts, demo's trade, the package's exits' trade, first and last bar) for every session in the period
    with a bar, a signal and VIX under demo's limit."""
    from backend.backtest import engine_fast as ef
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import only_open, polled_peak
    from backend.backtest.exit_rules import build_ohlc_cache
    s = _SHARED
    raw = frame(s["bars"], names, s["market"])
    held = [n for n in names if n in raw.columns.get_level_values(0)]
    of = {n: s["sectors"][n] for n in held}
    funds = sorted(set(s["etf"].values()))
    days, out = s["days"], []
    with only_open(all_open=True):
        spy, etf = ef._build_spy_cache(raw, days), ef._build_etf_cache(raw, funds, days)
        pre = {"raw_data": raw, "ticker_sector": of, "sector_etf": s["etf"], "trading_days": days, "price_cache": ef._build_price_cache(raw, held, days),
               "ohlc_cache": build_ohlc_cache(raw, held), "signal_cache": signals(raw, of, s["etf"], spy, etf, days, s.get("on"))}
        P = ld.panels(pre)
    at = [d.isoformat() for d in days]
    for j, n in enumerate(P["tickers"]):
        real = raw[n]["Close"].dropna().index.strftime("%Y-%m-%d")
        has, last = set(real), real[-1]
        for i, d in enumerate(at[:-1]):
            sig = pre["signal_cache"].get((n, d))
            if sig is None or d not in has or s["vix"].get(d, 0.0) >= s["vix_max"]:
                continue
            row = [n, d, sig["signal_score"], *sig["components"][:4], last]
            with polled_peak(), lp.sells_the_same_day():
                a = ld._simulate(P, pre, i, j, s["exits"])
            with polled_peak():
                b = ld._simulate(P, pre, i, j, s["waits"])
            for r in (a, b):
                over = n in STOPPED and at[r["exit_idx"]] > last
                row += [-1.0 if over else float(r["pnl"]), r["reason"], int(r["hold"])]
            out.append((*row, float(P["close"].iat[i, j])))
    return out


COLUMNS = ["ticker", "date", "score", *dr.PARTS, "last bar", "pnl", "reason", "hold", "pnl waits", "reason waits", "hold waits", "close"]


def run_all(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    exits = {"tp": demo["take_profit_pct"], "sl": demo["stop_loss_pct"], "pl": [demo["profit_lock_trigger_pct"], demo["profit_lock_trail_pct"]], "tdays": demo["max_hold_days"]}
    waits = {"tp": pk.WAIT["take_profit_pct"], "sl": pk.WAIT["stop_loss_pct"], "pl": None, "tdays": pk.WAIT["max_hold_days"]}
    started = archive.producer(WHY)
    raw = json.loads((s30 / "runs_IS.json").read_text())
    rows, bars, of = members(outdir / "members.csv"), pd.read_parquet(outdir / "bars.parquet"), sectors(outdir / "current.csv")
    names = sorted(set(bars["ticker"]))
    for w in ("OOS", "IS"):
        path = outdir / f"trades_{w}.parquet"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        funds = [t for t in [*sorted(set(raw["sector_etf"].values())), "SPY", "^VIX"] if t in pre["raw_data"].columns.get_level_values(0)]
        market = pre["raw_data"][funds].copy()
        market.index = pd.DatetimeIndex(market.index).tz_localize(None)
        days = [d for d in pre["trading_days"] if d.isoformat() >= FROM]
        _SHARED = {"bars": bars, "market": market, "sectors": of, "etf": raw["sector_etf"], "days": days, "vix": pre["vix_cache"], "vix_max": demo["l1_eligibility_vix_max"],
                   "exits": exits, "waits": waits}
        got = [r for part in _map(_chunk_job, [names[k:k + CHUNK] for k in range(0, len(names), CHUNK)], workers) for r in part]
        d = pd.DataFrame(got, columns=COLUMNS)
        d["member"] = [t in m for t, m in zip(d["ticker"], d["date"].map({x: on(rows, x) for x in d["date"].unique()}))]
        d["left"] = ~d["ticker"].isin(rows[-1][1])
        d.to_parquet(path, index=False)
        (outdir / f"trades_{w}.json").write_text(json.dumps(started))
        log(f"{w}: {len(d)} names and days, {int(d['member'].sum())} of them members that day, {d.loc[d['member'], 'ticker'].nunique()} names")


# ── the read ──────────────────────────────────────────────────────────────────

def under_a_running_trade(d: pd.DataFrame, sessions: list[str]) -> pd.Series:
    """Whether a trade in the name bought within HELD_WITHIN sessions, on demo's exits, is still open at the close and cost at least
    what the name costs now."""
    at = {x: k for k, x in enumerate(sessions)}
    out = pd.Series(False, index=d.index)
    for _, g in d.sort_values("date").groupby("ticker", sort=False):
        k, close, ends = g["date"].map(at).to_numpy(), g["close"].to_numpy(float), g["date"].map(at).to_numpy() + g["hold"].to_numpy(int)
        hit = np.zeros(len(g), bool)
        for back in range(1, HELD_WITHIN + 1):
            if back >= len(g):
                break
            near = k[back:] - k[:-back] <= HELD_WITHIN
            hit[back:] |= near & (ends[:-back] > k[back:]) & (close[back:] <= close[:-back])
        out.loc[g.index] = hit
    return out


def order_place(d: pd.DataFrame, weights: dict[str, dict[str, float]]) -> pd.Series:
    """S30's chosen score with the weights it had for each window; NaN outside them."""
    place = d.groupby("date")[dr.KNOWN].rank(pct=True) - 0.5
    out = pd.Series(np.nan, index=d.index)
    for w, b in weights.items():
        first, last = wh.READ[w]
        here = d["date"].str[:4].between(first, last)
        out[here] = place[here].to_numpy(float) @ np.array([b[k] for k in dr.KNOWN], float)
    return out


def table(outdir: Path, s30: Path) -> tuple[pd.DataFrame, list[str]]:
    """Members outside the roster with what was known at each close, S30's weights applied."""
    raw = json.loads((s30 / "runs_IS.json").read_text())
    d = pd.concat([pd.read_parquet(outdir / f"trades_{w}.parquet") for w in ("OOS", "IS")], ignore_index=True)
    bars = pd.read_parquet(outdir / "bars.parquet", columns=["ticker", "date", "Close"])
    own = bars.pivot(index="date", columns="ticker", values="Close").pct_change(fill_method=None)
    funds = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    m = own.join(funds[[e for e in sorted(set(raw["sector_etf"].values())) if e in funds]], how="left")
    of = {t: s for t, s in sectors(outdir / "current.csv").items() if t in own.columns}
    known = dr.known_at(m, of, raw["sector_etf"])
    d = d[d["member"]].merge(known, on=["date", "ticker"], how="inner").dropna(subset=dr.KNOWN).sort_values(["date", "ticker"]).reset_index(drop=True)
    return d, sorted(own.index)


def rules(d: pd.DataFrame, sessions: list[str], weights: dict | None) -> dict:
    """The five rules on one set of names and days."""
    d = d[(d["reason"] != "END")].reset_index(drop=True)
    d = d.assign(under=under_a_running_trade(d, sessions))
    out = {"names and days": len(d), "names": int(d["ticker"].nunique()), "a trade": float(d["pnl"].mean()), "the trades": od.tail(d["pnl"].to_numpy(float))}
    out["1 no bar: over 0.60 less under"] = en.cell(en.one_side(d, d["score"] >= wh.THR), 1, d.loc[d["score"] >= wh.THR, "pnl"].to_numpy(float))
    if weights:
        e = d.assign(new=order_place(d, weights)).dropna(subset=["new"])
        out["2 the chosen order: highest fifth less lowest"] = en.cell(dr.fifths(e, "new"), 1)
        out["2 beside it, today's score"] = en.cell(dr.fifths(e, "score"), 1)
    out["3 the add: at or under a running trade, less the others"] = en.cell(en.one_side(d, d["under"]), 1, d.loc[d["under"], "pnl"].to_numpy(float))
    if "pnl waits" in d:
        w = d[d["reason waits"] != "END"]
        diff = w["pnl waits"] - w["pnl"]
        r = wh.mean_ci(diff.to_numpy(float), w["date"].str[:7].to_numpy())
        out["4 the exits that wait, less demo's"] = {**r, **od.of_trades(r, 1), "the trades": od.tail(w["pnl waits"].to_numpy(float)), "a trade": float(w["pnl waits"].mean()),
                                                    "a day held": [float(w["pnl waits"].sum() / w["hold waits"].sum()), float(w["pnl"].sum() / w["hold"].clip(lower=1).sum())]}
    out["5 the sector filter: ahead less behind"] = en.cell(en.one_side(d, d["last 5, less the sector"] > 0), 1)
    return out


def read(outdir: Path, s30: Path) -> dict:
    commits = {json.loads((outdir / f"trades_{w}.json").read_text())["commit"] for w in ("OOS", "IS")}
    if len(commits) != 1:
        raise ValueError(f"the trades were run on more than one commit: {sorted(commits)}")
    d, sessions = table(outdir, s30)
    weights = {w: b for w, b in json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"].items() if w >= "2015"}
    r, _ = dr.table(s30)
    level = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    close = np.log1p(level).fillna(0.0).cumsum().stack().rename("close")
    r = r[r["date"] >= FROM].join(close, on=["date", "ticker"])
    fetched = json.loads((outdir / "bars.json").read_text())
    return {"run at commit": commits.pop(), "names outside the roster": fetched["names"], "without bars": fetched["without bars"], "members at": fetched["members at"],
            "all": rules(d, sessions, weights), "still in the index": rules(d[~d["left"]], sessions, weights), "left it": rules(d[d["left"]], sessions, None),
            "the roster, the same years": rules(r, sorted(level.index), weights)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names, moves and weights")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--threads", type=int, default=6)
    for flag in ("fetch", "run", "read"):
        ap.add_argument(f"--{flag}", action="store_true")
    a = ap.parse_args(argv)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.fetch:
        fetch(a.outdir, set(json.loads((a.s30 / "runs_IS.json").read_text())["ticker_sector"]), a.threads, log)
    if a.run:
        run_all(a.outdir, a.s30, a.workers, log)
    if a.read:
        archive.write(a.outdir / "index_as_it_was.json", read(a.outdir, a.s30), why=WHY)
        log("index_as_it_was.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
