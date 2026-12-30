"""S54's material: every company's own press release about its result, and what is measured in it by words and counts.

    withkeys venv/bin/python -u -m backend.backtest.releases_2026_12 OUTDIR --index INDEXDIR --high HIGHDIR --forms FORMSDIR

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s53-changed-forecasts-and-s54-what-a-report-says-
preregistration.md. The SEC's 8-K with item 2.02, exhibit 99.1, since 2009, asked for with the address made for APEX (insiders_2026_12.who).
FORMSDIR holds the insiders' files: a name that has left the index is found by the symbol its forms were filed under. The rules below were
written before a release was read by them, and no language model reads any: it was taught on what happened afterwards. Read by
new_each_day_2026_12.
"""
from __future__ import annotations

import argparse
import gzip
import html
import json
import math
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

import pandas as pd

from backend.backtest import company_price_2026_12 as cp
from backend.backtest import direction_2026_12 as dr
from backend.backtest import index_as_it_was_2026_12 as ia
from backend.backtest import insiders_2026_12 as ins
from backend.backtest import quality_2026_12 as qu
from backend.backtest import short_sellers_2026_12 as s5

WHY = "raw/notes/2026-12/2026-12-24-apex-s53-changed-forecasts-and-s54-what-a-report-says-preregistration.md"
SUBMISSIONS = "https://data.sec.gov/submissions/"
FILING = "https://www.sec.gov/Archives/edgar/data/{}/{}/{}.txt"
SINCE = "2009-01-01"                         # a year and four reports before the first day read
A_SECOND = 7                                 # questions to the SEC, whose own bound is ten
THREADS = 4
MOST = 8_000_000                             # characters of a filing that are looked through for the release
SHORTEST = 200                               # words a release has at least
TRIES = 3
NEAR = 8                                     # words at most between a verb of guidance and its noun
A_YEAR = [300, 430]                          # days back the release of the same quarter was told
FOUR = 4                                     # releases before it that a tone is held against

NOUN = r"(?:guidance|outlook|forecasts?|full[- ]year (?:estimates?|expectations?|targets?)|earnings expectations)"
RAISED = r"(?:rais(?:e|es|ed|ing)|increas(?:e|es|ed|ing)|lift(?:s|ed|ing)?|boost(?:s|ed|ing)?)"
LOWERED = r"(?:lower(?:s|ed|ing)|reduc(?:e|es|ed|ing)|cut(?:s|ting)?|withdr(?:aw|aws|awn|awing|ew)|suspend(?:s|ed|ing)?)"
GOOD = frozenset("""accelerate accelerated accelerating achieve achieved achievement achieving advantage beat benefit benefited best better confident delivered
delivering efficient exceed exceeded exceeding excellent exceptional expand expanded expanding expansion favorable gain gained gains great growing grew growth
improve improved improvement improvements improving momentum outperform outperformed outstanding pleased positive profitable progress record robust
solid strength strengthen strengthened strengthening strong stronger strongest success successful successfully""".split())
BAD = frozenset("""adverse adversely challenge challenged challenges challenging charge charges closure closures decline declined declines declining decrease decreased
decreases deteriorate deteriorated deterioration difficult disappointed disappointing disappointment disruption disruptions downturn drop dropped fell
headwind headwinds impairment impairments inflationary layoffs litigation lose loss losses lost lower negative negatively pressure pressures recession
restructuring shortage shortages shortfall slow slowed slower slowing soft softer softness uncertain uncertainty unfavorable weak weaker weakness
worse worsened""".split())
MIGHT = re.compile(r"\b(?:risks?|uncertaint(?:y|ies)|could|may|might|ability|forward-looking)\b")
WORD = re.compile(r"[a-z]+(?:'[a-z]+)?")


# ── the words ─────────────────────────────────────────────────────────────────

def cleaned(page: str) -> str:
    """A release as plain text, one line a paragraph, heading or row of a table."""
    x = re.sub(r"(?is)<(script|style|title)\b.*?</\1>", " ", page)
    x = re.sub(r"(?i)</(p|div|tr|li|h\d|table)>|<br\s*/?>", "\n", x)
    x = html.unescape(re.sub(r"(?s)<[^>]*>", " ", x)).replace("\xa0", " ")
    return "\n".join(s for line in x.split("\n") if (s := " ".join(line.split())))


