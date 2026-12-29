"""S45, part 2: a trade held past its own exit after a company's report: at least so many sessions?

    venv/bin/python -m backend.backtest.past_reports_2026_12 OUTDIR --ours S30DIR --index INDEXDIR --reports REPORTS.json --filings FILINGS     # past_reports.json
    … --paths PATHDIR                                                                                                            # past_reports_real.json
    … --nobody-sells                                                                         # nobody_sells.json: part 4, with PATHDIR's trades beside

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-
preregistration.md § Part 2. PATHDIR: target_path_2026_12's trades and their five-minute bars (M2 part 3). The trades, the reports and the days are after_reports_2026_12's (S45). A trade that ends by its target, its lock
or its time so soon after the market's answer is held to the close of that session instead, with the stop loss alone in force.
Part 4 (§ Part 4, Niclas 2026-12-29: "Ingen ska sälja innan 20 dagar efter rapporten?") takes the stop loss away too, and reads the two holds against each other.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import after_reports_2026_12 as af
from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s45-after-the-report-how-long-to-hold-and-what-to-buy-preregistration.md"
AT_LEAST = [5, 10, 20]                       # sessions after the day the market answers
STOP = 0.08                                  # demo's stop loss
HALF = 0.003                                 # a trade: half of what the daily model gave, asked of the real prices
SURE = 80                                    # odds of 100 there
OURS, INDEX = af.OURS, af.INDEX


def longer(e: pd.DataFrame, v: np.ndarray, j: np.ndarray, h: int, stop: float | None = STOP) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(what each trade makes, how long it lasts, whether it was held longer) with at least `h` sessions after the answer. `v`: closes,
    sessions x names; `j`: each trade's column. `stop` None: nobody sells before, and a trade its stop loss ended is held on as the others."""
    k, end = e["k"].to_numpy(int), (e["k"] + e["hold"]).to_numpy(int)
    at = e["next"].to_numpy(int) + h
    held = (end <= at) & (at < len(v)) & ((e["reason"] != "SL").to_numpy() | (stop is None))
    pnl, hold = e["pnl"].to_numpy(float).copy(), e["hold"].to_numpy(int).copy()
    for n in np.flatnonzero(held):
        path = v[end[n]:at[n] + 1, j[n]] / v[k[n], j[n]] - 1
        stopped = np.flatnonzero(path <= -stop) if stop is not None else ()
        m = int(stopped[0]) if len(stopped) else len(path) - 1
        if np.isnan(path[m]):
            held[n] = False
            continue
        pnl[n], hold[n] = path[m], end[n] + m - k[n]
    return pnl, hold, held


def a_day_more(pnl: np.ndarray, was: np.ndarray, hold: np.ndarray, lasted: np.ndarray, held: np.ndarray) -> pd.DataFrame:
    """What the sessions past a trade's own exit earned, and how many they were."""
    return pd.DataFrame({"earned": (pnl - was)[held], "sessions": (hold - lasted)[held]})


def beside_the_others(after: pd.DataFrame, others: pd.DataFrame) -> dict:
    """What a session past the exit earns after a report and without one, whole months drawn; `month` in both."""
    codes = np.unique(np.r_[after["month"], others["month"]], return_inverse=True)[1]
    W, n = wh.month_draws(codes)[1], len(after)
    k = W.shape[1]

    def rate(d: pd.DataFrame, c: np.ndarray, w: np.ndarray) -> np.ndarray:
        return (w @ np.bincount(c, d["earned"], k)) / np.maximum(w @ np.bincount(c, d["sessions"], k), 1)
    one = np.ones((1, k))
    drawn = rate(after, codes[:n], W) - rate(others, codes[n:], W)
    return {"after a report": float(rate(after, codes[:n], one)[0]), "without one": float(rate(others, codes[n:], one)[0]), "trades without one": len(others),
            "odds of 100 the report's is more": round(100 * float((drawn > 0).mean())), "ci95": [float(v) for v in np.percentile(drawn, [2.5, 97.5])]}


def what_sold_them(e: pd.DataFrame, v: np.ndarray, j: np.ndarray, more: np.ndarray, held: np.ndarray) -> dict:
    """Of the trades held longer: their own exits, how soon after the answer, and what holding on gave after a rise and after a fall that day."""
    x, n = e[held], e["next"].to_numpy(int)[held]
    rose = v[n, j[held]] > v[n - 1, j[held]]
    m = more[held]
    return {"sold by": {str(k): float(a) for k, a in x["reason"].value_counts(normalize=True).items()}, "sessions after the answer, the middle one": float((x["k"] + x["hold"] - x["next"]).median()), "rose on the answer": float(rose.mean()),
            "more a trade after a rise": float(m[rose].mean()) if rose.any() else None, "after a fall": float(m[~rose].mean()) if (~rose).any() else None}


