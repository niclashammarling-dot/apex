"""The S&P 500's members outside APEX's roster, by APEX sector: data/index_names.json, what a book with a longer list may buy (S35, S37,
Niclas 2026-12-23; vault 2026-12-23-apex-demo-widened-by-whole-sectors-of-the-index-scope.md, item 1).

    venv/bin/python scripts/index_names.py DIR            # what would stand there; nothing is written
    venv/bin/python scripts/index_names.py DIR --write    # data/index_names.json

DIR holds members.csv, current.csv and source_commit.txt of fja05680/sp500 (MIT), as the index read of 2026-12-23 used them. A company
with two share classes stands once, and not at all when the roster holds one of them. Symbols are written as the price source writes
them (BRK-B). exit 0.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DOC = ("The S&P 500's members outside data/tickers.json, by APEX sector: what a book may buy beside the roster, as many as its file says, by one lot "
       "(names_added_count; ticker_config.open_sectors). Written by scripts/index_names.py, never by hand. Live never reads it.")


def names(directory: Path, roster: dict) -> dict:
    from backend.backtest.index_as_it_was_2026_12 import members, sectors
    ours = {t for c in roster.values() for t in c["tickers"]}
    of = sectors(directory / "current.csv")
    with (directory / "current.csv").open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    company: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        company[r["CIK"]].append(r["Symbol"])
    called, words = {r["Symbol"]: r["Security"] for r in rows}, {}
    out: dict[str, list[str]] = defaultdict(list)
    for symbols in company.values():
        if any(s.replace(".", "-") in ours for s in symbols):
            continue
        one = min(symbols, key=lambda s: (not s.endswith("A"), s))          # the class more is traded in is the A share in both pairs (FOXA, NWSA)
        out[of[one]].append(one.replace(".", "-"))
        words[one.replace(".", "-")] = called[one]
    unknown = sorted(set(out) - set(roster))
    if unknown:
        raise ValueError(f"sectors the roster does not have: {unknown}")
    return {"_doc": DOC, "members at": members(directory / "members.csv")[-1][0], "source": f"fja05680/sp500 (MIT) at {(directory / 'source_commit.txt').read_text().strip()}",
            "names": {s: sorted(out[s]) for s in roster}, "companies": dict(sorted(words.items()))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("directory", type=Path)
    ap.add_argument("--write", action="store_true", help="write data/index_names.json")
    a = ap.parse_args(argv)
    from backend import ticker_config
    got = names(a.directory, ticker_config.get_sectors())
    print(f"members at {got['members at']}: " + ", ".join(f"{s} {len(t)}" for s, t in got["names"].items() if t))
    if not a.write:
        print("INDEX-NAMES: nothing written (--write)")
        return 0
    ticker_config._INDEX_PATH.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"INDEX-NAMES: {ticker_config._INDEX_PATH.name} written, {sum(map(len, got['names'].values()))} names")
    return 0


if __name__ == "__main__":
    sys.exit(main())
