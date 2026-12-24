"""The profit lock on real five-minute prices, 2016 to 2026 (Niclas 2026-12-22: "resultatet kan bero på hur dagens högsta kurs
modelleras, vad betyder detta? Se över modellen, kontrollera vad som kan förbättras").

    venv/bin/python -u -m backend.backtest.lock_path_2026_12 OUTDIR --trades [--workers 3]   # the entries that arm, and the daily models
    venv/bin/python -u -m backend.backtest.lock_path_2026_12 OUTDIR --fetch [--threads 4]    # their five-minute bars (Alpaca, read only)
    venv/bin/python -m backend.backtest.lock_path_2026_12 OUTDIR --read                      # lock_path.json

Pre-registered before any run: vault raw/notes/2026-12/2026-12-22-apex-improvement-and-noise-defined-five-cells-preregistration.md, cell P.

The three daily peak models raise the stop at the end of the bar (EXIT_PARITY.md R4), so none of them can sell on the day the
lock arms. Live polls every fifth minute and rests its stop at the polled peak less the trail, so it can. Here the same entries
run through the real path. `sells_the_same_day` gives the daily engine that sale in two forms: where the bar proves it, and as
often as the real prices show it.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from backend.backtest import unread
from backend.backtest import wider_history_2026_12 as wh
from backend.backtest.exit_rules import STOP_SLIP_GAP_PCT, STOP_SLIP_INTRADAY_PCT

PREREG = "vault raw/notes/2026-12/2026-12-22-apex-improvement-and-noise-defined-five-cells-preregistration.md"
ROWS = Path("/home/promenix/apex-battery/wider-2026-12-22")            # the stored entries of the wider-history cells
FIRST = "2016-01-04"                                                   # Alpaca's first day of history
WINDOWS = {"2016-2018": ("2016", "2018"), "2019-2022": ("2019", "2022"), "2023-2026": ("2023", "2026")}
LOCKS = {"lock 4/1": [0.04, 0.01], "lock 4/2": [0.04, 0.02]}
MODELS = {"same day": True, "as live": False}                          # the daily models beside the stored one: proved_only
# What the five-minute prices show on the day the lock arms (measured 2026-12-22 on 7,776 trades from 2016, cell P): the share
# sold by the close, by how far over its stop the day closed; the share sold on the way to a target reached that day, by
# whether the day opened over the trigger; and their price over the least the lock can sell for.
SOLD_BY_CLOSE = [[0.0, 0.88], [0.25, 0.91], [0.50, 0.58], [0.75, 0.42], [1.0, 0.23], [99.0, 0.13]]
SOLD_BEFORE_TARGET = {"opened over": 0.06, "opened under": 0.23}
SOLD_ON_THE_WAY = 0.0094
MEASURED_TRAIL = 0.01                                                  # the trail those three were measured on
MEASURED_TRIGGER = 0.04                                                # and where the lock began
MEASURED_TARGET = 0.06                                                 # and the target
PART = 200                                                             # trades a saved part holds: what a stopped fetch loses
CALLS_A_MINUTE = 185                                                   # Alpaca's free limit is 200
NY = ZoneInfo("America/New_York")

_SHARED: dict = {}
_BEYOND: list[str] = []                                                # why the model is asked outside what it was measured on, while it is


# ── the entries and the daily models ──────────────────────────────────────────

@contextmanager
def beyond_the_measured(why: str):
    """Lets `sells_the_same_day` answer for another target or another beginning than it was measured on, for this block. It is too kind to
    a target further off: of the trades it lets reach 6 % some 76 of 100 do on real five-minute prices, of 10 % 54, of 12 % 46 (measured
    2026-12-24 on 5,912 trades, target_path_2026_12). A lead found this way is asked on real prices before anybody hears of it: 10 % by 20
    sessions read +1.7 % a year at 100 of 100 by the model, on names and years it was not chosen on, and nothing on real prices."""
    _BEYOND.append(why)
    try:
        yield
    finally:
        _BEYOND.pop()


def _polled_stop(trade: dict, trigger: float, trail: float) -> float | None:
    """The stop resting under the trade's polled peak, as a share of the entry; None before the lock has armed."""
    entry, peak = trade["entry_price"], trade["peak_price"]
    return None if (peak - entry) / entry < trigger else peak * (1 - trail) / entry


