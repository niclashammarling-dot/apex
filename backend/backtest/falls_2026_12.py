"""S41: when the whole market falls: what there is to win, which signs come early, starting again after a halt, and live's 6 per cent.

    F=venv/bin/python -u -m backend.backtest.falls_2026_12; T="--high HIGHDIR --s30 S30DIR --index INDEXDIR"
    $F OUTDIR $T --signs --fear FEARDIR --sales DIR DIR                      # signs.parquet
    $F OUTDIR $T --books --plateau PLATEAUDIR [--workers 3]                   # eighteen arms on both lists
    $F OUTDIR $T --live [--workers 3]                                         # live's own form, halted and lifted
    $F OUTDIR $T --read                                                       # falls.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s41-when-the-whole-market-falls-signs-and-starting-
again-preregistration.md. The books are saturday_2026_12's. FEARDIR holds market_fear_2026_12's files, the two DIRs FINRA's short sales
(short_years_2026_12, short_sellers_2026_12).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s41-when-the-whole-market-falls-signs-and-starting-again-preregistration.md"
FALL = 0.15                                  # SPY from its highest close to the lowest before the next highest
LATE = 0.08                                  # under its high when a fall is seen surely but late
WITHIN = 60                                  # sessions either way in which SPY's low is looked for (M4's)
LEVELS = [0.16, 0.10]                        # demo's halt, and the middle he named for the general case
WEEK = 5                                     # sessions
MONTHS = 25                                  # M4's: every position held at the halt has closed
TURNED = 0.03                                # SPY over its lowest close since the halt began
CALMER = 0.20                                # VIX under its highest since then
ONE_IN = 3                                   # sign 1: under one name in three over its own average
AVERAGE = 50
TOGETHER = 21                                # sign 2: sessions a correlation is taken over
OWN_YEARS = 756                              # and placed among: three years
SECTORS = 0.9                                # sign 3: funds of ten under their close TOGETHER sessions ago
NEW_LOW = 63                                 # sign 4: sessions
SMOOTH = 5
YEAR = 252                                   # signs 6 and 7 are placed in their own last year
HIGHEST = 0.8                                # the place where the highest fifth begins
FUNDS = 8                                    # the fewest sector funds a sign is read on
NAMES = 30                                   # and names
MOST = 0.5                                   # of the signs known that day
LOOKS_B = 3                                  # the new ways to start again
LOOKS_C = 8                                  # the seven signs and most of them
LOOKS_D = 2
LIVES_STOP = 0.08                            # live's from 2026-12-26
LIVES_LEVELS = [0.06, 0.08, 0.10, 0.12, 0.16]

SIGNS = ("few names hold up", "everything moves as one", "the sectors fall together", "new lows", "the fear is for now", "the options buyers are afraid", "the short sellers press")
ALL = "most signs"
LOW, FIVE, SPY_TURNED, FEAR_TURNED, WAIT, OVER = "at SPY's low", "after five sessions", "SPY has turned", "the fear has turned", "after 25 sessions", "when SPY is over its average"
WAYS = (LOW, FIVE, SPY_TURNED, FEAR_TURNED, WAIT, OVER)
HIGH_TO_LOW, SOLD_AT_HIGH, SOLD_LATE = "nothing bought from SPY's high to its low", "sold out at the high, nothing until the low", "sold out 8 % under the high, nothing until the low"
NOT_BOUGHT, SOLD_OUT = "nothing bought while most signs are on", "sold out while most signs are on"
KNOWING, TWO = (HIGH_TO_LOW, SOLD_AT_HIGH, SOLD_LATE), (NOT_BOUGHT, SOLD_OUT)
# live's arms: the level and the sessions it is left
LIVE = {"never halted": None, "6 %, lifted within a week": (0.06, WEEK), "10 %, lifted within a week": (0.10, WEEK), "6 %, left 25 sessions": (0.06, MONTHS)}

_SHARED: dict = {}


def halting(way: str, level: float) -> str:
    return f"{level:.0%}, {way}"


ARMS = (*(halting(w, v) for v in LEVELS for w in WAYS), *KNOWING, *TWO)


# ── SPY's falls, seen from afterwards ─────────────────────────────────────────

def falls(spy: pd.Series, depth: float = FALL) -> list[dict]:
    """Every fall of `depth` or more: the day of the high, the day of the lowest close before the next high, how deep."""
    out, high = [], 0
    v = spy.to_numpy(float)
    for k in range(1, len(v) + 1):
        if k == len(v) or v[k] >= v[high]:
            if k - high > 1:
                low = high + 1 + int(np.argmin(v[high + 1:k]))
                if v[low] <= (1 - depth) * v[high]:
                    out.append({"high": spy.index[high], "low": spy.index[low], "depth": float(1 - v[low] / v[high])})
            high = k
    return out


def between(found: list[dict], days: list[str], spy: pd.Series, late: float = 0.0) -> set[str]:
    """The days after each high up to and with the low; `late`: only from the day after SPY first closed so far under the high."""
    out = set()
    for f in found:
        first = f["high"]
        if late:
            s = spy.loc[f["high"]:f["low"]]
            first = s.index[(s <= (1 - late) * s.iloc[0]).to_numpy().argmax()]
        out |= {d for d in days if first < d <= f["low"]}
    return out


# ── starting again ────────────────────────────────────────────────────────────

def decided(days: list[str], closed: dict[str, list[float]], begin: float, level: float, again: Callable[[int, int], bool]) -> tuple[list[float], list[dict]]:
    """halt_2026_12.decided for any way: `again(first, k)` says whether purchases go on at session k of a halt that began at `first`. A way
    that says so on the first day itself has no halt; the count begins anew from where the account stands."""
    eq = peak = begin
    first, share, halts = None, [], []
    for k, d in enumerate(days):
        for pnl in closed.get(d, ()):
            eq += pnl
            peak = max(peak, eq)
        if first is not None and again(first, k):
            peak, first, halts[-1]["again"] = eq, None, d
        fall = (peak - eq) / peak if peak > 0 else 0.0
        if first is None and fall >= level and again(k, k):
            peak, fall = eq, 0.0
        if fall >= level:
            if first is None:
                first = k
                halts.append({"from": d, "sessions": 0, "again": None})
            halts[-1]["sessions"] += 1
        else:
            first = None
        share.append(1.0 if first is None else 0.0)
    return share, halts


def ways(days: list[str], spy: np.ndarray, vix: np.ndarray, under: set[str]) -> dict[str, Callable[[int, int], bool]]:
    """Each way to start again, by what was known at the last close before the session; SPY's low alone knows what came."""
    def lows(first: int) -> int:
        a = max(0, first - WITHIN)
        return a + int(np.argmin(spy[a:first + WITHIN + 1]))
    return {LOW: lambda first, k: k > lows(first) or lows(first) < first, FIVE: lambda first, k: k - first >= WEEK, WAIT: lambda first, k: k - first >= MONTHS,
            SPY_TURNED: lambda first, k: k > first and spy[k - 1] >= (1 + TURNED) * spy[first:k].min(),
            FEAR_TURNED: lambda first, k: k > first and vix[k - 1] <= (1 - CALMER) * vix[first:k].max(), OVER: lambda first, k: k > first and days[k] not in under}


