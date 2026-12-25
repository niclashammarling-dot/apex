"""S55: is the talk about a company, and the interest in it, a signal? How many read about it each day, how much is written and in what words.

    N=backend.backtest.talk_2026_12
    venv/bin/python -u -m $N OUTDIR --high HIGHDIR --pages                 # pages.json: each name's articles on Wikipedia, by the index list's own links
    venv/bin/python -u -m $N OUTDIR --high HIGHDIR --readers               # readers/, a file a name: how many read them each day (Wikimedia)
    venv/bin/python -u -m $N OUTDIR --high HIGHDIR --written [--workers 3]  # written/, a file a day: articles a company and their tone (GDELT)
    venv/bin/python -m $N OUTDIR --high HIGHDIR --read [readers|written]   # talk_readers.json, talk_written.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-25-apex-s55-is-the-talk-about-a-company-a-signal-preregistration.md.
Neither source wants a key. The readers' asks a program for a name and gets one that tells of nobody, which it answers ten times a minute.
The articles are GDELT's file a day, about 45 MB each, read as they come and not kept: its search answered one question in three
(2026-12-25). It names the organisations of an article itself. The trades are demo's, HIGHDIR's (old_rules_2026_12 --high); a look is held
against names mixed by lot as S53's were (new_each_day_2026_12).
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import direction_2026_12 as dr
from backend.backtest import entries_2026_12 as en
from backend.backtest import halt_2026_12 as ht
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import new_each_day_2026_12 as nd
from backend.backtest import odds_2026_12 as od
from backend.backtest import short_sellers_2026_12 as s5
from backend.backtest import short_uses_2026_12 as su
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-25-apex-s55-is-the-talk-about-a-company-a-signal-preregistration.md"
WHO = {"User-Agent": "apex-research/1.0"}
WIKI = "https://en.wikipedia.org/w/api.php?"
VIEWS = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/{}/daily/{}/{}"
A_DAYS_ARTICLES = "https://data.gdeltproject.org/gkg/{}.gkg.csv.zip"
LIST = "List of S&P 500 companies"
# the list as it stood: today, and each summer back to where the trades begin
THEN = [None, *(f"{y}-06-30T00:00:00Z" for y in range(2025, 2016, -1)), "2017-01-05T00:00:00Z"]
NOT_THE_COMPANY = frozenset({"Insulin pump", "X (social network)", "Heartland Payment Systems"})      # a row of some year led there
BY_HAND = {"ASML": ["ASML Holding"], "SPOT": ["Spotify"], "MTH": ["Meritage Homes Corporation"], "MHO": ["M/I Homes"], "TOL": ["Toll Brothers"]}   # ours, never of the index
SINCE = {"readers": "2015-07-01", "written": "2017-01-01"}
LAST = ar.LAST                               # the last day the trades reach
A_QUESTION = 50                              # titles the encyclopedia takes at once
PAUSE = {"pages": 3.0, "readers": 0.1}       # seconds between two questions; the count of readers may be asked a hundred times a second
REFUSED = 20.0                               # seconds after a refusal, longer each time
WORKERS = 3
TRIES = 6

NOW = 5                                      # days that are now
USUAL = {"readers": [56, 40], "written": [40, 28]}           # eight weeks before them, and how many of its days have to be known: every day, or the week's five
MONTH, A_YEAR = 28, 364
FIFTH, TENTH, BUSY = 0.2, 0.1, 0.9
SURE, SAME_WAY, WITHOUT_PRICE = 90, 60, 80   # odds of 100: after the looks, on our own list, with price taken out
LOOKED = 7                                   # looks, both sources together
HALVES = {"2017 to 2021": ("2017", "2021"), "2022 to 2026": ("2022", "2026")}
MORE, YEAR, MOVE = "1, more readers than usual", "2, more readers than a year ago", "3, the most read: risen less fallen"
WRITTEN, WORDS, BOTH, GUARD = "4, more written than usual", "5, better words than usual", "6, the most written about: better words less worse", "7, the most written about in the worst words"
LOOKS = {"readers": (MORE, YEAR, MOVE), "written": (WRITTEN, WORDS, BOTH, GUARD)}
SIDES = (MOVE, BOTH, GUARD)                  # read as one side less the other; the rest as the highest fifth less the lowest
TRADES, QUARTER, LOT, PRICE_OUT = "demo's trades", "over a quarter", "beside names mixed by lot", "with price taken out"
INDEX, OURS = "the index outside our list, 2017 to 2026", "our own list"


# ── what is fetched ───────────────────────────────────────────────────────────

def ask(url: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=WHO), timeout=120) as r:
        return r.read()


def patient(url: str, get, rest, tries: int = TRIES) -> bytes:
    """One question; a refusal for pace or a broken line is met with a longer rest and a new try."""
    for k in range(1, tries + 1):
        try:
            return get(url)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            code = getattr(e, "code", 0)
            if k == tries or 400 <= code < 500 and code != 429:
                raise
            rest(REFUSED * k)
    raise RuntimeError("unreachable")


_ROW = re.compile(r"\{\{\s*(?:NyseSymbol|NasdaqSymbol|CboeSymbol|BZX link|New York Stock Exchange|NASDAQ|Nyse|Nasdaq)[^|}]*\|\s*([A-Z.\-]+)[^}]*\}\}[^\[]*\[\[([^\]|]+)", re.IGNORECASE)


def rows_of(page: str) -> dict[str, str]:
    """{symbol: the article its row links to} of one state of the list."""
    return {s.upper(): t.strip() for s, t in _ROW.findall(page)}


def pages_of(get, rest) -> dict[str, list[str]]:
    """{symbol: the titles its articles have had}: every state of the list, each title and the one it leads to now."""
    found: dict[str, list[str]] = {k: list(v) for k, v in BY_HAND.items()}
    for when in THEN:
        q = {"format": "json", "formatversion": 2, "action": "query", "prop": "revisions", "titles": LIST, "rvprop": "content", "rvslots": "main", "rvlimit": 1,
             **({"rvstart": when, "rvdir": "older"} if when else {})}
        rows = rows_of(json.loads(patient(WIKI + urllib.parse.urlencode(q), get, rest))["query"]["pages"][0]["revisions"][0]["slots"]["main"]["content"])
        if len(rows) < 400:
            raise RuntimeError(f"the list of {when or 'today'} gave {len(rows)} rows")
        for s, t in rows.items():
            if t not in found.setdefault(s, []):
                found[s].append(t)
        rest(PAUSE["pages"])
    titles, leads = sorted({t for v in found.values() for t in v}), {}
    for k in range(0, len(titles), A_QUESTION):
        q = {"format": "json", "formatversion": 2, "action": "query", "redirects": 1, "titles": "|".join(titles[k:k + A_QUESTION])}
        r = json.loads(patient(WIKI + urllib.parse.urlencode(q), get, rest))["query"]
        leads |= {x["from"]: x["to"] for x in (*r.get("normalized", ()), *r.get("redirects", ()))}
        rest(PAUSE["pages"])
    def now(t: str) -> str:
        return leads.get(leads.get(t, t), leads.get(t, t))
    return {s: [t for k, t in enumerate(dict.fromkeys([now(t) for t in v] + v)) if t not in NOT_THE_COMPANY and "#" not in t and "_" not in t and (not k or t == now(t) or not _TYPED.search(t))]
            for s, v in sorted(found.items())}


_TYPED = re.compile(r"[^,] (?:Inc|Corp|Co|Cos|Ltd|Plc|PLC)\.?$")          # a name as the list's editors typed it, which only leads to the article


def readers_of(titles: list[str], get, rest) -> dict[str, dict[str, int]]:
    """{title: {day: readers}}; a title nobody has a count for is empty."""
    out = {}
    for t in titles:
        url = VIEWS.format(urllib.parse.quote(t.replace(" ", "_"), safe=""), SINCE["readers"].replace("-", ""), LAST.replace("-", ""))
        try:
            got = json.loads(patient(url, get, rest))["items"]
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            got = []
        out[t] = {f"{x['timestamp'][:4]}-{x['timestamp'][4:6]}-{x['timestamp'][6:8]}": x["views"] for x in got}
        rest(PAUSE["readers"])
    return out


_KIND = re.compile(r"(?:,?\s+(?:Inc|Incorporated|Corp|Corporation|Company|Companies|Co|plc|Plc|PLC|Ltd|Limited|LLC|L\.P|LP|N\.V|NV|S\.A|SA|Holdings|Holding|Group)\.?)$")
WORDS_OF_THEIR_OWN = frozenset("""aon bard booking ca capri hartford xl zimmer coherent discovery everest flex fox harris patterson trimble waters williams apache apple ball best block cardinal carnival catalent charter constellation corning cooper dollar dover eaton entergy equity
fiserv ford fortive gap hess host huntington insulet iron key keys kroger lennar lincoln loews masco match mosaic nasdaq news nucor omnicom oneok paramount
paycom perrigo pool principal progressive range resmed revvity robert root sabre sherwin snap southern square stanley state steel target teleflex textron
trade tribune under united universal valero ventas visa western willis workday xerox xylem allegiant alliance ally analog crown discover edison evergy
expand genuine hologic hunt illumina international invitation public regions republic rollins signature synchrony""".split())


def spoken(title: str) -> str:
    """The company as it is written of: its title without what kind of company it is, unless what is left is a word of its own."""
    name = re.sub(r"\s*\([^)]*\)$", "", title).strip()
    short = name
    while (cut := re.sub(r"(?:,|\s+(?:&|and|of))$", "", _KIND.sub("", short).strip())) != short and cut:
        short = cut
    short = re.sub(r"^The\s+(?=\S)", "", short)
    return name if short.lower() in WORDS_OF_THEIR_OWN else short


def names_of(titles: list[str]) -> list[str]:
    """What a company has been written as, the name it has now first: at most three."""
    said = {s.lower(): s for s in reversed([spoken(t) for t in titles])}
    return [s for s in reversed(said.values()) if len(said) == 1 or s.lower() not in WORDS_OF_THEIR_OWN][:3]


# what may follow a company's name in an organisation's: "uber technologies inc", "domino pizza inc"
_WHAT_IT_IS = frozenset("""inc incorporated corp corporation co company companies plc ltd limited llc lp nv sa ag group holdings holding technologies technology markets
international financial services industries brands enterprises pharmaceuticals systems stores bancorp bancshares trust""".split())


def org(name: str) -> str:
    """A name as the archive writes an organisation's: small letters, no signs, and no 's."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", re.sub(r"['’]s\b", "", name.lower().replace("é", "e"))).split())


