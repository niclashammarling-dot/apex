"""S48: what a day held gives and where it comes from, and the money that lies still.

    D=backend.backtest.day_held_2026_12
    venv/bin/python -m $D OUTDIR --bills                                                                          # the Fed's three-month rate
    venv/bin/python -m $D OUTDIR --paths PATHDIR --books BOOKDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR     # day_held.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s48-what-a-day-held-gives-where-it-comes-from-and-the-money-
that-lies-still-preregistration.md. PATHDIR is target_path_2026_12's (M2 part 3): its trades and their five-minute bars. BOOKDIR is
stops_2026_12's: demo's form as whole books, with the share of the account that lay still each evening.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import conditions_2026_12 as co
from backend.backtest import direction_2026_12 as dr
from backend.backtest import halt_2026_12 as ht
from backend.backtest import market_fear_2026_12 as mf
from backend.backtest import odds_2026_12 as od
from backend.backtest import quarter_2026_12 as qr
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import stops_2026_12 as st
from backend.backtest import target_path_2026_12 as tp
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s48-what-a-day-held-gives-where-it-comes-from-and-the-money-that-lies-still-preregistration.md"
HELD = 12                                    # sessions, the trades' own mean
BILLS, BILLS_FROM = "DGS3MO", "2000-01-03"   # the St. Louis Fed's series: a year's per cent on three-month bills
COST_SPY = 0.0002                            # of what is moved into or out of SPY (estimated)
SURE = 80                                    # odds of 100
DEEPER = 0.02                                # points the worst window's fall may grow
SPY, ANY, NAME, DEMO = "1, SPY", "2, any name of the list", "3, the names demo's order puts first", "4, the same with demo's exits"
STEPS = {"what the list gives": (ANY, SPY), "what the order gives": (NAME, ANY), "what the exits give": (DEMO, NAME)}
IN_BILLS, IN_SPY = "the rest in bills", "the rest in SPY over its average, else in bills"
MARKET = "SPY and bills, swinging as the book"


# ── A, where a day's earnings come from ───────────────────────────────────────

def on_real_prices(paths: Path) -> pd.DataFrame:
    """Part 3's trades under Saturday's form: what each made and how many sessions it lasted."""
    picks, days, model, out = pd.read_parquet(paths / "picks.parquet"), tp.sessions(), pd.read_parquet(paths / "model.parquet"), []
    known = set(model["trade"]) - set(model.loc[model["reason"] == "END", "trade"])
    form = {tp.SATURDAY: tp.FORMS[tp.SATURDAY]}
    for f in sorted(paths.glob("bars_*.parquet")):
        for n, g in pd.read_parquet(f).groupby("trade", sort=False):
            if n in known and (got := tp.followed(list(g[["at", "open", "high", "low", "close"]].itertuples(index=False, name=None)), picks.loc[n, "date"], days, form)):
                out.append((n, got[tp.SATURDAY][0], got[tp.SATURDAY][2]))
    return picks.join(pd.DataFrame(out, columns=["trade", "pnl", "hold"]).set_index("trade"), how="inner").reset_index(drop=True)


def beside(trades: pd.DataFrame, names: pd.DataFrame, close: pd.DataFrame, spy: pd.Series) -> pd.DataFrame:
    """Each trade with what SPY, the day's names and the name itself made over the HELD sessions after the same close."""
    ahead = qr.long(qr.ahead(close, HELD), "own")
    every = names[["date", "ticker"]].drop_duplicates().merge(ahead, on=["date", "ticker"])
    market = (spy.shift(-HELD) / spy - 1).rename("spy")
    e = trades.merge(ahead, on=["date", "ticker"], how="left").merge(every.groupby("date")["own"].mean().rename("any"), left_on="date", right_index=True, how="left")
    return e.merge(market, left_on="date", right_index=True, how="left").dropna(subset=["own", "any", "spy"]).reset_index(drop=True)


