"""What the options market says of the whole market, day by day: the exchange's own put/call and the three-month VIX (S41, S43).

    venv/bin/python -u -m backend.backtest.market_fear_2026_12 OUTDIR          # the public files, then one a session; goes on where it stopped

Pre-registered: vault raw/notes/2026-12/2026-12-24-apex-s41-when-the-whole-market-falls-… and …-s43-puts-and-calls-other-windows-…. The
exchange is Cboe: its archives to 2019-10-04 and a file a session since. The older archive holds the total alone, so the ratio on single
stocks begins 2003-10-17. The three-month VIX is the St. Louis Fed's series, from 2007-12-04.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import date
from pathlib import Path

import pandas as pd

ARCHIVES = "https://cdn.cboe.com/resources/options/volume_and_call_put_ratios/{}.csv"
A_SESSION = "https://cdn.cboe.com/data/us/options/market_statistics/daily/{}_daily_options"
FED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={}&cosd={}&coed={}"
THREE_MONTHS = "VXVCLS"
FED_FROM = "2007-12-01"
FIRST = "2019-10-07"                         # the first session with a file of its own
LAST = "2026-10-16"                          # the last day the trades reach
# kind -> (its archives, each up to the day the next begins), and its name in a session's file
KINDS = {"single stocks": ((("equitypcarchive", "2006-10-31"), ("equitypc", "2019-10-04")), "EQUITY OPTIONS"),
         "all options": ((("pcratioarchive", "2003-10-16"), ("totalpcarchive", "2006-10-31"), ("totalpc", "2019-10-04")), "SUM OF ALL PRODUCTS")}
PAUSE = 0.3                                  # seconds between two questions


def the_file(url: str) -> str:
    """Python's own client: the Fed's server does not answer curl's (measured 2026-12-24)."""
    import urllib.request
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read().decode("utf-8", "replace")


def archive_rows(text: str) -> pd.Series:
    """Day -> puts over calls. A row is a date, then calls, puts, their sum and the ratio; the oldest archive holds ratios alone, the total
    first. The ratio is made from the two counts where they stand."""
    out = {}
    for line in text.splitlines():
        f = [x.strip() for x in line.split(",")]
        m = f[0].split("/")
        if len(m) != 3 or not all(x.isdigit() for x in m) or len(f) < 2:
            continue
        day = f"{int(m[2]):04d}-{int(m[0]):02d}-{int(m[1]):02d}"
        v = float(f[2]) / float(f[1]) if len(f) >= 5 and f[1].isdigit() and int(f[1]) else float(f[1]) if f[1] and not f[1].isdigit() else None
        if v is not None:
            out[day] = v
    if not out:
        raise ValueError(f"no row with a date, the answer began {text[:80]!r}")
    return pd.Series(out).sort_index()


def a_session(text: str, day: str) -> dict[str, float]:
    """{kind: puts over calls} from one session's file."""
    d = json.loads(text)
    out = {}
    for kind, (_, name) in KINDS.items():
        volume = next(r for r in d[name] if r["name"] == "VOLUME")
        if not volume["call"]:
            raise ValueError(f"{day}: no calls in {name}")
        out[kind] = volume["put"] / volume["call"]
    return out


def fetch(outdir: Path, days: list[str], get, pause: float, log) -> int:
    """The archives and the three-month VIX once, then every session not stored yet."""
    from backend.backtest import unread
    unread.refuse(date.fromisoformat(max([LAST, *days])), "the options market's files")
    for name in dict.fromkeys(n for (files, _) in KINDS.values() for n, _ in files):
        path = outdir / f"{name}.csv"
        if not path.exists():
            text = get(ARCHIVES.format(name))
            archive_rows(text)                                                # one that cannot be read is not stored
            path.write_text(text, encoding="utf-8")
    path = outdir / "three_months.csv"
    if not path.exists():
        text = get(FED.format(THREE_MONTHS, FED_FROM, LAST))
        fed_rows(text)
        path.write_text(text, encoding="utf-8")
    path = outdir / "sessions.jsonl"
    have = {json.loads(x)["day"] for x in path.read_text().splitlines()} if path.exists() else set()
    n = 0
    with path.open("a", encoding="utf-8") as f:
        for day in days:
            if day in have:
                continue
            f.write(json.dumps({"day": day, **a_session(get(A_SESSION.format(day)), day)}) + "\n")
            f.flush()
            n += 1
            if n % 200 == 0:
                log(f"{day}: {n} sessions")
            time.sleep(pause)
    return n


def fed_rows(text: str) -> pd.Series:
    rows = [x.split(",") for x in text.strip().splitlines()]
    if rows[0][1:] != [THREE_MONTHS]:
        raise ValueError(f"the answer began {text[:80]!r}")
    return pd.Series({d: float(v) for d, v in rows[1:] if v not in ("", ".")}).sort_index()


def sessions() -> list[str]:
    from backend.market_calendar import _nyse_year
    return [d.isoformat() for y in range(int(FIRST[:4]), int(LAST[:4]) + 1) for d in _nyse_year(y) if FIRST <= d.isoformat() <= LAST]


def put_call(outdir: Path, kind: str) -> pd.Series:
    """Day -> puts over calls, one series from the archives and the sessions' own files. A session that is not stored is a fault."""
    parts, after = [], ""
    for name, until in KINDS[kind][0]:
        s = archive_rows((outdir / f"{name}.csv").read_text(encoding="utf-8"))
        parts.append(s[(s.index > after) & (s.index <= until)])
        after = until
    rows = [json.loads(x) for x in (outdir / "sessions.jsonl").read_text().splitlines()]
    own = pd.Series({r["day"]: r[kind] for r in rows}).sort_index()
    lacking = set(sessions()) - set(own.index)
    if lacking:
        raise FileNotFoundError(f"{len(lacking)} sessions are not stored, the first {min(lacking)}")
    return pd.concat([*parts, own[own.index > after]])


def three_months(outdir: Path) -> pd.Series:
    return fed_rows((outdir / "three_months.csv").read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    n = fetch(a.outdir, sessions(), the_file, PAUSE, lambda m: print(m, flush=True))
    for kind in KINDS:
        s = put_call(a.outdir, kind)
        print(f"{kind}: {len(s)} days, {s.index[0]} to {s.index[-1]}")
    s = three_months(a.outdir)
    print(f"{n} sessions fetched; the three-month VIX: {len(s)} days, {s.index[0]} to {s.index[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
