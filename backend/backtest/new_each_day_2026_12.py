"""S53 and S54: what is new of a company on a day: analysts' changed forecasts, and what its own report says.

    N=backend.backtest.new_each_day_2026_12
    venv/bin/python -u -m $N OUTDIR --index INDEXDIR --high HIGHDIR --analysts                                   # yahoo/, a file a name
    venv/bin/python -m $N OUTDIR --index INDEXDIR --high HIGHDIR --s50 S50DIR --releases RELEASESDIR              # new_each_day.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s53-changed-forecasts-and-s54-what-a-report-says-
preregistration.md. RELEASESDIR is releases_2026_12's (S54's material and the rules by which a release is measured), S50DIR holds the prices of
2010 to 2016 (all_known_2026_12). The lists and their next sessions are insiders_2026_12's (S51).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from bisect import bisect_left, bisect_right
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import company_price_2026_12 as cp
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import insiders_2026_12 as ins
from backend.backtest import quality_2026_12 as qu
from backend.backtest import quarter_2026_12 as qr
from backend.backtest import releases_2026_12 as rl
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.data.company_reports import CLOSES

WHY = "raw/notes/2026-12/2026-12-24-apex-s53-changed-forecasts-and-s54-what-a-report-says-preregistration.md"
KEPT = 30                                    # days an analyst's change is counted
FRESH = 63                                   # sessions a report is
AT_LEAST = 2                                 # targets changed before a share of them is told
A_DAY = 10                                   # names with changed targets a day needs before the share's own move is taken out of them
MONTH = 21                                   # sessions the share's own move is taken over
TOLD = 365                                   # days since the last change of any kind that a name's analysts are known
WILD = 3.0                                   # a target moved to more than so many times what it was, or less than one part in it, is a split and not a view
PAUSE = 0.8                                  # seconds between two questions to Yahoo
REPORTS_BACK = 100                           # reports of a company asked for
IN_A_ROW = 5                                 # names that may fall before the run stops
ENOUGH = 0.95                                # of the names have to be stored before they are read
TARGETS, BEYOND, RATING = "1, more raised their target than lowered it", "2, targets moved more than the share", "3, ratings raised, not lowered"
SURPRISE, GUIDANCE, TONE, ALIKE = "4, the result over the forecast", "5, guidance raised, not lowered", "6, a better tone than its own last four", "7, like the release a year before"
FIFTHS, SIDES = (BEYOND, SURPRISE, TONE, ALIKE), (TARGETS, RATING, GUIDANCE)
SEVEN = tuple(sorted((*FIFTHS, *SIDES)))
SURE = 90                                    # odds of 100
SAME_WAY = 60                                # the years before
WITHOUT_PRICE = 80                           # with price's own looks taken out
LOTS = 400                                   # times every name is handed another's
TRADES, TEN, QUARTER = "demo's trades", "over ten sessions", "over a quarter"
LOT, PRICE_OUT = "beside names mixed by lot", "beside: price taken out"
ALONE, TOGETHER = "odds of 100", "of the looks taken together"


# ── what is fetched ───────────────────────────────────────────────────────────

def asked_for(index: Path, high: Path) -> list[str]:
    """Today's members and our own list, by Yahoo's symbols: a name that has left may be another company's symbol by now."""
    ours = dr.table(high / "s30", unfinished=True)[0]["ticker"].unique()
    return sorted({t.replace(".", "-") for t in (*qu.numbers(index), *ours)})


def of_yahoo(y) -> dict[str, list[list]]:
    """A name's changes [day, firm, action, target now, target before] and results [day, minute of the day in New York, per cent over the
    forecast]."""
    u, e = y.upgrades_downgrades, y.get_earnings_dates(limit=REPORTS_BACK)
    changes, results = [], []
    if u is not None and len(u):
        changes = [[t.strftime("%Y-%m-%d"), f, a, float(n), float(w)] for t, f, a, n, w in zip(pd.DatetimeIndex(u.index), u["Firm"], u["Action"], u["currentPriceTarget"], u["priorPriceTarget"])]
    if e is not None and len(e):
        at = pd.DatetimeIndex(e.index).tz_convert("America/New_York")
        results = [[t.strftime("%Y-%m-%d"), t.hour * 60 + t.minute, float(x)] for t, x in zip(at, e["Surprise(%)"]) if pd.notna(x)]
    return {"changes": changes, "results": results}


