"""S43: puts and calls with other windows and other measures, chosen on one year and asked on the next; and the whole market's over 26 years.

    venv/bin/python -m backend.backtest.option_forms_2026_12 OUTDIR --contracts S38DIR --sales SALESDIR --fear FEARDIR --high HIGHDIR     # option_forms.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s43-puts-and-calls-other-windows-and-other-measures-
preregistration.md. S38DIR holds the clearing house's sessions (puts_and_calls_2026_12), SALESDIR FINRA's (short_sellers_2026_12, for the
shares traded), FEARDIR the exchange's own ratio (market_fear_2026_12); the trades are those with the days of a high VIX.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

from backend.backtest import archive
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import market_fear_2026_12 as mf
from backend.backtest import odds_2026_12 as od
from backend.backtest import puts_and_calls_2026_12 as pc
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s43-puts-and-calls-other-windows-and-other-measures-preregistration.md"
CHOSEN_ON = ("2025-02-01", "2025-11-30")
ASKED_ON = ("2025-12-01", "2026-10-16")
WEEK = 5                                     # sessions the contracts are summed over
MONTH = 21
SHORT = 20                                   # sessions a usual level is the middle of
LONG = 120
USUAL = 60
A_CONTRACT = 100                             # shares
TAKEN = 2                                    # measures chosen, and so the looks of the second year
YEAR = 252                                   # the market's ratio is placed in its own last year
FIFTH = 0.2
SPANS = [1, 5, 21]                           # sessions the market's ratio is the mean of
MEASURES = ("put/call against its usual of 20", "put/call against its usual of 120", "put/call over 21 sessions", "put/call against the week before", "contracts over shares, against their usual",
            "calls against their usual", "puts against their usual")


# ── by name ───────────────────────────────────────────────────────────────────

def wide(folder: Path, days: list[str], columns: tuple[str, ...]) -> tuple[pd.DataFrame, ...]:
    """Sessions x names for each column of one file a session; a session without its file is a fault."""
    parts = pd.concat([pd.read_csv(folder / f"{d}.csv", keep_default_na=False).assign(date=d) for d in days])
    return tuple(parts.pivot_table(index="date", columns="name", values=c, aggfunc="sum").reindex(days).astype(float) for c in columns)


def usual(x: pd.DataFrame, back: int) -> pd.DataFrame:
    """The middle of the `back` values before each, two thirds of them known."""
    return x.shift(1).rolling(back, min_periods=back * 2 // 3).median()


def measures(calls: pd.DataFrame, puts: pd.DataFrame, traded: pd.DataFrame) -> pd.DataFrame:
    """Session, name, the seven measures, each turned so that the higher is the good side; all of it known before the day opens."""
    c, p = calls.fillna(0), puts.fillna(0)
    week = {k: x.rolling(WEEK).sum() for k, x in (("c", c), ("p", p), ("t", traded.reindex(index=c.index, columns=c.columns)))}
    enough = week["c"] + week["p"] >= pc.CONTRACTS
    ratio = (week["p"] / week["c"].where(week["c"] > 0)).where(enough)
    month = (p.rolling(MONTH).sum() / c.rolling(MONTH).sum().where(lambda x: x > 0)).where(enough)
    over = (A_CONTRACT * (week["c"] + week["p"]) / week["t"].where(week["t"] > 0)).where(enough)
    got = (-(ratio / usual(ratio, SHORT)), -(ratio / usual(ratio, LONG)), -month, -(ratio / ratio.shift(WEEK)), -(over / usual(over, USUAL)),
           (week["c"] / usual(week["c"], USUAL)).where(enough), -(week["p"] / usual(week["p"], USUAL)).where(enough))
    out = pd.concat({k: x.shift(1).stack() for k, x in zip(MEASURES, got)}, axis=1)
    out.index.names = ["date", "name"]
    return out.reset_index()


def beside(trades: pd.DataFrame, m: pd.DataFrame) -> pd.DataFrame:
    d = trades[trades["reason"] != "END"].assign(name=lambda x: s5.plain(x["ticker"]))
    return d.merge(m, on=["date", "name"], how="inner")


def of_year(d: pd.DataFrame, year: tuple[str, str], names: tuple[str, ...] = MEASURES, looks: int = 1) -> dict:
    """Each measure's highest fifth of the day less its lowest, over one year."""
    e = d[d["date"].between(*year)]
    return {k: {**en.cell(dr.fifths(e, k), looks), "names and days": int(e[k].notna().sum())} for k in names}


