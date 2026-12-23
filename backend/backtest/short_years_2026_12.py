"""S39, part 1: the short sellers in nine years nobody has asked, 2009-08 to 2018-07.

    venv/bin/python -u -m backend.backtest.short_years_2026_12 OUTDIR --index INDEXDIR --ours S30DIR --sales                   # FINRA's facilities, a session at a time
    venv/bin/python -u -m backend.backtest.short_years_2026_12 OUTDIR --index INDEXDIR --ours S30DIR --trades [--workers 3]    # today's index from Yahoo, 2009 to 2016
    venv/bin/python -m backend.backtest.short_years_2026_12 OUTDIR --index INDEXDIR --ours S30DIR                              # short_years.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s39-the-short-sellers-in-years-not-asked-and-in-the-
days-order-preregistration.md. The measure is S5's own (short_sellers_2026_12); what is new is the years. FINRA's consolidated file begins on
2018-08-01; before it the same shares stand facility by facility, and their sums are the consolidated file's on the days both exist (`the
control`). The trades are demo's exits by the code that made the index's table (index_as_it_was_2026_12).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from datetime import timedelta
from pathlib import Path

import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import direction_2026_12 as dr
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import package_2026_12 as pk
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import short_sellers_2026_12 as s5

WHY = "raw/notes/2026-12/2026-12-23-apex-s39-the-short-sellers-in-years-not-asked-and-in-the-days-order-preregistration.md"
PART = "https://cdn.finra.org/equity/regsho/daily/{}shvol{}.txt"
PARTS = ("FNSQ", "FNYX", "FNRA")             # Nasdaq's facility, NYSE's, FINRA's own
HEADS = {5: "Date|Symbol|ShortVolume|TotalVolume|Market", 6: "Date|Symbol|ShortVolume|ShortExemptVolume|TotalVolume|Market"}
OWN_UNTIL = "2014-01-01"                     # FINRA's own files end in 2013
FROM = "2009-08-03"
TO = "2018-07-31"
BOTH = 5                                     # sessions from 2018-08-01 on that are added up as well, to be held against the whole
PRICES = ["2008-06-01", "2017-03-02"]        # a year behind the first day, and the longest hold behind the last
OLD = {"OLD3": [FROM, "2011-12-30"], "OLD4": ["2012-01-03", "2014-12-31"], "OOS": ["2015-01-02", "2017-01-03"]}
FAULTY = 20                                  # files that may be faulty before the reader is taken to be
TICKERS = 40                                 # asked for at a time


# ── the short sales ───────────────────────────────────────────────────────────

def sessions() -> list[str]:
    """The nine years', and the first BOTH of the consolidated file's."""
    days = [d for d in s5.sessions(FROM[:8] + "01") if d >= FROM]
    return days[:days.index(TO) + 1 + BOTH]


def with_head(text: str) -> str:
    """A file that begins with its first row (Nasdaq's of 2010-11-22) gets the line the others have, by its number of columns. Its own count
    is one short, the line having been counted as if it were there; any other count is left for the reader to refuse."""
    lines = text.strip().splitlines()
    first = lines[0].split("|") if lines else [""]
    if first[0] == "Date" or len(first) not in HEADS:
        return text
    if lines[-1].strip() == str(len(lines) - 2):
        lines[-1] = str(len(lines) - 1)
    return "\n".join([HEADS[len(first)], *lines])


def summed(texts: dict[str, str | None], day: str) -> pd.DataFrame | None:
    """The facilities added together; None without Nasdaq's, which holds the most. A file that tells of no rows adds none."""
    if texts.get("FNSQ") is None:
        return None
    parts = [s5.sales(with_head(t), day) for t in texts.values() if t is not None and t.strip().splitlines()[1:] not in ([], ["0"])]
    return pd.concat(parts).groupby(level=0).sum()


def fetch(folder: Path, days: list[str], names: set[str], get, pause: float, log) -> tuple[int, int]:
    """Every session not stored yet. One whose file is faulty (2010-12-13's holds its rows twice) is marked with what was wrong and passed
    by, as one without a file is; more than FAULTY of them is a fault of the reader's and stops the run."""
    folder.mkdir(parents=True, exist_ok=True)
    n = none = 0
    for day in days:
        path = folder / f"{day}.csv"
        if path.exists() or path.with_suffix(".none").exists():
            continue
        texts = {}
        for p in PARTS:
            if p != "FNRA" or day < OWN_UNTIL:
                texts[p] = get(PART.format(p, day.replace("-", "")))
                time.sleep(pause)
        try:
            d, why = summed(texts, day), "no file"
        except ValueError as e:
            d, why = None, str(e)
            log(why)
        if d is None:
            path.with_suffix(".none").write_text(why)
            none += 1
            if sum(f.read_text() != "no file" for f in folder.glob("*.none")) > FAULTY:
                raise RuntimeError(f"more than {FAULTY} faulty files, the last {why}")
        else:
            part = path.with_suffix(".part")
            d[d.index.isin(names)].to_csv(part)
            part.rename(path)
            n += 1
        if (n + none) % 200 == 0:
            log(f"{day}: {n} sessions, {none} without a file")
    return n, none


def the_control(parts: Path, whole: Path, days: list[str]) -> int:
    """On the sessions both exist the facilities' sums must be the consolidated file's, name by name."""
    n = 0
    for day in days[-BOTH:]:
        a, b = (pd.read_csv(f / f"{day}.csv", keep_default_na=False).set_index("name") for f in (parts, whole))
        both = a.join(b, how="inner", lsuffix=" parts")
        if len(both) < 0.95 * len(b) or (both["short parts"] - both["short"]).abs().max() > 1 or (both["traded parts"] - both["traded"]).abs().max() > 1:
            raise RuntimeError(f"{day}: the facilities do not add up to the consolidated file")
        n += len(both)
    return n


# ── the trades ────────────────────────────────────────────────────────────────

def prices(names: list[str], log) -> pd.DataFrame:
    """Today's index from Yahoo, adjusted, in the form of the index's own bars."""
    import yfinance as yf
    unread.refuse(PRICES[1], "S39's prices")
    out = []
    for k in range(0, len(names), TICKERS):
        ask = {t.replace(".", "-"): t for t in names[k:k + TICKERS]}
        got = yf.download(list(ask), start=PRICES[0], end=PRICES[1], auto_adjust=True, progress=False, group_by="ticker", threads=False)
        for symbol, t in ask.items():
            if symbol in got.columns.get_level_values(0) and len(d := got[symbol].dropna(subset=["Close"])):
                out.append(d[list(ia.FIELDS.values())].assign(ticker=t, date=pd.DatetimeIndex(d.index).strftime("%Y-%m-%d")).reset_index(drop=True))
        log(f"{min(k + TICKERS, len(names))} of {len(names)} names asked for, {len(out)} answered")
    if len(out) < 0.8 * len(names):
        raise RuntimeError(f"Yahoo answered for {len(out)} of {len(names)} names")
    return pd.concat(out, ignore_index=True)


def make_trades(outdir: Path, s30: Path, index: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    exits = {"tp": demo["take_profit_pct"], "sl": demo["stop_loss_pct"], "pl": [demo["profit_lock_trigger_pct"], demo["profit_lock_trail_pct"]], "tdays": demo["max_hold_days"]}
    waits = {"tp": pk.WAIT["take_profit_pct"], "sl": pk.WAIT["stop_loss_pct"], "pl": None, "tdays": pk.WAIT["max_hold_days"]}
    raw, of = json.loads((s30 / "runs_IS.json").read_text()), ia.sectors(index / "current.csv")
    now = pd.read_csv(index / "current.csv")["Symbol"].tolist()
    ours = {str(x) for x in s5.plain(pd.Series(sorted(raw["ticker_sector"])))}
    names = [t for t in now if str(s5.plain(pd.Series([t]))[0]) not in ours and t not in ia.SAME]
    path = outdir / "bars.parquet"
    if not path.exists():
        prices(names, log).to_parquet(path, index=False)
    bars = pd.read_parquet(path)
    names = sorted(set(bars["ticker"]))
    for w, (first, last) in OLD.items():
        if (outdir / f"trades_{w}.parquet").exists():
            continue
        pre = rb._prepare(w, outdir)
        funds = [t for t in [*sorted(set(raw["sector_etf"].values())), "SPY", "^VIX"] if t in pre["raw_data"].columns.get_level_values(0)]
        market = pre["raw_data"][funds].copy()
        market.index = pd.DatetimeIndex(market.index).tz_localize(None)
        days = [d for d in pre["trading_days"] if first <= d.isoformat() <= last]
        ia._SHARED = {"bars": bars, "market": market, "sectors": of, "etf": raw["sector_etf"], "days": days, "vix": pre["vix_cache"], "vix_max": math.inf, "exits": exits, "waits": waits}
        got = [r for part in _map(ia._chunk_job, [names[k:k + ia.CHUNK] for k in range(0, len(names), ia.CHUNK)], workers) for r in part]
        d = pd.DataFrame(got, columns=ia.COLUMNS)
        d.to_parquet(outdir / f"trades_{w}.parquet", index=False)
        log(f"{w}: {len(d)} names and days, {d['ticker'].nunique()} names")


# ── the read ──────────────────────────────────────────────────────────────────

def read(outside: pd.DataFrame, ours: pd.DataFrame, share: pd.DataFrame) -> dict:
    def one(t: pd.DataFrame) -> dict:
        t = t[(t["reason"] != "END") & (t["date"] >= FROM) & (t["date"] <= TO)]
        d = t.assign(name=s5.plain(t["ticker"])).merge(share, on=["date", "name"]).dropna(subset=["share"]).reset_index(drop=True)
        return {"from": d["date"].min(), "to": d["date"].max(), "a trade": float(d["pnl"].mean()), "the least sold short less the most": s5.least(d, "share")}
    return {"1, outside our list": one(outside), "beside: of it from 2017 on, those that left with them": one(outside[outside["date"] >= OLD["OOS"][1]]), "2, our own list": one(ours)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--ours", type=Path, required=True, help="S30's folder, with the days of a high VIX")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, with them")
    ap.add_argument("--whole", type=Path, help="S5's folder of the consolidated file, for the control")
    ap.add_argument("--sales", action="store_true")
    ap.add_argument("--trades", action="store_true")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.sales:
        names = {*pd.read_csv(a.index / "current.csv")["Symbol"], *ia.table(a.index, a.ours)[0]["ticker"], *dr.table(a.ours)[0]["ticker"]}
        n, none = fetch(a.outdir / "sales", sessions(), set(s5.plain(pd.Series(sorted(names)))), s5.the_file, s5.PAUSE / 2, log)
        log(f"{n} sessions fetched, {none} without a file")
        return 0
    if a.trades:
        make_trades(a.outdir, a.ours, a.index, a.workers, log)
        return 0
    if a.whole is None:
        ap.error("the read needs --whole")
    held = the_control(a.outdir / "sales", a.whole, sessions())
    share = s5.shares(a.outdir / "sales", sessions()[:-BOTH])
    left = ia.table(a.index, a.ours)[0]
    outside = pd.concat([*(pd.read_parquet(a.outdir / f"trades_{w}.parquet") for w in OLD), left[left["date"] > OLD["OOS"][1]]], ignore_index=True)
    archive.write(a.outdir / "short_years.json", {"names and days the control held on": held, "sessions passed by": {f.stem: f.read_text() for f in sorted((a.outdir / "sales").glob("*.none"))},
                                                  **read(outside, dr.table(a.ours)[0], share)}, why=WHY)
    log("short_years.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