def without_a_report(d: pd.DataFrame, v: np.ndarray, col: dict[str, int], more: int) -> pd.DataFrame:
    """The trades with no report from the purchase to `more` sessions past their own exit, held those sessions longer the same way."""
    end = d["k"] + d["hold"]
    e = d[(d["reason"] != "END") & (d["next"].isna() | (d["next"] > end + more)) & d["ticker"].isin(col)].reset_index(drop=True)
    e = e.assign(next=(e["k"] + e["hold"]).astype(float))
    pnl, hold, held = longer(e, v, e["ticker"].map(col).to_numpy(int), more)
    return a_day_more(pnl, e["pnl"].to_numpy(float), hold, e["hold"].to_numpy(int), held).assign(month=e["date"].str[:7].to_numpy()[held])


def of_list(d: pd.DataFrame, close: pd.DataFrame, days: list[str]) -> dict:
    c = close.reindex(days).ffill()
    col = {t: n for n, t in enumerate(c.columns)}
    e = d[d["early"].notna() & (d["reason"] != "END")].reset_index(drop=True)
    j, v, was, lasted = e["ticker"].map(col).to_numpy(int), c.to_numpy(float), e["pnl"].to_numpy(float), e["hold"].to_numpy(float)
    out = {"trades": len(e), "as they went": {"a trade": float(was.mean()), "sessions held": float(lasted.mean()), "a day held": float(was.sum() / lasted.sum()), "worst twentieth": od.tail(was)["worst twentieth"]}}
    for h in AT_LEAST:
        pnl, hold, held = longer(e, v, j, h)
        f = pd.Series(pnl - was).groupby(e["date"]).mean()
        after = a_day_more(pnl, was, hold, lasted, held).assign(month=e["date"].str[:7].to_numpy()[held])
        more = max(1, round(float(after["sessions"].mean()))) if len(after) else 1
        out[f"at least {h} sessions after"] = {**en.cell(f, len(AT_LEAST)), "held longer, of all": float(held.mean()), "a trade": float(pnl.mean()), "sessions held": float(hold.mean()), "a day held": float(pnl.sum() / hold.sum()),
                                               "of those held longer, more a trade": float((pnl - was)[held].mean()) if held.any() else None, "worst twentieth": od.tail(pnl)["worst twentieth"],
                                               f"beside: a session past the exit, against {more} more of trades without a report": beside_the_others(after, without_a_report(d, v, col, more)) if len(after) else None,
                                               "beside: what had sold them": what_sold_them(e, v, j, pnl - was, held) if held.any() else None}
    return out


# ── on real five-minute prices ────────────────────────────────────────────────

def real_trades(paths: Path) -> pd.DataFrame:
    """The stored trades, each ended where the real path ends it under Saturday's exits."""
    from backend.backtest import target_path_2026_12 as tp
    picks, days, model, out = pd.read_parquet(paths / "picks.parquet"), tp.sessions(), pd.read_parquet(paths / "model.parquet"), []
    known = set(model["trade"]) - set(model.loc[model["reason"] == "END", "trade"])
    form = {tp.SATURDAY: tp.FORMS[tp.SATURDAY]}
    for f in sorted(paths.glob("bars_*.parquet")):
        for n, g in pd.read_parquet(f).groupby("trade", sort=False):
            if n in known and (got := tp.followed(list(g[["at", "open", "high", "low", "close"]].itertuples(index=False, name=None)), picks.loc[n, "date"], days, form)):
                out.append((n, *got[tp.SATURDAY]))
    return picks.join(pd.DataFrame(out, columns=["trade", "pnl", "reason", "hold"]).set_index("trade"), how="inner").reset_index(drop=True)


def on_real_prices(lists: dict[str, tuple[pd.DataFrame, pd.DataFrame]], days: list[str]) -> dict:
    """{list: (its trades with their reports, its closes)} -> each by itself, and the two together."""
    h, parts = AT_LEAST[-1], []
    each = {k: of_list(d, c, days) for k, (d, c) in lists.items()}
    for d, close in lists.values():
        c = close.reindex(days).ffill()
        e = d[d["early"].notna() & (d["reason"] != "END")].reset_index(drop=True)
        pnl, _, _ = longer(e, c.to_numpy(float), e["ticker"].map({t: n for n, t in enumerate(c.columns)}).to_numpy(int), h)
        parts.append(pd.DataFrame({"more": pnl - e["pnl"].to_numpy(float), "month": e["date"].str[:7]}))
    both = pd.concat(parts, ignore_index=True)
    r = wh.mean_ci(both["more"].to_numpy(float), both["month"].to_numpy(str))
    together = {**od.of_trades(r), "ci95": r["ci95"], "sees": r["sees"]}
    good = together["gain a trade"] >= HALF and together["odds of 100"] >= SURE and all(x[f"at least {h} sessions after"]["mean"] > 0 for x in each.values())
    return {"the answer": "put to him for demo" if good else "asked of the unread quarter" if together["gain a trade"] > 0 else "the find was the model's: discarded",
            f"both lists, at least {h} sessions after": together, **each}


# ── part 4: nobody sells, the stop loss neither ───────────────────────────────

