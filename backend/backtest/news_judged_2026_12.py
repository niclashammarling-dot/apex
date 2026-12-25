"""S55, links 1 and 2: which sources give something dated about the company itself, and is the direction of a piece of news read right?

    N=backend.backtest.news_judged_2026_12
    venv/bin/python -m $N OUTDIR --sources QUESTIONS.jsonl            # sources.json: source by source on the names of QUESTIONS (ask_grok_again's form)
    venv/bin/python -u -m $N OUTDIR --high HIGHDIR --fetch            # news.parquet (Alpaca's news, fiscal.ai) and bars.parquet
    venv/bin/python -m $N OUTDIR --high HIGHDIR --draw                # drawn.parquet: pieces of news by lot, one a name and session
    withkeys venv/bin/python -u -m $N OUTDIR --judge words|grok|claude     # judged_*.jsonl
    venv/bin/python -m $N OUTDIR --read                              # news_judged.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-25-apex-s55-is-the-talk-about-a-company-a-signal-preregistration.md.
A judge is given a title and a sentence and no day, and is held against what the share did less SPY on the session that answered. Alpaca has
this news since 2026-04-29, after both models were taught.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread
from backend.backtest import around_reports_2026_12 as ar
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import releases_2026_12 as rl
from backend.backtest import talk_2026_12 as tk

WHY = tk.WHY
NEWS, BARS = "https://data.alpaca.markets/v1beta1/news?", "https://data.alpaca.markets/v2/stocks/bars?"
SINCE, LAST = "2026-04-29", "2026-12-24"
LAST_DRAWN = "2026-12-18"                    # so that the session that answers is over
TOGETHER = 40                                # names in one question to Alpaca
DAYS, MOST = 14, 15                          # a source's titles, as the gate takes them
DRAWN = 1500
SEED = 55
AT_ONCE = 25                                 # pieces of news in one question to a judge
AFTER = 10                                   # sessions that follow the answer, shown and not decided on
ENOUGH = 0.9                                 # of the names have to get something about themselves
READS = 60                                   # of 100 that moved the way they were judged
GOOD = frozenset("""upgrade upgrades upgraded raises raised raise boosts beats beat tops topped surges jumps rises rallies gains wins won awarded approves approval approved
launches expands secures record outperform buy bullish strong growth partnership contract order orders dividend buyback repurchase initiates exceeds accelerates""".split())
BAD = frozenset("""downgrade downgrades downgraded cuts cut lowers lowered misses missed falls drops slumps plunges declines slides lawsuit sues sued probe investigation recall
recalls warns warning halts delays delayed layoffs fraud fine fined strike underperform sell bearish weak loss losses resigns bankruptcy breach outage rejects rejected""".split())
TASK = """For each numbered piece of news about the company named, say which way it by itself should move the company's share:
2 clearly up, 1 up, 0 neither or not about the company, -1 down, -2 clearly down. Judge the news alone, not what you may know of the company.
Return only a JSON object with every number as a key and your verdict as its value, as {"1": 0, "2": -1}."""


# ── link 1: the sources ───────────────────────────────────────────────────────

def of_alpaca(tickers: list[str], start: str, end: str, headers: dict, pace: lp.Pace, get: Callable[[str, dict], dict]) -> list[dict]:
    """Every piece of news on `tickers` between two times, a page at a time."""
    out, token = [], None
    while True:
        q = {"symbols": ",".join(tickers), "start": start, "end": end, "limit": 50, "sort": "asc", "include_content": "false", **({"page_token": token} if token else {})}
        pace.wait()
        d = get(NEWS + urllib.parse.urlencode(q), headers)
        out += d["news"]
        if not (token := d.get("next_page_token")):
            return out


def _json(url: str, headers: dict) -> dict:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as r:
        return json.load(r)


def told(title: str, company: str, ticker: str) -> bool:
    """Does a title name the company: its first word that is not a kind of company or too common, or its symbol?"""
    words = [w for w in re.findall(r"[A-Za-z0-9&'’.-]+", company) if len(w) > 2 and w.lower().strip(".,") not in {"the", "inc", "corp", "corporation", "company", "group", "and", "holdings", "international", "american", "united", "general", "first"}]
    first = re.sub(r"['’]s$", "", words[0]).lower() if words else ticker.lower()
    return first in title.lower() or re.search(rf"\b{re.escape(ticker)}\b", title) is not None


def a_source(titles: dict[str, list[tuple[str, str]] | None], company: dict[str, str], today: str) -> dict:
    """`titles`: {ticker: [(day, title)] or None where it did not answer}. What it gives a name: how much, how much of it about the
    company, and how old the newest of those is."""
    mine = {t: [(d, x) for d, x in v or [] if told(x, company[t], t)] for t, v in titles.items()}
    ages = [(pd.Timestamp(today) - pd.Timestamp(max(d for d, _ in v))).days for v in mine.values() if v]
    n = sum(len(v or []) for v in titles.values())
    return {"names asked": len(titles), "answered": sum(v is not None for v in titles.values()), "with something about themselves": sum(map(bool, mine.values())),
            "titles, the middle name": statistics.median(len(v or []) for v in titles.values()), "about the company, the middle name": statistics.median(map(len, mine.values())),
            "about the company, of 100 titles": round(100 * sum(map(len, mine.values())) / n) if n else None, "days since the newest, the middle name": statistics.median(ages) if ages else None}


def sources(questions: list[dict], fetchers: dict[str, Callable[[str], list[tuple[str, str]] | None]], today: str) -> dict:
    company = {q["ticker"]: re.search(r"Sentiment evaluation for (.*) \(", q["question"]).group(1) for q in questions}
    got = {name: {t: f(t) for t in company} for name, f in fetchers.items()}
    out = {name: a_source(v, company, today) for name, v in got.items()}
    out["together"] = a_source({t: [x for v in got.values() for x in v[t] or []] for t in company}, company, today)
    return {"names": sorted(company), "into the question": [k for k, v in out.items() if v["with something about themselves"] >= ENOUGH * v["names asked"]], **out}


# ── link 2: what is judged, and what the share did ────────────────────────────

def fetch(outdir: Path, names: list[str], headers: dict, get: Callable[[str, dict], dict], log) -> None:
    pace, rows, bars = lp.Pace(lp.CALLS_A_MINUTE), {}, []
    unread.refuse(LAST, "S55's news and the days that answered it")
    for k in range(0, len(names), TOGETHER):
        part = names[k:k + TOGETHER]
        for x in of_alpaca(part, f"{SINCE}T00:00:00Z", f"{LAST}T23:59:59Z", headers, pace, get):
            rows[x["id"]] = {"id": x["id"], "at": x["created_at"], "symbols": ",".join(x["symbols"]), "source": x["source"], "title": x["headline"], "said": x["summary"], "url": x["url"]}
        log(f"{k + len(part)} of {len(names)} names, {len(rows)} pieces of news")
    pd.DataFrame(rows.values()).to_parquet(outdir / "news.parquet", index=False)
    for k in range(0, len(names) + 1, 100):
        part, token = [*names, "SPY"][k:k + 100], None
        while part:
            q = {"symbols": ",".join(part), "timeframe": "1Day", "start": SINCE, "end": LAST, "limit": 10000, "adjustment": "all", "feed": "sip", **({"page_token": token} if token else {})}
            pace.wait()
            d = get(BARS + urllib.parse.urlencode(q), headers)
            bars += [(s, b["t"][:10], b["c"]) for s, v in (d.get("bars") or {}).items() for b in v]
            if not (token := d.get("next_page_token")):
                break
    pd.DataFrame(bars, columns=["ticker", "date", "close"]).to_parquet(outdir / "bars.parquet", index=False)
    log(f"{len(bars)} closes")


def beyond_spy(bars: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(each name's move on a session less SPY's, and over the AFTER sessions that follow it)."""
    c = bars.pivot(index="date", columns="ticker", values="close").sort_index()
    day, later = c.pct_change(fill_method=None), c.shift(-AFTER) / c - 1
    return tuple(x.sub(x["SPY"], axis=0).drop(columns="SPY") for x in (day, later))


