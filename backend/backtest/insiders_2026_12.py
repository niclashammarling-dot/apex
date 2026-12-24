"""S51: the insiders' own purchases: does a name whose officers and directors have bought with their own money go on to do better?

    N=backend.backtest.insiders_2026_12
    withkeys venv/bin/python -u -m $N OUTDIR --fetch                                            # the SEC's files, one a quarter since 2009
    venv/bin/python -m $N OUTDIR --index INDEXDIR --high HIGHDIR --s50 S50DIR --chance 60        # chance.json: purchases nobody made, 60 times
    venv/bin/python -m $N OUTDIR --index INDEXDIR --high HIGHDIR --s50 S50DIR                    # insiders.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s51-the-insiders-own-purchases-preregistration.md, with
what it had left open settled there the same day, before any file was fetched. The SEC answers a program that gives an address, and this one is
the APEX address Niclas made (R240 b): read from the environment as SEC_CONTACT, never written here or in a log. S50DIR holds the prices of
2010 to 2016 (all_known_2026_12).
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import all_known_2026_12 as ak
from backend.backtest import archive
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import odds_2026_12 as od
from backend.backtest import quality_2026_12 as qu
from backend.backtest import quarter_2026_12 as qr
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s51-the-insiders-own-purchases-preregistration.md"
PAGE = "https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets"
FILE = re.compile(r'href="([^"]*?/(\d{4})q([1-4])_form345\.zip)"')
SINCE = "2009q1"                             # a year before the first day read, as long as a form tells that the company's are known
FROM = "2010-01-04"
PAUSE = 1.0                                  # seconds between two questions
AT_LEAST = 10_000                            # dollars a person puts in on a day
KEPT = 30                                    # days a purchase is counted
TOLD = 365                                   # days since a company's last form of any kind that its purchases are known: every one files each year
A_YEAR = 1.5                                 # purchases a name and year in the runs by chance (estimated)
PEOPLE = 8                                   # and the people of a company they fall on
WORKERS = 4                                  # processes the runs by chance are shared on
NOT_SHARES = re.compile("prefer|note|debenture|bond|warrant|option", re.IGNORECASE)
INSIDER = re.compile("officer|director", re.IGNORECASE)
HOLD = 10                                    # sessions, the median hold of demo's trades on the index
QUARTER = 63                                 # sessions, a quarter ahead
ONE, TWO = "1, somebody bought in the last 30 days", "2, two or more bought in the last 30 days"
PERSONS = [1, 2]                             # who have to have bought, by look
LOOKS = dict(zip((ONE, TWO), PERSONS))
SURE = 90                                    # odds of 100, after two looks
SAME_WAY = 60                                # odds of 100 the years before have to show the same way
PARTS = ("demo's trades", "over ten sessions", "over a quarter")
SEES = 2.487                                 # what a cell sees is this many of its standard errors (wider_history_2026_12)
INDEX, BEFORE, OURS = "the index outside our list, 2017 to 2026", "the index as it was, 2010 to 2016", "our own list"
COLUMNS = {"SUBMISSION.tsv": ["ACCESSION_NUMBER", "FILING_DATE", "DOCUMENT_TYPE", "ISSUERCIK", "ISSUERTRADINGSYMBOL"],
           "REPORTINGOWNER.tsv": ["ACCESSION_NUMBER", "RPTOWNERCIK", "RPTOWNER_RELATIONSHIP"],
           "NONDERIV_TRANS.tsv": ["ACCESSION_NUMBER", "SECURITY_TITLE", "TRANS_DATE", "TRANS_CODE", "TRANS_SHARES", "TRANS_PRICEPERSHARE", "TRANS_ACQUIRED_DISP_CD"]}


# ── what is fetched ───────────────────────────────────────────────────────────

def who() -> dict[str, str]:
    """What the SEC asks of a program: a name and an address. Without the address nothing is asked for."""
    address = os.environ.get("SEC_CONTACT", "").strip()
    if "@" not in address:
        raise SystemExit("SEC_CONTACT holds no address: the SEC is asked with the one made for APEX and no other (R240 b)")
    return {"User-Agent": f"apex-research {address}"}


def fetch(folder: Path, get, pause: float, log) -> int:
    """Every quarter's file the SEC's own page links to, since SINCE, that is not stored."""
    folder.mkdir(parents=True, exist_ok=True)
    linked = {f"{y}q{q}": url for url, y, q in FILE.findall(get(PAGE).decode("utf-8", "replace"))}
    asked = {k: u for k, u in sorted(linked.items()) if k >= SINCE}
    if not asked or min(asked) != SINCE:
        raise RuntimeError(f"the SEC's page links to {len(linked)} files, the first of them {min(linked, default='none')}: {SINCE} is not there")
    n = 0
    for k, url in asked.items():
        path = folder / f"{k}.zip"
        if path.exists():
            continue
        time.sleep(pause)
        body = get(url if url.startswith("http") else "https://www.sec.gov" + url)
        with zipfile.ZipFile(io.BytesIO(body)) as z:                       # one that does not open is not stored
            missing = set(COLUMNS) - set(z.namelist())
        if missing:
            raise RuntimeError(f"{k}: the file lacks {sorted(missing)}")
        path.write_bytes(body)
        n += 1
        log(f"{k}: {len(body) / 1e6:.0f} MB")
    return n


# ── the purchases ─────────────────────────────────────────────────────────────

def forms(path: Path) -> pd.DataFrame:
    """One quarter's forms 4 as first filed: the form, the company's number, the symbol on it and the day it was filed."""
    with zipfile.ZipFile(path) as z:
        d = pd.read_csv(z.open("SUBMISSION.tsv"), sep="\t", dtype=str, usecols=COLUMNS["SUBMISSION.tsv"], quoting=3)
    d = d[d["DOCUMENT_TYPE"].str.strip() == "4"]
    filed = pd.to_datetime(d["FILING_DATE"], format="%d-%b-%Y").dt.strftime("%Y-%m-%d")
    return pd.DataFrame({"form": d["ACCESSION_NUMBER"].to_numpy(), "cik": pd.to_numeric(d["ISSUERCIK"]).to_numpy(), "symbol": s5.plain(d["ISSUERTRADINGSYMBOL"].fillna("").str.upper()).to_numpy(),
                         "filed": filed.to_numpy()})


def bought(path: Path, d: pd.DataFrame) -> pd.DataFrame:
    """Those of the quarter's forms that tell of a purchase with an insider's own money, with the person and the dollars. A form is one
    person, the first officer or director on it."""
    with zipfile.ZipFile(path) as z:
        own, tr = (pd.read_csv(z.open(f), sep="\t", dtype=str, usecols=COLUMNS[f], quoting=3) for f in ("REPORTINGOWNER.tsv", "NONDERIV_TRANS.tsv"))
    own = own[own["RPTOWNER_RELATIONSHIP"].fillna("").str.contains(INSIDER)].drop_duplicates("ACCESSION_NUMBER")
    tr = tr[(tr["TRANS_CODE"] == "P") & (tr["TRANS_ACQUIRED_DISP_CD"] == "A") & ~tr["SECURITY_TITLE"].fillna("").str.contains(NOT_SHARES)]
    dollars = pd.to_numeric(tr["TRANS_SHARES"], errors="coerce") * pd.to_numeric(tr["TRANS_PRICEPERSHARE"], errors="coerce")
    most = dollars.groupby([tr["ACCESSION_NUMBER"], tr["TRANS_DATE"]]).sum().groupby(level=0).max()
    return d.assign(person=d["form"].map(own.set_index("ACCESSION_NUMBER")["RPTOWNERCIK"]), dollars=d["form"].map(most[most >= AT_LEAST])).dropna(subset=["person", "dollars"]).reset_index(drop=True)


def of_names(d: pd.DataFrame, numbers: dict[str, int], names: list[str]) -> pd.DataFrame:
    """The forms of `names`: a name with a number at the SEC by it (every class of its shares), the others by the symbol the form was filed
    under."""
    number = dict(zip(s5.plain(pd.Series(list(numbers), dtype=str)), numbers.values()))
    mine = pd.DataFrame({"ticker": names, "symbol": s5.plain(pd.Series(names, dtype=str)).to_numpy()})
    mine["cik"] = mine["symbol"].map(number)
    numbered = d.drop(columns="symbol").merge(mine.dropna(subset=["cik"])[["ticker", "cik"]], on="cik")
    others = d[~d["cik"].isin(set(numbers.values()))].drop(columns="cik").merge(mine[mine["cik"].isna()][["ticker", "symbol"]], on="symbol")
    keep = ["ticker", *(c for c in d if c not in ("cik", "symbol"))]
    return pd.concat([numbered[keep], others[keep]], ignore_index=True)


def told(d: pd.DataFrame, days: list[str]) -> pd.DataFrame:
    """Name and session where the company's last form of any kind is at most TOLD days old. Elsewhere it is not known that nobody bought, and
    the name stands on neither side: the names that have left the index would else fill the side without a purchase."""
    at, rows = pd.DatetimeIndex(days), []
    for t, g in d.groupby("ticker"):
        filed = pd.DatetimeIndex(sorted(g["filed"].unique()))
        k = filed.searchsorted(at, side="left") - 1
        known = (k >= 0) & (at - filed[k.clip(min=0)] <= pd.Timedelta(days=TOLD))
        rows.append(pd.DataFrame({"date": at[known].strftime("%Y-%m-%d"), "ticker": t}))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["date", "ticker"])


def buyers(d: pd.DataFrame, days: list[str]) -> pd.DataFrame:
    """Name and session with how many people had bought: forms filed before the day and at most KEPT days before it."""
    at, rows = pd.DatetimeIndex(days), []
    for (t, person), g in d.groupby(["ticker", "person"]):
        filed = pd.DatetimeIndex(g["filed"].unique())
        a, b = at.searchsorted(filed, side="right"), at.searchsorted(filed + pd.Timedelta(days=KEPT), side="right")
        rows += [(t, days[k], person) for k in sorted({k for i, j in zip(a, b) for k in range(i, j)})]
    x = pd.DataFrame(rows, columns=["ticker", "date", "person"])
    return x.groupby(["date", "ticker"]).size().rename("buyers").reset_index()


# ── the reads ─────────────────────────────────────────────────────────────────

def beside(names: pd.DataFrame, found: pd.DataFrame) -> pd.DataFrame:
    return names.merge(found, on=["date", "ticker"], how="left").fillna({"buyers": 0}).reset_index(drop=True)


def looked(e: pd.DataFrame, value: str, by_quarter: bool) -> dict:
    """Each look's names of the day less those nobody bought in, whole months or whole quarters drawn."""
    out = {}
    e = e.dropna(subset=[value])
    for k, n in LOOKS.items():
        lead = en.one_side(e, e["buyers"] >= n, e["buyers"] == 0, value)
        r = {"days": 0}
        if len(lead) and by_quarter:
            c = wh.mean_ci(lead.to_numpy(float), su.quarter(pd.Series(lead.index)).to_numpy(str))
            r = {**od.of_trades(c, len(LOOKS)), "ci95": c["ci95"], "sees": c["sees"], "days": len(lead)}
        elif len(lead):
            r = en.cell(lead, len(LOOKS))
        out[k] = {**r, "names and days": int((e["buyers"] >= n).sum()), "names": int(e.loc[e["buyers"] >= n, "ticker"].nunique()),
                  "by year": {y: float(v.mean()) for y, v in lead.groupby(lead.index.str[:4])} if len(lead) else {}}
    return out


