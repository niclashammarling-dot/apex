"""Companies no test has read: each quarter from 2017 the 500 most traded that stood outside the S&P 500 that day and outside our own list,
those since gone included, in the files index_as_it_was_2026_12 lays its members in.

    venv/bin/python -u -m backend.backtest.names_unread_2026_12 OUTDIR --index INDEXDIR --s30 S30DIR --list      # who, quarter by quarter
    venv/bin/python -u -m backend.backtest.names_unread_2026_12 OUTDIR --index INDEXDIR --s30 S30DIR --bars      # their daily bars and sectors
    venv/bin/python -u -m backend.backtest.names_unread_2026_12 OUTDIR --s30 S30DIR --trades [--workers 4]       # every name's trade, every day

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-30-apex-the-orders-own-edge-on-names-no-test-has-read-
preregistration.md. Who was traded is read from FINRA's file for the last session before the quarter, where every symbol of the day stands;
what a symbol was, from the SEC's files of undelivered shares for that month; the prices from Alpaca, asked as of that day, so that a symbol
means the company it then was.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import direction_2026_12 as dr
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import insiders_2026_12 as ins
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_years_2026_12 as sy
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-30-apex-the-orders-own-edge-on-names-no-test-has-read-preregistration.md"
LIST = 500                                   # companies a quarter
PRICE = 5.0                                  # dollars a share on the last session before the quarter
MONTHS = 3                                   # months the turnover is counted over
ON_THE_EVE = 2500                            # the most traded of the last session alone, asked for their three months: the index, the funds and four times LIST
SPARE = 150                                  # names beside LIST kept until their year of prices is seen
A_CALL = 1000                                # symbols in one question
BEFORE, AFTER = 400, 60                      # calendar days of daily bars before the quarter and after it: a year of looks, the longest trade
CONSOLIDATED = "2018-08-01"                  # FINRA's one file a day begins; the facilities' own before it
UNDELIVERED = "https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data"        # the page that links to every half month's file
HALF = re.compile(r'href="([^"]*cnsfails(\d{6}[ab])[^"]*\.zip)"')
SEC_PAUSE = 0.2                              # seconds between two questions to the SEC: it allows ten a second
FUND_ALIKE = 0.95                            # a name whose days follow a fund's this closely is a fund
MARKET = "SPY"

SYMBOL = re.compile(r"^[A-Z]{1,5}([./][A-Z])?$")
# What a description says that is no company's ordinary share. Realty trusts are companies, so "trust" alone is not among them.
NO_COMPANY = re.compile(
    r"\b(?:ETF|ETFS|ETN|ETNS|FUND|FUNDS|FD|FDS|ISHARES|SPDR|PROSHARES|PROSHS|PROSHARE|DIREXION|VANECK|WISDOMTREE|POWERSHARES|INVESCO (?:QQQ|EXCH|EXCHANGE|ACTIV|ACTVELY|DB|CURRENCY)|IPATH|"
    r"VELOCITYSHARES|ETRACS|GLOBAL X|VANGUARD|SCHWAB STRATEGIC|FIRST TR(?:UST)? (?:EXCH|EXCHANGE|NASDAQ|DOW|LARGE|VALUE)|ARK ETF|EXCH(?:ANGE)?[- ]TRADED|GRAYSCALE|INDEX|IDX|NOTES?|NTS|NT|DEBENTURES?|"
    r"BONDS?|TREASURY|PREFERRED|PFD|PFDS|PREF|WARRANTS?|WTS?|WRT|UNITS?|UTS?|RIGHTS?|RTS?|ADR|ADRS|ADS|ADSS|SPONSORED|SPONS|SPON|SPONSOR|DEPOSITARY|DEPOSITORY|DEP(?:OSIT)? (?:SHS?|RCPTS?|RECEIPTS?)|"
    r"CREDIT SUISSE AG NASS\w*|SER(?:IES)? TR|ACTIVE TRUST|COMMODITY TRUST|X-?TRACKERS|VOLATILITY SHS|BANK MONTREAL QUE|TONTINE|HEDOSOPHIA|CITIGROUP GLB\w* MKTS?|UBS AG (?:LONDON|LDN|EXCH)|BARCLAYS BK|BARCLAYS BANK|DEUTSCHE BK AG (?:LONDON|LDN)|MICROSECTORS|JP ?MORGAN EXCH|DB (?:GOLD|CRUDE|AGRI)|"
    r"ACQUISITIONS?|ACQUISITN|ACQSTN|ACQ|ACQU|MERGER|BLANK CHECK|SPAC|BITCOIN|ETHEREUM|OIL FD|GOLD TR|SILVER TR|GOLD TRUST|SILVER TRUST|2X|3X|ULTRAPRO|ULTRASHORT)\b", re.IGNORECASE)
NOBODY_SAYS = frozenset({"ARKB"})            # a fund that neither the SEC's files nor Alpaca describe, seen by eye


# ── the quarters and who was traded ───────────────────────────────────────────

def quarters(days: list[str], first: str = ia.FROM) -> list[tuple[str, str]]:
    """(the quarter's first session, the last session before it) from `first` on."""
    q = [d[:4] + str((int(d[5:7]) - 1) // 3) for d in days]
    return [(d, days[k - 1]) for k, d in enumerate(days) if k and q[k] != q[k - 1] and d >= first]


def symbols_of(text: str) -> set[str]:
    """The ordinary symbols in a FINRA file: preferred, warrants and units are written with a small letter there. A class is written with a stroke."""
    rows = [x.split("|") for x in text.strip().splitlines()[1:]]
    return {r[1].replace("/", ".") for r in rows if len(r) > 4 and SYMBOL.match(r[1])}


def traded(day: str, get=s5.the_file) -> set[str]:
    """Every symbol traded that day, from FINRA's file; the facilities' own before CONSOLIDATED."""
    plain = day.replace("-", "")
    texts = [get(s5.SALES.format(plain))] if day >= CONSOLIDATED else [get(sy.PART.format(p, plain)) for p in sy.PARTS[:2]]
    got = set().union(*(symbols_of(t) for t in texts if t))
    if len(got) < 3000:
        raise RuntimeError(f"{day}: FINRA's file names {len(got)} symbols")
    return got


def halves(page: str) -> dict[str, str]:
    """{"202003b": the address of its file}; the files do not all lie in one place."""
    return {k: u if u.startswith("http") else "https://www.sec.gov" + u for u, k in HALF.findall(page)}


def undelivered(month: str, files: dict[str, str], get) -> dict[str, tuple[str, str]]:
    """Symbol -> (CUSIP, description) from the SEC's two files of a month, the later one's where both name it."""
    out: dict[str, tuple[str, str]] = {}
    for half in "ab":
        url = files.get(month.replace("-", "") + half)
        body = get(url) if url else None
        if body is None:
            continue
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            text = z.read(z.namelist()[0]).decode("latin-1")
        for line in text.splitlines()[1:]:
            c = line.split("|")
            if len(c) >= 6:
                out[c[2].strip()] = (c[1].strip(), c[4].strip())
    return out


def described(symbols: set[str], said: dict[str, tuple[str, str]]) -> dict[str, tuple[str, str]]:
    """The descriptions under FINRA's symbols: the SEC's files write a share class without its point."""
    return {s: said[k] for s in symbols if (k := next((x for x in (s, s.replace(".", ""), s.replace(".", " "), s.replace(".", "'")) if x in said), None))}


def _sec(url: str) -> bytes | None:
    time.sleep(SEC_PAUSE)
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=ins.who()), timeout=60) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


# ── Alpaca, many symbols at a time ────────────────────────────────────────────

def asked(symbols: list[str], start: str, end: str, asof: str, adjustment: str, headers: dict, pace: lp.Pace) -> dict[str, list[dict]]:
    """Symbol -> its daily bars, A_CALL symbols a question."""
    out: dict[str, list[dict]] = {}
    for k in range(0, len(symbols), A_CALL):
        out.update(many(symbols[k:k + A_CALL], start, end, asof, adjustment, headers, pace))
    return out


def many(symbols: list[str], start: str, end: str, asof: str, adjustment: str, headers: dict, pace: lp.Pace) -> dict[str, list[dict]]:
    """Symbol -> its daily bars, each symbol read as the company it was on `asof`."""
    unread.refuse(end, "the new names' bars")
    out: dict[str, list[dict]] = {}
    token = None
    while True:
        q = {"symbols": ",".join(symbols), "timeframe": "1Day", "start": start, "end": end, "asof": asof, "limit": 10000, "adjustment": adjustment, "feed": "sip",
             **({"page_token": token} if token else {})}
        for attempt in range(5):
            pace.wait()
            try:
                with urllib.request.urlopen(urllib.request.Request(f"https://data.alpaca.markets/v2/stocks/bars?{urllib.parse.urlencode(q)}", headers=headers), timeout=90) as r:
                    d = json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 and e.code < 500 or attempt == 4:
                    raise
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                if attempt == 4:
                    raise
            time.sleep(15 * (attempt + 1))
        for s, bars in (d.get("bars") or {}).items():
            out.setdefault(s, []).extend(bars)
        token = d.get("next_page_token")
        if not token:
            return out


def months_back(day: str, n: int) -> str:
    y, m = divmod(int(day[:4]) * 12 + int(day[5:7]) - 1 - n, 12)
    return f"{y:04d}-{m + 1:02d}-01"


def turnover(bars: dict[str, list[dict]], eve: str) -> pd.DataFrame:
    """Symbol -> dollars traded over the bars and the last price, of those traded on `eve`."""
    rows = [(s, sum(x["v"] * x["vw"] for x in b), b[-1]["c"]) for s, b in bars.items() if b[-1]["t"][:10] == eve]
    return pd.DataFrame(rows, columns=["symbol", "dollars", "price"]).set_index("symbol")


# ── who is on the list ────────────────────────────────────────────────────────

def is_company(symbol: str, then: str, name: str, funds: set[str]) -> bool:
    """Whether what is said of the symbol is said of a company's ordinary share. `then`: the SEC's description at the time; `name`: Alpaca's,
    of whoever has the symbol now, heard only where the two share a word or the first is silent (a fund took Six Flags' symbol in 2025)."""
    def words(x: str) -> set[str]:
        return set(re.findall(r"[A-Z]{5,}", x.upper()))
    same = not then or bool(words(then) & words(name))
    return not (symbol in NOBODY_SAYS or NO_COMPANY.search(then) or same and (symbol in funds or NO_COMPANY.search(name)))


def chosen(t: pd.DataFrame, inside: set[str], said: dict[str, tuple[str, str]], names: dict[str, str], funds: set[str]) -> list[str]:
    """The LIST most traded companies outside `inside` and SPARE more, one share class each, the most traded first. A class whose company is
    already inside, by the six signs of its CUSIP that name the company, is outside no more than the other."""
    held = {said[s][0][:6] for s in inside if s in said}
    out: list[str] = []
    for s in t[t["price"] >= PRICE].sort_values("dollars", ascending=False).index:
        if s in inside or not is_company(s, said.get(s, ("", ""))[1], names.get(s, ""), funds):
            continue
        company = said[s][0][:6] if s in said else s
        if company in held:
            continue
        held.add(company)
        out.append(s)
        if len(out) == LIST + SPARE:
            break
    return out


def make_list(outdir: Path, index: Path, roster: set[str], log, threads: int = 6) -> None:
    """quarters.json: each quarter's companies, the most traded first, with what is known of them."""
    folder = outdir / "quarters"
    folder.mkdir(parents=True, exist_ok=True)
    started = archive.producer(WHY)
    rows, headers, pace = ia.members(index / "members.csv"), lp._keys(), lp.Pace(lp.CALLS_A_MINUTE)
    names, funds = _named(headers)
    ours = {x for t in roster for x in (t, t.replace("-", "."))}
    days = s5.sessions("2016-12-01")

    def one(q: tuple[str, str]) -> None:
        first, eve = q
        path = folder / f"{first}.json"
        if path.exists():
            return
        symbols = sorted(traded(eve))
        inside = set(ia.on(rows, first)) | ia.SAME | ours
        said = described({*symbols, *inside}, _said(folder, eve[:7]))
        last = turnover(asked(symbols, eve, eve, eve, "raw", headers, pace), eve)
        most = last.sort_values("dollars", ascending=False).index[:ON_THE_EVE].tolist()
        t = turnover(asked(most, months_back(eve, MONTHS - 1), eve, eve, "raw", headers, pace), eve)
        got = chosen(t, inside, said, names, funds)
        path.write_text(json.dumps({"first": first, "eve": eve, "traded": len(symbols), "names": got,
                                    "said": {s: said.get(s, ("", names.get(s, ""))) for s in got}, "dollars": {s: float(t.at[s, "dollars"]) for s in got}}))
        log(f"{first}: {len(symbols)} symbols traded, {len(got)} companies down to {t.at[got[-1], 'dollars'] / 63e6:.0f} million dollars a day")
    qs = [q for q in quarters(days) if q[0] <= unread.until()]
    missing = [m for m in sorted({eve[:7] for _, eve in qs}) if not (folder / f"said_{m}.json").exists()]
    if missing:                                                             # the SEC is asked by one thread alone
        files = halves(_sec(UNDELIVERED).decode("utf-8", "replace"))
        for month in missing:
            got = undelivered(month, files, _sec)
            if len(got) < 3000:
                raise RuntimeError(f"{month}: the SEC's files describe {len(got)} symbols")
            (folder / f"said_{month}.json").write_text(json.dumps(got))
    log(f"{len(qs)} quarters, what each symbol was is stored")
    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(one, qs))
    (outdir / "quarters.json").write_text(json.dumps({"producer": started, "quarters": [json.loads((folder / f"{f}.json").read_text()) for f, _ in qs]}))


