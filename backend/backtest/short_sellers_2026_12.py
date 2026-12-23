"""S5: do the short sellers know something? FINRA's short sales a day and short interest twice a month, against each name's trades.

    venv/bin/python -u -m backend.backtest.short_sellers_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --fetch     # one file a session, two a month
    venv/bin/python -m backend.backtest.short_sellers_2026_12 OUTDIR --ours S30DIR --index INDEXDIR                # short_sellers.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s5-do-the-short-sellers-know-something-preregistration.md.
The files are FINRA's public ones: the consolidated short sale volume (what is reported to its facilities, about half of all trading) and
the equity short interest. One question a file with a pause between; the rows of our names and the index's kept, the rest thrown away.
The trades are S30's and the index's with the days of a high VIX (old_rules_2026_12 --high).
"""
from __future__ import annotations

import argparse
import sys
import time
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od

WHY = "raw/notes/2026-12/2026-12-23-apex-s5-do-the-short-sellers-know-something-preregistration.md"
SALES = "https://cdn.finra.org/equity/regsho/daily/CNMSshvol{}.txt"
INTEREST = "https://cdn.finra.org/equity/otcmarket/biweekly/shrt{}.csv"
FIRST = "2018-08-01"                         # the earliest day FINRA's file is given for
FIRST_INTEREST = "2017-12-29"
LAST = "2026-10-16"                          # the last day the trades reach
SUM = 5                                      # sessions the short sales are summed over
HELD = 4                                     # of them that must hold a file
KNOWN = 10                                   # sessions after its date before a short interest is taken as known
BACK = 60                                    # sessions a name's usual level is taken from
LEAST = 20                                   # of them that must hold a share
LOOKS = 2                                    # the two reads that decide
PAUSE = 0.6                                  # seconds between two questions


def plain(symbol: pd.Series) -> pd.Series:
    """BRK.B, BF-B and BF/B as BRKB, BFB: one name in every source."""
    return symbol.str.replace("[^A-Za-z0-9]", "", regex=True)


# ── the files ─────────────────────────────────────────────────────────────────

def sales(text: str, day: str) -> pd.DataFrame:
    """Name -> shares sold short and shares traded; a file of another day, or one cut short of its own count, is refused."""
    lines = text.strip().splitlines()
    head, rows = lines[0].split("|"), [x.split("|") for x in lines[1:]]
    if head[:3] != ["Date", "Symbol", "ShortVolume"]:
        raise ValueError(f"{day}: the answer began {lines[0][:80]!r}")
    if len(rows[-1]) == 1:
        told, rows = int(rows[-1][0]), rows[:-1]
        if told != len(rows):
            raise ValueError(f"{day}: {len(rows)} rows where the file tells of {told}")
    d = pd.DataFrame(rows, columns=head)
    if set(d["Date"]) != {day.replace("-", "")}:
        raise ValueError(f"{day}: rows of another day, {sorted(set(d['Date']))[:3]}")
    return pd.DataFrame({"name": plain(d["Symbol"]), "short": d["ShortVolume"].astype(float), "traded": d["TotalVolume"].astype(float)}).groupby("name").sum()


def interest(text: str, day: str) -> pd.DataFrame:
    """Name -> shares standing short and the days of trading they are. A line is a row: a quote inside a company's name is a character like
    the others (read as csv, one such swallowed the rows after it)."""
    lines = [[f.strip('"') for f in x.split("|")] for x in text.strip().splitlines()]
    if "daysToCoverQuantity" not in lines[0]:
        raise ValueError(f"{day}: the answer began {text[:80]!r}")
    odd = [x for x in lines if len(x) != len(lines[0])]
    if odd:
        raise ValueError(f"{day}: {len(odd)} rows of another width, the first {odd[0][:3]}")
    rows = [dict(zip(lines[0], x)) for x in lines[1:]]
    if {r["settlementDate"] for r in rows} != {day}:
        raise ValueError(f"{day}: rows of another day")
    d = pd.DataFrame({"name": plain(pd.Series([r["symbolCode"] for r in rows])), "short": pd.to_numeric([r["currentShortPositionQuantity"] or 0 for r in rows]),
                      "volume": pd.to_numeric([r["averageDailyVolumeQuantity"] or 0 for r in rows])})
    d = d.groupby("name").sum()
    return d.assign(cover=(d["short"] / d["volume"].where(d["volume"] > 0)))


