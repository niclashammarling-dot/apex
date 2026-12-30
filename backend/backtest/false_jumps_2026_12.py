"""Overnight jumps in Alpaca's daily prices that no holder met: a spin-off adjusted the wrong way or not at all, a symbol another company took over.

    venv/bin/python -u -m backend.backtest.false_jumps_2026_12 OUTDIR --of FOLDER      # FOLDER with its bars mended, and false_jumps.json

Found 2026-12-30 when the prices of companies no test had read were looked through before any trade of theirs was made: CNX stands at 129
dollars the day before its coal was split off, where it closed at 16. Wyndham falls by half on the day its hotels became a company of their
own, in adjusted and unadjusted prices alike. A trade open over such a night is booked with a loss nobody made, and the order, which asks
what a name did in its last month and its last year, reads it for a year after. The index's prices of 12-23 are from the same source.

What tells them from news: on a day of news the price goes on moving and everybody trades, on the day of a spin-off neither. The limits were
set by looking at which nights they take, with no trade read: vault raw/notes/2026-12/2026-12-30-apex-the-orders-own-edge-on-names-no-test-
has-read-preregistration.md. A spin-off that took less than a quarter of the price is not looked for. A day's low or high that no neighbouring
price knows (UBS at 0.84 dollars on 2022-08-30, 14.51 at the close) is set to the day's own open or close.

What the limits miss was looked for afterwards among the trades that ended with more than 45 % lost or 35 % gained, night by night
(SPLIT_OFF). The order had not been read then, and the trades of those names alone were made again.
"""
from __future__ import annotations

import argparse
import math
import shutil
import sys
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import names_unread_2026_12 as nu

JUMP = 1.3                                   # a night is looked at when the open is this many times the close before it, or the other way
APART = 0.05                                 # share by which the move in adjusted prices may differ from the unadjusted's
ALIKE = 0.01                                 # share by which the day's own range may differ between the two, or they are two companies'
CALM, BUSY = 0.15, 10                        # a fall is false when the day's range is under this share of the jump and the volume under this many times the usual,
STILL, CROWD = 0.09, 30                      # and on a still day with more
ORDINARY = 3                                 # the same for a rise: a takeover bid makes a calm day too, but a crowd
USUAL = 20                                   # sessions the usual volume is taken over
REST = 10                                    # calendar days without a price after which the symbol may be another company's
FAR = 2                                      # times beyond the day's own open and close, the close before and the open after that a low or a high is wrong
ANOTHERS = {"XON": "from 2017-01-09 its bars are another's, a hundred shares a day at 2 to 610 dollars",      # seen by eye, and left out
            "PARA": "its bars are another's, at up to a hundred million dollars and no shares sold: Paramount's own stand under no symbol that was asked for"}
WRONG_DAYS = {("JWN", "2018-03-26"): "its low is adjusted and its open, high and close are not: 51 dollars between two days at 37 and 38"}        # the same
SPLIT_OFF = {("CFX", "2022-04-05"): "ESAB was split off and three shares made one, on a day neither calm nor still",
             ("DLPH", "2017-12-05"): "the symbol went from Delphi Automotive to the company split off from it, and everybody traded"}     # what the limits miss
PRICES = ["Open", "High", "Low", "Close"]
BESIDE = ("members.csv", "current.csv", "unread.json", "source_commit.txt")   # what goes along with the prices


def jumps(bars: pd.DataFrame) -> pd.DataFrame:
    """Every night whose move is a JUMP: the move, the day's range as a share of it, the volume against the usual, and whether the symbol had rested."""
    d = bars.sort_values(["ticker", "date"], ignore_index=True)
    of = d.groupby("ticker")
    before, last, sold = of["date"].shift(), of["Close"].shift(), of["Volume"].shift()
    usual = of["Volume"].transform(lambda v: v.shift().rolling(USUAL, min_periods=5).median())
    out = pd.DataFrame({"ticker": d["ticker"], "date": d["date"], "before": before, "over": d["Open"] / last, "range": d["High"] / d["Low"],
                        "crowd": d["Volume"] / usual.where(usual > 0), "rested": (sold == 0) | ((pd.to_datetime(d["date"]) - pd.to_datetime(before)).dt.days > REST)})
    out = out[np.log(out["over"]).abs() >= math.log(JUMP)]
    return out.assign(calm=np.log(out["range"]) / np.log(out["over"]).abs()).reset_index(drop=True)


def unadjusted(j: pd.DataFrame, headers: dict, pace, ask=nu.asked) -> pd.Series:
    """The same nights' moves in unadjusted prices, a month of them in a question; nothing where the source has none, or another company's."""
    out = pd.Series(np.nan, index=j.index)
    for _, g in j[~j["rested"]].groupby(j["date"].str[:7]):
        symbols = sorted(set(g["ticker"].str.split("~").str[0]))
        end = min(g["date"].max(), unread.until())
        got = ask(symbols, (date.fromisoformat(g["before"].min()) - timedelta(days=1)).isoformat(), end, end, "raw", headers, pace)
        for i, r in g.iterrows():
            day = {b["t"][:10]: b for b in got.get(r["ticker"].split("~")[0], [])}
            if r["before"] in day and r["date"] in day and abs(day[r["date"]]["h"] / day[r["date"]]["l"] / r["range"] - 1) < ALIKE:
                out[i] = day[r["date"]]["o"] / day[r["before"]]["c"]
    return out


