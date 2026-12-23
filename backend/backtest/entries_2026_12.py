"""S31: when to buy a name that is a candidate (Niclas 2026-12-23: "hitta en fördel vi kan utnyttja"; "för få [tester] på entries").

    venv/bin/python -u -m backend.backtest.entries_2026_12 OUTDIR --s30 S30DIR --trades [--workers 3]    # family D: another price
    venv/bin/python -u -m backend.backtest.entries_2026_12 OUTDIR --s30 S30DIR --fetch                   # family E: Alpaca's half-hour bars
    venv/bin/python -u -m backend.backtest.entries_2026_12 OUTDIR --s30 S30DIR --books [--workers 3]     # A and C in the whole book
    venv/bin/python -m backend.backtest.entries_2026_12 OUTDIR --s30 S30DIR --package PACKAGEDIR --read  # entries.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s31-when-to-buy-a-candidate-preregistration.md.

  A  the long winner that has just fallen, and the one that has just risen
  B  a name whose score is rising under the bar, bought then or when it has crossed
  C  ahead of its sector's fund over five sessions: half of L5's price group, and a filter the engine has and leaves off
  D  the next open, or an order resting under the signal's close
  E  the hour of the day
Every look within the same day, S30's names and days, demo's trade from 2026-12-28.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import odds_2026_12 as od
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import unread
from backend.backtest import wider_history_2026_12 as wh
from backend.backtest.exit_rules import STOP_SLIP_INTRADAY_PCT

WHY = "raw/notes/2026-12/2026-12-23-apex-s31-when-to-buy-a-candidate-preregistration.md"
THIRD = 1 / 3
FEWEST = 3                                                  # names a side of a day needs to be read
BAND, BAR = (0.45, 0.60), 0.60
RISE, OVER, QUIET, WAITS = 0.10, 5, 10, 10                  # points of score, over sessions; without another in the last; how long the other waits
UNDER = {"1 % under": 0.01, "2 % under": 0.02}
RESTS = 3                                                   # sessions an order under the price stands
OPEN = "the next open"
HOURS = ["10:00", "11:00", "12:00", "13:30", "15:00"]
CLOSE = "the close"
EVERY = 3                                                   # family E's names: the roster in the alphabet's order, each third
CHUNK = 1500
ENTRIES = (pk.BAR, pk.ORDER, pk.ADD)                         # S29's three entry parts, "all but exits" there
FILTER, FALLEN, ON_TOP = "with the sector filter", "the fallen winner first", "the entries, the fallen winner first"
BOOKS = {FILTER: ((), False), FALLEN: ((), True), ON_TOP: (ENTRIES, True)}   # arm -> (the package's parts, A1's names first)

_SHARED: dict = {}


# ── family D: another price ───────────────────────────────────────────────────

def followed(P: dict, pre: dict, i: int, j: int, entry: float, cfg: dict, first: int) -> tuple[float, str]:
    """Demo's trade in name j bought at `entry` on day i, followed from day `first` with the engine's own exits."""
    from backend.backtest import engine_fast as ef
    from backend.backtest import ladder_2026_10 as ld
    days, t, pl = P["days"], P["tickers"][j], cfg["pl"]
    trade = {"ticker": t, "sector": P["sector"][t], "entry_date": days[i], "entry_price": entry, "peak_price": entry, "shares": 1.0, "amount": 1.0,
             "signal_score": 0.0, "tp": cfg["tp"], "sl": cfg["sl"]}
    for k in range(first, len(days)):
        closed = ef._check_exits_fast([trade], pre["price_cache"], date.fromisoformat(days[k]), days[k], cfg["tp"], cfg["sl"], cfg["tdays"], None,
                                      pl[0] if pl else None, pl[1] if pl else None, ohlc_cache=pre["ohlc_cache"], **ld.PEAK)
        if closed:
            return float(closed[0]["record"]["pnl_pct"]), closed[0]["record"]["exit_reason"]
    return float(P["close"].iat[len(days) - 1, j] / entry - 1), "END"


def resting(bars: list[tuple[float, float] | None], limit: float) -> tuple[int, float] | None:
    """Which of the sessions' (open, low) fills an order at `limit`, and its price: the open when the day starts under it."""
    for k, b in enumerate(bars):
        if b is not None and b[1] <= limit:
            return k, min(b[0], limit)
    return None