def the_file(url: str) -> str | None:
    """None where the house has no file for the day."""
    import requests
    r = requests.get(url, timeout=(5, 60))
    if r.status_code in (403, 404):
        return None
    r.raise_for_status()
    return r.text


def fetch(folder: Path, days: list[str], url: str, read, names: set[str], get, pause: float, log) -> tuple[int, int]:
    """Every day not stored yet, the rows of `names` alone; a day without a file is marked, and any other fault stops the run."""
    folder.mkdir(parents=True, exist_ok=True)
    n = none = 0
    for day in days:
        path = folder / f"{day}.csv"
        if path.exists() or path.with_suffix(".none").exists():
            continue
        text = get(url.format(day.replace("-", "")))
        if text is None:
            path.with_suffix(".none").touch()
            none += 1
        else:
            d = read(text, day)
            part = path.with_suffix(".part")
            d[d.index.isin(names)].to_csv(part)
            part.rename(path)
            n += 1
        if (n + none) % 200 == 0:
            log(f"{day}: {n} files, {none} days without one")
        time.sleep(pause)
    return n, none


def sessions(first: str = FIRST) -> list[str]:
    from backend.market_calendar import _nyse_year
    return [d.isoformat() for y in range(int(first[:4]), int(LAST[:4]) + 1) for d in _nyse_year(y) if first <= d.isoformat() <= LAST]


def settlements(days: list[str]) -> list[str]:
    """The two dates a month: the last session to the fifteenth, and the last of the month."""
    d = pd.Series(days)
    month = d.str[:7]
    mid = d[d.str[8:] <= "15"].groupby(month).max()
    full = month.unique()[:-1] if d.iloc[-1][8:] < "26" else month.unique()
    return sorted([*mid[mid.str[8:] >= "10"], *d.groupby(month).max()[full]])


# ── what is known on a day ────────────────────────────────────────────────────

def shares(folder: Path, days: list[str]) -> pd.DataFrame:
    """Session, name, the share sold short of the five sessions before the day, and its usual level."""
    parts = [pd.read_csv(folder / f"{d}.csv", keep_default_na=False).assign(date=d) for d in days if (folder / f"{d}.csv").exists()]
    lacking = [d for d in days if not (folder / f"{d}.csv").exists() and not (folder / f"{d}.none").exists()]
    if lacking:
        raise FileNotFoundError(f"{len(lacking)} sessions neither stored nor marked, the first {lacking[0]}")
    short, traded = (pd.concat(parts).pivot(index="date", columns="name", values=k).reindex(days) for k in ("short", "traded"))
    s, t = (x.rolling(SUM, min_periods=HELD).sum().shift(1) for x in (short, traded))
    share = s / t.where(t > 0)
    out = pd.concat({"share": share.stack(), "usual share": share.shift(1).rolling(BACK, min_periods=LEAST).median().stack()}, axis=1)
    out.index.names = ["date", "name"]
    return out.reset_index()


def covers(folder: Path, dates: list[str], days: list[str]) -> pd.DataFrame:
    """Session, name, the newest short interest known: days to cover, and the change in shares since the file before."""
    at, rows, before = {d: k for k, d in enumerate(days)}, {}, None
    for day in dates:
        path = folder / f"{day}.csv"
        if not path.exists():
            before = None
            continue
        d = pd.read_csv(path, keep_default_na=False).set_index("name")
        d["cover"] = pd.to_numeric(d["cover"], errors="coerce")
        d["change"] = d["short"] / before.where(before > 0) - 1 if before is not None else np.nan
        before = d["short"]
        rows[day] = d[["cover", "change"]]
    known = sorted((at[day] + KNOWN, day) for day in rows)
    out = []
    for (k, day), nxt in zip(known, [*(x[0] for x in known[1:]), len(days)]):
        for i in range(k, min(nxt, len(days))):
            out.append(rows[day].assign(date=days[i]))
    return pd.concat(out).reset_index()