def orgs_of(pages: dict[str, list[str]], symbols: list[str]) -> dict[str, list[str]]:
    """{an organisation's name: the symbols it stands for}; two classes of shares have one name."""
    out: dict[str, list[str]] = defaultdict(list)
    for s in symbols:
        for n in names_of(pages[s]):
            if s not in out[org(n)]:
                out[org(n)].append(s)
    return dict(out)


def whose(o: str, orgs: dict[str, list[str]]) -> list[str]:
    """The symbols an organisation of an article stands for: a name of ours, alone or followed by what kind of company it is. A name that is
    a word of its own is only taken with one."""
    words = o.split()
    for k in range(len(words), 0, -1):
        if (name := " ".join(words[:k])) in orgs:
            return orgs[name] if k < len(words) or name not in WORDS_OF_THEIR_OWN else []
        if words[k - 1] not in _WHAT_IT_IS:
            return []
    return []


def a_day(body: bytes, orgs: dict[str, list[str]], known: dict[bytes, list[str]] | None = None) -> dict:
    """{"all": the day's articles, "of": {symbol: [how many name it, the sum of their tones]}} from one day's file."""
    known, total, of = {} if known is None else known, 0, defaultdict(lambda: [0, 0.0])
    with zipfile.ZipFile(io.BytesIO(body)) as z, z.open(z.namelist()[0]) as f:
        next(f)
        for line in f:
            c = line.split(b"\t")
            if len(c) < 8 or not c[1].isdigit():
                continue
            n = int(c[1])
            total += n
            if not c[6]:
                continue
            mine: set[str] = set()
            for o in c[6].split(b";"):
                if o not in known:
                    known[o] = whose(o.decode("utf-8", "replace"), orgs)
                mine.update(known[o])
            if mine:
                tone = float(c[7].split(b",", 1)[0] or 0)
                for s in mine:
                    of[s][0] += n
                    of[s][1] += n * tone
    return {"all": total, "of": {s: [v[0], round(v[1], 3)] for s, v in sorted(of.items())}}