def steps(e: pd.DataFrame) -> dict:
    """What a day held gives at each step, and each step less the one before it, whole months drawn."""
    codes, W = wh.month_draws(e["date"].str[:7].to_numpy())
    one = np.ones((1, W.shape[1]))

    def rate(w: np.ndarray, value: str) -> np.ndarray:
        x, d = e["pnl" if value == "pnl" else value].to_numpy(float), e["hold"].to_numpy(float) if value == "pnl" else np.full(len(e), float(HELD))
        return (w @ np.bincount(codes, x, W.shape[1])) / (w @ np.bincount(codes, d, W.shape[1]))
    col = {SPY: "spy", ANY: "any", NAME: "own", DEMO: "pnl"}
    drawn, now = {k: rate(W, c) for k, c in col.items()}, {k: float(rate(one, c)[0]) for k, c in col.items()}
    out = {}
    for k, (a, b) in STEPS.items():
        d = drawn[a] - drawn[b]
        out[k] = {"a day": now[a] - now[b], "odds of 100": round(100 * float((d > 0).mean())), "lower end": float(np.percentile(d, od.LOWER)), "ci95": [float(x) for x in np.percentile(d, [2.5, 97.5])]}
    exits = {"swing of a trade, with exits": float(e["pnl"].std()), f"swing over {HELD} sessions, without": float(e["own"].std()), "worst twentieth, with exits": od.tail(e["pnl"].to_numpy(float))["worst twentieth"],
             "worst twentieth, without": od.tail(e["own"].to_numpy(float))["worst twentieth"]}
    return {"trades": len(e), "from": e["date"].min(), "to": e["date"].max(), "sessions held": float(e["hold"].mean()), "a day held": now, "each step": out, "beside, what the exits take away": exits}


# ── B, the money that lies still ──────────────────────────────────────────────

def bills(outdir: Path) -> pd.Series:
    """Day -> what a session earns at that day's rate."""
    rows = [x.split(",") for x in (outdir / "bills.csv").read_text().strip().splitlines()]
    if rows[0][1:] != [BILLS]:
        raise ValueError(f"the answer began {rows[0]!r}")
    return pd.Series({d: float(v) for d, v in rows[1:] if v not in ("", ".")}).sort_index() / 100 / od.YEAR


def with_the_rest(row: dict, rate: pd.Series, spy: pd.Series, under: set[str], in_spy: bool) -> list[float]:
    """The book's days with what lay still the evening before at work: in bills at the rate of the day before, or in SPY from a close when
    SPY stood over its average the evening before that close."""
    days = row["days"]
    rest = np.asarray(row["still"], float)[:-1]
    earned = rate.reindex(sorted({*rate.index, *days})).ffill().reindex(days).fillna(0.0).to_numpy(float)[:-1]
    if not in_spy:
        return (np.asarray(row["returns"], float) + rest * earned).tolist()
    moved = spy.reindex(days).ffill().pct_change().fillna(0.0).to_numpy(float)[1:]
    on = np.array([d not in under for d in days[:-1]])                        # the day the purchase is made at whose close; `under` is known before it
    part = np.where(on, rest, 0.0)
    cost = COST_SPY * np.abs(np.diff(np.r_[0.0, part]))
    return (np.asarray(row["returns"], float) + np.where(on, part * moved, rest * earned) - cost).tolist()


def put_to_work(runs: dict[str, list[dict]], rate: pd.Series, spy: pd.Series, under: set[str]) -> dict:
    out: dict[str, list[dict]] = {}
    for w, rows in runs.items():
        mine = [{**r, "arm": sa.TODAY} for r in rows if r["arm"] == st.NO_CAP]
        out[w] = mine + [{**r, "arm": a, "returns": with_the_rest(r, rate, spy, under, a == IN_SPY)} for r in mine for a in (IN_BILLS, IN_SPY)]

    def worst(a: str) -> float:
        return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in out.values())
    table: dict = {"as every test has had it, a year": wd.growth(out, sa.TODAY), "worst window's fall": worst(sa.TODAY), "lies still, of the account": float(np.mean([np.mean(r["still"]) for rows in runs.values() for r in rows if r["arm"] == st.NO_CAP]))}
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows", "swing, with and without")
    for a in (IN_BILLS, IN_SPY):
        o = od.of_books(out, a, sa.TODAY)
        table[a] = {"a year": wd.growth(out, a), **{k: o[k] for k in keep}, "deeper in the worst window": worst(a) - worst(sa.TODAY),
                    "a year more, window by window": {w: float(np.log1p(np.array([r["returns"] for r in rows if r["arm"] == a])).mean() * od.YEAR - np.log1p(np.array([r["returns"] for r in rows if r["arm"] == sa.TODAY])).mean() * od.YEAR) for w, rows in out.items()}}
    return table


