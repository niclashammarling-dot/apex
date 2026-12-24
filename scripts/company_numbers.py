"""data/company_numbers.json: the number at the SEC of every name a book may hold, which demo's exits ask by (backend/data/company_reports.py, R241 a).

    venv/bin/python scripts/company_numbers.py CURRENT.csv [NAME=NUMBER ...] [--write]

CURRENT.csv is the index's table with Symbol and CIK (index_as_it_was_2026_12's); a name it lacks is given beside it. A number is kept only when
the company's own list of symbols at the SEC holds the name; where that list is empty (Sysco, 2026-12-24) the index's own number stands and is
said. A name goes under "asked of Yahoo" when the company sends no 8-K with item 2.02, as one from another country does. Without --write it
says what it found and writes nothing.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "data" / "company_numbers.json"
PAUSE = 0.15                                 # seconds between two questions


def names() -> list[str]:
    """Every name of the roster and every name of the index a book may be widened with."""
    from backend.ticker_config import index_names
    roster = json.loads((ROOT / "data" / "tickers.json").read_text(encoding="utf-8"))
    return sorted({t for s in roster.values() if isinstance(s, dict) for t in s["tickers"]} | {t for ts in index_names().values() for t in ts})


def shown(wanted: list[str], numbers: dict[str, int], get, pause: float) -> tuple[dict[str, int], list[str], dict[str, str]]:
    """({name: its number}, those asked of Yahoo, {name: why it has none})."""
    from backend.data.company_reports import results
    out, foreign, without = {}, [], {}
    for t in wanted:
        n = numbers.get(t) or numbers.get(t.replace("-", "."))
        if not n:
            without[t] = "no number given"
            continue
        d = get(n)
        time.sleep(pause)
        if d.get("tickers") and t.replace(".", "-") not in d["tickers"]:
            without[t] = f"{n} is {d.get('name')} with {d.get('tickers')}"
            continue
        if not d.get("tickers"):
            print(f"{t}: the SEC lists no symbol for {d.get('name')} ({n}); the index's number stands")
        if results(d["filings"]["recent"]):
            out[t] = n
        else:
            foreign.append(t)
    return out, foreign, without


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("current", type=Path)
    ap.add_argument("given", nargs="*", help="NAME=NUMBER")
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args(argv)
    import requests

    from backend.data.company_reports import FILINGS, WHO

    def get(n: int) -> dict:
        r = requests.get(FILINGS.format(f"CIK{n:010d}.json"), headers=WHO, timeout=(5, 30))
        r.raise_for_status()
        return r.json()
    with a.current.open(encoding="utf-8") as f:
        numbers = {r["Symbol"]: int(r["CIK"]) for r in csv.DictReader(f)}
    numbers |= {k: int(v) for k, v in (g.split("=") for g in a.given)}
    out, foreign, without = shown(names(), numbers, get, PAUSE)
    print(f"{len(out)} names with a number, {len(foreign)} asked of Yahoo {foreign}, {len(without)} without: {without}")
    if without:
        return 1
    if a.write:
        doc = ("Each name's number at the SEC, for every name of data/tickers.json and data/index_names.json; shown by the company's own list of symbols there. "
               "Written by scripts/company_numbers.py, never by hand; tests/test_company_reports.py refuses a name that is in neither list.")
        OUT.write_text(json.dumps({"_doc": doc, "asked of Yahoo": foreign, "numbers": out}, indent=1) + "\n", encoding="utf-8")
        print(f"{OUT.relative_to(ROOT)} written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