def chosen(first: dict) -> list[str]:
    """The TAKEN with the best odds; between equals the one furthest over nought in its own noise."""
    return sorted(first, key=lambda k: (first[k]["odds of 100"], first[k]["mean"] / first[k]["se"]), reverse=True)[:TAKEN]


# ── the whole market's ────────────────────────────────────────────────────────

def market_places(ratio: pd.Series, span: int) -> pd.Series:
    """The place, 0 to 1, of the mean of `span` sessions in its own last year, known before the session."""
    return ratio.rolling(span).mean().rolling(YEAR, min_periods=YEAR * 2 // 3).rank(pct=True).shift(1)


def by_market(d: pd.DataFrame, ratio: pd.Series, looks: int) -> dict:
    """Trades bought on the days of the highest fifth less those of the lowest."""
    day, out = d.groupby("date")["pnl"].mean(), {}
    for n in SPANS:
        x = market_places(ratio, n).reindex(day.index)
        high, low = x > 1 - FIFTH, x <= FIFTH
        m = high | low
        r = wh.split_ci(day[m].to_numpy(float), high[m].to_numpy(bool), day.index[m].str[:7].to_numpy(str))
        out[f"{n} sessions"] = {"days after a high ratio": int(high.sum()), "after a low": int(low.sum()), "bought after a high": r["kept"]["mean"], "after a low one": r["stopped"]["mean"], "bought any day it is known": float(day[x.notna()].mean()),
                                **od.of_trades(r, looks), "ci95": r["ci95"]}
    return out


def read(ours: pd.DataFrame, index: pd.DataFrame, m: pd.DataFrame, fear: Path) -> dict:
    a, b = beside(index, m), beside(ours, m)
    first = of_year(a, CHOSEN_ON)
    picked = tuple(chosen(first))
    second, sign = of_year(a, ASKED_ON, picked, TAKEN), of_year(b, ASKED_ON, picked)
    holds = [k for k in picked if second[k]["of the looks taken together"] >= 90 and sign[k]["odds of 100"] >= 60]
    single, every = mf.put_call(fear, "single stocks"), mf.put_call(fear, "all options")
    market = {k: by_market(d, single, len(SPANS)) for k, d in (("our own list", ours), ("the index as it was", index))}
    lasting = [n for n, r in market["our own list"].items() if r["of the looks taken together"] >= 90 and market["the index as it was"][n]["gain a trade"] > 0]
    return {"the answers": {"by name": f"a watch from January: {holds}" if holds else "nothing that lasts", "the whole market's": f"into a book: {lasting}" if lasting else "written down"},
            "A, chosen on": {"the index": first}, "A, picked": list(picked), "A, asked on": {"the index": second, "our own list": sign},
            "A, beside: every measure on the second year": {"the index": of_year(a, ASKED_ON), "our own list": of_year(b, ASKED_ON)}, "A, beside: our own list on the first": of_year(b, CHOSEN_ON),
            "B, the exchange's put/call on single stocks": market, "B, beside: on all options": {k: by_market(d, every, 1) for k, d in (("our own list", ours), ("the index as it was", index))}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--contracts", type=Path, required=True, help="S38's folder")
    ap.add_argument("--sales", type=Path, required=True, help="S5's folder of FINRA's consolidated file")
    ap.add_argument("--fear", type=Path, required=True, help="market_fear_2026_12's folder")
    ap.add_argument("--high", type=Path, required=True, help="the tables with the days of a high VIX")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    days = pc.sessions()
    calls, puts = wide(a.contracts / "days", days, ("calls", "puts"))
    traded, = wide(a.sales, days, ("traded",))
    ours, index = dr.table(a.high / "s30")[0], ia.table(a.high / "index", a.high / "s30")[0].query("reason != 'END'")
    archive.write(a.outdir / "option_forms.json", read(ours, index, measures(calls, puts, traded), a.fear), why=WHY)
    print("option_forms.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
