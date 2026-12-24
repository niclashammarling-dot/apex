"""S52: cash over price and fewer shares, on other companies, and what the two can be used for.

    C=backend.backtest.cash_and_shares_2026_12
    venv/bin/python -u -m $C OUTDIR --page SP400.html --numbers                           # numbers.json: their numbers at the SEC
    venv/bin/python -u -m $C OUTDIR --fetch                                               # the SEC's facts for the companies of middle size
    venv/bin/python -u -m $C OUTDIR --page SP400.html --prices                            # their prices since 2008, Yahoo, with every split
    venv/bin/python -u -m $C OUTDIR --books --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR --facts FACTS --company S49DIR [--workers 3]
    venv/bin/python -m $C OUTDIR --read                                                   # cash_and_shares.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s52-cash-and-bought-back-shares-on-other-companies-and-what-
they-can-be-used-for-preregistration.md. SP400.html is the page universe_candidates_2026_12 stored on 2026-12-02. The figures are S6's and S49's
(quality_2026_12, company_price_2026_12), each as first filed and known from the session after.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import all_known_2026_12 as ak
from backend.backtest import archive
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import company_price_2026_12 as cp
from backend.backtest import odds_2026_12 as od
from backend.backtest import plateau_2026_12 as pl
from backend.backtest import profit_metrics as pm
from backend.backtest import quality_2026_12 as qu
from backend.backtest import quarter_2026_12 as qr
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import wide_2026_12 as wd

WHY = "raw/notes/2026-12/2026-12-24-apex-s52-cash-and-bought-back-shares-on-other-companies-and-what-they-can-be-used-for-preregistration.md"
FROM = "2010-01-04"
QUARTER = 63                                 # sessions
FIFTH = 0.2                                  # of the companies, what the book of its own holds
COST = 0.0005                                # of what is bought or sold (estimated)
SURE = 90                                    # odds of 100
STRUCK = 60                                  # under this the two were what looking left
DEEPER = 0.02                                # points the worst window's fall may grow
TRIES = 4                                    # companies of nearly the same name that are asked for their symbols
FRAME = "https://data.sec.gov/api/xbrl/frames/us-gaap/Assets/USD/CY2026Q2I.json"            # everybody who told of assets at midsummer
COMMON = {"inc", "corp", "corporation", "co", "company", "companies", "group", "holdings", "holding", "plc", "ltd", "limited", "the", "and", "of", "lp", "nv", "sa", "trust", "international", "de"}
BOTH = "cash over price and fewer shares"
CHOSEN, EVERY = "the fifth highest", "every company with both figures"
WITHOUT = "without the third that stood lowest"
NOBODY = "nobody left out"                   # the control
WINDOWS = sa.WINDOWS[sa.INDEX]

_SHARED: dict = {}


# ── the companies ─────────────────────────────────────────────────────────────

def constituents(page: str) -> dict[str, str]:
    """{symbol: the company's name} from the stored page."""
    from backend.backtest.universe_candidates_2026_12 import parse_constituents
    return {r["symbol"]: r["security"] for r in parse_constituents(page, "400")}


def words(name: str) -> list[str]:
    """A company's name as the words that tell it from others."""
    plain = re.sub(r"[^a-z0-9 ]", " ", re.sub(r"[.'’]", "", name.lower().replace("&", " and ")))
    return [w for w in plain.split() if w not in COMMON]


def candidates(name: str, everybody: dict[int, list[str]]) -> list[int]:
    """The companies at the SEC whose name begins with the same word and shares the most of the others, the likeliest first."""
    mine = words(name)
    same = [(len(set(mine) & set(w)) - len(set(mine) ^ set(w)) / 10, cik) for cik, w in everybody.items() if mine and w and w[0] == mine[0]]
    return [cik for _, cik in sorted(same, key=lambda x: (-x[0], x[1]))[:TRIES]]


def numbers(page: str, get, pause: float) -> dict[str, int]:
    """{symbol: its number at the SEC}: the page's own link where it holds one, else the company of the same name whose own list of
    symbols, at the SEC, has this one in it. Never guessed: one that cannot be shown is left out."""
    from scripts.s6_edgar_inventory import sp400_ciks
    told, _ = sp400_ciks(page)
    everybody = {int(r["cik"]): words(r["entityName"]) for r in get(FRAME)["data"]}
    for t, name in constituents(page).items():
        for cik in candidates(name, everybody) if t not in told else ():
            time.sleep(pause)
            if t.replace(".", "-") in get(ar.FILINGS.format(f"CIK{cik:010d}.json")).get("tickers", ()):
                told[t] = cik
                break
    return dict(sorted(told.items()))


def fetch(folder: Path, asked: dict[str, int], get, pause: float, log) -> int:
    """S6's figures and S49's, one question a company."""
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for t, cik in sorted(asked.items()):
        path = folder / f"{t}.json"
        if path.exists():
            continue
        facts = get(qu.FACTS.format(cik))
        path.write_text(json.dumps({"old": qu.kept(facts), "new": cp.kept(facts)}))
        n += 1
        if n % 100 == 0:
            log(f"{t}: {n} companies")
        time.sleep(pause)
    return n


# ── the look ──────────────────────────────────────────────────────────────────

def looked(names: pd.DataFrame, companies: dict[str, pd.DataFrame], price: pd.DataFrame) -> pd.DataFrame:
    """Name and day with both figures, and the mean of its places in them."""
    e = cp.beside(names[["date", "ticker"]], companies, price)
    e = e.dropna(subset=[cp.FREE, cp.FEWER])[["date", "ticker", cp.FREE, cp.FEWER]].reset_index(drop=True)
    return e.assign(**{BOTH: e.groupby("date")[[cp.FREE, cp.FEWER]].rank(pct=True).mean(axis=1)})


def first_days(days: list[str]) -> list[str]:
    """Each quarter's first session."""
    d = pd.Series(days)
    return d.groupby(su.quarter(d)).min().tolist()


# ── 2, a book of its own ──────────────────────────────────────────────────────

def a_book(look: pd.DataFrame, close: pd.DataFrame, part: float) -> pd.Series:
    """Daily returns of the names over the look's `part` on each quarter's first session, bought in equal parts at that close and held until
    the next quarter's; what is bought and sold costs. One that leaves the market earns to its last close."""
    held, firsts = close.ffill(), [d for d in first_days(list(close.index)) if d >= look["date"].min()]
    out, before = [], pd.Series(dtype=float)
    for a, b in zip(firsts, [*firsts[1:], close.index[-1]]):
        day = look[look["date"] == a]
        chosen = day.loc[day[BOTH].rank(pct=True) > 1 - part, "ticker"]
        now = pd.Series(1 / len(chosen), index=chosen) if len(chosen) else before * 0
        span = held.loc[a:b, now.index]
        worth = (span / span.iloc[0] * now).sum(axis=1)
        moved = float(now.sub(before, fill_value=0.0).abs().sum())
        r = worth.pct_change().iloc[1:]
        if len(r):
            r.iloc[0] -= COST * moved
        out.append(r)
        end = span.iloc[-1] / span.iloc[0] * now
        before = end / end.sum() if end.sum() else end
    return pd.concat(out)


def as_books(look: pd.DataFrame, close: pd.DataFrame) -> dict:
    a, b = (a_book(look, close, p) for p in (FIFTH, 1.0))
    days = list(a.index)
    rows = [{"arm": k, "draw": 1, "days": days, "returns": x.reindex(days).tolist()} for k, x in ((CHOSEN, a), (EVERY, b))]
    o = od.of_books({"quarters": rows}, CHOSEN, EVERY)
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "swing, with and without")
    lead = pd.Series(np.log1p(a.to_numpy()) - np.log1p(b.reindex(days).to_numpy()), index=days)
    return {"a year": [float(np.expm1(np.log1p(x).mean() * od.YEAR)) for x in (a, b)], **{k: o[k] for k in keep}, "worst fall": [pm.max_drawdown(pd.Series(x.to_numpy())) for x in (a, b)],
            "by year": {str(y): float(np.expm1(v)) for y, v in lead.groupby(lead.index.str[:4]).sum().items()}}


