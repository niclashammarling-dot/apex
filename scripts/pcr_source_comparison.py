"""R126: Alpaca's open interest beside yfinance's over twenty sessions: does the put/call check decide the same?

    venv/bin/python scripts/pcr_source_comparison.py OUT.json [--db PATH]

Read only. The criteria, the two pairings and the rule that chooses between them were sealed before the first collection: vault
raw/notes/2026-11/2026-11-22-apex-r126-pcr-source-comparison-preregistration.md (R129, R130, and its amendments). The verdict: the check
passes or fails the same way on 95 % of the ticker-days in each book by that book's own line, and the ratios lie no further apart than
yfinance's own change from day to day (3.7 %). exit 0 whatever the verdict; 2 when the twenty sessions are not all there.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

WHY = "raw/notes/2026-11/2026-11-22-apex-r126-pcr-source-comparison-preregistration.md"
FIRST, LAST, SESSIONS = "2026-11-23", "2026-12-21", 20
SINCE = "2026-11-02"                         # complete chains from here on: yfinance's own change from day to day is measured from it
AGREE, SIZE = 0.95, 0.037                    # R129: the share of ticker-days decided alike; the median ticker's difference
SIZE_PAIRS, OWN_CHANGES = 10, 8              # sessions a ticker needs in the difference; changes it needs in its own
STEADY = 0.95                                # R130: each source's own timing
NEAR = 0.10                                  # a ratio this near the line, as a share of it
HALF_OF = {"live": 0.105, "demo": 0.115}     # near-the-line shares under these say little (half of 2026-11-22's)
APART = 0.05                                 # the rows of L5 against the collector's: further apart than this and the switch waits
NO_RATIO = (0.0, 99.0)
BOOKS = ("live", "demo")
YF, ALPACA = "yf", "alpaca"


def lines(rows: pd.DataFrame) -> tuple[dict[str, float], float]:
    """Ticker -> demo's line, and the pooled one for a ticker without rows: `pcr_baseline._build` on the same rows (a test holds them alike)."""
    from backend.gate.pcr_baseline import PCR_DESIGN_PCT, PCR_SHRINK_K
    pooled = float(np.percentile(rows["pcr"], PCR_DESIGN_PCT))
    out = {}
    for t, x in rows.groupby("ticker")["pcr"]:
        w = len(x) / (len(x) + PCR_SHRINK_K)
        out[t] = round(w * float(np.percentile(x, PCR_DESIGN_PCT)) + (1 - w) * pooled, 4)
    return out, round(pooled, 4)


def paired(yf: pd.DataFrame, al: pd.DataFrame, sessions: list[str]) -> dict[str, pd.DataFrame]:
    """The three pairings: the same run; the open interest two sessions before the run (the latest read of it); the run the session before."""
    at = {d: k for k, d in enumerate(sessions)}
    y = yf[yf["date"].between(FIRST, LAST)].rename(columns={"pcr": YF})[["ticker", "date", YF]]
    a = al.rename(columns={"pcr": ALPACA})[["ticker", "date", "oi_date", ALPACA]]
    before = {n: {d: sessions[k - n] for d, k in at.items() if k >= n} for n in (1, 2)}
    old = y.assign(oi_date=y["date"].map(before[2])).merge(a.rename(columns={"date": "read"}), on=["ticker", "oi_date"])
    old = old[old["read"] <= old["date"]].sort_values("read").drop_duplicates(["ticker", "date"], keep="last")
    return {"P1, the same run": y.merge(a, on=["ticker", "date"]).reset_index(drop=True), "P2, open interest two sessions before": old.reset_index(drop=True),
            "beside them, Alpaca as read the session before": y.assign(read=y["date"].map(before[1])).merge(a.rename(columns={"date": "read"}), on=["ticker", "read"]).reset_index(drop=True)}


def own_change(yf: pd.DataFrame) -> pd.Series:
    """Ticker -> yfinance's median change from one row to the next since SINCE, as a share."""
    x = yf[(yf["date"] >= SINCE) & ~yf["pcr"].isin(NO_RATIO)].sort_values("date")
    c = x.groupby("ticker")["pcr"].transform(lambda s: (s / s.shift(1) - 1).abs())
    g = c.groupby(x["ticker"])
    return g.median()[g.count() >= OWN_CHANGES]