def release(filing: str) -> str | None:
    """The press release in a whole filing: exhibit 99.1, else the first that is a 99. None when neither is there or it is too short."""
    found = [(m.group(1).upper(), m.end()) for m in re.finditer(r"<TYPE>(EX-99[^\s<]*)", filing, re.IGNORECASE)]
    if not found:
        return None
    at = next((k for name, k in found if name in ("EX-99.1", "EX-99.01")), found[0][1])
    end = filing.find("</DOCUMENT>", at)
    text = cleaned(filing[at:end if end > 0 else len(filing)])
    return text if len(text.split()) >= SHORTEST else None


def sentences(text: str) -> list[str]:
    return [s for line in text.lower().split("\n") for s in re.split(r"(?<=[.;!?])\s+", line) if s]


# "raised its full-year 2024 guidance", "guidance for the year has been lowered"; a comma or a figure between them ends it, so that "revenue
# increased 5 %, guidance reaffirmed" is neither, and a noun first needs its "is" or "has been"
_BETWEEN = rf"(?:\s+[\w'’&/-]+){{0,{NEAR}}}?\s+"
_UP = re.compile(rf"\b(?:{RAISED}{_BETWEEN}{NOUN}|{NOUN}{_BETWEEN}(?:is|are|was|were|been|being)\s+{RAISED})\b")
_DOWN = re.compile(rf"\b(?:{LOWERED}{_BETWEEN}{NOUN}|{NOUN}{_BETWEEN}(?:is|are|was|were|been|being)\s+{LOWERED})\b")


def guidance(text: str) -> int:
    """1: the company raises its own guidance in words, -1: lowers or withdraws it, 0: neither, or both. A sentence of what might happen, as
    the paragraph on risks that ends every release, is not one of them."""
    s = [x for x in sentences(text) if not MIGHT.search(x)]
    up, down = any(_UP.search(x) for x in s), any(_DOWN.search(x) for x in s)
    return int(up) - int(down)


def tone(words: Counter) -> float | None:
    """The good words less the bad ones, of both together."""
    g, b = sum(words[w] for w in GOOD), sum(words[w] for w in BAD)
    return (g - b) / (g + b) if g + b else None


def alike(a: Counter, b: Counter) -> float:
    """How like two releases are: the angle between their counts of words, 1 for the same."""
    dot = sum(n * b[w] for w, n in a.items() if w in b)
    return dot / math.sqrt(sum(n * n for n in a.values()) * sum(n * n for n in b.values()))


def measured(rows: list[dict]) -> pd.DataFrame:
    """One company's releases in order with what is measured in each: guidance, the tone against its own last four, and how like it is to
    the one a year before."""
    out, held = [], []
    for r in sorted(rows, key=lambda r: r["received"]):
        words = Counter(WORD.findall(r["text"].lower()))
        t, day = tone(words), pd.Timestamp(r["received"])
        before = [h[1] for h in held[-FOUR:] if h[1] is not None]
        then = min(((abs((day - h[0]).days - sum(A_YEAR) / 2), h[2]) for h in held if A_YEAR[0] <= (day - h[0]).days <= A_YEAR[1]), key=lambda x: x[0], default=None)
        out.append({"received": r["received"], "guidance": guidance(r["text"]), "tone": t - sum(before) / FOUR if t is not None and len(before) == FOUR else None, "alike": alike(words, then[1]) if then else None})
        held.append((day, t, words))
    return pd.DataFrame(out, columns=["received", "guidance", "tone", "alike"]).astype({"tone": float, "alike": float})


# ── what is fetched ───────────────────────────────────────────────────────────

def reports(cik: int, get) -> list[tuple[str, str]]:
    """(when it was received, the filing's number) of every 8-K about a result since SINCE and up to the last day the trades reach."""
    def of(page: dict) -> list[tuple[str, str]]:
        return [(t, a) for f, items, a, t in zip(page["form"], page["items"], page["accessionNumber"], page["acceptanceDateTime"])
                if f == "8-K" and "2.02" in (items or "").split(",") and SINCE <= t[:10] <= cp.LAST]
    d = json.loads(get(f"{SUBMISSIONS}CIK{cik:010d}.json"))
    out = of(d["filings"]["recent"])
    for f in d["filings"]["files"]:
        if f["filingTo"] >= SINCE:
            out += of(json.loads(get(SUBMISSIONS + f["name"])))
    return sorted(set(out))


def by_forms(span: pd.DataFrame, forms: Path) -> dict:
    """{key: the number at the SEC that most of the insiders' forms carried which were filed under its `symbol` from its `min` to its `max`},
    those that had any."""
    under = {s: list(zip(g.index, g["min"], g["max"])) for s, g in span.groupby("symbol")}
    votes: dict = {}
    for path in sorted(forms.glob("*.zip")):
        d = ins.forms(path)
        for s, cik, filed in d.loc[d["symbol"].isin(under), ["symbol", "cik", "filed"]].itertuples(index=False):
            for key, first, last in under[s]:
                if first <= filed <= last:
                    votes.setdefault(key, Counter())[int(cik)] += 1
    return {key: v.most_common(1)[0][0] for key, v in votes.items()}