# ── 3, demo's list ────────────────────────────────────────────────────────────

def left_out(look: pd.DataFrame, names: pd.DataFrame) -> set[tuple[str, str]]:
    """The days of each quarter for the names that stood in the look's lowest third on its first session."""
    day = names["date"].drop_duplicates()
    q = dict(zip(day, su.quarter(day)))
    first = names.groupby(names["date"].map(q))["date"].min()
    at = look[look["date"].isin(first)]
    at = at[at.groupby("date")[BOTH].rank(pct=True) <= 1 / su.THIRD]
    gone = set(zip(at["date"].map(q), at["ticker"]))
    return {(t, d) for d, t in zip(names["date"], names["ticker"]) if (q[d], t) in gone}


def _job(job: tuple[str, int]) -> dict:
    arm, draw = job
    held, gone = sa._SHARED["order"], {WITHOUT: _SHARED["out"], NOBODY: set()}.get(arm)
    try:
        if gone is not None:
            sa._SHARED["order"] = {day: [c for c in names if (c["ticker"], day) not in gone] for day, names in held.items()}
        with pl.without(gone) if gone else pl.without(set()):
            got = sa.book(draw)
    finally:
        sa._SHARED["order"] = held
    return {"arm": arm, "draw": draw, **sa.kept(got)}


