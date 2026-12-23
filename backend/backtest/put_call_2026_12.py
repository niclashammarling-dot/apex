"""S4: does the put/call ratio of open interest say anything of what a name earns?

    venv/bin/python -u -m backend.backtest.put_call_2026_12 OUT.json [--db PATH] [--workers 3]             # the three reads, and the table beside it
    venv/bin/python -m backend.backtest.put_call_2026_12 OUT.json --after                                 # asked after them: does it hold?

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-23-apex-s4-does-the-put-call-ratio-say-what-a-name-earns-
preregistration.md. The ratios are the collector's own rows, one a name and session, read only; each name's trade begins at that day's
close with demo's exits, on the engine's prices. Three differences within the day: the line both books use, the name's own usual level,
and the day's order.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import add_to_held_2026_12 as ah
from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb

WHY = "raw/notes/2026-12/2026-12-23-apex-s4-does-the-put-call-ratio-say-what-a-name-earns-preregistration.md"
PRICES = ["2019-01-02", "2026-12-17"]        # the monthly table's own window, already fetched
LAST = "2026-12-01"                          # yfinance's figure is exact until here and stale after
EARLIER = 10                                 # rows a name needs behind it before its usual level is one
READS = ("under the line of 0.85", "under its own usual level", "the day's lowest fifth less its highest")


def ratios(db: Path) -> pd.DataFrame:
    """Name, session and ratio, dislocation days left out as both books' baseline does."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        return pd.read_sql_query("SELECT ticker, date, pcr FROM lock4_pcr_history WHERE is_dislocation = 0 AND date <= ? ORDER BY date, ticker", c, params=(LAST,))
    finally:
        c.close()


def usual(d: pd.DataFrame) -> pd.Series:
    """The median of the name's own earlier rows, NaN before EARLIER of them."""
    return d.sort_values("date").groupby("ticker")["pcr"].transform(lambda s: s.shift(1).expanding(min_periods=EARLIER).median())