def fetch(folder: Path, names: list[str], ticker, pause: float, log) -> None:
    """A file a name; one that is there is not asked for again, and more than a few that fall in a row stop the run."""
    folder.mkdir(parents=True, exist_ok=True)
    fell = 0
    for k, t in enumerate(names):
        path = folder / f"{t}.json"
        if path.exists():
            continue
        try:
            path.write_text(json.dumps(of_yahoo(ticker(t))))
            fell = 0
        except Exception as e:               # named, and asked again the next time
            fell += 1
            log(f"{t}: {type(e).__name__} {str(e)[:100]}")
            if fell >= IN_A_ROW:
                raise RuntimeError(f"{fell} names in a row fell: Yahoo has stopped answering") from e
        time.sleep(pause)
        if (k + 1) % 50 == 0:
            log(f"{k + 1} of {len(names)} names")


def joined(folder: Path, names: list[str]) -> tuple[pd.DataFrame, pd.DataFrame]:
    """All names' changes and results up to the last day the trades reach."""
    raw = {t: json.loads(f.read_text()) for t in names if (f := folder / f"{t}.json").exists()}
    if len(raw) < ENOUGH * len(names):
        raise RuntimeError(f"{len(raw)} of {len(names)} names are stored")
    changes = pd.DataFrame([(t, *x) for t, d in raw.items() for x in d["changes"]], columns=["ticker", "date", "firm", "action", "now", "was"])
    results = pd.DataFrame([(t, *x) for t, d in raw.items() for x in d["results"]], columns=["ticker", "date", "minute", "surprise"])
    return tuple(d[d["date"] <= cp.LAST].reset_index(drop=True) for d in (changes, results))


# ── S53: the changes of the last month ────────────────────────────────────────

def in_the_month(d: pd.DataFrame, days: list[str]) -> pd.DataFrame:
    """Each change on every session after its day and at most KEPT days from it."""
    at = pd.DatetimeIndex(days)
    when = pd.DatetimeIndex(d["date"])
    a, b = at.searchsorted(when, side="right"), at.searchsorted(when + pd.Timedelta(days=KEPT), side="right")
    n = b - a
    row = np.repeat(np.arange(len(d)), n)
    k = np.repeat(a, n) + np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    return d.iloc[row].reset_index(drop=True).assign(day=np.asarray(days, object)[k])


def beyond(e: pd.DataFrame) -> pd.Series:
    """How much further the targets moved than the day's other names' did for the same move of the share: what is left of them when the
    share's own move is taken out, day by day. The one less the other would be the share's own move turned round where the targets say
    nothing (found on names mixed by lot, before anything was read)."""
    d = e.dropna(subset=["targets", "own"])
    d = d[d.groupby("date")["own"].transform("size") >= A_DAY]
    g = d.groupby("date")
    x, y = d["own"] - g["own"].transform("mean"), d["targets"] - g["targets"].transform("mean")
    slope = (x * y).groupby(d["date"]).transform("sum") / (x * x).groupby(d["date"]).transform("sum")
    return (y - slope * x).reindex(e.index)


def of_analysts(changes: pd.DataFrame, days: list[str], close: pd.DataFrame) -> pd.DataFrame:
    """Name and session with looks 1 to 3, where the name's last change of any kind is at most TOLD days old."""
    d = changes[(changes["date"] <= days[-1])]
    ratio = (d["now"] / d["was"]).where((d["now"] > 0) & (d["was"] > 0))
    ratio = ratio.where((ratio < WILD) & (ratio > 1 / WILD))
    d = d.assign(moved=ratio - 1, way=np.sign(ratio - 1), rated=d["action"].map({"up": 1.0, "down": -1.0}).fillna(0.0))
    x = in_the_month(d, days)
    g = x.groupby(["day", "ticker"])
    # of one firm's changes in the month the newest alone
    last = x[x["way"].fillna(0) != 0].sort_values("date").drop_duplicates(["day", "ticker", "firm"], keep="last").groupby(["day", "ticker"])
    out = pd.concat([last["way"].agg(["mean", "size"]), last["moved"].mean(), g["rated"].sum()], axis=1)
    enough = out["size"] >= AT_LEAST
    told = ins.told(d.rename(columns={"date": "filed"})[["ticker", "filed"]], days)
    e = told.merge(out.assign(**{TARGETS: out["mean"].where(enough), "targets": out["moved"].where(enough), RATING: np.sign(out["rated"])})[[TARGETS, "targets", RATING]],
                   left_on=["date", "ticker"], right_index=True, how="left")
    own = qr.long(close / close.shift(MONTH) - 1, "own")
    e = e.merge(own, on=["date", "ticker"], how="left")
    return e.assign(**{BEYOND: beyond(e), RATING: e[RATING].fillna(0.0)})[["date", "ticker", TARGETS, BEYOND, RATING]]