def _said(folder: Path, month: str) -> dict[str, tuple[str, str]]:
    return {k: tuple(v) for k, v in json.loads((folder / f"said_{month}.json").read_text()).items()}


def _named(headers: dict) -> tuple[dict[str, str], set[str]]:
    """Alpaca's names, and the symbols listed where only funds are. A symbol used twice keeps no name: it could be the other's."""
    seen: dict[str, list[dict]] = {}
    for status in ("active", "inactive"):
        q = urllib.request.Request(f"https://paper-api.alpaca.markets/v2/assets?status={status}&asset_class=us_equity", headers=headers)
        with urllib.request.urlopen(q, timeout=120) as r:
            for a in json.load(r):
                seen.setdefault(a["symbol"], []).append(a)
    alone = {s: a[0] for s, a in seen.items() if len({x["name"] for x in a}) == 1}
    return {s: a["name"] for s, a in alone.items()}, {s for s, a in alone.items() if a["exchange"] in ("ARCA", "BATS")}


# ── their prices ──────────────────────────────────────────────────────────────

def one_company(parts: list[pd.DataFrame]) -> list[pd.DataFrame]:
    """A symbol's quarters laid together: those whose common days hold the same closes are one company, a quarter that says otherwise another."""
    out: list[pd.DataFrame] = []
    for p in parts:
        for k, had in enumerate(out):
            both = had.set_index("date")["Close"].to_frame("a").join(p.set_index("date")["Close"].rename("b"), how="inner")
            if not len(both) or (both["a"] / both["b"] - 1).abs().median() < 0.001:
                out[k] = pd.concat([had, p[~p["date"].isin(had["date"])]], ignore_index=True).sort_values("date", ignore_index=True)
                break
        else:
            out.append(p)
    return out