def agreement(p: pd.DataFrame, line: pd.Series) -> dict:
    """How often both ratios fall on the same side of the line, on all ticker-days and on those near it."""
    same = (p[YF] < line) == (p[ALPACA] < line)
    near = (p[YF] / line - 1).abs() <= NEAR
    return {"ticker-days": len(p), "decided alike": float(same.mean()), "passes, yfinance": float((p[YF] < line).mean()), "passes, Alpaca": float((p[ALPACA] < line).mean()),
            "near the line": float(near.mean()), "near ones decided alike": float(same[near].mean()) if near.any() else None}


def size(p: pd.DataFrame, own: pd.Series) -> dict:
    """The median ticker's median difference, and the tickers that lie further apart than their own change from day to day."""
    q = p[~p[YF].isin(NO_RATIO) & ~p[ALPACA].isin(NO_RATIO)]
    g = (q[ALPACA] / q[YF] - 1).abs().groupby(q["ticker"])
    each = g.median()[g.count() >= SIZE_PAIRS]
    both = pd.concat([each.rename("apart"), own.rename("own")], axis=1).dropna()
    far = both[both["apart"] > both["own"]].sort_values("apart", ascending=False)
    return {"tickers": len(each), "the median ticker": float(each.median()), "further apart than their own change": {t: [round(r["apart"], 4), round(r["own"], 4)] for t, r in far.iterrows()}}


