"""S4: does the put/call ratio of open interest say anything of what a name earns?

    venv/bin/python -u -m backend.backtest.put_call_2026_12 OUT.json [--db PATH] [--workers 3]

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

import pandas as pd

from backend.backtest import add_to_held_2026_12 as ah
from backend.backtest import archive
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
    return d.join(pd.DataFrame([got[c] for c in cells], columns=["pnl", "reason", "hold"], index=d.index))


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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--db", type=Path, default=Path(__file__).resolve().parents[2] / "data" / "apex.db")
    ap.add_argument("--workers", type=int, default=3)
    a = ap.parse_args(argv)
    d = ratios(a.db)
    d = with_trades(d.assign(usual=usual(d)), a.workers)
    archive.write(a.out, read(d), why=WHY)
    print(f"{a.out} written: {len(d)} names and days")
    return 0


if __name__ == "__main__":
    sys.exit(main())