def settled(run: Callable[[dict[str, float]], dict], never: dict, days: list[str], begin: float, level: float, again: Callable[[int, int], bool]) -> tuple[dict, list[dict]]:
    """The book whose halted days are the ones its own trades decide, begun from the one that is never halted."""
    got, share = never, [1.0] * len(days)
    for _ in range(ht.TURNS):
        new, halts = decided(days, ht.closed_by_day(got), begin, level, again)
        if new == share:
            return got, halts
        share, got = new, run(dict(zip(days, new)))
    raise RuntimeError(f"a halt at {level} did not settle in {ht.TURNS} turns")


# ── the signs ─────────────────────────────────────────────────────────────────

def places(s: pd.Series, back: int) -> pd.Series:
    """Each value's place, 0 to 1, among its own last `back`, itself with them; two thirds of them must be there."""
    return s.rolling(back, min_periods=back * 2 // 3).rank(pct=True)


def as_one(r: pd.DataFrame, back: int = TOGETHER) -> pd.Series:
    """The mean correlation between every two names over the last `back` sessions, from the swing of the mean of their standardised moves."""
    v, out = r.to_numpy(float), np.full(len(r), np.nan)
    for k in range(back - 1, len(v)):
        x = v[k - back + 1:k + 1]
        x = x[:, ~np.isnan(x).any(axis=0)]
        x = x[:, x.std(axis=0) > 0]
        n = x.shape[1]
        if n >= NAMES:
            z = (x - x.mean(axis=0)) / x.std(axis=0)
            out[k] = (n * z.mean(axis=1).var() - 1) / (n - 1)
    return pd.Series(out, index=r.index)


def on(state: pd.Series, known: pd.Series) -> pd.Series:
    return state.astype(float).where(known.astype(bool))


def signs(names: pd.DataFrame, funds: pd.DataFrame, vix: pd.Series, three: pd.Series, puts: pd.Series, short: pd.Series) -> pd.DataFrame:
    """Session -> each sign, 1 on, 0 off, missing where it cannot be known, by the last close before the session. `names` and `funds`: daily
    moves; `puts`: the exchange's puts over calls; `short`: the share of our names' trading sold short, five sessions."""
    level = (1 + names.fillna(0)).cumprod().where(names.notna())
    mean = level.rolling(AVERAGE).mean()
    known = mean.notna().sum(axis=1)
    over = (level > mean).sum(axis=1)
    low, high = level.rolling(NEW_LOW).min(), level.rolling(NEW_LOW).max()
    held = low.notna().sum(axis=1)
    net = (((level <= low) & low.notna()).sum(axis=1) - ((level >= high) & high.notna()).sum(axis=1)) / held.where(held >= NAMES)
    fund = (1 + funds.fillna(0)).cumprod().where(funds.notna())
    back = fund / fund.shift(TOGETHER) - 1
    one, calm = places(as_one(names), OWN_YEARS), (vix.reindex(names.index), three.reindex(names.index))
    afraid, press = places(puts.reindex(names.index).rolling(SMOOTH, min_periods=SMOOTH - 1).mean(), YEAR), places(short.reindex(names.index), YEAR)
    out = pd.DataFrame({SIGNS[0]: on(ONE_IN * over < known, known >= NAMES), SIGNS[1]: on(one > HIGHEST, one.notna()),
                        SIGNS[2]: on((back < 0).sum(axis=1) >= SECTORS * back.notna().sum(axis=1), back.notna().sum(axis=1) >= FUNDS),
                        SIGNS[3]: on(net.rolling(SMOOTH).mean() > 0, net.rolling(SMOOTH).mean().notna()), SIGNS[4]: on(calm[0] > calm[1], calm[0].notna() & calm[1].notna()),
                        SIGNS[5]: on(afraid > HIGHEST, afraid.notna()), SIGNS[6]: on(press > HIGHEST, press.notna())}).shift(1)
    told = out.notna().sum(axis=1)
    return out.assign(**{ALL: (out.sum(axis=1) >= MOST * told).astype(float).where(told > 0)})


def pressed(folders: list[Path], ours: set[str]) -> pd.Series:
    """Session -> the share of all trading in our names that was sold short, over five sessions."""
    rows = {}
    for folder in folders:
        for f in sorted(folder.glob("*.csv")):
            d = pd.read_csv(f, keep_default_na=False)
            d = d[d["name"].isin(ours)]
            rows[f.stem] = (d["short"].sum(), d["traded"].sum())
    t = pd.DataFrame(rows, index=["short", "traded"]).T.sort_index().rolling(SMOOTH).sum()
    return t["short"] / t["traded"]


def run_signs(outdir: Path, s30: Path, fear: Path, sales: list[Path], log) -> None:
    from backend.backtest import market_fear_2026_12 as mf
    raw = json.loads((s30 / "runs_IS.json").read_text())
    m = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    names = [t for t in raw["ticker_sector"] if t in m.columns]
    funds = [f for f in sorted(set(raw["sector_etf"].values()) - {None}) if f in m.columns]
    vix = pd.Series({d: v for w in wh.RUNS for d, v in rb._prepare(w, outdir)["vix_cache"].items() if v is not None}).sort_index()
    s = signs(m[names], m[funds], vix, mf.three_months(fear), mf.put_call(fear, "single stocks"), pressed(sales, set(s5.plain(pd.Series(names)))))
    s.to_parquet(outdir / "signs.parquet")
    (outdir / "signs.json").write_text(json.dumps({**archive.producer(WHY), "known from": {c: s[c].first_valid_index() for c in s}, "on, of the sessions known": {c: float(s[c].mean()) for c in s}}))
    log(f"signs.parquet: {len(s)} sessions, {len(names)} names, {len(funds)} funds")


# ── the books ─────────────────────────────────────────────────────────────────

def _never_job(draw: int) -> tuple[int, dict]:
    return draw, sa.book(draw)                                               # the workers answer in no order


def _arm_job(job: tuple[str, int]) -> dict:
    arm, draw = job
    s, days = _SHARED, sa._SHARED["days"]
    if arm in s["blocked"]:
        off = s["blocked"][arm]
        got, halts = sa.book(draw, scale={d: 0.0 if d in off else 1.0 for d in days}, sold=off if arm in (SOLD_AT_HIGH, SOLD_LATE, SOLD_OUT) else None), []
    else:
        level, way = next((v, w) for v in LEVELS for w in WAYS if halting(w, v) == arm)
        got, halts = settled(lambda scale: sa.book(draw, scale=scale), s["never"][draw], days, ht.ACCOUNT, level, s["ways"][way])
    return {"arm": arm, "draw": draw, **sa.kept(got), "halts": halts}


def run_books(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, spy = archive.producer(WHY), ht.spy_closes(outdir)
    most = pd.read_parquet(outdir / "signs.parquet")[ALL]
    found = falls(spy)
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"falls_{w}.json").exists()):
        s = sa._SHARED
        days, draws = s["days"], sa.draws(w)
        flagged = {d for d in days if most.get(d) == 1.0}
        blocked = {HIGH_TO_LOW: between(found, days, spy), SOLD_AT_HIGH: between(found, days, spy), SOLD_LATE: between(found, days, spy, LATE), NOT_BOUGHT: flagged, SOLD_OUT: flagged}
        never = dict(sorted(_map(_never_job, draws, workers)))
        rows = [{"arm": sa.TODAY, "draw": n, **sa.kept(g), "halts": []} for n, g in never.items()]
        same = sa.as_m2s(rows, plateau, w)
        vix = pd.Series(s["pre"]["vix_cache"]).reindex(days).ffill().bfill().to_numpy(float)
        _SHARED = {"never": never, "blocked": blocked, "ways": ways(days, spy.reindex(days).ffill().bfill().to_numpy(float), vix, s["closed"])}
        rows += list(_map(_arm_job, [(a, n) for a in ARMS for n in draws], workers))
        (outdir / f"falls_{w}.json").write_text(json.dumps({"producer": started, "books": rows, "blocked": {a: len(x) for a, x in blocked.items()}}))
        log(f"{w}: {len(rows)} books, the reference is M2's in {same} draws, {sum(len(r['halts']) for r in rows)} halts")