def timing(yf: pd.DataFrame, al: pd.DataFrame, seen: pd.DataFrame, sessions: list[str]) -> dict:
    """R130: is yfinance's figure the same all day and new every night, and is Alpaca's always the session before's?"""
    at = {d: k for k, d in enumerate(sessions)}
    y = yf[yf["date"].between(FIRST, LAST)]
    m = seen[seen["date"].between(FIRST, LAST)].merge(y, on=["ticker", "date"], suffixes=(" seen", ""))
    same = ((m["call_oi seen"] == m["call_oi"]) & (m["put_oi seen"] == m["put_oi"])).groupby([m["ticker"], m["date"]]).all()
    s = y.sort_values("date").assign(k=lambda d: d["date"].map(at))
    g = s.groupby("ticker")
    night = (s["k"] - g["k"].shift(1)) == 1
    new = (s["call_oi"] != g["call_oi"].shift(1)) | (s["put_oi"] != g["put_oi"].shift(1))
    a = al[al["date"].between(FIRST, LAST)]
    late = a["date"].map(at) - a["oi_date"].map(at)
    day = pd.to_datetime(a["date"]).dt.day_name()
    return {"yfinance the same from the first look to 16:30": float(same.mean()), "ticker-days looked at": len(same),
            "yfinance new the next session": float(new[night].mean()), "nights": int(night.sum()),
            "Alpaca dated the session before": float((late == 1).mean()), "Alpaca's age in sessions": {str(int(k)): int(v) for k, v in late.value_counts().sort_index().items()},
            "the same a weekday": {d: {"share": float((late[day == d] == 1).mean()), "rows": int((day == d).sum()), "sessions": int(a.loc[day == d, "date"].nunique())} for d in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday") if (day == d).any()},
            "without Mondays": float((late[day != "Monday"] == 1).mean())}


def same_contracts(yf: pd.DataFrame, al: pd.DataFrame, sessions: list[str]) -> dict:
    """Not registered, read after the verdict (2026-12-23): which session's open interest is yfinance's? Its figure of a day beside Alpaca's
    dated one, two and three sessions before that day, on the same two expiries: how often the calls and the puts are the very same number."""
    at = {d: k for k, d in enumerate(sessions)}
    y, keys = yf[yf["date"].between(FIRST, LAST)], ["ticker", "expiry_1", "expiry_2"]
    a = al.sort_values("date").drop_duplicates([*keys, "oi_date"])[[*keys, "oi_date", "pcr", "call_oi", "put_oi"]]
    out = {}
    for n in (1, 2, 3):
        m = y.assign(oi_date=y["date"].map(lambda d, n=n: sessions[at[d] - n])).merge(a, on=[*keys, "oi_date"], suffixes=("", " alpaca"))
        ok = m[~m["pcr"].isin(NO_RATIO) & ~m["pcr alpaca"].isin(NO_RATIO)]
        apart = (ok["pcr alpaca"] / ok["pcr"] - 1).abs()
        out[f"{n} before"] = {"ticker-days": len(m), "the very same numbers": float(((m["call_oi"] == m["call_oi alpaca"]) & (m["put_oi"] == m["put_oi alpaca"])).mean()) if len(m) else None,
                              "median difference of the ratio": float(apart.median()) if len(ok) else None, "within one per cent": float((apart <= 0.01).mean()) if len(ok) else None}
    return out


def compare(yf: pd.DataFrame, al: pd.DataFrame, seen: pd.DataFrame, sessions: list[str]) -> dict:
    from backend.gate.l5_positioning import PCR_THRESHOLD
    table, pooled = lines(yf[yf["is_dislocation"] == 0])
    when, own = timing(yf, al, seen, sessions), own_change(yf)

    def of(book: str, p: pd.DataFrame) -> pd.Series:
        return pd.Series(PCR_THRESHOLD, index=p.index) if book == "live" else p["ticker"].map(table).fillna(pooled)
    pairs = {}
    for name, p in paired(yf, al, sessions).items():
        books = {b: agreement(p, of(b, p)) for b in BOOKS}
        s = size(p, own)
        pairs[name] = {"books": books, "size": s, "holds": all(r["decided alike"] >= AGREE for r in books.values()) and s["the median ticker"] <= SIZE}
    first = seen[seen["date"].between(FIRST, LAST) & seen[ALPACA].notna()].sort_values("timestamp").drop_duplicates(["book", "ticker", "date"])
    rows = {b: agreement(x, of(b, x)) for b in BOOKS if len(x := first[first["book"] == b].reset_index(drop=True))}
    steady = [when[k] for k in ("yfinance the same from the first look to 16:30", "yfinance new the next session", "Alpaca dated the session before")]
    p1, p2 = list(pairs)[:2]
    counts = [p1] if min(steady) >= STEADY else [p1, p2]
    apart = {b: abs(r["decided alike"] - pairs[p1]["books"][b]["decided alike"]) for b, r in rows.items()}
    return {"sessions": [FIRST, LAST, SESSIONS], "timing": when, "the pairings that count": counts, "pairings": pairs,
            "yfinance's own change, the median ticker": float(own.median()), "L5's own rows": rows, "L5's rows against the collector's": apart,
            "exploratory, whose session is yfinance's": same_contracts(yf, al, sessions),
            "says little near the line": [b for b in BOOKS if pairs[p1]["books"][b]["near the line"] < HALF_OF[b]],
            "switch": all(pairs[k]["holds"] for k in counts) and max(apart.values(), default=0.0) <= APART}


def rows_of(db: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Both collectors' rows, and every L5 row of the two books that holds the ratio."""
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    try:
        yf, al = (pd.read_sql_query(f"SELECT * FROM {t}", c) for t in ("lock4_pcr_history", "pcr_history_alpaca"))
        got = [(b, *r) for b in BOOKS for r in c.execute(f"SELECT ticker, timestamp, l5_positioning_checks FROM {b}_gate_history WHERE timestamp >= ? AND l5_positioning_checks IS NOT NULL", (FIRST,))]
    finally:
        c.close()
    out = []
    for book, ticker, at, checks in got:
        r = json.loads(checks).get("put_call_ratio") or {}
        if "call_oi" in r and r.get("source") == "yfinance":
            shadow = r.get("alpaca_shadow") or {}
            out.append({"book": book, "ticker": ticker, "timestamp": at, "date": pd.Timestamp(at).tz_convert("America/New_York").date().isoformat(), "call_oi": r["call_oi"], "put_oi": r["put_oi"],
                        YF: r["put_oi"] / r["call_oi"] if r["call_oi"] else NO_RATIO[1], ALPACA: shadow.get("pc_ratio")})
    return yf, al, pd.DataFrame(out, columns=["book", "ticker", "timestamp", "date", "call_oi", "put_oi", YF, ALPACA])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--db", type=Path, default=ROOT / "data" / "apex.db")
    a = ap.parse_args(argv)
    from backend.backtest import archive
    from backend.market_calendar import _nyse_year
    sessions = sorted(d.isoformat() for y in (2026,) for d in _nyse_year(y) if d <= date.fromisoformat(LAST))
    yf, al, seen = rows_of(a.db)
    asked = [d for d in sessions if d >= FIRST]
    if len(asked) != SESSIONS or any(d not in set(x["date"]) for d in asked for x in (yf, al)):
        print("the twenty sessions are not all there")
        return 2
    archive.write(a.out, compare(yf, al, seen, sessions), why=WHY)
    print(f"{a.out} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