def draw(news: pd.DataFrame, bars: pd.DataFrame, names: list[str], n: int = DRAWN) -> pd.DataFrame:
    """`n` pieces of news by lot, on one company each and one a name and session, with what the share did on the session that answered."""
    day, later = beyond_spy(bars)
    days = list(day.index)
    d = news[news["symbols"].isin(set(names) & set(day.columns)) & (news["at"].str[:10] <= LAST_DRAWN)].rename(columns={"symbols": "ticker"})
    d = d.assign(session=[ar.reaction(t, days) for t in d["at"]]).dropna(subset=["session"])
    d = d.sample(frac=1, random_state=SEED).drop_duplicates(["ticker", "session"])
    at, col = {x: k for k, x in enumerate(days)}, {x: k for k, x in enumerate(day.columns)}
    i, j = d["session"].map(at).to_numpy(int), d["ticker"].map(col).to_numpy(int)
    d = d.assign(move=day.to_numpy(float)[i, j], after=later.to_numpy(float)[i, j]).dropna(subset=["move"])
    return d.head(n).reset_index(drop=True)


def by_words(title: str, said: str) -> int:
    """The sign of the good words less the bad ones, S54's and those of a headline."""
    w = rl.WORD.findall(f"{title} {said}".lower())
    x = sum((a in GOOD or a in rl.GOOD) - (a in BAD or a in rl.BAD) for a in w)
    return (x > 0) - (x < 0)