def with_trades(d: pd.DataFrame, workers: int) -> pd.DataFrame:
    """Each row's trade from that day's close, on demo's exits; a name or day without a price is left out."""
    from backend.backtest import engine_fast as ef
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    with only_open(all_open=True):
        pre = ef.precompute(*PRICES)
        P = ld.panels(pre)
    day, name = {x: i for i, x in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
    d = d[d["date"].isin(day) & d["ticker"].isin(name)].reset_index(drop=True)
    cells = [(day[x], name[t]) for x, t in zip(d["date"], d["ticker"])]
    known = P["close"].notna().to_numpy()
    keep = [bool(known[c]) for c in cells]
    d, cells = d[keep].reset_index(drop=True), [c for c, k in zip(cells, keep) if k]
    ah._SHARED = {"pre": pre, "P": P, "files": {"demo": rb.files()[0]}}
    got = {(i, j): rest for part in _map(ah._trade_job, [cells[k:k + dr.CHUNK] for k in range(0, len(cells), dr.CHUNK)], workers) for i, j, *rest in part}
    d = d.join(pd.DataFrame([got[c] for c in cells], columns=["pnl", "reason", "hold"], index=d.index)).assign(sector=[P["sector"][t] for t in d["ticker"]])
    return d.merge(dr.known_at(dr.moves(pre), pre["ticker_sector"], pre["sector_etf"]), on=["date", "ticker"], how="left")


def read(d: pd.DataFrame) -> dict:
    """The three differences; `d` has ticker, date, pcr, usual, pnl and reason."""
    from backend.gate.l5_positioning import PCR_THRESHOLD
    e = d[d["reason"] != "END"].reset_index(drop=True)
    under, own = e["pcr"] < PCR_THRESHOLD, e["pcr"] < e["usual"]
    known = e["usual"].notna()
    line = en.cell(en.one_side(e, under), 1, e.loc[under, "pnl"].to_numpy(float))
    low = en.cell(en.one_side(e, own & known, ~own & known), len(READS), e.loc[own & known, "pnl"].to_numpy(float))
    order = en.cell(dr.fifths(e.assign(low=-e["pcr"]), "low"), len(READS))
    return {"names and days": len(e), "not ended": int((d["reason"] == "END").sum()), "sessions": int(e["date"].nunique()), "from": e["date"].min(), "to": e["date"].max(),
            "under the line": float(under.mean()), "a trade": float(e["pnl"].mean()), "the trades": od.tail(e["pnl"].to_numpy(float)), **dict(zip(READS, (line, low, order))),
            "month by month, under the line less the others": {m: float(x.mean()) for m, x in en.one_side(e, under).groupby(lambda x: x[:7])}}


# ── asked after the read ──────────────────────────────────────────────────────
# Registered nowhere (2026-12-23): the second read stood at 98 of 100 after three looks, on eight months of one year.

def beside_the_looks(e: pd.DataFrame) -> dict:
    """Under its own usual level or not, with S30's six looks and the volatility taken out: the ratio's own slope a day, all as places."""
    price = [*dr.LOOKS, "volatility"]
    e = e.dropna(subset=["usual", *price])
    days, out = [], []
    for day, g in e.groupby("date"):
        x = np.column_stack([np.ones(len(g)), (g["pcr"] < g["usual"]).to_numpy(float), g[price].rank(pct=True).to_numpy(float) - 0.5])
        if len(g) >= 2 * x.shape[1] and 0 < x[:, 1].sum() < len(g):
            days.append(day)
            out.append(float(np.linalg.lstsq(x, g["pnl"].to_numpy(float), rcond=None)[0][1]))
    r = co._daily(pd.Series(out, index=days))
    return {**r, **od.of_trades(r, 1)}


def after(d: pd.DataFrame) -> dict:
    """The name's own usual level again: beside the looks at price, within its sector, by halves, a session late, further ahead, and with each
    sector and each month left out."""
    e = d[(d["reason"] != "END") & d["usual"].notna()].sort_values(["ticker", "date"]).reset_index(drop=True)
    under = e["pcr"] < e["usual"]
    late = e.groupby("ticker")["pcr"].shift(1)

    def lead(x: pd.DataFrame, u: pd.Series, value: str = "pnl") -> dict:
        r = en.cell(en.one_side(x, u, ~u, value), 1)
        return {k: r[k] for k in ("gain a trade", "odds of 100", "lower end", "days", "ci95") if k in r}
    half = sorted(e["date"].unique())[e["date"].nunique() // 2]
    inside = e.assign(pnl=e["pnl"] - e.groupby(["date", "sector"])["pnl"].transform("mean"))
    known = late.notna()
    usual_rank = (e["pcr"] / e["usual"] - 1).rename("over")
    out = {"beside price's six looks and the volatility": beside_the_looks(e), "within its sector": lead(inside, under), f"before {half}": lead(e[e["date"] < half], under[e["date"] < half]),
           f"from {half}": lead(e[e["date"] >= half], under[e["date"] >= half]), "by the session before's ratio": lead(e[known], (late < e["usual"])[known]),
           "the fifth furthest under its level less the fifth furthest over": en.cell(dr.fifths(e.assign(low=-usual_rank), "low"), 1)}
    for h in dr.AHEAD:
        x = e[e[f"next {h}"].notna()]
        out[f"the price alone, {h} sessions on"] = lead(x, under[x.index], f"next {h}")
    out["one left out, the gain a trade"] = {"sector": {s: lead(e[e["sector"] != s], under[e["sector"] != s])["gain a trade"] for s in sorted(e["sector"].unique())},
                                             "month": {m: lead(e[e["date"].str[:7] != m], under[e["date"].str[:7] != m])["gain a trade"] for m in sorted(e["date"].str[:7].unique())}}
    out["names under their level that stand under 0.85, and over it"] = {k: lead(e[s], under[s]) for k, s in (("under", e["pcr"] < 0.85), ("over", e["pcr"] >= 0.85))}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "apex.db")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--after", action="store_true", help="what was asked after the three reads, on the stored table")
    a = ap.parse_args(argv)
    table = a.out.with_suffix(".parquet")
    if a.after:
        out = a.out.with_name(a.out.stem + "_after.json")
        archive.write(out, after(pd.read_parquet(table)), why=WHY)
        print(f"{out} written")
        return 0
    d = ratios(a.db)
    d = with_trades(d.assign(usual=usual(d)), a.workers)
    d.to_parquet(table, index=False)
    archive.write(a.out, read(d), why=WHY)
    print(f"{a.out} written: {len(d)} names and days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
