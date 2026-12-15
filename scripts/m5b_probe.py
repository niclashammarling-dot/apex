#!/usr/bin/env python3
"""
m5b_probe.py — M5 (B′) probe (Q-DAT; vault INDEX "APEX M5 survivorship-free universe", Tuesday 12-15 order item 5):
can a rule-picked universe (the N largest per sector by dollar volume, R: (B′) chosen 2026-12-08) be built for the
names that left the S&P 500 since 2016, and can their sector be read from SIC? Read-only: GET on Alpaca's data and
asset endpoints (the account APEX already uses) and on data.sec.gov (no contact details sent; www.sec.gov is not used).

Per symbol (the 242 that left, from the 11-23 archive, and today's roster):
  dollar volume   median close × volume per calendar year inside its span (Alpaca SIP daily bars, adjustment all)
  name            Alpaca's asset record (inactive symbols keep a name; 404 is recorded, never skipped)
  CIK             the name matched, normalised, against entity names in XBRL frames (dei EntityCommonStockShares-
                  Outstanding, instant frames CY2016Q4..CY2025Q4): exact normalised match only, so a hole is a hole
  SIC             data.sec.gov submissions for that CIK
Summary: counts per step (no name, no CIK, no SIC), and for today's roster a crosstab of APEX sector against SIC
major group, which says whether SIC can carry an APEX sector for a name that left.

Every symbol's record is appended to OUT.jsonl as it completes; a re-run skips symbols already there (resumable).
Usage: m5b_probe.py COVERAGE_ARCHIVE.json OUT.jsonl SUMMARY.json
Record: vault INDEX M5 row; scope raw/notes/2026-11/2026-11-23-apex-m5-point-in-time-universe-scope.md § EDGAR probe
"""
from __future__ import annotations

import json
import re
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict
from pathlib import Path

ROSTER_START = "2016-01-04"
ROSTER_END = "2026-12-11"
SEC_UA = {"User-Agent": "apex-research-probe/1.0"}     # generic; data.sec.gov answers it (measured 2026-11-23)
FRAMES = [f"CY{y}Q4I" for y in range(2016, 2026)]
_SUFFIX = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|lp|llc|the|holdings?|group|"
                     r"n\.?v|s\.?a|ag|class [a-z]|common stock|ordinary shares?|new)\b")


def norm(name: str | None) -> str:
    """Lowercase, '&' as 'and', drop corporate suffixes and punctuation: 'The Walt Disney Co.' -> 'walt disney'."""
    if not name:
        return ""
    s = name.lower().replace("&", " and ").replace(".com", "com")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    s = _SUFFIX.sub(" ", s)
    return " ".join(s.split())


def dv_by_year(bars: list[dict]) -> dict[str, float]:
    """{year: median close × volume} over the bars given."""
    by = defaultdict(list)
    for b in bars:
        if b.get("c") and b.get("v"):
            by[b["t"][:4]].append(b["c"] * b["v"])
    return {y: round(statistics.median(v), 0) for y, v in sorted(by.items())}


def match(name: str | None, index: dict[str, set[int]]) -> tuple[int | None, str]:
    """(cik, how): 'exact' for one CIK under the normalised name, 'ambiguous' for several, 'none' otherwise."""
    k = norm(name)
    if not k:
        return None, "no_name"
    ciks = index.get(k, set())
    if len(ciks) == 1:
        return next(iter(ciks)), "exact"
    return None, "ambiguous" if ciks else "none"


def crosstab(records: list[dict]) -> dict[str, dict[str, int]]:
    """Today's roster: {APEX sector: {SIC major group (2 digits): count}}, 'none' where SIC is missing."""
    out: dict[str, Counter] = defaultdict(Counter)
    for r in records:
        if r.get("apex_sector"):
            out[r["apex_sector"]][str(r["sic"])[:2] if r.get("sic") else "none"] += 1
    return {s: dict(c.most_common()) for s, c in sorted(out.items())}


def summary(records: list[dict]) -> dict:
    def counts(rs):
        return {"n": len(rs), "no_name": sum(r["match"] == "no_name" for r in rs),
                "cik_exact": sum(r["match"] == "exact" for r in rs), "cik_ambiguous": sum(r["match"] == "ambiguous" for r in rs),
                "cik_none": sum(r["match"] == "none" for r in rs), "sic": sum(bool(r.get("sic")) for r in rs),
                "dv_years": sum(bool(r.get("dv")) for r in rs), "errors": sum(bool(r.get("errors")) for r in rs)}
    left = [r for r in records if r["set"] == "left"]
    today = [r for r in records if r["set"] == "today"]
    return {"left": counts(left), "today": counts(today), "today_sector_by_sic": crosstab(today),
            "left_unmatched": sorted(r["symbol"] for r in left if not r.get("sic"))}