def against_the_market(runs: dict[str, list[dict]], rate: pd.Series, spy: pd.Series) -> dict:
    """Beside: the book with its rest in bills against so much SPY, the rest in bills, that both swing as much over all the days."""
    plain, moved, earned = [], {}, {}
    for w, rows in runs.items():
        mine, days = [r for r in rows if r["arm"] == st.NO_CAP], rows[0]["days"]
        moved[w] = spy.reindex(days).ffill().pct_change().fillna(0.0).to_numpy(float)[1:]
        earned[w] = rate.reindex(sorted({*rate.index, *days})).ffill().reindex(days).fillna(0.0).to_numpy(float)[:-1]
        plain.append(np.mean([with_the_rest(r, rate, spy, set(), False) for r in mine], axis=0))
    part = float(np.concatenate(plain).std() / np.concatenate(list(moved.values())).std())
    both = {w: [{**r, "arm": a, "returns": with_the_rest(r, rate, spy, set(), False) if a == IN_BILLS else (part * moved[w] + (1 - part) * earned[w]).tolist()} for r in rows if r["arm"] == st.NO_CAP for a in (IN_BILLS, MARKET)]
            for w, rows in runs.items()}
    o = od.of_books(both, IN_BILLS, MARKET)
    return {"of SPY": part, "the book, a year": wd.growth(both, IN_BILLS), "SPY and bills, a year": wd.growth(both, MARKET), "SPY alone, a year": float(np.expm1(np.log1p(np.concatenate(list(moved.values()))).mean() * od.YEAR)),
            **{k: o[k] for k in ("odds of 100 a year is better", "gain a year", "lower end a year", "windows ahead", "windows", "swing, with and without")},
            "worst window's fall, the book and SPY with bills": [max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in both.values()) for a in (IN_BILLS, MARKET)]}


# ── the answers ───────────────────────────────────────────────────────────────

def answer(a: dict, b: dict) -> dict[str, str]:
    exits = all(x["each step"]["what the exits give"]["odds of 100"] <= 20 for x in a.values())
    order = a[tp.INDEX]["each step"]["what the order gives"]["odds of 100"] >= 90
    spy = all(x[IN_SPY]["the same at an equal swing"] >= SURE and x[IN_SPY]["deeper in the worst window"] <= DEEPER for x in b.values())
    return {"the exits": "they cost, on both lists: told beside what they take off the fall" if exits else "they do not cost on both lists",
            "the order": "it is where the profit is made: what sends the book past its first names is weighed next" if order else "not seen on the index",
            "bills": "put to him as something for the account", "SPY": "put to him" if spy else "more money out is a dial, as before"}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = ("paths", "books", "high", "s30", "index")
    for name in needs:
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--bills", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    if a.bills:
        unread.refuse(mf.LAST, "the rate on bills")
        (a.outdir / "bills.csv").write_text(mf.the_file(mf.FED.format(BILLS, BILLS_FROM, mf.LAST)), encoding="utf-8")
        s = bills(a.outdir)
        print(f"{len(s)} days, {s.index[0]} to {s.index[-1]}, a year's mean {s.mean() * od.YEAR:.2%}")
        return 0
    if not all(getattr(a, n) for n in needs):
        ap.error(f"the read needs {', '.join('--' + n for n in needs)}")
    archive.producer(WHY)
    spy, trades = ht.spy_closes(a.outdir), on_real_prices(a.paths)
    ours, everyone = dr.table(a.high / "s30", unfinished=True)[0], wd.everybody(a.high / "s30", a.high / "index")[0]
    from backend.backtest import demo_start_2026_12 as ds
    from backend.config import EXCLUDED_SECTORS
    ours = ours[~ours["sector"].isin(set(EXCLUDED_SECTORS) - set(ds.ARMS[ds.MONDAY][3]))]
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    moves = ar.closes_of(dr.one_series([pd.read_parquet(a.high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))
    lists = {tp.INDEX: (everyone[~everyone["ours"]], bars[bars.index <= ar.LAST]), tp.OURS: (ours, moves)}
    first = {k: steps(beside(trades[trades["list"] == k], names, close, spy)) for k, (names, close) in lists.items()}
    under = {d for w in wh.RUNS for d in co.closed_market_days(rb._prepare(w, a.outdir))}
    books = {k: sa.stored_books(a.books, "demo", w) for k, w in sa.WINDOWS.items()}
    if len({c for _, c in books.values()}) != 1:
        raise ValueError("the two lists' books were run on different commits")
    rate = bills(a.outdir)
    second = {k: {**put_to_work(r, rate, spy, under), "beside: the book against the market at the same swing": against_the_market(r, rate, spy)} for k, (r, _) in books.items()}
    archive.write(a.outdir / "day_held.json", {"the answers": answer(first, second), "A, where a day's earnings come from": first, "B, the money that lies still": second}, why=WHY)
    print("day_held.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