def lives_book(draw: int, scale: dict[str, float] | None = None) -> dict:
    s = _SHARED
    _, regime, way, _ = ds.ARMS[ds.LIVE]
    return rb.one_run(s["pre"], s["closed"], s["cfg"], (regime, True, way), ds.CHANCE, draw, begin=ht.ACCOUNT, scale=scale)


def _live_job(draw: int) -> list[dict]:
    days, never, out = _SHARED["days"], lives_book(draw), []
    for arm, rule in LIVE.items():
        got, halts = (never, []) if rule is None else settled(lambda scale: lives_book(draw, scale), never, days, ht.ACCOUNT, rule[0], lambda first, k, wait=rule[1]: k - first >= wait)
        by = ht.closed_by_day(got)
        out.append({"arm": arm, "draw": draw, **sa.kept(got), "halts": halts, "closed": np.round(ht.ACCOUNT + np.cumsum([sum(by.get(d, ())) for d in days]), 2).tolist()})
    return out


def run_live(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started, live = archive.producer(WHY), {**rb.files()[1], "stop_loss_pct": LIVES_STOP}
    for w in wh.RUNS:
        if (outdir / f"live_{w}.json").exists():
            continue
        pre = rb._prepare(w, outdir)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "cfg": live, "days": [d.isoformat() for d in pre["trading_days"]]}
        rows = [r for part in _map(_live_job, rb.DRAWS, workers) for r in part]
        (outdir / f"live_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"live, {w}: {len(rows)} books, {sum(len(r['halts']) for r in rows)} halts")


# ── the reads ─────────────────────────────────────────────────────────────────

def against(runs: dict[str, list[dict]], arms: tuple[str, ...], base: str, looks: int) -> dict:
    """Each arm against `base`: a year, the odds, the worst window's fall, the halts."""
    def worst(a: str) -> float:
        return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values())
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows")
    out = {}
    for a in arms:
        o, every = od.of_books(runs, a, base), [r for rows in runs.values() for r in rows if r["arm"] == a]
        out[a] = {"a year": wd.growth(runs, a), **{k: o[k] for k in keep}, "after the looks": max(0.0, 100 - looks * (100 - o["odds of 100 a year is better"])), "worst window's fall": worst(a),
                  "off the worst window's fall": worst(base) - worst(a), "halts": sum(len(r["halts"]) for r in every), "sessions halted": float(np.mean([sum(h["sessions"] for h in r["halts"]) for r in every])),
                  "years": {y: [ht.in_years(every, a, k), ht.in_years([r for rows in runs.values() for r in rows], base, k)] for y, k in ht.YEARS.items() if ht.in_years(every, a, k) is not None}}
    return out