# ── I/O ───────────────────────────────────────────────────────────────────────

def _get(url: str, headers: dict) -> dict:
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30))


def _bars(sym: str, start: str, end: str, headers: dict) -> list[dict]:
    q = urllib.parse.urlencode({"timeframe": "1Day", "start": start, "end": end, "limit": 10000,
                                "adjustment": "all", "feed": "sip"})
    out, token = [], None
    while True:
        url = f"https://data.alpaca.markets/v2/stocks/{urllib.parse.quote(sym)}/bars?{q}" + (f"&page_token={token}" if token else "")
        d = _get(url, headers)
        out += d.get("bars") or []
        token = d.get("next_page_token")
        if not token:
            return out


def _name_index() -> dict[str, set[int]]:
    idx: dict[str, set[int]] = defaultdict(set)
    for f in FRAMES:
        d = _get(f"https://data.sec.gov/api/xbrl/frames/dei/EntityCommonStockSharesOutstanding/shares/{f}.json", SEC_UA)
        for row in d["data"]:
            idx[norm(row["entityName"])].add(int(row["cik"]))
        time.sleep(0.2)
    return idx


def probe(sym: str, span: tuple[str, str], which: str, sector: str | None, alp: dict, base: str,
          idx: dict[str, set[int]]) -> dict:
    rec = {"symbol": sym, "set": which, "span": list(span), "apex_sector": sector, "errors": []}
    try:
        rec["dv"] = dv_by_year(_bars(sym, span[0], span[1], alp))
    except Exception as e:                                   # recorded per symbol, never skipped
        rec["errors"].append(f"bars {type(e).__name__} {getattr(e, 'code', '')}")
    try:
        rec["name"] = _get(f"{base}/v2/assets/{urllib.parse.quote(sym)}", alp).get("name")
    except Exception as e:
        rec["name"] = None
        rec["errors"].append(f"asset {type(e).__name__} {getattr(e, 'code', '')}")
    rec["cik"], rec["match"] = match(rec["name"], idx)
    if rec["cik"]:
        try:
            sub = _get(f"https://data.sec.gov/submissions/CIK{rec['cik']:010d}.json", SEC_UA)
            rec.update(sic=sub.get("sic") or None, sic_desc=sub.get("sicDescription"), sec_tickers=sub.get("tickers"))
        except Exception as e:
            rec["errors"].append(f"submissions {type(e).__name__} {getattr(e, 'code', '')}")
        time.sleep(0.15)
    return rec


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from dotenv import dotenv_values
    from backend.ticker_config import get_sectors
    env = dotenv_values(Path(__file__).resolve().parent.parent / ".env")
    alp = {"APCA-API-KEY-ID": env["ALPACA_API_KEY"], "APCA-API-SECRET-KEY": env["ALPACA_SECRET_KEY"]}
    # .env holds the trading base with its version ("…/v2"); the asset path adds /v2 itself (found 2026-12-15: every
    # asset read was a 404 on /v2/v2/assets)
    base = re.sub(r"/v2/?$", "", env.get("ALPACA_BASE_URL", "https://paper-api.alpaca.markets").rstrip("/"))
    left = json.loads(Path(argv[0]).read_text())["symbols"]
    todo = [(s, tuple(v["span"]), "left", None) for s, v in sorted(left.items())]
    todo += [(t, (ROSTER_START, ROSTER_END), "today", sec) for sec, cfg in sorted(get_sectors().items())
             for t in cfg["tickers"]]
    out = Path(argv[1])
    done = {json.loads(l)["symbol"] + "|" + json.loads(l)["set"] for l in out.read_text().splitlines()} if out.exists() else set()
    print(f"{len(todo)} symbols, {len(done)} already in {out}", flush=True)
    idx = _name_index()
    print(f"name index: {len(idx)} normalised names from {len(FRAMES)} frames", flush=True)
    with out.open("a") as fh:
        for i, (s, span, which, sec) in enumerate(todo):
            if f"{s}|{which}" in done:
                continue
            rec = probe(s, span, which, sec, alp, base, idx)
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            if i % 25 == 0:
                print(i, s, which, rec.get("match"), rec.get("sic"), rec["errors"], flush=True)
            time.sleep(0.35)
    records = [json.loads(l) for l in out.read_text().splitlines()]
    Path(argv[2]).write_text(json.dumps(summary(records), indent=1))
    print(json.dumps(summary(records)["left"]), json.dumps(summary(records)["today"]), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
