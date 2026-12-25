"""S18 IPO history inventory (2026-12-07; scope vault raw/notes/2026-10/2026-10-31-apex-saturday-scopes.md § 6, INDEX
"APEX S18 IPO history inventory, then the IPO term's review"; run tonight per riktning Niclas 2026-12-07: "den hämtar
EDGAR-data och kan köra i bakgrunden").

Live's IPO term (`backend/regime/ipo_sentiment.py`) confirms a listing by price history, which drops every IPO later
delisted or acquired (survivorship; biotech delists often, so Healthcare's share is understated exactly where S18
asks). For history the final prospectus itself is the confirmation: a 424B4 means the deal priced. This producer:

1. Lists every 424B4 per month 2015-01..2026-11 from EDGAR full-text search (sequence 1 documents, SIC from the hit),
   cached per month.
2. Per issuer (CIK), reads its EDGAR submissions (cached per CIK) and flags the IPO: its first 424B4 with no periodic
   report (10-K, 10-Q, 20-F, 40-F) filed before it. A 424B4 after a periodic report is a follow-on, counted apart.
   SPACs (SIC 6770) are counted apart; an issuer whose submissions cannot be read is counted as unresolved, never
   dropped.
3. Maps SIC to apex's sectors with live's own map (`ipo_sentiment._sic_to_sector`), and writes per year and sector the
   IPO count and share, with the unclassifiable and unresolved counts beside them.

Resumable: every month and every CIK is cached under OUTDIR/cache; a rerun fetches only what is missing. Network only to
EDGAR, at most ~6.7 requests/s (live's REQUEST_DELAY_SEC), with the address made for APEX (SEC_CONTACT, R240 b). Usage:
    withkeys venv/bin/python -u scripts/s18_ipo_inventory_2026_12.py OUTDIR [--since 2001-01] [--through 2026-11]
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # backend.* when run as a script
# Outside backend/backtest/ on purpose: the engines never import ipo_sentiment (tests/test_engine_regime_layer.py);
# this research producer reads only its EDGAR constants and SIC map, never IpoSentiment or its cache.
from backend.backtest.insiders_2026_12 import who
from backend.regime.ipo_sentiment import EDGAR_SEARCH_URL, EDGAR_SUBMIT_URL, REQUEST_DELAY_SEC, _sic_to_sector

FIRST_MONTH = [2015, 1]                      # of the inventory of 2026-12-07; the SEC's search reaches back to 2001
PERIODIC = {"10-K", "10-Q", "20-F", "40-F", "10-K405", "10-KSB", "10-QSB"}
SPAC_SIC = 6770


def _get(url: str, params: dict | None = None, tries: int = 4) -> dict:
    """One EDGAR GET with backoff on 429/5xx; raises after the last try (a month or CIK that fails is reported)."""
    for k in range(1, tries + 1):
        time.sleep(REQUEST_DELAY_SEC)
        r = requests.get(url, params=params, headers={**who(), "Accept": "application/json"}, timeout=30)
        if r.status_code in (429, 500, 502, 503, 504) and k < tries:
            time.sleep(2.0 * k)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError("unreachable")


def months(through: tuple[int, int], since: tuple[int, int] | None = None):
    y, m = since or FIRST_MONTH
    while (y, m) <= through:
        yield y, m
        y, m = (y + (m == 12), m % 12 + 1)


def month_filings(y: int, m: int, cache: Path) -> list[dict]:
    """Every 424B4 (sequence-1 document) filed in the month: cik, name, sic, file_date, adsh."""
    path = cache / "months" / f"{y}-{m:02d}.json"
    if path.exists():
        return json.loads(path.read_text())
    end = date(y + (m == 12), m % 12 + 1, 1).toordinal() - 1
    params = {"dateRange": "custom", "startdt": f"{y}-{m:02d}-01", "enddt": date.fromordinal(end).isoformat(),
              "forms": "424B4"}
    out, offset, total = [], 0, None
    while True:
        d = _get(EDGAR_SEARCH_URL, {**params, "from": offset})
        hits = d["hits"]["hits"]
        if total is None:
            total = d["hits"]["total"]["value"]
            if d["hits"]["total"].get("relation") != "eq":
                raise RuntimeError(f"{y}-{m:02d}: EDGAR reports a lower bound for the total ({total}), not a count")
        for h in hits:
            s = h["_source"]
            if s.get("form") != "424B4" or s.get("sequence") not in (1, None):
                continue
            out.append({"cik": (s.get("ciks") or [""])[0], "name": (s.get("display_names") or [""])[0],
                        "sic": (s.get("sics") or [""])[0], "file_date": s["file_date"], "adsh": s.get("adsh")})
        offset += len(hits)
        if not hits or offset >= total:
            break
    seen, uniq = set(), []
    for f in out:                                  # one row per filing (a filing can carry several documents)
        if f["adsh"] not in seen:
            seen.add(f["adsh"])
            uniq.append(f)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"total_hits": total, "filings": uniq}))
    return json.loads(path.read_text())


def submissions(cik: str, cache: Path) -> dict:
    """The issuer's SIC and every filing's (form, date), older pages included; cached per CIK."""
    path = cache / "ciks" / f"{cik}.json"
    if path.exists():
        return json.loads(path.read_text())
    d = _get(EDGAR_SUBMIT_URL.format(cik=cik.zfill(10)))
    rec = d["filings"]["recent"]
    forms = list(zip(rec["form"], rec["filingDate"]))
    for f in d["filings"].get("files", []):
        old = _get(f"https://data.sec.gov/submissions/{f['name']}")
        forms += list(zip(old["form"], old["filingDate"]))
    out = {"sic": d.get("sic"), "name": d.get("name"), "tickers": d.get("tickers") or [], "forms": forms}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


def classify(first_424b4: str, sub: dict) -> str:
    """ipo: no periodic report before the issuer's first 424B4; follow_on otherwise."""
    before = [d for f, d in sub["forms"] if f in PERIODIC and d < first_424b4]
    return "follow_on" if before else "ipo"