def waited(runs: dict[str, list[dict]], spy: pd.Series) -> dict:
    """Of every halt that was lifted: how long it lasted, and what SPY and the book that never halted had made between the last close before
    it and the close before purchases went on."""
    out = {}
    for level in LEVELS:
        for way in WAYS:
            rows = []
            for books in runs.values():
                never = {r["draw"]: pd.Series(r["returns"], index=r["days"][-len(r["returns"]):]) for r in books if r["arm"] == sa.TODAY}
                for r in books:
                    if r["arm"] == halting(way, level):
                        for h in r["halts"]:
                            if h["again"]:
                                span = spy.loc[h["from"]:h["again"]].iloc[:-1]
                                mine = never[r["draw"]]
                                rows.append((h["sessions"], float(span.iloc[-1] / spy.loc[:h["from"]].iloc[-2] - 1), float(np.prod(1 + mine.loc[h["from"]:span.index[-1]]) - 1)))
            if rows:
                x = np.array(rows, float)
                out[halting(way, level)] = {"lifted": len(x), "sessions, the middle": float(np.median(x[:, 0])), "SPY had risen": float(x[:, 1].mean()), "the book never halted had made": float(x[:, 2].mean())}
    return out


def on_trades(d: pd.DataFrame, s: pd.DataFrame, under: set[str]) -> dict:
    """What a name bought on a day with the sign off earned over one bought with it on: over nought, the sign tells of worse trades."""
    day = d.groupby("date")["pnl"].mean()
    half = pd.Series(day.index.isin(under), index=day.index)
    out = {}
    for c in s:
        x = s[c].reindex(day.index)
        out[c] = {"known from": s[c].first_valid_index()}
        for name, m in (("every day", x.notna()), ("days SPY stands under its average", x.notna() & half)):
            flag = x[m] == 1.0
            if flag.sum() < en.FEWEST or (~flag).sum() < en.FEWEST:
                out[c][name] = {"days on": int(flag.sum())}
                continue
            r = wh.split_ci(day[m].to_numpy(float), ~flag.to_numpy(bool), day.index[m].str[:7].to_numpy(str))
            out[c][name] = {"days on": int(flag.sum()), "days off": int((~flag).sum()), "bought with it on": r["stopped"]["mean"], "bought with it off": r["kept"]["mean"], **od.of_trades(r, LOOKS_C), "ci95": r["ci95"]}
    return out