def _draw(ticker: str, day: str) -> float:
    """A number in [0, 1) that is the same for a name and a day in every run."""
    return zlib.crc32(f"{ticker}|{day}".encode()) / 2 ** 32


def chance_sold(over: float) -> float:
    """How often the lock had sold by the close, by how far over its stop the day closed (points of the entry price)."""
    return next(p for edge, p in SOLD_BY_CLOSE if over <= edge)


def modelled() -> list[tuple[str, str]]:
    """The (model, lock) pairs that can be read: "as live" is measured on the 1 % trail and says nothing of another."""
    return [(m, k) for m, proved_only in MODELS.items() for k, (_, trail) in LOCKS.items() if proved_only or trail == MEASURED_TRAIL]


@contextmanager
def sells_the_same_day(proved_only: bool = False):
    """engine_fast with the lock's sale on the day its peak is made, for this block. `_simulate` and `run` both reach it
    through the module.
    `proved_only`: only where the bar proves it, a close at or under the trail. That is the lock at its kindest, since the days
    that dipped and came back are left out.
    Otherwise as the five-minute prices show: on a day that left the trade open, with the chance its close gives; and some
    of the trades that reach their target were sold on the way there."""
    from backend.backtest import engine_fast as ef
    plain = ef._check_exits_fast

    def record(t: dict, day: str, pnl: float, calendar: bool) -> dict:
        return {"_trade": t, "record": ef.TradeRecord(
            ticker=t["ticker"], sector=t["sector"], entry_date=t["entry_date"], exit_date=day, entry_price=t["entry_price"],
            exit_price=round(t["entry_price"] * (1 + pnl), 4), shares=t["shares"], amount=t["amount"], pnl=round(t["amount"] * pnl, 2),
            pnl_pct=round(pnl, 4), outcome="WIN" if pnl >= 0 else "LOSS", exit_reason="TSL", signal_score=t["signal_score"],
            days_held=ef._trading_days_count(t["entry_date"], day, calendar))}

    def checked(open_trades, price_cache, today, today_str, tp, sl, tdays, trailing=None, trigger=None, trail=None, **kw):
        before = {id(t): t.get("peak_price", t["entry_price"]) / t["entry_price"] - 1 for t in open_trades}
        closed = plain(open_trades, price_cache, today, today_str, tp, sl, tdays, trailing, trigger, trail, **kw)
        if not (trigger and trail):
            return closed
        if not proved_only and trail != MEASURED_TRAIL:
            raise ValueError(f"the chances are measured on a trail of {MEASURED_TRAIL:.0%}, not {trail:.0%}")
        if not proved_only and not _BEYOND and (abs(tp - MEASURED_TARGET) > 1e-9 or abs(trigger - MEASURED_TRIGGER) > 1e-9):
            raise ValueError(f"the chances are measured on a target of {MEASURED_TARGET:.0%} and a lock from {MEASURED_TRIGGER:.0%}, not {tp:.0%} and {trigger:.0%}: "
                             f"beyond_the_measured says why, and what it finds is asked on real prices (target_path_2026_12)")
        calendar, bars = kw.get("session_calendar", True), kw.get("ohlc_cache") or {}
        gone = {id(c["_trade"]) for c in closed}
        for n, c in enumerate(closed):
            t, bar = c["_trade"], bars.get((c["_trade"]["ticker"], today_str))
            if proved_only or c["record"]["exit_reason"] != "TP" or before[id(t)] >= trigger or bar is None or bar.open is None:
                continue
            if _draw(t["ticker"], today_str) < SOLD_BEFORE_TARGET["opened over" if bar.open >= t["entry_price"] * (1 + trigger) else "opened under"]:
                closed[n] = record(t, today_str, trigger - trail + SOLD_ON_THE_WAY, calendar)
        for t in open_trades:
            close, stop = price_cache.get((t["ticker"], today_str)), _polled_stop(t, trigger, trail)
            if id(t) in gone or close is None or stop is None or t["peak_price"] / t["entry_price"] - 1 <= before[id(t)]:
                continue                                                    # no new peak: the stop that rested all day decides
            over = 100 * (close / t["entry_price"] - stop)
            if over <= 0 if proved_only else _draw(t["ticker"], today_str) < chance_sold(over):
                closed.append(record(t, today_str, stop * (1 - STOP_SLIP_INTRADAY_PCT) - 1, calendar))
        return closed
    ef._check_exits_fast = checked
    try:
        yield
    finally:
        ef._check_exits_fast = plain