def _days_job(job: tuple[list[str], Path, dict[str, list[str]]]) -> list[str]:
    """A share of the days, each fetched, read and stored; the days that fell."""
    days, folder, orgs = job
    known, fell = {}, []
    for day in days:
        try:
            got = a_day(patient(A_DAYS_ARTICLES.format(day.replace("-", "")), ask, time.sleep, 4), orgs, known)
        except (urllib.error.URLError, TimeoutError, ConnectionError, zipfile.BadZipFile) as e:
            fell.append(f"{day}: {type(e).__name__} {str(e)[:80]}")
            continue
        (folder / f"{day}.json").write_text(json.dumps(got))
        if len(known) > 2_000_000:
            known.clear()
    return fell


def fetch_days(folder: Path, orgs: dict[str, list[str]], workers: int, log) -> int:
    """Every weekday's articles, the newest first; a day that is there is not asked for again."""
    from backend.backtest.excluded_sectors_2026_12 import _map
    folder.mkdir(parents=True, exist_ok=True)
    days = [d for d in reversed(pd.bdate_range(SINCE["written"], LAST).strftime("%Y-%m-%d")) if not (folder / f"{d}.json").exists()]
    fell: list[str] = []
    for k in range(0, len(days), 60):
        part = days[k:k + 60]
        for x in _map(_days_job, [(part[n::workers], folder, orgs) for n in range(workers)], workers):
            fell += x
        log(f"{part[-1]}: {len(list(folder.glob('*.json')))} days are stored, {len(fell)} fell")
    for x in fell:
        log(x)
    return len(fell)


