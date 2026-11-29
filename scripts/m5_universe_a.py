#!/usr/bin/env python3
"""
m5_universe_a.py — the producer of data/m5_universe_a.json, M5 shape (A) (built 2026-11-29; R156; vault
raw/notes/2026-11/2026-11-29-apex-m5-a-code-probe-two-masks-and-the-universe-in-every-key.md).

For each of today's names (ticker_config.get_sectors(), every sector) it reads the point-in-time S&P 500 membership
file (GitHub fja05680/sp500, MIT, one row per change date holding that date's members, symbols as of the date) and
writes the spans in which the name was a member, from the row in effect at AS_OF on. A row is in effect from its date
to the next row's date. Names that were members at AS_OF and stayed are written as unrestricted (no spans); names
never listed are the never-members, kept eligible by R156 (b).

Symbols are keyed by company, not by symbol (scope note § engine changes): RENAMES maps today's symbol to the one the
company carried before, and the cutover is the start of today's symbol's final continuous run in the file. A symbol
alone cannot key a name: "TT" belonged to another company in 2002-2008 and "IR" to Gardner Denver after 2020-03-03,
so a first-appearance cutover reads Trane as entering in 2020 (found 2026-11-29 on the first run). PX/LIN (Praxair
to Linde plc, 2018-11-06) is the fifth change, beside the four the 11-23 scope listed.

Usage: m5_universe_a.py MEMBERSHIP.csv OUT.json --source-sha SHA [--as-of 2015-01-02]
The source SHA is the fja05680/sp500 commit the CSV was fetched at; it and the CSV's sha256 go into the producer block.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

AS_OF = "2015-01-02"
RENAMES = {"META": "FB", "RTX": "UTX", "HWM": "ARNC", "TT": "IR", "LIN": "PX"}
BRIDGE_DAYS = 10
SOURCE_FILE = "S&P 500 Historical Components & Changes (Updated).csv"


def load_rows(path: Path) -> list[tuple[str, frozenset]]:
    with open(path, newline="") as f:
        rows = [(r["date"], frozenset(s.strip() for s in r["tickers"].split(","))) for r in csv.DictReader(f)]
    if not rows:
        raise ValueError(f"{path}: no rows")
    return sorted(rows)


def cutover(rows: list[tuple[str, frozenset]], symbol: str) -> str | None:
    """Start of the symbol's final continuous run of rows that list it (None if the last row does not list it)."""
    start = None
    for d, members in rows:
        if symbol in members:
            start = start or d
        else:
            start = None
    return start


def member_flags(rows, ticker: str, renames: dict[str, str]) -> list[tuple[str, bool]]:
    pred = renames.get(ticker)
    cut = cutover(rows, ticker) if pred else None
    out = []
    for d, members in rows:
        if pred and cut:
            out.append((d, (ticker in members and d >= cut) or (pred in members and d < cut)))
        else:
            out.append((d, ticker in members))
    return out


def spans_from(flags: list[tuple[str, bool]], as_of: str) -> list[list]:
    """[from, until) runs, clipped to the row in effect at as_of; until None = still a member on the last row."""
    eff = max((i for i, (d, _) in enumerate(flags) if d <= as_of), default=0)
    out, cur = [], None
    for i, (d, f) in enumerate(flags):
        if i < eff:
            continue
        d0 = as_of if i == eff else d
        if f and cur is None:
            cur = d0
        elif not f and cur is not None:
            out.append([cur, d])
            cur = None
    if cur is not None:
        out.append([cur, None])
    return out


def bridge(spans: list[list], max_days: int = BRIDGE_DAYS) -> list[list]:
    """Join runs separated by fewer than max_days calendar days: a renamed company's cutover can leave a row in the
    file listing neither symbol (Praxair removed 2018-10-31, Linde plc listed 2018-11-06), which is the change itself,
    not an exit from the index."""
    from datetime import date
    out: list[list] = []
    for a, b in spans:
        if out and out[-1][1] is not None and (date.fromisoformat(a) - date.fromisoformat(out[-1][1])).days < max_days:
            out[-1][1] = b
        else:
            out.append([a, b])
    return out


def build(active: list[str], rows, as_of: str = AS_OF, renames: dict[str, str] | None = None) -> dict:
    renames = RENAMES if renames is None else renames
    never, spans = [], {}
    for t in sorted(set(active)):
        flags = member_flags(rows, t, renames)
        if not any(f for _, f in flags):
            never.append(t)
            continue
        s = spans_from(flags, as_of)
        if t in renames:
            s = bridge(s)
        if s == [[as_of, None]]:
            continue                       # a member since as_of and still: unrestricted
        spans[t] = s
    from backend.backtest.universe import digest_of
    payload = {"as_of": as_of, "never_members": never, "spans": spans}
    payload["digest"] = digest_of(payload)
    return payload


def _git(*args) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True, check=True).stdout.strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument("membership", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--source-sha", required=True)
    ap.add_argument("--as-of", default=AS_OF)
    a = ap.parse_args(argv)
    from backend.ticker_config import get_sectors
    active = [t for c in get_sectors().values() for t in c["tickers"]]
    rows = load_rows(a.membership)
    payload = build(active, rows, a.as_of)
    payload["producer"] = {
        "repo": "apex", "commit": _git("rev-parse", "--short", "HEAD"),
        "dirty": bool(_git("status", "--porcelain", "--", "scripts/m5_universe_a.py", "backend/backtest/universe.py")),
        "script": "scripts/m5_universe_a.py",
        "run": f".venv/bin/python scripts/m5_universe_a.py MEMBERSHIP.csv {a.out} --source-sha {a.source_sha} --as-of {a.as_of}",
        "source": {"repo": "fja05680/sp500", "commit": a.source_sha, "file": SOURCE_FILE, "licence": "MIT",
                   "sha256": hashlib.sha256(a.membership.read_bytes()).hexdigest(), "rows": len(rows),
                   "first_row": rows[0][0], "last_row": rows[-1][0]},
        "renames": RENAMES, "active_names": len(set(active)),
        "why": "vault raw/notes/2026-11/2026-11-29-apex-m5-a-code-probe-two-masks-and-the-universe-in-every-key.md (R156)",
    }
    a.out.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8")
    print(f"m5_universe_a: {len(payload['spans'])} restricted, {len(payload['never_members'])} never-members, "
          f"digest {payload['digest']} -> {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