def of_list(trades: pd.DataFrame | None, ahead: pd.DataFrame) -> dict:
    """`trades`: demo's, or None where there are none; `ahead`: every name and day with its own next HOLD and QUARTER sessions."""
    short = {"demo's trades": looked(trades, "pnl", False)} if trades is not None else {"over ten sessions": looked(ahead, f"next {HOLD}", False)}
    return {"names and days": len(ahead), "from": ahead["date"].min(), "to": ahead["date"].max(), "of them with a purchase": float((ahead["buyers"] > 0).mean()), **short,
            "over a quarter": looked(ahead, f"next {QUARTER}", True)}


def answer(r: dict) -> str:
    def holds(now: dict, before: dict, k: str) -> bool:
        return now[k].get("of the looks taken together", 0) >= SURE and before[k].get("odds of 100", 0) >= SAME_WAY
    short = [k for k in LOOKS if holds(r[INDEX]["demo's trades"], r[BEFORE]["over ten sessions"], k)]
    if short:
        return f"into the day's order, in whole books: {short}"
    long = [k for k in LOOKS if holds(r[INDEX]["over a quarter"], r[BEFORE]["over a quarter"], k)]
    return f"with S50's hold of a quarter: {long}" if long else "the forms are not fetched each evening; changed forecasts are asked next"