# ── S54: the last report ──────────────────────────────────────────────────────

def of_reports(rows: pd.DataFrame, looks: list[str], days: list[str]) -> pd.DataFrame:
    """Name and session with what the name's last report said, from the session that first could answer it (`day`) and FRESH sessions on."""
    at = {d: k for k, d in enumerate(days)}
    d = rows.assign(k=rows["day"].map(at)).dropna(subset=["k"]).sort_values(["ticker", "k"]).drop_duplicates(["ticker", "k"], keep="last")
    nxt = d.groupby("ticker")["k"].shift(-1).fillna(len(days))
    a = d["k"].to_numpy(int)
    n = (np.minimum(np.minimum(nxt, len(days)), d["k"] + FRESH) - d["k"]).to_numpy(int)
    row = np.repeat(np.arange(len(d)), n)
    k = np.repeat(a, n) + np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n)
    return d.iloc[row][["ticker", *looks]].reset_index(drop=True).assign(date=np.asarray(days, object)[k])


def answered(date: str, minute: int, days: list[str]) -> str | None:
    """The session that first could answer a result told at `minute` of `date` in New York; at midnight the hour is not known: the next one."""
    late = minute >= CLOSES or minute == 0
    k = bisect_right(days, date) if late else bisect_left(days, date)
    return days[k] if k < len(days) else None


def known(names: list[str], days: list[str], close: pd.DataFrame, changes: pd.DataFrame, results: pd.DataFrame, releases: pd.DataFrame) -> pd.DataFrame:
    """Name and session with all seven, by the names' own symbols."""
    of = {str(p): t for t, p in zip(names, s5.plain(pd.Series(names, dtype=str)))}

    def mine(d: pd.DataFrame) -> pd.DataFrame:
        return d.assign(ticker=s5.plain(d["ticker"]).map(of)).dropna(subset=["ticker"])
    e = of_analysts(mine(changes), days, close)
    r = mine(results[results["date"] >= days[0]])
    r = r.assign(day=[answered(d, m, days) for d, m in zip(r["date"], r["minute"])]).rename(columns={"surprise": SURPRISE}).dropna(subset=["day"])
    w = mine(releases[releases["received"].str[:10] >= days[0]])
    w = w.assign(day=[ar.reaction(t, days) for t in w["received"]]).rename(columns={"guidance": GUIDANCE, "tone": TONE, "alike": ALIKE}).dropna(subset=["day"])
    for part, looks in ((r, [SURPRISE]), (w, [GUIDANCE, TONE, ALIKE])):
        e = e.merge(of_reports(part, looks, days), on=["date", "ticker"], how="outer")
    return e


# ── the reads ─────────────────────────────────────────────────────────────────

def lead(e: pd.DataFrame, look: str, value: str) -> pd.Series:
    """By day the look's good side less its bad one."""
    d = e.dropna(subset=[look, value])
    return en.one_side(d, d[look] > 0, d[look] < 0, value) if look in SIDES else dr.fifths(d, look, value)