def sector_of(name: pd.Series, funds: pd.DataFrame, market: pd.Series) -> tuple[str | None, float]:
    """The fund a name's days followed most once the market's are taken from both, and how closely; and nothing under half a year of days."""
    own = (name - market).dropna()
    beside = funds.sub(market, axis=0).reindex(own.index)
    if len(own) < 126:
        return None, 0.0
    r = beside.corrwith(own, min_periods=126).dropna()
    return (str(r.idxmax()), float(r.max())) if len(r) else (None, 0.0)


def still_companies(lists: list[dict]) -> list[dict]:
    """The stored lists with their descriptions read again: what NO_COMPANY learnt after they were made goes out, and a spare name comes in."""
    return [{**q, "names": [s for s in q["names"] if is_company(s, q["said"][s][1], "", set())]} for q in lists]


def fetch_bars(outdir: Path, s30: Path, log, threads: int = 6) -> None:
    """bars.parquet, members.csv, current.csv and unread.json: the quarters' names under one ticker a company."""
    lists = still_companies(json.loads((outdir / "quarters.json").read_text())["quarters"])
    etf = json.loads((s30 / "runs_IS.json").read_text())["sector_etf"]
    headers, pace, parts = lp._keys(), lp.Pace(lp.CALLS_A_MINUTE), outdir / "daily"
    parts.mkdir(exist_ok=True)

    def table(bars: dict[str, list[dict]]) -> pd.DataFrame:
        d = pd.concat([pd.DataFrame(b).assign(ticker=s) for s, b in bars.items()], ignore_index=True)
        return d.assign(date=d["t"].str[:10]).rename(columns=ia.FIELDS)[["ticker", "date", *ia.FIELDS.values()]]

    def one(q: dict) -> None:
        path = parts / f"{q['first']}.parquet"
        if path.exists():
            return
        end = min((date.fromisoformat(q["first"]) + timedelta(days=92 + AFTER)).isoformat(), unread.until())
        start = max((date.fromisoformat(q["first"]) - timedelta(days=BEFORE)).isoformat(), lp.FIRST)
        got = asked(q["names"], start, end, q["eve"], "all", headers, pace)
        table(got).to_parquet(path, index=False)
        log(f"{q['first']}: {len(got)} of {len(q['names'])} with daily bars")
    with ThreadPoolExecutor(threads) as pool:
        list(pool.map(one, lists))
    sectors = sorted({f for f in etf.values() if f})
    market = table(many([MARKET, "QQQ", "IWM", *sectors], lp.FIRST, unread.until(), unread.until(), "all", headers, pace))
    moves = market.pivot(index="date", columns="ticker", values="Close").sort_index().pct_change(fill_method=None)
    lay_down(outdir, lists, {q["first"]: pd.read_parquet(parts / f"{q['first']}.parquet") for q in lists}, moves, etf, log)