def lists(index: Path, high: Path, s50: Path) -> dict[str, tuple[pd.DataFrame | None, pd.DataFrame]]:
    """Each list's trades, None where demo's form has none, and its names and days with their own next HOLD and QUARTER sessions."""
    from backend.backtest import around_reports_2026_12 as ar

    def ahead(names: pd.DataFrame, close: pd.DataFrame) -> pd.DataFrame:
        e = names[["date", "ticker"]]
        for h in (HOLD, QUARTER):
            e = e.merge(qr.long(qr.ahead(close, h), f"next {h}"), on=["date", "ticker"], how="left")
        return e

    def trades(names: pd.DataFrame) -> pd.DataFrame:
        return names.loc[names["reason"] != "END", ["date", "ticker", "pnl"]]
    now, ours = ia.table(high / "index", high / "s30")[0], dr.table(high / "s30", unfinished=True)[0]
    ours = ours[ours["date"] >= FROM]
    prices = pd.read_parquet(s50 / "prices.parquet")
    then = ak.then_members(ia.members(index / "members.csv"), sorted(prices["company"].astype(str).unique()), [x for x in sorted(prices["date"].unique()) if ak.UNREAD[0] <= x <= ak.UNREAD[1]])
    bars = pd.read_parquet(index / "bars.parquet", columns=["ticker", "date", "Close"]).pivot(index="date", columns="ticker", values="Close")
    moves = ar.closes_of(dr.one_series([pd.read_parquet(high / "s30" / f"moves_{w}.parquet") for w in wh.RUNS]))
    return {INDEX: (trades(now), ahead(now, bars[bars.index <= ar.LAST])), BEFORE: (None, ahead(then, prices.pivot(index="date", columns="company", values="whole"))), OURS: (trades(ours), ahead(ours, moves))}


