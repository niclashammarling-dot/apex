"""S30 and S5 held against names mixed by lot: the order demo buys by, and the names least sold short.

    venv/bin/python -m backend.backtest.by_lot_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --early S39DIR --sales SALESDIR          # by_lot.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-the-order-and-the-short-sellers-held-against-names-mixed-
by-lot-preregistration.md. A look that keeps to the same names carries what the names are, and drawing months does not see it
(new_each_day_2026_12.by_lot). The trades are demo's, HIGHDIR's; the order's weights S30's own for each window of years; the share sold short
is that of five sessions, as S5 read it (short_uses_2026_12).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import new_each_day_2026_12 as nd
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import short_years_2026_12 as sy

WHY = "raw/notes/2026-12/2026-12-24-apex-the-order-and-the-short-sellers-held-against-names-mixed-by-lot-preregistration.md"
ORDER, SHORT = "the day's order", "the least sold short"
SURE = 90                                    # odds of 100 by lot
PERHAPS = 60                                 # under this the order is put to him before Monday
OURS, INDEX = "our own list", "the index outside our list"


def looked(trades: pd.DataFrame, look: str) -> dict:
    """Highest fifth of the day less the lowest, by months drawn and by lot."""
    d = trades.dropna(subset=[look])[["date", "ticker", "pnl", look]].reset_index(drop=True)
    by_months = en.cell(dr.fifths(d, look), 1)
    return {"names and days": len(d), "from": d["date"].min(), "to": d["date"].max(), "by months drawn": {k: by_months[k] for k in ("odds of 100", "gain a trade", "ci95", "days")}, "by lot": nd.by_lot(d, "pnl", (look,))[look]}


def answers(index: dict) -> dict[str, str]:
    order, short = (index[k]["by lot"]["odds of 100"] for k in (ORDER, SHORT))
    return {ORDER: "it stands as told" if order >= SURE else "it goes in as ruled, with the lower odds told" if order >= PERHAPS else "put to him before Monday",
            SHORT: "stays a fact of the names" if short >= SURE else "leaning, and no more"}


def read(high: Path, s30: Path, early: Path, sales: Path) -> dict:
    weights = json.loads((s30 / "direction.json").read_text())["B, the score chosen beforehand"]["weights"]
    week = su.share(*su.daily([(early / "sales", sy.sessions()[:-sy.BOTH]), (sales, s5.sessions())]), su.WEEK)
    out = {}
    for name, d in ((INDEX, ia.table(high / "index", high / "s30")[0]), (OURS, dr.table(high / "s30")[0])):
        d = d[d["reason"] != "END"].reset_index(drop=True)
        d = d.assign(**{ORDER: ia.order_place(d, weights)}, name=s5.plain(d["ticker"]).to_numpy()).merge(su.long(-week, SHORT), on=["date", "name"], how="left")
        out[name] = {k: looked(d, k) for k in (ORDER, SHORT)}
    return {"the answers": answers(out[INDEX]), **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("high", "s30", "early", "sales"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    archive.write(a.outdir / "by_lot.json", read(a.high, a.s30, a.early, a.sales), why=WHY)
    print("by_lot.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