def beside(trades: pd.DataFrame, share: pd.DataFrame, cover: pd.DataFrame) -> pd.DataFrame:
    d = trades[trades["reason"] != "END"].assign(name=lambda x: plain(x["ticker"]))
    return d.merge(share, on=["date", "name"], how="left").merge(cover, on=["date", "name"], how="left").dropna(subset=["share", "cover"], how="all").reset_index(drop=True)


# ── the reads ─────────────────────────────────────────────────────────────────

def least(d: pd.DataFrame, by: str, looks: int = 1) -> dict:
    """The fifth lowest on `by` less the fifth highest, day by day, and each year."""
    f = dr.fifths(d.assign(look=-d[by]), "look")
    e = d.dropna(subset=[by])
    return {**en.cell(f, looks), "names and days": len(e), "names": int(e["ticker"].nunique()), "by year": {y: float(x.mean()) for y, x in f.groupby(f.index.str[:4])}}


def without_price(d: pd.DataFrame, by: str) -> dict:
    """The slope a day of the least sold short with price's six looks and the volatility taken out, all as places."""
    price = [*dr.LOOKS, "volatility"]
    e, days, out = d.dropna(subset=[by, *price]), [], []
    for day, g in e.groupby("date"):
        x = np.column_stack([np.ones(len(g)), 0.5 - g[by].rank(pct=True).to_numpy(float), g[price].rank(pct=True).to_numpy(float) - 0.5])
        if len(g) >= 2 * x.shape[1]:
            days.append(day)
            out.append(float(np.linalg.lstsq(x, g["pnl"].to_numpy(float), rcond=None)[0][1]))
    r = co._daily(pd.Series(out, index=days))
    return {**r, **od.of_trades(r, 1)}


def of_list(d: pd.DataFrame) -> dict:
    usual = d.dropna(subset=["share", "usual share"])
    return {"from": d["date"].min(), "to": d["date"].max(), "a trade": float(d["pnl"].mean()), "1, the least sold short of five sessions less the most": least(d, "share", LOOKS),
            "2, the fewest days to cover less the most": least(d, "cover", LOOKS), "beside: under its own usual share less the others": en.cell(en.one_side(usual, usual["share"] < usual["usual share"]), 1),
            "beside: short interest falling most less rising most": least(d, "change"), "beside: 1 with price's looks taken out": without_price(d, "share"),
            "beside: 2 with price's looks taken out": without_price(d, "cover")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--ours", type=Path, required=True, help="S30's folder, with the days of a high VIX")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, with them")
    ap.add_argument("--fetch", action="store_true", help="ask FINRA for the files that are not stored")
    a = ap.parse_args(argv)
    ours, index = dr.table(a.ours)[0], ia.table(a.index, a.ours)[0]
    days, dates = sessions(), settlements(sessions(FIRST_INTEREST[:8] + "01"))
    dates = [d for d in dates if d >= FIRST_INTEREST and date.fromisoformat(d) <= date.fromisoformat(LAST)]
    if a.fetch:
        names = set(plain(pd.Series(sorted({*ours["ticker"], *index["ticker"]}))))
        for folder, asked, url, reader in (("interest", dates, INTEREST, interest), ("sales", days, SALES, sales)):
            n, none = fetch(a.outdir / folder, asked, url, reader, names, the_file, PAUSE, lambda m: print(m, flush=True))
            print(f"{folder}: {n} files fetched, {none} days without one, {len(asked)} asked for", flush=True)
        return 0
    share, cover = shares(a.outdir / "sales", days), covers(a.outdir / "interest", dates, sessions(FIRST_INTEREST))
    lacking = {k: len(list((a.outdir / k).glob("*.none"))) for k in ("sales", "interest")}
    archive.write(a.outdir / "short_sellers.json", {"days without a file": lacking, "the index as it was": of_list(beside(index, share, cover)), "our own list": of_list(beside(ours, share, cover))}, why=WHY)
    print("short_sellers.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
