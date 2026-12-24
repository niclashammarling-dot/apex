"""S49: what we have not asked of a company: what it costs, what it does with its shares, how it grows, and all that is not price together.

    P=backend.backtest.company_price_2026_12
    venv/bin/python -u -m $P OUTDIR --index INDEXDIR --fetch                 # the SEC's facts, one question a company
    withkeys venv/bin/python -u -m $P OUTDIR --index INDEXDIR --prices       # closes as they were paid and with splits taken out, Alpaca
    venv/bin/python -m $P OUTDIR --index INDEXDIR --high HIGHDIR --early S39DIR --sales SALESDIR --facts FACTS      # company_price.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s49-what-we-have-not-asked-of-a-company-its-price-its-
shares-and-its-growth-preregistration.md. FACTS is quality_2026_12's (S6): net income, cash and assets, each as first filed and known from the
session after. What a company costs is its last told count of shares times the day's price, the split since then taken out.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import quality_2026_12 as qu
from backend.backtest import quarter_2026_12 as qr
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import short_years_2026_12 as sy
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s49-what-we-have-not-asked-of-a-company-its-price-its-shares-and-its-growth-preregistration.md"
# figure -> (its unit, the names it goes by, the first that tells of a period taken)
COUNTS = {"diluted": ("shares", ("WeightedAverageNumberOfDilutedSharesOutstanding",)), "basic": ("shares", ("WeightedAverageNumberOfSharesOutstandingBasic",)),
          "one for both": ("shares", ("WeightedAverageNumberOfShareOutstandingBasicAndDiluted", "WeightedAverageNumberOfSharesOutstandingBasicAndDiluted")),
          "outstanding": ("shares", ("CommonStockSharesOutstanding",))}
PLANT = "plant"
CONCEPTS = {**COUNTS, PLANT: ("USD", ("PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets", "PaymentsForCapitalImprovements", "PaymentsToAcquireOtherProductiveAssets",
                                    "PaymentsToAcquireOtherPropertyPlantAndEquipment"))}
BARS = "https://data.alpaca.markets/v2/stocks/bars?"
FIRST, LAST = "2016-01-04", "2026-10-16"     # Alpaca's first session, and the last day the trades reach
TOGETHER = 50                                # names a question for closes holds
YEAR = 365                                   # days between a figure and the same a year before
SAME = 15                                    # days two spans may differ and be the same kind of period
A_UNIT = 1.0                                 # a year's earnings over the whole price: more than this is a count told in another unit
AT_LEAST = 4                                 # of the six
LOOKS = 4
QUARTER = 63                                 # sessions
EARNINGS, FREE, FEWER, SLOW = "1, earnings over price", "2, cash over price", "3, fewer shares", "4, slow growth"
FOUR = (EARNINGS, FREE, FEWER, SLOW)
SHORT, SOUND = "the least sold short", "sound"
ALL = "5, all that is not price"
OURS, INDEX = "our own list", "the index outside our list"


# ── what is fetched ───────────────────────────────────────────────────────────

def kept(facts: dict) -> dict[str, list[list]]:
    """[start, end, value, filed] of every figure in the quarterly and yearly reports, each period as first filed (quality_2026_12.kept's rule)."""
    out = {}
    for figure, (unit, names) in CONCEPTS.items():
        rows: dict[tuple[str | None, str], list] = {}
        for name in names:
            first: dict[tuple[str | None, str], list] = {}
            for f in facts.get("facts", {}).get("us-gaap", {}).get(name, {}).get("units", {}).get(unit, ()):
                if f["form"].split("/")[0] in ("10-Q", "10-K") and f["filed"] <= LAST:
                    k = (f.get("start"), f["end"])
                    if k not in first or f["filed"] < first[k][3]:
                        first[k] = [f.get("start"), f["end"], f["val"], f["filed"]]
            rows = {**first, **rows}
        out[figure] = sorted(rows.values(), key=lambda r: (r[1], r[0] or ""))
    return out


def fetch(folder: Path, asked: dict[str, int], get, pause: float, log) -> int:
    folder.mkdir(parents=True, exist_ok=True)
    n = 0
    for t, cik in sorted(asked.items()):
        path = folder / f"{t}.json"
        if path.exists():
            continue
        path.write_text(json.dumps(kept(get(qu.FACTS.format(cik)))))
        n += 1
        if n % 100 == 0:
            log(f"{t}: {n} companies")
        time.sleep(pause)
    return n


def _page(names: list[str], adjustment: str, token: str | None, headers: dict) -> dict:
    unread.refuse(LAST, "the companies' closes")
    q = {"symbols": ",".join(names), "timeframe": "1Day", "start": FIRST, "end": LAST, "adjustment": adjustment, "feed": "sip", "limit": 10000}
    if token:
        q["page_token"] = token
    with urllib.request.urlopen(urllib.request.Request(BARS + urllib.parse.urlencode(q), headers=headers), timeout=60) as r:
        return json.load(r)


def closes(names: list[str], headers: dict, page, pause: float, log) -> pd.DataFrame:
    """Session and name with the close as it was paid and the close with every split since taken out."""
    parts = []
    for adjustment, col in (("raw", "paid"), ("split", "split")):
        rows = []
        for k in range(0, len(names), TOGETHER):
            token = None
            while True:
                d = page(names[k:k + TOGETHER], adjustment, token, headers)
                rows += [(b["t"][:10], t, float(b["c"])) for t, bars in (d.get("bars") or {}).items() for b in bars]
                token = d.get("next_page_token")
                time.sleep(pause)
                if not token:
                    break
        log(f"{adjustment}: {len(rows)} closes")
        parts.append(pd.DataFrame(rows, columns=["date", "company", col]))
    return parts[0].merge(parts[1], on=["date", "company"])


# ── the figures ───────────────────────────────────────────────────────────────

def factor_on(day: str, factor: pd.Series) -> float:
    """How many of today's shares one share of `day` has become: the splits since. Before the first close known, that day's own."""
    known = factor[factor.index <= day]
    return float(known.iloc[-1] if len(known) else factor.iloc[0])


def a_count(rows: list[list], end: str, by: str, factor: pd.Series) -> tuple[float, tuple[int, float]] | None:
    """(the count of shares the period to `end` was told with, in today's shares; its span and the same a year before): the shortest span."""
    e = qu._day(end)
    known = [(0 if r[0] is None else qu._day(r[1]) - qu._day(r[0]), qu._day(r[1]), r[2] * factor_on(r[3], factor)) for r in rows if r[3] <= by and r[2] and r[2] > 0]
    now = min(((span, n) for span, b, n in known if b == e), default=None)
    if now is None:
        return None
    before = next((n for span, b, n in known if abs(b - (e - YEAR)) <= qu.NEAR and abs(span - now[0]) <= SAME), np.nan)
    return now[1], (now[0], before)


def of_company(old: dict[str, list[list]], new: dict[str, list[list]], factor: pd.Series) -> pd.DataFrame:
    """One row a quarter: when it was first filed, four quarters' net income and cash left after plant, the count of shares in today's, and
    how it and the assets stood against a year before."""
    rows = []
    assets = {r[1]: r[2] for r in old["assets"]}
    for _, end, held, filed in old["assets"]:
        if qu._day(filed) - qu._day(end) > qu.LATE or not held or held <= 0:
            continue
        earned, cash, plant = qu.four_quarters(old["net income"], end, filed), qu.four_quarters(old["cash"], end, filed), qu.four_quarters(new[PLANT], end, filed)
        got = next((c for k in COUNTS if (c := a_count(new[k], end, filed, factor))), None)
        was = next((v for d, v in assets.items() if v and v > 0 and abs(qu._day(d) - (qu._day(end) - YEAR)) <= qu.NEAR), None)
        rows.append({"filed": filed, "end": end, "earned": earned, "free": None if cash is None or plant is None else cash - plant, "count": got[0] if got else None,
                     FEWER: -(got[0] / got[1][1] - 1) if got and got[1][1] == got[1][1] else None, SLOW: None if was is None else -(held / was - 1)})
    cols = ["earned", "free", "count", FEWER, SLOW]
    return pd.DataFrame(rows, columns=["filed", "end", *cols]).astype(dict.fromkeys(cols, float)).drop_duplicates("end").sort_values("end").reset_index(drop=True)


def beside(d: pd.DataFrame, companies: dict[str, pd.DataFrame], price: pd.DataFrame) -> pd.DataFrame:
    """Each name and day with the four, from the newest quarter filed before the day unless that ended more than OLD days ago, and the
    day's own close with splits taken out."""
    told = pd.concat([c.assign(company=t) for t, c in companies.items() if len(c)], ignore_index=True)
    told = told.assign(at=pd.to_datetime(told["filed"])).sort_values(["at", "end"])
    e = d.assign(company=d["ticker"].str.replace("-", "."), at=pd.to_datetime(d["date"])).sort_values("at")
    e = pd.merge_asof(e, told, on="at", by="company", allow_exact_matches=False).merge(price, on=["date", "company"], how="left")
    cost = e["count"] * e["split"]
    e = e.assign(**{EARNINGS: e["earned"] / cost, FREE: e["free"] / cost})
    e.loc[((pd.to_datetime(e["date"]) - pd.to_datetime(e["end"])).dt.days > qu.OLD).fillna(True), list(FOUR)] = np.nan
    other = e[EARNINGS].abs() > A_UNIT
    e.loc[other | (e[FREE].abs() > A_UNIT), [EARNINGS, FREE]] = np.nan
    return e.sort_values(["date", "ticker"]).reset_index(drop=True)


def together(e: pd.DataFrame, season: pd.DataFrame, sound: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """With how little it is sold short (S5) and how sound it is (S6), and the mean of the name's places in all six."""
    e = e.assign(name=s5.plain(e["ticker"]).to_numpy(), reason=e.get("reason", "held")).merge(su.long(-season, SHORT), on=["date", "name"], how="left")
    s = qu.beside(e[["date", "ticker", "reason"]], sound)[["date", "ticker", qu.ALL]].rename(columns={qu.ALL: SOUND})
    e = e.merge(s, on=["date", "ticker"], how="left")
    place = e.groupby("date")[[*FOUR, SOUND, SHORT]].rank(pct=True)
    return e.assign(**{ALL: place.mean(axis=1).where(place.notna().sum(axis=1) >= AT_LEAST)})


# ── the reads ─────────────────────────────────────────────────────────────────

def of_list(trades: pd.DataFrame, ahead: pd.DataFrame) -> dict:
    """`trades`: demo's, with their looks; `ahead`: every name and day with its own move over the next quarter."""
    looks = {k: LOOKS for k in FOUR} | {ALL: 1}
    return {"from": trades["date"].min(), "to": trades["date"].max(), "names and days": len(trades), "a trade": float(trades["pnl"].mean()),
            "known, of the names and days": {k: float(trades[k].notna().mean()) for k in (*FOUR, SOUND, SHORT, ALL)},
            "demo's trades": {k: qu.cell(trades, k, n) for k, n in looks.items()}, "over a quarter": {k: qr.cell(ahead, k, QUARTER, n) for k, n in looks.items()},
            "beside: all of them, price's looks taken out": s5.without_price(trades.assign(turned=-trades[ALL]), "turned"),
            "beside: all of them, within the sector": qu.cell(trades.assign(own=qu.within_sector(trades, ALL)), "own", 1)}


def answer(index: dict, ours: dict) -> str:
    def holds(where: str, k: str) -> bool:
        return index[where][k]["of the looks taken together"] >= 90 and ours[where][k]["odds of 100"] >= 60
    if holds("demo's trades", ALL):
        return "into the day's order beside S30's score, in whole books"
    if holds("over a quarter", ALL):
        return "the hold of months is taken up again with it"
    one = [f"{k} ({where})" for where in ("demo's trades", "over a quarter") for k in FOUR if holds(where, k)]
    return f"asked further: {one}" if one else "what is public and slow does not tell large companies apart: next is what is new each day"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--index", type=Path, required=True, help="the index's folder, for the companies' numbers and closes")
    for name in ("high", "early", "sales", "facts"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--prices", action="store_true")
    a = ap.parse_args(argv)
    if not (a.fetch or a.prices) and not (a.high and a.early and a.sales and a.facts):
        ap.error("the read needs --high, --early, --sales and --facts")
    a.outdir.mkdir(parents=True, exist_ok=True)
    asked = qu.numbers(a.index)

    def log(m: str) -> None:
        print(m, flush=True)
    if a.fetch:
        log(f"{fetch(a.outdir / 'facts', asked, ar.ask, qu.PAUSE, log)} companies fetched, {len(asked)} asked for")
        return 0
    if a.prices:
        from backend.backtest import lock_path_2026_12 as lp
        closes(sorted(asked), lp._keys(), _page, qu.PAUSE, log).to_parquet(a.outdir / "closes.parquet", index=False)
        return 0
    paid = pd.read_parquet(a.outdir / "closes.parquet")
    factors = {t: (g.set_index("date")["paid"] / g.set_index("date")["split"]).sort_index() for t, g in paid.groupby("company")}
    old = {t: json.loads((a.facts / f"{t}.json").read_text()) for t in asked}
    companies = {t: of_company(old[t], json.loads((a.outdir / "facts" / f"{t}.json").read_text()), factors[t]) for t in asked if t in factors}
    sound = {t: qu.of_company(f) for t, f in old.items()}
    season = su.share(*su.daily([(a.early / "sales", sy.sessions()[:-sy.BOTH]), (a.sales, s5.sessions())]), su.SEASON)
    bars = pd.read_parquet(a.index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    of = ia.sectors(a.index / "current.csv")
    index, ours, all_ours = ia.table(a.high / "index", a.high / "s30")[0], dr.table(a.high / "s30")[0], dr.table(a.high / "s30", unfinished=True)[0]
    moves = ar.closes_of(dr.one_series([pd.read_parquet(a.high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))
    out, lacking = {}, {}
    for name, trades, names, close in ((INDEX, index.assign(sector=index["ticker"].map(of)), index, bars[bars.index <= LAST]), (OURS, ours, all_ours, moves)):
        t = together(beside(trades[(trades["date"] >= FIRST) & (trades["reason"] != "END")].drop(columns=[c for c in trades if c.startswith("next ")]), companies, paid), season, sound)
        e = together(beside(names.loc[names["date"] >= FIRST, ["date", "ticker"]], companies, paid), season, sound)
        e = e.merge(qr.long(qr.ahead(close, QUARTER), f"next {QUARTER}"), on=["date", "ticker"], how="left")
        out[name] = of_list(t, e)
        lacking[name] = sorted(set(t["ticker"]) - set(t.loc[t[EARNINGS].notna(), "ticker"]))
    archive.write(a.outdir / "company_price.json", {"the answer": answer(out[INDEX], out[OURS]), "names whose price could not be told": lacking, **out}, why=WHY)
    log("company_price.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