def lay_down(outdir: Path, lists: list[dict], daily: dict[str, pd.DataFrame], moves: pd.DataFrame, etf: dict[str, str], log) -> None:
    of_fund = {f: s for s, f in sorted(etf.items(), reverse=True) if f}
    sectors = [f for f in of_fund if f in moves]
    by: dict[str, list[tuple[str, pd.DataFrame]]] = {}
    for first, d in daily.items():
        for s, g in d.groupby("ticker"):
            by.setdefault(s, []).append((first, g.drop(columns="ticker").reset_index(drop=True)))
    bars, called, sector, funds, closeness = [], {}, {}, [], {}
    for s, quarters_ in by.items():
        for k, whole in enumerate(one_company([g for _, g in quarters_])):
            ticker = s if k == 0 else f"{s}~{k + 1}"
            at = whole.set_index("date")["Close"]
            mine = [f for f, g in quarters_ if at.get(g["date"].iloc[-1]) == g["Close"].iloc[-1] and (g["date"] < f).sum() >= dr.YEAR]
            if not mine:
                continue                                                    # never a year of prices before a quarter
            own = at.pct_change(fill_method=None)
            year = own[own.index < mine[0]].iloc[-dr.YEAR:]
            alike = moves.reindex(year.index).corrwith(year, min_periods=126).abs().max()
            if alike >= FUND_ALIKE:
                funds.append(ticker)
                continue
            found, r = sector_of(year, moves[sectors], moves[MARKET])
            if found is None:
                continue
            sector[ticker], closeness[ticker] = of_fund[found], r
            called.update({(s, f): ticker for f in mine})
            bars.append(whole.assign(ticker=ticker))
    pd.concat(bars, ignore_index=True)[["ticker", "date", *ia.FIELDS.values()]].to_parquet(outdir / "bars.parquet", index=False)
    rows = [(q["first"], [called[s, q["first"]] for s in q["names"] if (s, q["first"]) in called][:LIST]) for q in lists]
    with (outdir / "members.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([("date", "tickers"), *((d, ",".join(t)) for d, t in rows)])
    with (outdir / "current.csv").open("w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([("Symbol", "GICS Sector", "GICS Sub-Industry"), *((t, s, "") for t, s in sorted(sector.items()))])
    archive.write(outdir / "unread.json", {"names": len(sector), "a quarter": {d: len(t) for d, t in rows}, "taken for funds by their days": funds,
                                           "how closely a name follows its fund, the middle": float(np.median(list(closeness.values())))}, why=WHY)
    log(f"{len(sector)} companies, {np.mean([len(t) for _, t in rows]):.0f} a quarter; {len(funds)} taken for funds by their days: {funds}")


def right_of_ten(index: Path, s30: Path) -> dict:
    """The rule for sectors tried on the index's names, whose sectors are known: how often it finds the right one, and what it says where not."""
    etf = json.loads((s30 / "runs_IS.json").read_text())["sector_etf"]
    of_fund = {f: s for s, f in sorted(etf.items(), reverse=True) if f}
    of, bars = ia.sectors(index / "current.csv"), pd.read_parquet(index / "bars.parquet", columns=["ticker", "date", "Close"])
    own = bars.pivot(index="date", columns="ticker", values="Close").sort_index().pct_change(fill_method=None)
    m = dr.one_series([pd.read_parquet(s30 / f"moves_{w}.parquet") for w in wh.RUNS])
    funds = m[[f for f in of_fund if f in m]].reindex(own.index)
    market = funds.mean(axis=1)
    found = {}
    for t in own:
        s, _ = sector_of(own[t].dropna().iloc[-3 * dr.YEAR:], funds, market)
        if s and t in of:
            found[t] = (of[t], of_fund[s])
    wrong = pd.Series([f"{a} as {b}" for a, b in found.values() if a != b]).value_counts()
    return {"names": len(found), "right": float(np.mean([a == b for a, b in found.values()])), "the commonest mistakes": wrong.head(8).to_dict()}


# ── their trades ──────────────────────────────────────────────────────────────

def trades(outdir: Path, s30: Path, workers: int, log, anew: frozenset[str] = frozenset()) -> None:
    """index_as_it_was_2026_12's trades on these names, the days of a high VIX included as demo buys on them. A stored window stands; with
    `anew` these names alone are made again in it, and take the place of their stored rows."""
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, _ = rb.files()
    started, raw = archive.producer(WHY), json.loads((s30 / "runs_IS.json").read_text())
    exits = {"tp": demo["take_profit_pct"], "sl": demo["stop_loss_pct"], "pl": [demo["profit_lock_trigger_pct"], demo["profit_lock_trail_pct"]], "tdays": demo["max_hold_days"]}
    rows, bars, of = ia.members(outdir / "members.csv"), pd.read_parquet(outdir / "bars.parquet"), ia.sectors(outdir / "current.csv")
    for w in ("OOS", "IS"):
        path = outdir / f"trades_{w}.parquet"
        kept = pd.read_parquet(path) if path.exists() else None
        if kept is not None and not anew & set(kept["ticker"]):
            continue
        pre = rb._prepare(w, outdir)
        funds = [t for t in [*sorted(set(raw["sector_etf"].values())), "SPY", "^VIX"] if t in pre["raw_data"].columns.get_level_values(0)]
        market = pre["raw_data"][funds].copy()
        market.index = pd.DatetimeIndex(market.index).tz_localize(None)
        days = [d for d in pre["trading_days"] if d.isoformat() >= ia.FROM]
        now = set().union(*(t for d, t in rows if d <= days[-1].isoformat() and d >= (days[0] - timedelta(days=100)).isoformat()))
        names = sorted(now & set(bars["ticker"]) & (anew if kept is not None else now))
        ia._SHARED = {"bars": bars[bars["ticker"].isin(names)], "market": market, "sectors": of, "etf": raw["sector_etf"], "days": days, "vix": {}, "vix_max": np.inf, "exits": exits, "waits": exits,
                      "on": {d.isoformat(): ia.on(rows, d.isoformat()) for d in days}}
        got = [r for part in _map(ia._chunk_job, [names[k:k + ia.CHUNK] for k in range(0, len(names), ia.CHUNK)], workers) for r in part]
        d = pd.DataFrame(got, columns=ia.COLUMNS)
        d["member"] = [t in m for t, m in zip(d["ticker"], d["date"].map({x: ia.on(rows, x) for x in d["date"].unique()}))]
        d, by = d[d["member"]].reset_index(drop=True), started
        if kept is not None:
            d = pd.concat([x for x in (kept[~kept["ticker"].isin(anew)], d) if len(x)], ignore_index=True)          # a name without prices now goes out
            first = json.loads((outdir / f"trades_{w}.json").read_text())
            by = {**first, "made again": {**first.get("made again", {}), **{n: started for n in names}}}
        d.to_parquet(path, index=False)
        (outdir / f"trades_{w}.json").write_text(json.dumps(by))
        log(f"{w}: {len(d)} names and days, {d['ticker'].nunique()} names")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--index", type=Path, help="the index's members (index_as_it_was_2026_12)")
    ap.add_argument("--s30", type=Path, required=True, help="S30's stored names, moves and weights")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--anew", nargs="+", default=[], help="with --trades: these names alone are made again in the stored windows")
    for flag in ("list", "bars", "trades"):
        ap.add_argument(f"--{flag}", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.list:
        make_list(a.outdir, a.index, set(json.loads((a.s30 / "runs_IS.json").read_text())["ticker_sector"]), log)
    if a.bars:
        fetch_bars(a.outdir, a.s30, log)
        log(f"the rule for sectors on the index's names: {right_of_ten(a.index, a.s30)}")
    if a.trades:
        trades(a.outdir, a.s30, a.workers, log, frozenset(a.anew))
    return 0


if __name__ == "__main__":
    sys.exit(main())