def question(part: pd.DataFrame, company: dict[str, str]) -> str:
    return TASK + "\n\n" + "\n".join(f"{k}. {company.get(r.ticker, r.ticker)}: {r.title}. {r.said}" for k, r in enumerate(part.itertuples(), 1))


def verdicts(text: str, n: int) -> list[int | None]:
    """The reply's verdicts in order; one that is missing or no number is none."""
    try:
        got = json.loads(text[text.index("{"):text.rindex("}") + 1])
    except ValueError:
        return [None] * n
    return [int(v) if isinstance(v := got.get(str(k)), (int, float)) and -2 <= v <= 2 else None for k in range(1, n + 1)]


def grok(q: str) -> tuple[str, dict]:
    import os

    import httpx

    from backend.gate import l4_sentiment as l4
    r = httpx.post(l4.GROK_URL, headers={"Authorization": f"Bearer {os.environ['XAI_API_KEY']}"}, timeout=120, json={
        "model": l4.GROK_MODEL, "messages": [{"role": "user", "content": q}], "response_format": {"type": "json_object"}, "temperature": 0.1})
    r.raise_for_status()
    d = r.json()
    u = d.get("usage") or {}
    return d["choices"][0]["message"]["content"], {"model": d.get("model"), "in": u.get("prompt_tokens"), "out": u.get("completion_tokens"), "usd": (u.get("cost_in_usd_ticks") or 0) / 1e10}


def claude(q: str) -> tuple[str, dict]:
    import os

    import anthropic

    from backend.gate import l6_review as l6
    r = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"]).messages.create(model=l6._SONNET_MODEL, max_tokens=1500, messages=[{"role": "user", "content": q}])
    return r.content[0].text, {"model": r.model, "in": r.usage.input_tokens, "out": r.usage.output_tokens}


def judge(path: Path, drawn: pd.DataFrame, company: dict[str, str], who: Callable[[str], tuple[str, dict]] | None, log) -> None:
    """A line a piece of news, written as each question is answered; what is there is not asked again. `who` None: the list of words."""
    have = {json.loads(x)["id"] for x in path.read_text().splitlines()} if path.exists() else set()
    left = drawn[~drawn["id"].isin(have)]
    with path.open("a", buffering=1) as f:
        if who is None:
            for r in left.itertuples():
                f.write(json.dumps({"id": r.id, "way": by_words(r.title, r.said)}) + "\n")
            return
        for k in range(0, len(left), AT_ONCE):
            part = left.iloc[k:k + AT_ONCE]
            text, usage = who(question(part, company))
            for r, way in zip(part.itertuples(), verdicts(text, len(part)), strict=True):
                f.write(json.dumps({"id": r.id, "way": way, **(usage if r.Index == part.index[0] else {})}) + "\n")
            log(f"{k + len(part)} of {len(left)}: {usage}")


# ── the read ──────────────────────────────────────────────────────────────────

def of_judge(d: pd.DataFrame) -> dict:
    """`d`: the drawn with a judge's `way`. How often the share moved its way, a day's news together drawn with replacement for the interval."""
    x = d.dropna(subset=["way"])
    said = x[(x["way"] != 0) & (x["move"] != 0)]
    right = (np.sign(said["way"]) == np.sign(said["move"])).to_numpy(float)
    codes = np.unique(said["session"], return_inverse=True)[1]
    k = codes.max() + 1
    W = np.random.default_rng(SEED).multinomial(k, np.full(k, 1 / k), size=2000)
    share = (W @ np.bincount(codes, right)) / (W @ np.bincount(codes))
    other = np.random.default_rng(SEED).permutation(said["move"].to_numpy(float))
    by = {w: x[x["way"] == w] for w in sorted(x["way"].unique())}
    return {"judged": len(x), "called good or bad, of 100": round(100 * len(said) / len(x)), "good, of those": round(100 * float((said["way"] > 0).mean())), "moved its way, of 100": round(100 * float(right.mean()), 1),
            "ci95": [round(100 * float(v), 1) for v in np.percentile(share, [2.5, 97.5])], "by chance": round(100 * float((np.sign(said["way"]) == np.sign(other)).mean()), 1), "reads direction": bool(100 * right.mean() >= READS),
            "by verdict": {str(int(w)): {"n": len(g), "the day's move beyond SPY, points": round(100 * float(g["move"].mean()), 2), f"and the {AFTER} sessions after it": round(100 * float(g["after"].mean()), 2)} for w, g in by.items()}}