def numbers(index: Path, high: Path, forms: Path) -> dict[str, int]:
    """{name: its number at the SEC}: today's members by the index's own list, the others by the forms filed while they stood in the tables."""
    now = {str(p): n for p, n in zip(s5.plain(pd.Series(list(qu.numbers(index)), dtype=str)), qu.numbers(index).values())}
    others, ours = ia.table(high / "index", high / "s30")[0], dr.table(high / "s30", unfinished=True)[0]
    span = pd.concat([others, ours])[["ticker", "date"]].groupby("ticker")["date"].agg(["min", "max"])
    span["symbol"] = s5.plain(pd.Series(span.index, index=span.index, dtype=str))
    known = {t: now[p] for t, p in span["symbol"].items() if p in now}
    return {**known, **by_forms(span[~span.index.isin(known)], forms)}


def paced(a_second: float):
    """ask(how, url) for several threads, no more than `a_second` questions a second in all; one that fails is asked TRIES times, further
    apart."""
    lock, nxt = threading.Lock(), [0.0]

    def get(ask, url: str):
        for k in range(TRIES):
            with lock:
                at = max(time.monotonic(), nxt[0])
                nxt[0] = at + 1 / a_second
            time.sleep(max(0.0, at - time.monotonic()))
            try:
                return ask(url)
            except Exception:
                if k == TRIES - 1:
                    raise
                time.sleep(5 * (k + 1))
        raise AssertionError
    return get


def fetch(folder: Path, ciks: list[int], page, filing, log) -> dict[str, int]:
    """A file a company with the text of its releases; one that is there is not asked for again, one that falls is counted and left for the
    next run."""
    folder.mkdir(parents=True, exist_ok=True)
    done: Counter = Counter()

    def one(cik: int) -> None:
        path = folder / f"{cik}.json.gz"
        if path.exists():
            return
        try:
            rows = []
            for received, number in reports(cik, page):
                text = release(filing(FILING.format(cik, number.replace("-", ""), number)))
                rows.append({"received": received, "number": number, "text": text})
        except Exception as e:  # noqa: BLE001 — counted, named and asked again the next time
            done["companies that fell"] += 1
            log(f"{cik}: {type(e).__name__} {str(e)[:120]}")
            return
        half = path.with_suffix(".half")
        half.write_bytes(gzip.compress(json.dumps(rows).encode()))
        half.rename(path)
        done["companies"] += 1
        done["reports"] += len(rows)
        done["with a release"] += sum(r["text"] is not None for r in rows)
        if done["companies"] % 25 == 0:
            log(str(dict(done)))
    with ThreadPoolExecutor(THREADS) as pool:
        list(pool.map(one, ciks))
    return dict(done)


def stored(folder: Path, cik: int) -> list[dict]:
    path = folder / f"{cik}.json.gz"
    return [r for r in json.loads(gzip.decompress(path.read_bytes())) if r["text"]] if path.exists() else []


def main(argv: list[str] | None = None) -> int:
    import requests
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    for name in ("index", "high", "forms"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    headers, local = ins.who(), threading.local()

    def session() -> requests.Session:
        if not hasattr(local, "s"):
            local.s = requests.Session()
            local.s.headers.update(headers)
        return local.s

    def page(url: str) -> str:
        r = session().get(url, timeout=(10, 60))
        r.raise_for_status()
        return r.text

    def filing(url: str) -> str:
        """As much of a filing as holds the release: read until the first exhibit 99 is whole."""
        with session().get(url, timeout=(10, 60), stream=True) as r:
            r.raise_for_status()
            got = ""
            for part in r.iter_content(1 << 18):
                got += part.decode("utf-8", "replace")
                at = got.upper().find("<TYPE>EX-99")
                if len(got) > MOST or at > 0 and got.find("</DOCUMENT>", at) > 0:
                    break
        return got
    path = a.outdir / "numbers.json"
    if not path.exists():
        path.write_text(json.dumps(numbers(a.index, a.high, a.forms), indent=1, sort_keys=True))
    asked = json.loads(path.read_text())
    log = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)  # noqa: E731
    log(f"{len(asked)} names, {len(set(asked.values()))} companies")
    ask = paced(A_SECOND)
    log(f"{fetch(a.outdir / 'releases', sorted(set(asked.values())), partial(ask, page), partial(ask, filing), log)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