def fetch(folder: Path, names: list[str], one, log) -> int:
    """A file a name; one that is there is not asked for again. A name that falls is told and left for the next run."""
    folder.mkdir(parents=True, exist_ok=True)
    fell = 0
    for k, t in enumerate(names):
        path = folder / f"{t}.json"
        if path.exists():
            continue
        try:
            got = one(t)
        except (urllib.error.URLError, TimeoutError, ConnectionError, ValueError, KeyError) as e:
            fell += 1
            log(f"{t}: {type(e).__name__} {str(e)[:120]}")
            continue
        path.write_text(json.dumps(got))
        if (k + 1) % 25 == 0:
            log(f"{k + 1} of {len(names)} names")
    log(f"{len(list(folder.glob('*.json')))} of {len(names)} names are stored, {fell} fell")
    return fell


# ── what is known on a day ────────────────────────────────────────────────────

def symbol(t: str) -> str:
    return t.replace("-", ".")


def read_each_day(folder: Path) -> pd.DataFrame:
    """Every name's readers, its titles' together, day by day; what the source does not tell of is nothing known."""
    out = {}
    for f in sorted(folder.glob("*.json")):
        s = pd.DataFrame(json.loads(f.read_text())).sum(axis=1, min_count=1)
        if len(s):
            out[f.stem] = s
    return pd.DataFrame(out).reindex(pd.date_range(SINCE["readers"], LAST).strftime("%Y-%m-%d"))