def build(outdir: Path, through: tuple[int, int], since: tuple[int, int] | None = None) -> dict:
    cache = outdir / "cache"
    filings, month_totals, failed_months = [], {}, []
    for y, m in months(through, since):
        try:
            mf = month_filings(y, m, cache)
        except Exception as e:
            failed_months.append(f"{y}-{m:02d}: {type(e).__name__}: {e}")
            print(f"month {y}-{m:02d} FAILED: {e}", flush=True)
            continue
        month_totals[f"{y}-{m:02d}"] = len(mf["filings"])
        filings += mf["filings"]
        print(f"{y}-{m:02d} {len(mf['filings'])} filings", flush=True)
    first = {}
    for f in sorted(filings, key=lambda f: f["file_date"]):
        if f["cik"] and f["cik"] not in first:
            first[f["cik"]] = f
    events, unresolved = [], []
    for i, (cik, f) in enumerate(sorted(first.items())):
        try:
            sub = submissions(cik, cache)
        except Exception as e:
            unresolved.append({**f, "error": f"{type(e).__name__}: {e}"})
            continue
        sic = int(sub["sic"]) if str(sub.get("sic") or "").isdigit() else (int(f["sic"]) if str(f["sic"]).isdigit() else 0)
        kind = "spac" if sic == SPAC_SIC else classify(f["file_date"], sub)
        events.append({**f, "sic": sic, "kind": kind, "sector": _sic_to_sector(sic) if sic else None,
                       "listed_now": bool(sub["tickers"])})
        if i % 200 == 0:
            print(f"issuers {i}/{len(first)}", flush=True)
    by_year = defaultdict(lambda: {"ipo": 0, "spac": 0, "follow_on": 0, "unclassifiable": 0, "sectors": Counter(),
                                   "ipo_not_listed_now": 0})
    for e in events:
        y = by_year[e["file_date"][:4]]
        y[e["kind"]] += 1
        if e["kind"] == "ipo":
            if e["sector"] is None:
                y["unclassifiable"] += 1
            else:
                y["sectors"][e["sector"]] += 1
            y["ipo_not_listed_now"] += not e["listed_now"]
    for y in by_year.values():
        n = sum(y["sectors"].values())
        y["shares"] = {s: round(c / n, 4) for s, c in y["sectors"].most_common()} if n else {}
        y["sectors"] = dict(y["sectors"])
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--", "scripts/s18_ipo_inventory_2026_12.py"],
                                capture_output=True, text=True).stdout.strip())
    return {"producer": {"repo": "apex", "commit": commit, "script_dirty": dirty,
                         "script": "scripts/s18_ipo_inventory_2026_12.py",
                         "run_at": datetime.now(timezone.utc).isoformat(), "through": f"{through[0]}-{through[1]:02d}",
                         "since": "{}-{:02d}".format(*(since or FIRST_MONTH))},
            "failed_months": failed_months, "unresolved_issuers": unresolved, "month_filings": month_totals,
            "issuers": len(first), "by_year": dict(sorted(by_year.items())), "events": events}


def main(argv: list[str]) -> int:
    if not argv or argv[0].startswith("-"):
        print(__doc__)
        return 2
    outdir = Path(argv[0])

    def month(flag: str) -> tuple[int, int] | None:
        return tuple(int(x) for x in argv[argv.index(flag) + 1].split("-")) if flag in argv else None
    outdir.mkdir(parents=True, exist_ok=True)
    res = build(outdir, month("--through") or (2026, 11), month("--since"))
    (outdir / "inventory.json").write_text(json.dumps(res, indent=1))
    print(json.dumps({k: res[k] for k in ("producer", "failed_months", "issuers")}, indent=1))
    print("unresolved", len(res["unresolved_issuers"]))
    for y, v in res["by_year"].items():
        print(y, {k: v[k] for k in ("ipo", "spac", "follow_on", "unclassifiable", "ipo_not_listed_now")})
    return 1 if res["failed_months"] or res["unresolved_issuers"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