def warned(s: pd.DataFrame, found: list[dict], spy: pd.Series) -> dict:
    """For each fall: the sessions from the high to the sign's first day, what SPY had lost by the close before it and what was left to lose;
    and how much of all other time it stood on."""
    out = {}
    days = [d for d in s.index if d in spy.index]
    inside = {d for f in found for d in days if f["high"] < d <= f["low"]}
    for c in s:
        x = s[c].reindex(days)
        rows = []
        for f in found:
            span = [d for d in days if f["high"] < d <= f["low"]]
            if not span or x[span].isna().all():
                continue
            first = next((d for d in span if x[d] == 1.0), None)
            if first is None:
                rows.append({"high": f["high"], "depth": f["depth"], "sessions after": None})
                continue
            before = float(spy.loc[:first].iloc[-2])
            rows.append({"high": f["high"], "depth": f["depth"], "sessions after": span.index(first) + 1, "lost by then": 1 - before / float(spy[f["high"]]), "left to lose": 1 - float(spy[f["low"]]) / before,
                         "on, of the fall's sessions": float((x[span] == 1.0).mean())})
        other = x[[d for d in days if d not in inside]].dropna()
        starts = int(((other == 1.0) & (other.shift(1) != 1.0)).sum())
        out[c] = {"falls": rows, "on, of all other sessions": float((other == 1.0).mean()) if len(other) else None, "times it came on then": starts}
    return out


def answer_d(ours: dict, index: dict) -> dict[str, str]:
    out = {}
    for a in TWO:
        pays = any(x[a]["after the looks"] >= 90 and y[a]["odds of 100 a year is better"] >= 60 for x, y in ((ours, index), (index, ours)))
        brake = all(x[a]["gain a year"] >= -0.005 and x[a]["off the worst window's fall"] >= 0.05 for x in (ours, index))
        out[a] = "put to him" if pays or brake else "the brake stays as it is"
    return out