def run_books(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, facts: Path, company: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    started = archive.producer(WHY)
    paid = pd.read_parquet(company / "closes.parquet")
    companies = {str(t): cp.of_company(json.loads((facts / f"{t}.json").read_text()), json.loads((company / "facts" / f"{t}.json").read_text()), (g.set_index("date")["paid"] / g.set_index("date")["split"]).sort_index())
                 for t, g in paid.groupby("company")}
    names = wd.everybody(high / "s30", high / "index")[0][["date", "ticker"]]
    gone = left_out(looked(names, companies, paid[["date", "company", "split"]]), names)
    log(f"{len(gone)} of {len(names)} names and days left out")
    _SHARED = {"out": gone}
    for w in sa.each_window(outdir, high, s30, index, lambda w: w not in WINDOWS or (outdir / f"list_{w}.json").exists()):
        rows = list(_map(_job, [(a, n) for a in (sa.TODAY, WITHOUT) for n in sa.draws(w)] + [(NOBODY, 1)], workers))
        same = sa.as_m2s(rows, plateau, w)
        one, told = (next(r["returns"] for r in rows if r["arm"] == a and r["draw"] == 1) for a in (sa.TODAY, NOBODY))
        if one != told:
            raise RuntimeError(f"{w}: with nobody left out the book is not the reference")
        (outdir / f"list_{w}.json").write_text(json.dumps({"producer": started, "books": [r for r in rows if r["arm"] != NOBODY]}))
        log(f"{w}: {len(rows)} books, the reference is M2's in {same} draws, the control holds")


# ── the read ──────────────────────────────────────────────────────────────────

def of_the_list(runs: dict[str, list[dict]]) -> dict:
    def worst(a: str) -> float:
        return max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values())
    o = od.of_books(runs, WITHOUT, sa.TODAY)
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows")
    return {"a year": [wd.growth(runs, a) for a in (WITHOUT, sa.TODAY)], **{k: o[k] for k in keep}, "deeper by": worst(WITHOUT) - worst(sa.TODAY)}


def answers(other: dict, book: dict, listed: dict) -> dict[str, str]:
    if other["odds of 100"] >= SURE and book["the same at an equal swing"] >= SURE:
        first = "a second book that holds for a quarter is scoped and put to him"
    elif other["odds of 100"] >= SURE:
        first = "a fact of the names without a use of its own"
    else:
        first = "struck: the two were what looking left" if other["odds of 100"] < STRUCK else "leaning, and no more: asked again of the unread quarter"
    s = listed["the same at an equal swing"]
    third = "put to him: demo's new names are chosen by the look" if s >= SURE and listed["deeper by"] <= DEEPER else "the lot stands, asked again of the unread quarter" if s >= STRUCK else "the lot stands"
    return {"1 and 2": first, "3": third}


def read(outdir: Path) -> dict:
    prices = pd.read_parquet(outdir / "prices.parquet")
    close, of = prices.pivot(index="date", columns="company", values="whole"), ak.factors(prices)
    facts = {t: json.loads(f.read_text()) for t in of if (f := outdir / "facts" / f"{t}.json").exists()}
    companies = {t: cp.of_company(f["old"], f["new"], of[t]) for t, f in facts.items()}
    names = close.stack().rename("close").reset_index().set_axis(["date", "ticker", "close"], axis=1)
    look = looked(names[names["date"] >= FROM], companies, prices[["date", "company", "split"]])
    e = look.merge(qr.long(qr.ahead(close, QUARTER), f"next {QUARTER}"), on=["date", "ticker"], how="left")
    other = {k: qr.cell(e, k, QUARTER, 1) for k in (BOTH, cp.FREE, cp.FEWER)}
    book = as_books(look, close)
    runs, commit = sa.stored_books(outdir, "list", WINDOWS)
    listed = of_the_list(runs)
    return {"the answers": answers(other[BOTH], book, listed), "1, other companies": {"names": int(look["ticker"].nunique()), "names and days": len(look), "from": look["date"].min(), "to": look["date"].max(), **other},
            "2, a book of its own": book, "3, demo's list": {"run at commit": commit, **listed}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    needs = ("high", "s30", "index", "plateau", "facts", "company")
    for name in ("page", *needs):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    what = ap.add_mutually_exclusive_group(required=True)
    for name in ("numbers", "fetch", "prices", "books", "read"):
        what.add_argument(f"--{name}", action="store_true")
    a = ap.parse_args(argv)
    if (a.numbers or a.prices) and not a.page or a.books and not all(getattr(a, n) for n in needs):
        ap.error(f"--numbers and --prices need --page, --books needs {', '.join('--' + n for n in needs)}")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.numbers:
        page = a.page.read_text(encoding="utf-8")
        found = numbers(page, ar.ask, qu.PAUSE / 2)
        (a.outdir / "numbers.json").write_text(json.dumps(found))
        log(f"{len(found)} of {len(constituents(page))} companies with a number; without: {sorted(set(constituents(page)) - set(found))}")
    elif a.fetch:
        asked = json.loads((a.outdir / "numbers.json").read_text())
        log(f"{fetch(a.outdir / 'facts', asked, ar.ask, qu.PAUSE, log)} companies fetched, {len(asked)} asked for")
    elif a.prices:
        ak.fetch_prices(sorted(constituents(a.page.read_text(encoding="utf-8"))), log).to_parquet(a.outdir / "prices.parquet", index=False)
    elif a.books:
        run_books(a.outdir, a.high, a.s30, a.index, a.plateau, a.facts, a.company, a.workers, log)
    else:
        archive.write(a.outdir / "cash_and_shares.json", read(a.outdir), why=WHY)
        log("cash_and_shares.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