def looked(e: pd.DataFrame, value: str, by_quarter: bool) -> dict:
    from backend.backtest import odds_2026_12 as od
    from backend.backtest import wider_history_2026_12 as wh
    out = {}
    for k in SEVEN:
        f = lead(e, k, value)
        r: dict = {"days": 0}
        if len(f) and by_quarter:
            c = wh.mean_ci(f.to_numpy(float), su.quarter(pd.Series(f.index)).to_numpy(str))
            r = {**od.of_trades(c, len(SEVEN)), "ci95": c["ci95"], "sees": c["sees"], "days": len(f)}
        elif len(f):
            r = en.cell(f, len(SEVEN))
        has = e[k].notna() if k in FIFTHS else e[k].fillna(0) != 0
        out[k] = {**r, "names and days": int(has.sum()), "names": int(e.loc[has, "ticker"].nunique()), "by year": {y: float(v.mean()) for y, v in f.groupby(f.index.str[:4])} if len(f) else {}}
    return out


def leads(look: np.ndarray, value: np.ndarray, sides: bool) -> float:
    """The mean over the days of the look's good side less its bad one; both are sessions x names, and a day is read by the names that have
    both."""
    a = np.where(np.isnan(value), np.nan, look)
    if sides:
        good, bad, fewest = a > 0, a < 0, en.FEWEST
    else:
        n = np.sum(~np.isnan(a), axis=1, keepdims=True)
        place = np.empty(a.shape)
        np.put_along_axis(place, np.argsort(a, axis=1), np.broadcast_to(np.arange(1, a.shape[1] + 1), a.shape), axis=1)               # those without come last
        place = np.where(np.isnan(a), np.nan, place / np.maximum(n, 1))
        good, bad, fewest = place > 1 - dr.FIFTH, place <= dr.FIFTH, 1
    k, m = good.sum(axis=1), bad.sum(axis=1)
    read = (k >= fewest) & (m >= fewest)
    v = np.nan_to_num(value)
    return float(np.mean((v * good).sum(axis=1)[read] / k[read] - (v * bad).sum(axis=1)[read] / m[read])) if read.any() else float("nan")


def by_lot(e: pd.DataFrame, value: str, looks: tuple[str, ...] = SEVEN) -> dict:
    """Each look's lead beside LOTS where every name got another's changes and reports: what a name is, year in and year out, goes along
    with the look, and the draws of months and quarters do not see it (found 2026-12-24: of 21 reads over a quarter on names mixed by
    lot, eight said 95 or more, or 5 or less)."""
    v = e.pivot(index="date", columns="ticker", values=value)
    rng, out = np.random.default_rng(LOTS), {}
    for k in looks:
        x = e.pivot(index="date", columns="ticker", values=k).reindex(index=v.index, columns=v.columns).to_numpy(float)
        told = np.flatnonzero(~np.isnan(x).all(axis=0))
        found = leads(x[:, told], v.to_numpy(float)[:, told], k in SIDES)
        if np.isnan(found):
            out[k] = {"lots": 0}
            continue
        other = np.array([leads(x[:, rng.permutation(told)], v.to_numpy(float)[:, told], k in SIDES) for _ in range(LOTS)])
        odds = 100 * float(np.mean(other < found))
        out[k] = {"lots": LOTS, "gain": found, "odds of 100": round(odds, 1), "of the looks taken together": round(max(0.0, 100 - len(looks) * (100 - odds)), 1), "a lot swings": float(np.nanstd(other))}
    return out


def without_price(trades: pd.DataFrame, price: pd.DataFrame) -> dict:
    """Each look with price's own looks and the volatility taken out, on demo's trades."""
    e, looks = trades.merge(price, on=["date", "ticker"]), [*dr.LOOKS, "volatility"]
    out: dict = {}
    for k in SEVEN:
        d = e.dropna(subset=[k, *looks])
        # s5.without_price reads a day with twice as many names as it has columns: the look, price's own and one for the level
        wide = d.groupby("date")["pnl"].transform("size") >= 2 * (len(looks) + 2)
        out[k] = s5.without_price(d[wide].assign(turned=-d.loc[wide, k]), "turned") if wide.any() else {"days": 0}
    return out


def of_list(trades: pd.DataFrame | None, ahead: pd.DataFrame, price: pd.DataFrame | None) -> dict:
    out = {"names and days": len(ahead), "from": ahead["date"].min(), "to": ahead["date"].max(), "known, of the names and days": {k: float(ahead[k].notna().mean()) for k in SEVEN},
           **({TRADES: looked(trades, "pnl", False)} if trades is not None else {TEN: looked(ahead, f"next {ins.HOLD}", False)}), QUARTER: looked(ahead, f"next {ins.QUARTER}", True),
           LOT: {**({TRADES: by_lot(trades, "pnl")} if trades is not None else {TEN: by_lot(ahead, f"next {ins.HOLD}")}), QUARTER: by_lot(ahead, f"next {ins.QUARTER}")}}
    return {**out, **({PRICE_OUT: without_price(trades, price)} if price is not None and trades is not None else {})}