def _price_job(cells: list[tuple[int, int]]) -> list[tuple]:
    """Per signal (day i's close): the trade from the next open and from an order under the close, None where nobody bought."""
    from backend.backtest.excluded_sectors_2026_12 import polled_peak
    P, pre, cfg = _SHARED["P"], _SHARED["pre"], _SHARED["exits"]
    days, bars = P["days"], pre["ohlc_cache"]
    out = []
    with polled_peak(), lp.sells_the_same_day():
        for i, j in cells:
            t, close = P["tickers"][j], float(P["close"].iat[i, j])
            ahead = [bars.get((t, d)) for d in days[i + 1:i + 1 + RESTS]]
            ahead = [(float(b.open), float(b.low)) if b is not None and b.open is not None else None for b in ahead]
            row: list = [i, j]
            row += followed(P, pre, i + 1, j, ahead[0][0], cfg, i + 1) if ahead and ahead[0] else (None, None)
            for share in UNDER.values():
                hit = resting(ahead, close * (1 - share))
                if hit is None:
                    row += (None, None)
                    continue
                k, price = i + 1 + hit[0], hit[1]
                if ahead[hit[0]][1] <= price * (1 - cfg["sl"]):          # the same day's low is under the stop: it is taken as sold there
                    row += ((1 - cfg["sl"]) * (1 - STOP_SLIP_INTRADAY_PCT) - 1, "SL")
                else:
                    row += followed(P, pre, k, j, price, cfg, k + 1)
            out.append(tuple(row))
    return out


def run_trades(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    demo, _ = rb.files()
    exits = {"tp": demo["take_profit_pct"], "sl": demo["stop_loss_pct"], "pl": [demo["profit_lock_trigger_pct"], demo["profit_lock_trail_pct"]], "tdays": demo["max_hold_days"]}
    started = archive.producer(WHY)
    for w in wh.RUNS:
        path = outdir / f"prices_{w}.parquet"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        with only_open(all_open=True):
            P = ld.panels(pre)
        _SHARED = {"pre": pre, "P": P, "exits": exits}
        d = pd.read_parquet(s30 / f"names_{w}.parquet", columns=["date", "ticker"])
        di, dj = {x: i for i, x in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
        cells = [(di[x], dj[t]) for x, t in zip(d["date"], d["ticker"])]
        got = {r[:2]: r[2:] for part in _map(_price_job, [cells[k:k + CHUNK] for k in range(0, len(cells), CHUNK)], workers) for r in part}
        names = [c for how in (OPEN, *UNDER) for c in (f"pnl {how}", f"reason {how}")]
        d[names] = [got[c] for c in cells]
        d.to_parquet(path, index=False)
        (outdir / f"prices_{w}.json").write_text(json.dumps(started))
        log(f"{w}: {len(d)} signals, {d['pnl 1 % under'].notna().mean():.0%} met 1 % under, {d['pnl 2 % under'].notna().mean():.0%} met 2 %")


# ── family E: the hour ────────────────────────────────────────────────────────

def page(symbol: str, token: str | None, headers: dict, pace: lp.Pace) -> dict:
    """One page of a name's half-hour bars since 2016 (Alpaca, read only). A page holds the minutes of about nineteen sessions whatever
    the bar's length or the number of names (measured 2026-12-23), which is why family E reads every EVERY-th name."""
    q = {"timeframe": "30Min", "start": lp.FIRST, "end": unread.until(), "limit": 10000, "adjustment": "all", "feed": "sip"}
    if token:
        q["page_token"] = token
    url = f"https://data.alpaca.markets/v2/stocks/{urllib.parse.quote(symbol)}/bars?{urllib.parse.urlencode(q)}"
    for attempt in range(5):
        pace.wait()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=90) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or attempt == 4:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 4:
                raise
        time.sleep(15 * (attempt + 1))
    raise RuntimeError("unreachable")


def hours_of(bars: list[dict]) -> list[dict]:
    """Per day of one name: the price at each hour (that bar's open) and at the close, over the day's mean price. A day with a missing
    half hour is left out."""
    by_day: dict[str, dict[str, tuple[float, float]]] = {}
    for t, o, _, _, c in lp.regular(bars):
        by_day.setdefault(t[:10], {})[t[11:]] = (o, c)
    out = []
    for d, x in by_day.items():
        if len(x) != 13:
            continue
        mean = float(np.mean([(o + c) / 2 for o, c in x.values()]))
        out.append({"date": d, **{h: x[h][0] / mean - 1 for h in HOURS}, CLOSE: x["15:30"][1] / mean - 1})
    return out


def run_fetch(outdir: Path, s30: Path, threads: int, log, get=page) -> None:
    raw = json.loads((s30 / "runs_IS.json").read_text())
    headers, pace = lp._keys(), lp.Pace(lp.CALLS_A_MINUTE)
    (outdir / "hours.json").write_text(json.dumps(archive.producer(WHY)))

    def one(name: str) -> tuple[str, int]:
        path = outdir / f"hours_{name}.parquet"
        if path.exists():
            return name, 0
        bars, token = [], None
        while True:
            d = get(name.replace("-", "."), token, headers, pace)
            bars += d.get("bars") or []
            token = d.get("next_page_token")
            if token is None:
                break
        rows = [{"ticker": name, **r} for r in hours_of(bars)]
        pd.DataFrame(rows, columns=["ticker", "date", *HOURS, CLOSE]).to_parquet(path, index=False)
        return name, len(rows)
    with ThreadPoolExecutor(threads) as pool:
        for n, (name, days) in enumerate(pool.map(one, sorted(raw["ticker_sector"])[::EVERY]), 1):
            if n % 5 == 0 or not days:
                log(f"{n} names; {name}: {days} days")


# ── A and C in the whole book ─────────────────────────────────────────────────

def fallen_winners(d: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """(the highest third of the year and the lowest of the month, the highest third of both), within the day."""
    year = (d["2 to 6 months"] + d["7 to 12 months"]).groupby(d["date"]).rank(pct=True)
    month = d["last 21"].groupby(d["date"]).rank(pct=True)
    return (year > 1 - THIRD) & (month <= THIRD), (year > 1 - THIRD) & (month > 1 - THIRD)


def fallen_first(d: pd.DataFrame, then: dict[tuple[str, str], float]) -> dict[tuple[str, str], float]:
    """(name, day) -> a place from 0 to 1: A1's names in the upper half, each half in the order of `then` and, where that says nothing,
    of today's score."""
    fell, _ = fallen_winners(d)
    today = d.groupby("date")["score"].rank(pct=True)
    keys = list(zip(d["ticker"], d["date"], strict=True))
    return {k: (float(f) + then.get(k, float(s))) / 2 for k, f, s in zip(keys, fell, today)}


def _book_job(job: tuple[str, int]) -> dict:
    from contextlib import nullcontext

    from backend.backtest.excluded_sectors_2026_12 import only_open
    arm, draw = job
    s, (parts, fallen) = _SHARED, BOOKS[arm]
    _, regime, way, opened = ds.ARMS[ds.MONDAY]
    cfg = pk.values(parts, s["window"], s["demo"])
    place = s["place"][arm]
    with only_open(*opened), pk.ordered_by(place, cfg) if fallen else nullcontext():
        got = rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), ds.CHANCE, draw, begin=ds.DEMO_DOLLARS, add="down" if pk.ADD in parts else None,
                         engine={"l2_risk_overflow_step": math.inf, "use_leading_rs": arm == FILTER})
    b = got["book"]
    return {"arm": arm, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()),
            "trade": [[round(float(p), 5), int(h)] for (*_, p, h), (*_, why) in zip(got["log"], got["exits"]) if why != "END_OF_BACKTEST"]}