def written_each_day(folder: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """(how many articles name it, their share of a million, their mean tone on days with one), each weekday. A day that is stored and
    does not hold a name has no article of it; a name no day holds is not known."""
    n, share, tone = {}, {}, {}
    for f in sorted(folder.glob("*.json")):
        d = json.loads(f.read_text())
        if not d["all"]:
            continue
        n[f.stem] = {s: v[0] for s, v in d["of"].items()}
        share[f.stem] = {s: 1e6 * v[0] / d["all"] for s, v in d["of"].items()}
        tone[f.stem] = {s: v[1] / v[0] for s, v in d["of"].items()}
    week = pd.bdate_range(SINCE["written"], LAST).strftime("%Y-%m-%d")
    stored = sorted(n)
    n, share, tone = (pd.DataFrame.from_dict(x, orient="index").sort_index() for x in (n, share, tone))
    return n.reindex(stored).fillna(0.0).reindex(week), share.reindex(stored).fillna(0.0).reindex(week), tone.reindex(week)


def against_usual(x: pd.DataFrame, least: float, usual: list[int]) -> pd.DataFrame:
    """The last NOW days against the middle day of the eight weeks before them; `least` is added to both, so that few are not many times
    none."""
    return np.log((x.rolling(NOW, min_periods=NOW - 1).mean() + least) / (x.shift(NOW).rolling(usual[0], min_periods=usual[1]).median() + least))


def against_a_year_ago(x: pd.DataFrame, least: float) -> pd.DataFrame:
    m = x.rolling(MONTH, min_periods=MONTH - NOW).mean()
    return np.log((m + least) / (m.shift(A_YEAR) + least))


def its_own_title(x: pd.DataFrame, back: int = 0) -> pd.DataFrame:
    """Where a name's readers, in the last days and in those they are held against (`back` days earlier, or the eight weeks), are not under a
    tenth of what its busy days have: an article that had another title then, one the index's list never led to, is not a name nobody read."""
    floor, (usual, enough) = x.quantile(BUSY) * TENTH, USUAL["readers"]
    now = x.rolling(NOW, min_periods=NOW - 1).mean() if not back else x.rolling(MONTH, min_periods=MONTH - NOW).mean()
    then = x.shift(NOW).rolling(usual, min_periods=enough).median() if not back else now.shift(back)
    return (now >= floor) & (then >= floor)


def better_words(n: pd.DataFrame, tone: pd.DataFrame, usual: list[int]) -> pd.DataFrame:
    """The last NOW days' tone, each article counted, less that of the eight weeks before, in the name's own swings from one such week to
    another."""
    total = (tone * n).where(n > 0)
    week = total.rolling(NOW, min_periods=1).sum() / n.where(n > 0).rolling(NOW, min_periods=1).sum()
    before = week.shift(NOW).rolling(usual[0], min_periods=usual[1])
    return (week - before.mean()) / before.std().replace(0, np.nan)


def the_day_before(x: pd.DataFrame, sessions: list[str], name: str) -> pd.DataFrame:
    """Session and name with what stood on the calendar day before it: that day's count is all that is out when the session closes."""
    y = x.shift(1).reindex(sessions)
    y.index.name, y.columns.name = "date", "symbol"
    return y.stack().rename(name).reset_index()


def in_the_top(e: pd.DataFrame, look: str) -> pd.Series:
    return e.groupby("date")[look].rank(pct=True) > 1 - FIFTH


def with_readers(e: pd.DataFrame, folder: Path, sessions: list[str], spy5: pd.Series) -> pd.DataFrame:
    x = read_each_day(folder)
    for k, v in ((MORE, against_usual(x, 10.0, USUAL["readers"]).where(its_own_title(x))), (YEAR, against_a_year_ago(x, 10.0).where(its_own_title(x, A_YEAR)))):
        e = e.merge(the_day_before(v, sessions, k), on=["date", "symbol"], how="left")
    beyond = e["last 5"] - e["date"].map(spy5)
    return e.assign(**{MOVE: np.sign(beyond).where(in_the_top(e, MORE), 0.0).where(e[MORE].notna() & beyond.notna())})


def with_written(e: pd.DataFrame, folder: Path, sessions: list[str], _spy5: pd.Series) -> pd.DataFrame:
    n, share, tone = written_each_day(folder)
    for k, v in ((WRITTEN, against_usual(share, 10.0, USUAL["written"])), (WORDS, better_words(n, tone, USUAL["written"]))):
        e = e.merge(the_day_before(v, sessions, k), on=["date", "symbol"], how="left")
    top, known = in_the_top(e, WRITTEN), e[WRITTEN].notna() & e[WORDS].notna()
    worst = e[WORDS].where(top & known).groupby(e["date"]).rank(pct=True) <= TENTH
    return e.assign(**{BOTH: np.sign(e[WORDS]).where(top, 0.0).where(known), GUARD: pd.Series(np.where(worst, 1.0, -1.0), index=e.index).where(known)})


# ── the reads ─────────────────────────────────────────────────────────────────

def lead(e: pd.DataFrame, look: str, value: str) -> pd.Series:
    d = e.dropna(subset=[look, value])
    return en.one_side(d, d[look] > 0, d[look] < 0, value) if look in SIDES else dr.fifths(d, look, value)


def looked(e: pd.DataFrame, looks: tuple[str, ...], value: str, by_quarter: bool) -> dict:
    out = {}
    for k in looks:
        f = lead(e, k, value)
        r: dict = {"days": 0}
        if len(f) and by_quarter:
            c = wh.mean_ci(f.to_numpy(float), su.quarter(pd.Series(f.index)).to_numpy(str))
            r = {**od.of_trades(c, LOOKED), "ci95": c["ci95"], "sees": c["sees"], "days": len(f)}
        elif len(f):
            r = en.cell(f, LOOKED)
        out[k] = {**r, "names and days": int(e[k].notna().sum()), "names": int(e.loc[e[k].notna(), "ticker"].nunique()), "by year": {y: float(v.mean()) for y, v in f.groupby(f.index.str[:4])} if len(f) else {},
                  "in each half": {h: float(f[(f.index >= a) & (f.index < str(int(b) + 1))].mean()) for h, (a, b) in HALVES.items()} if len(f) else {}}
    return out


def by_lot(e: pd.DataFrame, looks: tuple[str, ...], value: str, lots: int = nd.LOTS) -> dict:
    """Each look's lead beside `lots` where every name was given another's readers and articles."""
    v = e.pivot(index="date", columns="ticker", values=value)
    rng, out = np.random.default_rng(lots), {}
    for k in looks:
        x = e.pivot(index="date", columns="ticker", values=k).reindex(index=v.index, columns=v.columns).to_numpy(float)
        told = np.flatnonzero(~np.isnan(x).all(axis=0))
        found = nd.leads(x[:, told], v.to_numpy(float)[:, told], k in SIDES) if len(told) else float("nan")
        if np.isnan(found):
            out[k] = {"lots": 0}
            continue
        other = np.array([nd.leads(x[:, rng.permutation(told)], v.to_numpy(float)[:, told], k in SIDES) for _ in range(lots)])
        odds = 100 * float(np.mean(other < found))
        out[k] = {"lots": lots, "gain": found, "odds of 100": round(odds, 1), "of the looks taken together": round(max(0.0, 100 - LOOKED * (100 - odds)), 1), "a lot swings": float(np.nanstd(other))}
    return out


def without_price(e: pd.DataFrame, looks: tuple[str, ...]) -> dict:
    """Each look with price's own looks and the volatility taken out, on demo's trades."""
    price, out = [*dr.LOOKS, "volatility"], {}
    for k in looks:
        d = e.dropna(subset=[k, *price])
        wide = d.groupby("date")["pnl"].transform("size") >= 2 * (len(price) + 2)
        out[k] = s5.without_price(d[wide].assign(turned=-d.loc[wide, k]), "turned") if wide.any() else {"days": 0}
    return out


def the_guarded(e: pd.DataFrame) -> dict:
    """Look 7's trades beside the day's others: how many end at the stop loss, and the worst twentieth."""
    d = e.dropna(subset=[GUARD, "pnl"])
    return {n: {"trades": len(x), "a trade": float(x["pnl"].mean()), "at the stop loss, of 100": round(100 * float((x["reason"] == "SL").mean()), 1), "worst twentieth": od.tail(x["pnl"].to_numpy(float))["worst twentieth"]}
            for n, x in (("the worst words", d[d[GUARD] > 0]), ("the others", d[d[GUARD] < 0])) if len(x)}


def of_list(e: pd.DataFrame, looks: tuple[str, ...]) -> dict:
    return {"names and days": len(e), "from": e["date"].min(), "to": e["date"].max(), "known, of the names and days": {k: float(e[k].notna().mean()) for k in looks}, TRADES: looked(e, looks, "pnl", False),
            QUARTER: looked(e, looks, "next 63", True), LOT: {TRADES: by_lot(e, looks, "pnl"), QUARTER: by_lot(e, looks, "next 63")}, PRICE_OUT: without_price(e, looks), **({"look 7's trades": the_guarded(e)} if GUARD in looks else {})}


def answers(index: dict, ours: dict, looks: tuple[str, ...]) -> dict[str, str]:
    """The table: the months drawn and the lots both, the lower of the two; look 7 is good where it is under nought."""
    out = {}
    for k in looks:
        def odds(book: dict, part: str, what: str, look: str = k) -> float:
            a, b = book[part][look].get(what, 0), book[LOT][part][look].get(what, 0)
            if look == GUARD and what == "odds of 100":
                a, b = 100 - a, 100 - b
            return min(a, b)
        together = max(0.0, 100 - LOOKED * (100 - odds(index, TRADES, "odds of 100")))
        half = index[TRADES][k].get("in each half", {}).values()
        same = len({v > 0 for v in half}) == 1 and bool(half)
        price = index[PRICE_OUT][k].get("odds of 100", 0)
        if together >= SURE and k == GUARD:
            out[k] = "the lock is kept to stop the clearly bad, in demo first"
        elif together >= SURE and odds(ours, TRADES, "odds of 100") >= SAME_WAY and same and price >= WITHOUT_PRICE:
            out[k] = "into the day's order, in whole books"
        elif max(odds(index, TRADES, "odds of 100"), odds(index, QUARTER, "odds of 100")) >= SURE:
            out[k] = "asked once of the unread quarter"
        else:
            out[k] = "struck"
    return out


def tables(high: Path) -> dict[str, pd.DataFrame]:
    now, ours = ia.table(high / "index", high / "s30")[0], dr.table(high / "s30", unfinished=True)[0]
    keep = ["date", "ticker", "pnl", "reason", *dict.fromkeys([*dr.LOOKS, "volatility", "last 5", "next 63"])]
    return {k: d.loc[d["reason"] != "END", keep].assign(symbol=lambda x: x["ticker"].map(symbol)).reset_index(drop=True) for k, d in ((INDEX, now), (OURS, ours[ours["date"] >= SINCE["readers"]]))}


def read(outdir: Path, high: Path, source: str) -> dict:
    spy = ht.spy_closes(outdir)
    spy5, beside, looks, out = spy / spy.shift(5) - 1, {"readers": with_readers, "written": with_written}[source], LOOKS[source], {}
    for name, e in tables(high).items():
        got = beside(e, outdir / source, sorted(e["date"].unique()), spy5)
        out[name] = of_list(got[got["date"] >= "2017"].reset_index(drop=True), looks)
    return {"the answers": answers(out[INDEX], out[OURS], looks), "names with a file": len(list((outdir / source).glob("*.json"))), **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, required=True)
    does = ap.add_mutually_exclusive_group(required=True)
    for name in ("pages", "readers", "written"):
        does.add_argument(f"--{name}", action="store_true")
    does.add_argument("--read", choices=tuple(LOOKS))
    ap.add_argument("--workers", type=int, default=WORKERS)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)

    def log(m: str) -> None:
        print(time.strftime("%H:%M:%S"), m, flush=True)
    if a.read:
        archive.write(a.outdir / f"talk_{a.read}.json", read(a.outdir, a.high, a.read), why=WHY)
        log(f"talk_{a.read}.json written")
        return 0
    unread.refuse(LAST, "S55's readers and articles")
    if a.pages:
        found = pages_of(ask, time.sleep)
        (a.outdir / "pages.json").write_text(json.dumps(found, indent=0))
        missing = sorted({s for e in tables(a.high).values() for s in e["symbol"].unique()} - set(found))
        log(f"{len(found)} names have a page, {len(missing)} of the trades' names have none: {missing}")
        return 0
    pages = json.loads((a.outdir / "pages.json").read_text())
    names = [s for s in sorted({s for e in tables(a.high).values() for s in e["symbol"].unique()}) if s in pages]
    if a.readers:
        fell = fetch(a.outdir / "readers", names, lambda s: readers_of(pages[s], ask, time.sleep), log)
    else:
        fell = fetch_days(a.outdir / "written", orgs_of(pages, names), a.workers, log)
    return 1 if fell else 0


if __name__ == "__main__":
    sys.exit(main())