def answers(index: dict, before: dict) -> dict[str, str]:
    """The table: for trades the draws of months and the lots both, over a quarter the lots alone."""
    out = {}
    for k in SEVEN:
        def odds(book: dict, part: str, what: str, look: str = k) -> float:
            lot = book[LOT][part][look].get(what, 0)
            return lot if part == QUARTER else min(lot, book[part][look].get(what, 0))
        if odds(index, TRADES, TOGETHER) >= SURE and odds(before, TEN, ALONE) >= SAME_WAY and index[PRICE_OUT][k].get(ALONE, 0) >= WITHOUT_PRICE:
            out[k] = "into the day's order, in whole books"
        elif odds(index, QUARTER, TOGETHER) >= SURE and odds(before, QUARTER, ALONE) >= SAME_WAY:
            out[k] = "kept for a hold of a quarter, and asked again of the unread quarter"
        elif max(odds(index, p, ALONE) for p in (TRADES, QUARTER)) >= SURE:
            out[k] = "asked again of the unread quarter, once"
        else:
            out[k] = "struck"
    return out


def measured(folder: Path) -> pd.DataFrame:
    """Every name's releases with their three measures."""
    parts = []
    for t, cik in json.loads((folder / "numbers.json").read_text()).items():
        rows = rl.stored(folder / "releases", cik)
        if rows:
            parts.append(rl.measured(rows).assign(ticker=t))
    return pd.concat(parts, ignore_index=True)


def read(outdir: Path, index: Path, high: Path, s50: Path, releases: Path) -> dict:
    from backend.backtest import wider_history_2026_12 as wh
    path = outdir / "releases.parquet"
    if not path.exists():
        measured(releases).to_parquet(path, index=False)
    said, (changes, results) = pd.read_parquet(path), joined(outdir / "yahoo", asked_for(index, high))
    bars = pd.read_parquet(index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    closes = {ins.INDEX: bars[bars.index <= ar.LAST], ins.BEFORE: pd.read_parquet(s50 / "prices.parquet").pivot(index="date", columns="company", values="whole"),
              ins.OURS: ar.closes_of(dr.one_series([pd.read_parquet(high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))}
    now, ours = ia.table(high / "index", high / "s30")[0], dr.table(high / "s30", unfinished=True)[0]
    looks = [*dr.LOOKS, "volatility"]
    price = {ins.INDEX: now[["date", "ticker", *looks]], ins.OURS: ours[["date", "ticker", *looks]]}
    out: dict = {}
    for name, (trades, ahead) in ins.lists(index, high, s50).items():
        close = closes[name]
        e = known(sorted(ahead["ticker"].unique()), [d for d in close.index if d >= rl.SINCE], close, changes, results, said)
        out[name] = of_list(None if trades is None else trades.merge(e, on=["date", "ticker"]), ahead.merge(e, on=["date", "ticker"]), price.get(name))
    return {"the answers": answers(out[ins.INDEX], out[ins.BEFORE]), "changes": len(changes), "results": len(results), "releases": len(said), **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("index", "high"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    for name in ("s50", "releases"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--analysts", action="store_true")
    a = ap.parse_args(argv)
    if not a.analysts and not (a.s50 and a.releases):
        ap.error("the read needs --s50 and --releases")
    a.outdir.mkdir(parents=True, exist_ok=True)
    if a.analysts:
        import yfinance as yf
        unread.refuse(cp.LAST, "S53's changes and results")
        fetch(a.outdir / "yahoo", asked_for(a.index, a.high), yf.Ticker, PAUSE, lambda m: print(time.strftime("%H:%M:%S"), m, flush=True))
        return 0
    archive.write(a.outdir / "new_each_day.json", read(a.outdir, a.index, a.high, a.s50, a.releases), why=WHY)
    print("new_each_day.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