def run_books(outdir: Path, s30: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started = archive.producer(WHY)
    d, _ = dr.table(s30, unfinished=True)
    chosen = pk.order_scores(s30)
    places = {FILTER: None, FALLEN: fallen_first(d, {}), ON_TOP: fallen_first(d, chosen)}
    for w, (a, b) in wh.RUNS.items():
        path = outdir / f"books_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        here = {k: {x: v for x, v in p.items() if a <= x[1] <= b} if p else None for k, p in places.items()}
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "demo": demo, "window": w, "place": here}
        rows = list(_map(_book_job, [(arm, n) for arm in BOOKS for n in rb.DRAWS], workers))
        path.write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books")


def books(outdir: Path, package: Path) -> dict:
    """The three arms against demo from Monday, and the last against S29's three entry parts, on S29's own draws."""
    raw = {w: json.loads((outdir / f"books_{w}.json").read_text()) for w in wh.RUNS}
    theirs = {w: json.loads((package / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the books were run on more than one commit: {sorted(commits)}")
    own, three = next(iter(pk.ACCOUNTS)), f"all but {pk.EXITS}"
    runs = {w: [*raw[w]["books"], *(r for r in theirs[w]["books"] if r["account"] == own and r["arm"] in (pk.REF, three))] for w in wh.RUNS}
    out: dict = {"run at commit": commits.pop(), "S29's books at": theirs["IS"]["producer"]["commit"]}
    for arm, bases in {FILTER: (pk.REF,), FALLEN: (pk.REF,), ON_TOP: (pk.REF, three)}.items():
        out[arm] = {**pk.shape([r for rows in runs.values() for r in rows if r["arm"] == arm]),
                    **{f"against {b}": {**od.of_books(runs, arm, b), "lead at an equal swing by window": pk.lead_at_even_swing(runs, arm, b)} for b in bases}}
    return out


# ── the reads ─────────────────────────────────────────────────────────────────

def one_side(d: pd.DataFrame, chosen: pd.Series, other: pd.Series | None = None, value: str = "pnl") -> pd.Series:
    """Per day the mean trade of the chosen names less that of the others; days with FEWEST on each side."""
    other = ~chosen if other is None else other
    a, b = (d[m].groupby("date")[value].agg(["mean", "size"]) for m in (chosen, other))
    both = a.join(b, lsuffix=" a", rsuffix=" b", how="inner")
    both = both[(both["size a"] >= FEWEST) & (both["size b"] >= FEWEST)]
    return (both["mean a"] - both["mean b"]).rename("lead")


def cell(diff: pd.Series, family: int, own: np.ndarray | None = None) -> dict:
    """A same-day difference with its odds, and the chosen trades' losing side."""
    if not len(diff):
        return {"days": 0}                                                  # no day held FEWEST on each side
    r = co._daily(diff)
    return {**r, **od.of_trades(r, family), "days": len(diff), **({"the trades": {**od.tail(own), "a trade": float(np.mean(own))}} if own is not None else {})}


def long_and_short(d: pd.DataFrame) -> dict:
    """A: thirds of the day by the year but its last month, and by the last 21 sessions."""
    fell, rose = fallen_winners(d)
    return {"the long winner that has just fallen": cell(one_side(d, fell), 2, d.loc[fell, "pnl"].to_numpy()),
            "the long winner that has just risen": cell(one_side(d, rose), 2, d.loc[rose, "pnl"].to_numpy())}


def rising(score: pd.DataFrame) -> pd.DataFrame:
    """Sessions x names: the first day a score stands in the band, RISE over where it stood OVER sessions before, with no such day in the
    QUIET sessions before."""
    now = (score >= BAND[0]) & (score < BAND[1]) & (score - score.shift(OVER) >= RISE)
    lately = now.astype(float).rolling(QUIET, min_periods=1).max().shift(1).fillna(0.0) > 0
    return now & ~lately


def first_over(score: pd.DataFrame) -> pd.DataFrame:
    """Sessions x names: how many sessions ahead the first close at the bar lies, NaN when none within WAITS."""
    out = pd.DataFrame(np.nan, index=score.index, columns=score.columns)
    for k in range(WAITS, 0, -1):
        out = out.mask(score.shift(-k) >= BAR, float(k))
    return out


def early(d: pd.DataFrame, sessions: list[str]) -> dict:
    """B: rising names against the band's others, and the early trade against the one that waits for the bar."""
    score = d.pivot(index="date", columns="ticker", values="score").reindex(pd.Index(sessions, name="date"))
    up = rising(score).stack().rename("up")
    d = d.join(up, on=["date", "ticker"])
    band = (d["score"] >= BAND[0]) & (d["score"] < BAND[1])
    out = {"rising, less the others in the band": cell(one_side(d, band & d["up"], band & ~d["up"].astype(bool)), 2, d.loc[band & d["up"], "pnl"].to_numpy())}
    ahead = first_over(score).stack().rename("ahead")
    e = d[band & d["up"]].join(ahead, on=["date", "ticker"])
    at = {x: k for k, x in enumerate(sessions)}
    pnl = d.set_index(["date", "ticker"])["pnl"].to_dict()
    e["late"] = [pnl.get((sessions[at[x] + int(k)], t), np.nan) if np.isfinite(k) else np.nan for x, t, k in zip(e["date"], e["ticker"], e["ahead"])]
    crossed = e[e["late"].notna()]
    months = crossed["date"].str[:7].to_numpy()
    pair = wh.mean_ci((crossed["pnl"] - crossed["late"]).to_numpy(float), months)
    whole = wh.mean_ci((e["pnl"] - e["late"].fillna(0.0)).to_numpy(float), e["date"].str[:7].to_numpy())
    out["early less waiting, the names that crossed"] = {**pair, **od.of_trades(pair, 2)}
    out["early less waiting, every signal"] = {**whole, **od.of_trades(whole, 2)}
    out["signals"] = {"n": len(e), "crossed within ten sessions": float(e["late"].notna().mean()), "early": float(e["pnl"].mean()),
                      "late, where it crossed": float(crossed["late"].mean()), "early, where it crossed": float(crossed["pnl"].mean()),
                      "early, where it never crossed": float(e.loc[e["late"].isna(), "pnl"].mean())}
    return out


def ahead_of_sector(d: pd.DataFrame) -> dict:
    """C: ahead of its sector's fund over five sessions, less behind it."""
    ahead = d["last 5, less the sector"] > 0
    return {**cell(one_side(d, ahead), 1, d.loc[ahead, "pnl"].to_numpy()), "stopped": {**od.tail(d.loc[~ahead, "pnl"].to_numpy()), "a trade": float(d.loc[~ahead, "pnl"].mean())}}


def prices(outdir: Path, d: pd.DataFrame) -> dict:
    """D: another price for the same signal, per trade made and per signal with the money idle where none was."""
    p = pd.concat([pd.read_parquet(outdir / f"prices_{w}.parquet") for w in wh.RUNS], ignore_index=True)
    e = d[["date", "ticker", "pnl", "score"]].merge(p, on=["date", "ticker"], validate="one_to_one")
    months = e["date"].str[:7].to_numpy()
    out = {}
    for how in (OPEN, *UNDER):
        x, cut = e[f"pnl {how}"].astype(float), e[f"reason {how}"] == "END"
        x = x.where(~cut)
        made = (x.notna() & ~cut).to_numpy()
        same = wh.mean_ci((x - e["pnl"])[made].to_numpy(float), months[made])
        read = (~cut).to_numpy()
        idle = wh.mean_ci((x.fillna(0.0) - e["pnl"])[read].to_numpy(float), months[read])
        out[how] = {"met": float(made.mean()), "a trade": float(x[made].mean()), "the same signals at the close": float(e.loc[made, "pnl"].mean()),
                    "the signals that were not met, at the close": float(e.loc[~made & read, "pnl"].mean()) if (~made & read).any() else None,
                    "per trade": {**same, **od.of_trades(same, 3)}, "per signal": {**idle, **od.of_trades(idle, 3)}, "the trades": od.tail(x[made].to_numpy(float))}
    return out


def hour(outdir: Path, d: pd.DataFrame, sessions: list[str]) -> dict:
    """E: the price at each hour over the day's mean, the session after a signal; cheaper is under zero."""
    h = pd.concat([pd.read_parquet(p) for p in sorted(outdir.glob("hours_*.parquet"))], ignore_index=True)
    after = dict(pairwise(sessions))
    s = d[["date", "ticker", "score"]].assign(date=d["date"].map(after)).dropna(subset=["date"])
    e = s.merge(h, on=["date", "ticker"], how="inner")
    out: dict = {"names and days": len(e), "from": str(e["date"].min())}
    for who, g in (("every name", e), ("over the bar", e[e["score"] >= BAR])):
        cells = {}
        for c in (*HOURS, CLOSE):
            r = co._daily(-g.groupby("date")[c].mean())                        # cheaper than the day's mean is a gain
            cells[c] = {**r, **od.of_trades(r, len(HOURS) + 1)}
        out[who] = cells
    return out


def read(outdir: Path, s30: Path, package: Path | None = None) -> dict:
    d, raw = dr.table(s30)
    sessions = sorted({x for w in wh.RUNS for x in pd.read_parquet(s30 / f"moves_{w}.parquet").index})
    out = {"names and days": len(d), "S30's commit": raw["IS"]["producer"]["commit"], "A": long_and_short(d), "B": early(d, sessions), "C": ahead_of_sector(d)}
    if all((outdir / f"prices_{w}.parquet").exists() for w in wh.RUNS):
        commits = {json.loads((outdir / f"prices_{w}.json").read_text())["commit"] for w in wh.RUNS}
        if len(commits) != 1:
            raise ValueError(f"the prices were run on more than one commit: {sorted(commits)}")
        out["D"] = {"run at commit": commits.pop(), **prices(outdir, d)}
    if list(outdir.glob("hours_*.parquet")):
        out["E"] = hour(outdir, d, sessions)
    if package is not None and all((outdir / f"books_{w}.json").exists() for w in wh.RUNS):
        out["the books"] = books(outdir, package)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names and moves")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--package", type=Path, help="S29's stored books, to read A and C in the whole book against")
    for flag in ("trades", "fetch", "books", "read"):
        ap.add_argument(f"--{flag}", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.trades:
        run_trades(a.outdir, a.s30, a.workers, log)
    if a.fetch:
        run_fetch(a.outdir, a.s30, a.workers, log)
    if a.books:
        run_books(a.outdir, a.s30, a.workers, log)
    if a.read:
        archive.write(a.outdir / "entries.json", read(a.outdir, a.s30, a.package), why=WHY)
        log("entries.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