def false_ones(j: pd.DataFrame) -> pd.Series:
    """Which of the nights no holder met, and why; empty where the move was the market's. A volume that is not known makes no day ordinary."""
    size, raw, down = np.log(j["over"]).abs(), np.log(j["raw"]).abs(), j["over"] < 1
    wrongly = ((j["over"] / j["raw"] - 1).abs() > APART) & (size > raw)
    fall = down & ((j["calm"] < CALM) & (j["crowd"] < BUSY) | (j["calm"] < STILL) & ~(j["crowd"] >= CROWD))
    rise = ~down & (j["calm"] < CALM) & (j["crowd"] < ORDINARY)
    seen = pd.Series(list(zip(j["ticker"], j["date"])), index=j.index).isin(list(SPLIT_OFF))
    return pd.Series(np.select([seen, j["rested"], wrongly, fall, rise], ["a company split off, seen by eye", "the symbol had rested", "adjusted the wrong way", "a fall and then a calm day",
                                                                          "a rise and then an ordinary day"], ""), index=j.index)


def mended(bars: pd.DataFrame, false: pd.DataFrame) -> pd.DataFrame:
    """The prices with each false night taken out: what came before is scaled so that the day opens where the one before it closed."""
    out = bars.sort_values(["ticker", "date"], ignore_index=True)
    at = {t: g.index for t, g in out.groupby("ticker") if t in set(false["ticker"])}
    k = np.ones(len(out))
    for r in false.itertuples():
        i = at[r.ticker]
        k[i[out.loc[i, "date"] < r.date]] *= r.over
    out[PRICES] = out[PRICES].mul(k, axis=0)
    return out


def wrong_ends(bars: pd.DataFrame) -> tuple[pd.DataFrame, list[tuple[str, str]]]:
    """The prices with a low or a high FAR beyond every neighbour, on a day of ordinary volume, set to the day's own open or close; and which days."""
    d = bars.sort_values(["ticker", "date"], ignore_index=True)
    of = d.groupby("ticker")
    beside = pd.concat([d["Open"], d["Close"], of["Close"].shift(), of["Open"].shift(-1)], axis=1)
    usual = of["Volume"].transform(lambda v: v.shift().rolling(USUAL, min_periods=5).median())
    plain = d["Volume"] < ORDINARY * usual
    low, high = plain & (d["Low"] * FAR < beside.min(axis=1)), plain & (d["High"] > FAR * beside.max(axis=1))
    d.loc[low, "Low"] = d.loc[low, ["Open", "Close"]].min(axis=1)
    d.loc[high, "High"] = d.loc[high, ["Open", "Close"]].max(axis=1)
    return d, list(zip(d.loc[low | high, "ticker"], d.loc[low | high, "date"]))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--of", type=Path, required=True, help="a folder with bars.parquet and who was on the list (names_unread or index_as_it_was)")
    a = ap.parse_args(argv)
    t0 = time.time()
    archive.producer(nu.WHY)                                                    # a changed tree is refused before anything is asked
    a.outdir.mkdir(parents=True, exist_ok=True)
    if a.outdir.resolve() == a.of.resolve():
        raise ValueError("the mended prices would stand on the fetched")
    bars = pd.read_parquet(a.of / "bars.parquet")
    wrong = pd.Series(list(zip(bars["ticker"], bars["date"])), index=bars.index).isin(list(WRONG_DAYS))
    bars, ends = wrong_ends(bars[~bars["ticker"].isin(ANOTHERS) & ~wrong])
    j = jumps(bars)
    j["raw"] = unadjusted(j, lp._keys(), lp.Pace(lp.CALLS_A_MINUTE))
    j["why"] = false_ones(j)
    false = j[j["why"] != ""]
    mended(bars, false).to_parquet(a.outdir / "bars.parquet", index=False)
    for name in BESIDE:
        if (a.of / name).exists():
            shutil.copy(a.of / name, a.outdir / name)
    archive.write(a.outdir / "false_jumps.json", {"names": int(bars["ticker"].nunique()), "nights looked at": len(j), "not found unadjusted": int((j["raw"].isna() & ~j["rested"]).sum()),
                                                  "taken out": {w: int(n) for w, n in false["why"].value_counts().items()}, "lows and highs no neighbour knows": ends, "left out": ANOTHERS, "days left out": [[*d, why] for d, why in WRONG_DAYS.items()], "nights": j.astype(object).where(j.notna(), None).to_dict("records")}, why=nu.WHY)
    print(f"[{timedelta(seconds=int(time.time() - t0))}] {len(j)} nights looked at, {len(false)} taken out: {false['why'].value_counts().to_dict()}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