def read(outdir: Path) -> dict:
    drawn = pd.read_parquet(outdir / "drawn.parquet")
    judged = {p.stem.removeprefix("judged_"): pd.DataFrame([json.loads(x) for x in p.read_text().splitlines()]).drop_duplicates("id", keep="last") for p in sorted(outdir.glob("judged_*.jsonl"))}
    each = {k: drawn.merge(v[["id", "way"]], on="id") for k, v in judged.items()}
    signs = pd.DataFrame({k: np.sign(d.set_index("id")["way"].astype(float)) for k, d in each.items()})
    pairs = {f"{a} and {b}": round(100 * float((signs[a] == signs[b])[signs[a].notna() & signs[b].notna()].mean())) for n, a in enumerate(signs) for b in list(signs)[n + 1:]}
    return {"drawn": len(drawn), "names": int(drawn["ticker"].nunique()), "from": drawn["session"].min(), "to": drawn["session"].max(), "judges": {k: of_judge(d) for k, d in each.items()}, "same sign, of 100": pairs,
            "asked for": {k: {c: float(v[c].sum()) for c in ("in", "out", "usd") if c in v} for k, v in judged.items()}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path)
    does = ap.add_mutually_exclusive_group(required=True)
    does.add_argument("--sources", type=Path)
    for name in ("fetch", "draw", "read"):
        does.add_argument(f"--{name}", action="store_true")
    does.add_argument("--judge", choices=("words", "grok", "claude"))
    a = ap.parse_args(argv)
    if (a.fetch or a.draw) and a.high is None:
        ap.error("--fetch and --draw need --high")
    a.outdir.mkdir(parents=True, exist_ok=True)

    def log(m: str) -> None:
        print(time.strftime("%H:%M:%S"), m, flush=True)
    if a.sources:
        from backend.data.fetcher_rss import dated_titles
        pace, today = lp.Pace(lp.CALLS_A_MINUTE), LAST

        def feed(name: str) -> Callable[[str], list[tuple[str, str]] | None]:
            return lambda t: None if (v := dated_titles(name, t)) is None else [(x[:10], x[11:]) for x in v]

        def fiscal(t: str) -> list[tuple[str, str]]:
            start = (pd.Timestamp(today) - pd.Timedelta(days=DAYS)).strftime("%Y-%m-%dT00:00:00Z")
            return [(x["created_at"][:10], x["headline"]) for x in of_alpaca([t], start, f"{today}T23:59:59Z", lp._keys(), pace, _json)][-MOST:]
        r = sources([json.loads(x) for x in a.sources.read_text().splitlines()], {"Alpaca (fiscal.ai)": fiscal, "Yahoo Finance": feed("yahoo"), "Seeking Alpha": feed("seeking_alpha")}, today)
        archive.write(a.outdir / "sources.json", r, why=WHY)
    elif a.fetch or a.draw:
        names = sorted({t for e in tk.tables(a.high).values() for t in e.loc[e["date"] >= "2026-06", "symbol"].unique()})
        if a.fetch:
            fetch(a.outdir, names, lp._keys(), _json, log)
        else:
            draw(pd.read_parquet(a.outdir / "news.parquet"), pd.read_parquet(a.outdir / "bars.parquet"), names).to_parquet(a.outdir / "drawn.parquet", index=False)
    elif a.judge:
        pages = json.loads((a.outdir / "pages.json").read_text())
        judge(a.outdir / f"judged_{a.judge}.jsonl", pd.read_parquet(a.outdir / "drawn.parquet"), {s: tk.spoken(v[0]) for s, v in pages.items() if v}, {"words": None, "grok": grok, "claude": claude}[a.judge], log)
    else:
        archive.write(a.outdir / "news_judged.json", read(a.outdir), why=WHY)
    log("done")
    return 0


if __name__ == "__main__":
    sys.exit(main())
