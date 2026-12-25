"""R244, R245: what a purchase gives when the price has stood still, which is what a share does whose company has agreed to be bought for cash.

    venv/bin/python -m backend.backtest.still_price_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR          # still_price.json

Shown and not decided on (vault raw/notes/2026-12/2026-12-25-apex-what-the-sentiment-lock-was-really-asked.md § What Claude is told before it
answers): how large the hole is that a question to Claude would close. A still price is known on the day, so offers that fell through are in it.
The trades are demo's on the index as it was, HIGHDIR's; the place in the day's order S30's, fitted on earlier years.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od

WHY = "raw/notes/2026-12/2026-12-25-apex-what-the-sentiment-lock-was-really-asked.md"
BACK = 10                                    # sessions the swing is taken over
STILL = [0.002, 0.003, 0.004]                # a daily swing under this
PLACES = 14                                  # demo's


def side(d: pd.DataFrame, days: int) -> dict:
    x = d["pnl"].to_numpy(float)
    first = d[d["nr"] <= PLACES]
    return {"names and days": len(d), "names": int(d["ticker"].nunique()), "a trade": float(x.mean()), "sessions held": float(d["hold"].mean()), "a session held": float(x.sum() / d["hold"].sum()),
            "worst twentieth": od.tail(x)["worst twentieth"], "at the stop loss, of 100": round(100 * float((d["reason"] == "SL").mean()), 1), "among the day's first": len(first), "purchases a year among them": round(len(first) / d["hold"].mean() / days * od.YEAR, 2)}


def of_table(d: pd.DataFrame, close: pd.DataFrame) -> dict:
    """`d`: the trades with their place in the day's order (`order`); `close`: every name's closes. A purchase holds its place for as long as the
    trade lasts, so the names and days among the day's first are divided by that."""
    swing = close.pct_change(fill_method=None).rolling(BACK, min_periods=BACK).std().stack().rename("swing").reset_index().set_axis(["date", "ticker", "swing"], axis=1)
    e = d.assign(nr=d.groupby("date")["order"].rank(ascending=False)).merge(swing, on=["date", "ticker"], how="left")
    e, days = e[(e["reason"] != "END") & e["swing"].notna()], d["date"].nunique()
    return {**{f"under {100 * s:g} % a day": side(e[e["swing"] < s], days) for s in STILL if (e["swing"] < s).any()}, "the others": side(e[e["swing"] >= STILL[-1]], days)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, required=True)
    ap.add_argument("--s30", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    weights = json.loads((a.s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    d = ia.table(a.high / "index", a.high / "s30")[0]
    close = pd.read_parquet(a.high / "index" / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    archive.write(a.outdir / "still_price.json", {"from": d["date"].min(), "to": d["date"].max(), **of_table(d.assign(order=ia.order_place(d, weights)), close)}, why=WHY)
    print("still_price.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