def read(outdir: Path, index: Path, high: Path, s50: Path) -> dict:
    filed, purchases = [], []
    for path in sorted((outdir / "files").glob("*.zip")):
        d = forms(path)
        filed.append(d.drop(columns="form"))
        purchases.append(bought(path, d).drop(columns="form"))
    filed, purchases, numbers = pd.concat(filed, ignore_index=True), pd.concat(purchases, ignore_index=True), qu.numbers(index)
    out, found = {}, {}
    for name, (trades, ahead) in lists(index, high, s50).items():
        names, days = sorted(ahead["ticker"].unique()), sorted(ahead["date"].unique())
        known, mine = told(of_names(filed, numbers, names), days), of_names(purchases, numbers, names)
        who_bought = buyers(mine, days)
        x = ahead.merge(known, on=["date", "ticker"])
        out[name] = of_list(None if trades is None else beside(trades.merge(known, on=["date", "ticker"]), who_bought), beside(x, who_bought))
        share = (x.groupby("ticker").size() / ahead.groupby("ticker").size()).reindex(names).fillna(0)
        found[name] = {"purchases": len(mine), "names with one": int(mine["ticker"].nunique()), "median dollars": float(mine["dollars"].median()), "names": len(names), "of the names and days, told": len(x) / len(ahead),
                       "names told on less than half of their days": sorted(share[share < 0.5].index)}
    return {"the answer": answer(out), "purchases": found, **out}


# ── by chance ─────────────────────────────────────────────────────────────────

_SHARED: dict = {}


def by_chance(seed: int) -> list[dict]:
    """Every read on purchases nobody made: each name as many as the years it stood, on days drawn at random."""
    rng, rows = np.random.default_rng(seed), []
    for name, (trades, ahead) in _SHARED.items():
        names, days = sorted(ahead["ticker"].unique()), sorted(ahead["date"].unique())
        n = max(3, round(A_YEAR * len(days) / od.YEAR))
        d = pd.DataFrame([(t, day, f"p{rng.integers(PEOPLE)}") for t in names for day in rng.choice(days, n, replace=False)], columns=["ticker", "filed", "person"])
        found = buyers(d, days)
        r = of_list(None if trades is None else beside(trades, found), beside(ahead, found))
        rows += [{"list": name, "part": part, "look": k, "odds": v["odds of 100"], "gain": v["gain a trade"], "se": v["sees"] / SEES} for part in PARTS for k, v in r.get(part, {}).items() if v["days"]]
    return rows


def of_chance(rows: list[dict]) -> list[dict]:
    """How often a lead that is not there is read as one at SURE, and the error that is told beside the true one."""
    return [{"list": a, "part": b, "look": c, "runs": len(g), f"read as {SURE} or more, of 100": round(100 * float((g["odds"] >= SURE).mean())), f"as {100 - SURE} or less": round(100 * float((g["odds"] <= 100 - SURE).mean())),
             "the error told over the true": float(g["se"].mean() / g["gain"].std())} for (a, b, c), g in pd.DataFrame(rows).groupby(["list", "part", "look"])]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("index", "high", "s50"):
        ap.add_argument(f"--{name}", type=Path)
    ap.add_argument("--fetch", action="store_true")
    ap.add_argument("--chance", type=int, metavar="RUNS")
    a = ap.parse_args(argv)
    if not a.fetch and not (a.index and a.high and a.s50):
        ap.error("the read needs --index, --high and --s50")
    a.outdir.mkdir(parents=True, exist_ok=True)
    if a.fetch:
        import requests
        headers = who()

        def get(url: str) -> bytes:
            r = requests.get(url, headers=headers, timeout=(10, 180))
            r.raise_for_status()
            return r.content
        print(f"{fetch(a.outdir / 'files', get, PAUSE, lambda m: print(m, flush=True))} files fetched", flush=True)
        return 0
    if a.chance:
        from backend.backtest.excluded_sectors_2026_12 import _map
        _SHARED.update(lists(a.index, a.high, a.s50))
        archive.write(a.outdir / "chance.json", {"runs": a.chance, "reads": of_chance([x for rows in _map(by_chance, range(a.chance), WORKERS) for x in rows])}, why=WHY)
        print("chance.json written")
        return 0
    archive.write(a.outdir / "insiders.json", read(a.outdir, a.index, a.high, a.s50), why=WHY)
    print("insiders.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