def nobody_sells(d: pd.DataFrame, close: pd.DataFrame, days: list[str]) -> tuple[dict, pd.DataFrame]:
    """The hold without the stop loss less the hold as ruled, the same trades; and each trade's difference with its month."""
    c = close.reindex(days).ffill()
    e = d[d["early"].notna() & (d["reason"] != "END")].reset_index(drop=True)
    j, v = e["ticker"].map({t: n for n, t in enumerate(c.columns)}).to_numpy(int), c.to_numpy(float)
    ruled, _, _ = longer(e, v, j, AT_LEAST[-1])
    free, _, _ = longer(e, v, j, AT_LEAST[-1], stop=None)
    more = free - ruled
    parted = more != 0
    out = {"trades": len(e), "parted by the stop loss, of all": float(parted.mean()), **en.cell(pd.Series(more).groupby(e["date"]).mean(), 1),
           "of those parted, more a trade": float(more[parted].mean()) if parted.any() else None, "of those parted, better without it": float((more[parted] > 0).mean()) if parted.any() else None,
           "as ruled": {"a trade": float(ruled.mean()), **od.tail(ruled), "the worst": float(ruled.min())}, "nobody sells": {"a trade": float(free.mean()), **od.tail(free), "the worst": float(free.min())}}
    return out, pd.DataFrame({"more": more, "month": e["date"].str[:7]})


def together(parts: list[pd.DataFrame]) -> dict:
    both = pd.concat(parts, ignore_index=True)
    r = wh.mean_ci(both["more"].to_numpy(float), both["month"].to_numpy(str))
    return {**od.of_trades(r), "ci95": r["ci95"], "sees": r["sees"]}


def without_the_stop(index: dict, ours: dict, real: dict) -> str:
    good = index["odds of 100"] >= 90 and ours["odds of 100"] >= 60 and real["gain a trade"] > 0
    return "whole books, before it is put to him" if good else "the stop loss stays in force during the hold"


def answer(index: dict, ours: dict) -> str:
    good = [h for h in AT_LEAST if index[f"at least {h} sessions after"]["of the looks taken together"] >= 90 and ours[f"at least {h} sessions after"]["odds of 100"] >= 60]
    return f"the exits are held back {good} sessions after a report, in a book of its own" if good else "the trade's own exit decides, on both sides of it: neither sooner nor later"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--ours", type=Path, required=True, help="S30's folder, with the days of a high VIX")
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, with them")
    ap.add_argument("--reports", type=Path, required=True, help="our own list's reports")
    ap.add_argument("--filings", type=Path, required=True, help="the index's, by company")
    ap.add_argument("--paths", type=Path, help="ask the trades with stored five-minute prices")
    ap.add_argument("--nobody-sells", action="store_true", help="part 4: the hold without the stop loss, against the hold as ruled")
    a = ap.parse_args(argv)
    if a.nobody_sells and not a.paths:
        ap.error("--nobody-sells reads the stored five-minute prices too: --paths")
    a.outdir.mkdir(parents=True, exist_ok=True)
    days, spy = ar.sessions(), ht.spy_closes(a.outdir)
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    moves = dr.one_series([pd.read_parquet(a.ours / f"moves_{w}.parquet") for w in wh.RUNS])
    told = {INDEX: (ar.events_of(a.filings, days), bars[bars.index <= ar.LAST]), OURS: (ar.ours_of(a.reports, days), ar.closes_of(moves))}
    if a.paths:
        t = real_trades(a.paths)
        real = {k: (ar.with_reactions(ar.around(t[t["list"] == k].reset_index(drop=True), e, days), c, spy, days), c) for k, (e, c) in told.items()}
        if a.nobody_sells:
            trades = {INDEX: ia.table(a.index, a.ours)[0], OURS: dr.table(a.ours)[0]}
            model = {k: nobody_sells(ar.with_reactions(ar.around(trades[k], e, days), c, spy, days), c, days)[0] for k, (e, c) in told.items()}
            by = {k: nobody_sells(d, c, days) for k, (d, c) in real.items()}
            both = together([p for _, p in by.values()])
            archive.write(a.outdir / "nobody_sells.json", {"the answer": without_the_stop(model[INDEX], model[OURS], both), "the daily model": model,
                                                           "real prices": {"both lists": both, **{k: r for k, (r, _) in by.items()}}}, why=WHY)
            print("nobody_sells.json written")
            return 0
        archive.write(a.outdir / "past_reports_real.json", {"trades followed": len(t), **on_real_prices(real, days)}, why=WHY)
        print("past_reports_real.json written")
        return 0
    trades = {INDEX: ia.table(a.index, a.ours)[0], OURS: dr.table(a.ours)[0]}
    r = {k: of_list(ar.with_reactions(ar.around(trades[k], e, days), c, spy, days), c, days) for k, (e, c) in told.items()}
    archive.write(a.outdir / "past_reports.json", {"the answer": answer(r[INDEX], r[OURS]), **r}, why=WHY)
    print("past_reports.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