def answer_b(ours: dict) -> dict[str, str]:
    return {w: "put to him" if (r := ours[halting(w, LEVELS[0])])["after the looks"] >= 60 or r["gain a year"] >= -0.003 and r["off the worst window's fall"] >= 0.03 else "the halt stays a stop for looking" for w in (FIVE, SPY_TURNED, FEAR_TURNED)}


def met(rows: list[dict], arm: str) -> dict[str, dict[str, float]]:
    """halt_2026_12.met at live's levels."""
    out: dict[str, dict[str, float]] = {}
    for m, n in ht.MONTHS.items():
        fell = [float((1 - x / np.maximum.accumulate(x)).max()) for r in rows if r["arm"] == arm for e in [np.asarray(r["closed"], float)] for k in range(0, len(e) - n, rb.STEP) for x in [e[k:k + n + 1]]]
        out[m] = {f"{v:.0%}": float(np.mean([f >= v for f in fell])) for v in LIVES_LEVELS}
    return out


def read(outdir: Path, high: Path, index: Path) -> dict:
    runs, commits = {}, set()
    for k, windows in sa.WINDOWS.items():
        runs[k], c = sa.stored_books(outdir, "falls", windows)
        commits.add(c)
    live, c = sa.stored_books(outdir, "live", tuple(wh.RUNS))
    s, spy = pd.read_parquet(outdir / "signs.parquet"), ht.spy_closes(outdir)
    if len(commits | {c}) != 1:
        raise ValueError(f"the books were run at {sorted(commits | {c})}")
    found = [f for f in falls(spy) if f["low"] >= wh.RUNS["OLD1"][0]]
    under = {d for w in wh.RUNS for d in co.closed_market_days(rb._prepare(w, outdir))}
    trades = {sa.OURS: dr.table(high / "s30")[0], sa.INDEX: ia.table(high / "index", high / "s30")[0].query("reason != 'END'")}
    looks = {**{a: 1 for a in ARMS}, **{halting(w, v): LOOKS_B for v in LEVELS for w in (FIVE, SPY_TURNED, FEAR_TURNED)}, **{a: LOOKS_D for a in TWO}}
    table = {k: {a: against(r, (a,), sa.TODAY, looks[a])[a] for a in ARMS} for k, r in runs.items()}
    every = [r for rows in live.values() for r in rows]
    return {"run at commit": c, "SPY's falls": found, "as on Saturday": {k: {"a year": wd.growth(r, sa.TODAY)} for k, r in runs.items()}, "the books": table,
            "what a halt waited through": {k: waited(r, spy) for k, r in runs.items()}, "B, the answers": answer_b(table[sa.OURS]), "D, the answers": answer_d(table[sa.OURS], table[sa.INDEX]),
            "C, on the trades": {k: on_trades(d, s, under) for k, d in trades.items()}, "C, the warning": warned(s, found, spy),
            "E, live": {"a year": wd.growth(live, "never halted"), "how often a level is met": met(every, "never halted"), "halted": against(live, tuple(a for a in LIVE if LIVE[a]), "never halted", 1)}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, required=True, help="the tables with the days of a high VIX")
    ap.add_argument("--s30", type=Path, required=True)
    ap.add_argument("--index", type=Path, required=True)
    ap.add_argument("--fear", type=Path, help="market_fear_2026_12's folder")
    ap.add_argument("--sales", type=Path, nargs="+", help="FINRA's short sales, one folder or more")
    ap.add_argument("--plateau", type=Path, help="M2's books, which the reference must equal")
    ap.add_argument("--workers", type=int, default=3)
    what = ap.add_mutually_exclusive_group(required=True)
    for name in ("signs", "books", "live", "read"):
        what.add_argument(f"--{name}", action="store_true")
    a = ap.parse_args(argv)
    if a.signs and not (a.fear and a.sales) or a.books and not a.plateau:
        ap.error("--signs needs --fear and --sales, --books needs --plateau")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.signs:
        run_signs(a.outdir, a.s30, a.fear, a.sales, log)
    elif a.books:
        run_books(a.outdir, a.high, a.s30, a.index, a.plateau, a.workers, log)
    elif a.live:
        run_live(a.outdir, a.workers, log)
    else:
        archive.write(a.outdir / "falls.json", read(a.outdir, a.high, a.index), why=WHY)
        log("falls.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