def _model_job(cells: list[tuple[int, int]]) -> list[tuple]:
    from backend.backtest.excluded_sectors_2026_12 import polled_peak
    P, pre = _SHARED["P"], _SHARED["pre"]
    out: list[tuple] = [(i, j) for i, j in cells]
    for model, lock in modelled():
        with polled_peak() as ld, sells_the_same_day(MODELS[model]):
            for n, (i, j) in enumerate(cells):
                r = ld._simulate(P, pre, i, j, {**wh.BASE, "pl": LOCKS[lock]})
                out[n] += (r["pnl"], r["reason"], r["hold"])
    return out


def arming_day(high: np.ndarray, i: int, last: int, entry: float, trigger: float) -> int | None:
    """The first session after the entry, up to `last`, whose high reached the trigger."""
    up = np.flatnonzero(high[i + 1:last + 1] >= entry * (1 + trigger) - 1e-9)
    return int(i + 1 + up[0]) if len(up) else None


def run_trades(w: str, outdir: Path, workers: int, log) -> None:
    """The stored entries of one window with the same-day model beside the stored ones, and where each one arms."""
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.engine_fast import precompute
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    coverage.CENSUS_DIR = outdir / "coverage"
    with wh.caches_in(ROWS / "cache" if w in wh.OLD else None), only_open(all_open=True):
        pre = precompute(*wh.RUNS[w])
        P = ld.panels(pre)
    _SHARED = {"pre": pre, "P": P}
    keep = ["date", "ticker", "sector", "entry", "entry_regime", "pnl_base", "reason_base", "hold_base",
            *(f"{k}_{a}" for a in ("no lock", "lock 4/2 %") for k in ("pnl", "reason", "exit", "hold"))]
    df = pd.read_parquet(ROWS / f"rows_{w}.parquet", columns=keep)
    df = df[df["entry"] | df["entry_regime"]].reset_index(drop=True)
    di, dj = {d: i for i, d in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
    cells = [(di[d], dj[t]) for d, t in zip(df["date"], df["ticker"])]
    got = {(i, j): rest for part in _map(_model_job, [cells[k:k + 2000] for k in range(0, len(cells), 2000)], workers) for i, j, *rest in part}
    names = [f"{model} {lock}|{field}" for model, lock in modelled() for field in ("pnl", "reason", "hold")]
    for n, name in enumerate(names):
        df[name] = [got[c][n] for c in cells]
    high = P["high"].to_numpy(float)
    trigger = LOCKS["lock 4/1"][0]
    df["entry_price"] = [float(P["close"].iat[i, j]) for i, j in cells]
    arms = [arming_day(high[:, j], i, di[x], float(P["close"].iat[i, j]), trigger) for (i, j), x in zip(cells, df["exit_no lock"])]
    df["arm"] = [P["days"][a] if a is not None else None for a in arms]
    df["arm_close"] = [float(P["close"].iat[a, j]) if a is not None else np.nan for a, (_, j) in zip(arms, cells)]
    df["arm_high"] = [float(high[a, j]) if a is not None else np.nan for a, (_, j) in zip(arms, cells)]
    df.to_parquet(outdir / f"trades_{w}.parquet", index=False)
    log(f"{w}: {len(df)} entries, {int(df['arm'].notna().sum())} reached the trigger")


# ── the five-minute path ──────────────────────────────────────────────────────

class Pace:
    """At most `per_minute` calls a minute over every thread."""

    def __init__(self, per_minute: int):
        self.gap, self.next, self.lock = 60 / per_minute, 0.0, threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(max(0.0, at - now))


def regular(bars: list[dict]) -> list[tuple[str, float, float, float, float]]:
    """(New York time, open, high, low, close) of the bars inside the regular session, 09:30 to 16:00."""
    out = []
    for b in bars:
        t = datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(NY)
        if "09:30" <= t.strftime("%H:%M") < "16:00":
            out.append((t.strftime("%Y-%m-%d %H:%M"), float(b["o"]), float(b["h"]), float(b["l"]), float(b["c"])))
    return out


def replay(bars: list[tuple], entry: float, lock: list[float], tp: float, sl: float) -> dict | None:
    """The first exit on the path with the lock as live runs it: before each bar the stop rests at the fixed stop or, once
    a poll has seen the trigger, at the highest polled price less the trail; the poll is the bar's close. None: still open."""
    trigger, trail = lock
    peak, fixed, target, day = entry, entry * (1 - sl), entry * (1 + tp), None
    for n, (t, o, h, low, c) in enumerate(bars):
        armed = peak >= entry * (1 + trigger)
        stop = max(fixed, peak * (1 - trail)) if armed else fixed
        first_of_day, day = t[:10] != day, t[:10]
        if o <= stop or low <= stop:
            gap = o <= stop
            slip = STOP_SLIP_GAP_PCT if gap and first_of_day else STOP_SLIP_INTRADAY_PCT
            fill = max((o if gap else stop) * (1 - slip), low)
            return {"pnl": fill / entry - 1, "reason": "TSL" if armed and stop > fixed else "SL", "at": t, "bars": n + 1}
        if h >= target:
            return {"pnl": max(o, target) / entry - 1, "reason": "TP", "at": t, "bars": n + 1}
        peak = max(peak, c)
    return None


def scale(bars: list[tuple], factor: float) -> list[tuple]:
    return [(t, o * factor, h * factor, low * factor, c * factor) for t, o, h, low, c in bars]


def _keys() -> dict:
    from backend.config import ALPACA_API_KEY, ALPACA_SECRET_KEY
    return {"APCA-API-KEY-ID": ALPACA_API_KEY, "APCA-API-SECRET-KEY": ALPACA_SECRET_KEY}


def _page(symbol: str, start: str, end: str, token: str | None, headers: dict, pace: Pace) -> dict:
    """One page of five-minute bars; a full minute's rest and a new try on a refusal for pace or a broken line."""
    unread.refuse(end, f"{symbol}'s five-minute bars")
    q = {"timeframe": "5Min", "start": start, "end": end, "limit": 10000, "adjustment": "all", "feed": "sip"}
    if token:
        q["page_token"] = token
    url = f"https://data.alpaca.markets/v2/stocks/{urllib.parse.quote(symbol)}/bars?{urllib.parse.urlencode(q)}"
    for attempt in range(5):
        pace.wait()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or attempt == 4:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 4:
                raise
        time.sleep(15 * (attempt + 1))
    raise RuntimeError("unreachable")


def path_of(row: dict, headers: dict, pace: Pace, page=_page) -> dict:
    """One trade's real exits under both locks, from the day it arms. Pages are read until both locks have sold or the
    trade's own exit day without a lock has passed."""
    zero = datetime.fromisoformat(f"{row['arm']}T09:30:00").replace(tzinfo=NY)
    end = datetime.fromisoformat(f"{row['exit_no lock']}T16:00:00").replace(tzinfo=NY)
    symbol, token, raw = row["ticker"].replace("-", "."), None, []
    out = {k: row[k] for k in ("ticker", "date", "arm", "exit_no lock")}
    while True:
        d = page(symbol, zero.isoformat(), end.isoformat(), token, headers, pace)
        raw += regular(d.get("bars") or [])
        token = d.get("next_page_token")
        first = [b for b in raw if b[0][:10] == row["arm"]]
        whole = token is None or (raw and raw[-1][0][:10] > row["arm"])
        if not first and token is None:
            return {**out, "note": "no bars"}
        if first and whole:
            factor = row["arm_close"] / first[-1][4]
            bars = scale(raw, factor)
            got = {k: replay(bars, row["entry_price"], lock, wh.BASE["tp"], wh.BASE["sl"]) for k, lock in LOCKS.items()}
            if token is None or all(got.values()):
                break
    out.update(factor=factor, bars=len(raw), high_gap=max(b[2] for b in first) * factor / row["arm_high"] - 1, note="")
    for k, g in got.items():
        out.update({f"{k}|pnl": g["pnl"] if g else row["pnl_no lock"], f"{k}|reason": g["reason"] if g else "as no lock",
                    f"{k}|at": g["at"] if g else None})
    return out


def armed_trades(outdir: Path) -> pd.DataFrame:
    df = pd.concat([pd.read_parquet(outdir / f"trades_{w}.parquet") for w in ("OOS", "IS")], ignore_index=True)
    df = df[(df["date"] >= FIRST) & df["arm"].notna() & (df["reason_no lock"] != "END")]
    return df.sort_values(["ticker", "date"]).reset_index(drop=True)


def run_fetch(outdir: Path, threads: int, log) -> None:
    df, headers, pace = armed_trades(outdir), _keys(), Pace(CALLS_A_MINUTE)
    parts = [df.iloc[k:k + PART] for k in range(0, len(df), PART)]
    log(f"{len(df)} armed trades in {len(parts)} parts")
    for n, part in enumerate(parts):
        path = outdir / f"path_{n:03d}.parquet"
        if path.exists():
            continue
        with ThreadPoolExecutor(threads) as pool:
            rows = list(pool.map(lambda r: path_of(r, headers, pace), part.to_dict("records")))
        pd.DataFrame(rows).to_parquet(path, index=False)
        log(f"{path.name}: {len(rows)} trades, {sum(r['note'] == 'no bars' for r in rows)} without bars")


# ── the read ──────────────────────────────────────────────────────────────────

def _compare(d: pd.Series, dates: pd.Series) -> dict:
    """A mean difference per trade, in points, with the month draws and the three windows."""
    r = wh.mean_ci(d.to_numpy(float), dates.str[:7].to_numpy())
    y = dates.str[:4]
    r["windows"] = {w: float(d[(y >= a) & (y <= b)].mean()) for w, (a, b) in WINDOWS.items() if ((y >= a) & (y <= b)).any()}
    return r


def verdict(r: dict) -> str:
    """The note's table: sure in every window, better but not sure, or not better."""
    if r["p_better"] <= wh.ALPHA and all(v > 0 for v in r["windows"].values()):
        return "R222's premise stands"
    return "better, not sure" if r["mean"] > 0 else "not better: R222's recommendation is withdrawn"


def read(outdir: Path) -> dict:
    every = pd.concat([pd.read_parquet(outdir / f"trades_{w}.parquet").assign(run=w) for w in wh.RUNS], ignore_index=True)
    every = every[(every["reason_no lock"] != "END") & (every["reason_base"] != "END")]
    paths = pd.concat([pd.read_parquet(p) for p in sorted(outdir.glob("path_*.parquet"))], ignore_index=True)
    usable = paths[(paths["note"] == "") & (paths["high_gap"].abs() <= 0.01)]
    df = every[every["date"] >= FIRST].merge(usable.drop(columns=["arm", "exit_no lock", "note"]), on=["ticker", "date"], how="left")
    known = df["arm"].isna() | df["factor"].notna()
    out = {"prereg": PREREG, "entries": len(df), "armed": int(df["arm"].notna().sum()), "paths": len(paths), "no_bars": int((paths["note"] == "no bars").sum()),
           "unlike_the_daily_high": int((paths["high_gap"].abs() > 0.01).sum()), "read": {}}
    df = df[known].copy()
    for k in LOCKS:
        df[f"{k}|pnl"] = df[f"{k}|pnl"].fillna(df["pnl_no lock"])         # never armed: the same trade without a lock
    stored = {"lock 4/1": "pnl_base", "lock 4/2": "pnl_lock 4/2 %"}
    for mask in ("entry", "entry_regime"):
        e = df[df[mask]]
        cell = {"trades": len(e)}
        for k in LOCKS:
            cell[f"no lock less {k}, real path"] = _compare(e["pnl_no lock"] - e[f"{k}|pnl"], e["date"])
            cell[f"no lock less {k}, daily model"] = _compare(e["pnl_no lock"] - e[stored[k]], e["date"])
            read_by = [m for m, lock in modelled() if lock == k]
            for m in read_by:
                cell[f"no lock less {k}, {m} model"] = _compare(e["pnl_no lock"] - e[f"{m} {k}|pnl"], e["date"])
            real = e[f"{k}|pnl"]
            cell[f"{k}, error against the real path"] = {m: {"mean": float((e[c] - real).mean()), "typical": float((e[c] - real).abs().mean())}
                                                         for m, c in (("daily", stored[k]), *((m, f"{m} {k}|pnl") for m in read_by))}
            if "as live" in read_by:
                cell[f"{k}, as live by window"] = {w: float((g[f"as live {k}|pnl"] - g[f"{k}|pnl"]).mean()) for w, (a, b) in WINDOWS.items()
                                                   if len(g := e[(e["date"].str[:4] >= a) & (e["date"].str[:4] <= b)])}
            sold = e[e[f"{k}|reason"] == "TSL"]
            cell[f"{k}, sold by the lock"] = {"n": len(sold), "same_day": float((sold[f"{k}|at"].str[:10] == sold["arm"]).mean()), "mean": float(sold[f"{k}|pnl"].mean()),
                                              "without_a_lock": float(sold["pnl_no lock"].mean())}
        cell["win_rate"] = {"lock 4/1": float((e["lock 4/1|pnl"] > 0).mean()), "no lock": float((e["pnl_no lock"] > 0).mean())}
        cell["mean"] = {"lock 4/1": float(e["lock 4/1|pnl"].mean()), "lock 4/2": float(e["lock 4/2|pnl"].mean()), "no lock": float(e["pnl_no lock"].mean())}
        cell["verdict"] = verdict(cell["no lock less lock 4/1, real path"])
        out["read"][mask] = cell
    back = every[every["entry"]]
    for m in MODELS:
        r = wh.mean_ci((back["pnl_no lock"] - back[f"{m} lock 4/1|pnl"]).to_numpy(float), back["date"].str[:7].to_numpy())
        r["windows"] = {w: float((g["pnl_no lock"] - g[f"{m} lock 4/1|pnl"]).mean()) for w in wh.READ if len(g := wh.in_window(back, w))}
        out[f"2000-2026, {m} model"] = r
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--trades", action="store_true")
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--threads", type=int, default=4)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.trades:
        for w in ("IS", "OOS", *wh.OLD):                               # the two windows the bars cover first
            if not (a.outdir / f"trades_{w}.parquet").exists():
                run_trades(w, a.outdir, a.workers, log)
    if a.fetch:
        run_fetch(a.outdir, a.threads, log)
    if a.read:
        out = read(a.outdir)
        out["read_at_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
        (a.outdir / "lock_path.json").write_text(json.dumps(out, indent=1))
        log("lock_path.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
