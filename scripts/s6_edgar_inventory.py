"""S6 part 1 (vault INDEX "APEX S6 data inventory", split 2026-12-08): which profitability and quality fields exist per
quarter since 2016 in EDGAR XBRL, for the universe candidates in every APEX sector, and their coverage per sector.

Read-only. Names: the 2026-12-02 candidate table (apex backend/backtest/universe_candidates_2026_12.py; 623 names,
S&P 500 and 400, the APEX sector each trades in). CIK: the S&P 500 table's CIK column; the S&P 400 table's EDGAR link
(`browse-edgar?CIK=<n>`); a link that carries a ticker instead of a number is counted unresolved, never guessed.
Facts: data.sec.gov XBRL frames, one file per concept and calendar period (CY2016Q1..), holding each filer's one fact
for that period: a ~3-month duration for flows, a period-end instant (`I`) for balances. A name is covered for a
field in a quarter when its CIK is in any of the field's concept frames. Generic client string, no contact details
(data.sec.gov answers it, measured 2026-11-23); www.sec.gov is not called.

Limit, by construction of frames: a flow reported only inside a 10-K's annual total (fiscal Q4) has no 3-month frame,
so flow coverage reads lower than what an annual-minus-nine-months derivation would give; the summary shows coverage
by calendar quarter so the Q4 gap is visible, not hidden.

Run: .venv/bin/python -u scripts/s6_edgar_inventory.py CANDIDATES.csv SP500.html SP400.html OUT_DIR
Per-frame saves in OUT_DIR/frames/ (a rerun skips frames already saved).
"""
from __future__ import annotations

import csv
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

SEC_UA = {"User-Agent": "apex-research-probe/1.0"}
FIRST_YEAR, LAST = 2016, (2026, 3)          # CY2016Q1 .. CY2026Q3 (Q3 2026 is the last closed quarter on 2026-12-16)
FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {     # field -> (kind, concepts); kind flow = USD duration, bal = instant
    "revenue":          ("flow", ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet")),
    "gross_profit":     ("flow", ("GrossProfit",)),
    "operating_income": ("flow", ("OperatingIncomeLoss",)),
    "net_income":       ("flow", ("NetIncomeLoss",)),
    "cfo":              ("flow", ("NetCashProvidedByUsedInOperatingActivities",)),
    "assets":           ("bal",  ("Assets",)),
    "equity":           ("bal",  ("StockholdersEquity",
                                  "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")),
}


def quarters() -> list[str]:
    out = []
    for y in range(FIRST_YEAR, LAST[0] + 1):
        for q in range(1, 5):
            if (y, q) <= LAST:
                out.append(f"CY{y}Q{q}")
    return out


def sp500_ciks(html: str) -> dict[str, int]:
    import pandas as pd
    from io import StringIO
    t = [x for x in pd.read_html(StringIO(html)) if "CIK" in x.columns][0]
    return {str(s).strip(): int(c) for s, c in zip(t["Symbol"], t["CIK"])}


_ROW = re.compile(r"<tr\b.*?</tr>", re.S)
_FIRST_LINK_TEXT = re.compile(r"<td[^>]*>\s*(?:<a[^>]*>)?\s*([A-Z][A-Z0-9.\-]*)\s*(?:</a>)?\s*</td>", re.S)
_CIK_LINK = re.compile(r"browse-edgar\?CIK=([^&\"]+)")


def sp400_ciks(html: str) -> tuple[dict[str, int], dict[str, str]]:
    """({symbol: cik} for numeric links, {symbol: link value} for links that carry no number)."""
    ok, bad = {}, {}
    for row in _ROW.findall(html):
        sym, link = _FIRST_LINK_TEXT.search(row), _CIK_LINK.search(row)
        if not sym or not link:
            continue
        v = link.group(1)
        if v.isdigit():
            ok[sym.group(1)] = int(v)
        else:
            bad[sym.group(1)] = v
    return ok, bad


def frame_ciks(frame: dict) -> set[int]:
    return {int(d["cik"]) for d in frame.get("data", [])}


def coverage(ciks_by_frame: dict[tuple[str, str], set[int]], cik: int, qs: list[str]) -> dict[str, list[int]]:
    """{field: [1/0 per quarter]}: 1 when the CIK appears in any of the field's concept frames for that quarter."""
    out = {}
    for field, (_, concepts) in FIELDS.items():
        out[field] = [int(any(cik in ciks_by_frame.get((c, q), set()) for c in concepts)) for q in qs]
    return out


def _period(kind: str, q: str) -> str:
    return q + ("I" if kind == "bal" else "")


def fetch_frames(out_dir: Path, qs: list[str]) -> dict[tuple[str, str], set[int]]:
    import requests
    fdir = out_dir / "frames"
    fdir.mkdir(parents=True, exist_ok=True)
    got: dict[tuple[str, str], set[int]] = {}
    for field, (kind, concepts) in FIELDS.items():
        for c in concepts:
            for q in qs:
                path = fdir / f"{c}_{_period(kind, q)}.json"
                if not path.exists():
                    url = f"https://data.sec.gov/api/xbrl/frames/us-gaap/{c}/USD/{_period(kind, q)}.json"
                    r = requests.get(url, headers=SEC_UA, timeout=60)
                    if r.status_code == 404:
                        path.write_text(json.dumps({"data": [], "status": 404}))
                    else:
                        r.raise_for_status()
                        d = r.json()
                        path.write_text(json.dumps({"data": [{"cik": x["cik"]} for x in d.get("data", [])]}))
                    print(f"frame {c} {_period(kind, q)}", flush=True)
                    time.sleep(0.15)
                got[(c, q)] = frame_ciks(json.loads(path.read_text()))
    return got


def main(cand_csv: str, sp500_html: str, sp400_html: str, out: str) -> None:
    out_dir = Path(out)
    out_dir.mkdir(parents=True, exist_ok=True)
    qs = quarters()
    m500 = sp500_ciks(Path(sp500_html).read_text(encoding="utf-8"))
    m400, unresolved_400 = sp400_ciks(Path(sp400_html).read_text(encoding="utf-8"))
    rows = list(csv.DictReader(open(cand_csv, encoding="utf-8")))
    frames = fetch_frames(out_dir, qs)
    recs, per_sector = [], defaultdict(list)
    for r in rows:
        sym = r["ticker"]
        cik = m500.get(sym) or m400.get(sym) or m500.get(sym.replace(".", "-")) or m400.get(sym.replace(".", "-"))
        rec = {"ticker": sym, "sector": r["sector"], "index": r["index"], "in_universe": r["in_universe"] == "True",
               "cik": cik, "unresolved": None if cik else unresolved_400.get(sym, "no link")}
        if cik:
            cov = coverage(frames, cik, qs)
            rec["coverage"] = {f: round(sum(v) / len(v), 3) for f, v in cov.items()}
            rec["by_quarter"] = {f: "".join(map(str, v)) for f, v in cov.items()}
        recs.append(rec)
        per_sector[r["sector"]].append(rec)
    with open(out_dir / "s6-inventory.jsonl", "w") as f:
        for rec in recs:
            f.write(json.dumps(rec) + "\n")
    summary = {"quarters": [qs[0], qs[-1], len(qs)], "names": len(recs),
               "resolved": sum(1 for r in recs if r["cik"]), "sectors": {}}
    for s, rs in sorted(per_sector.items()):
        res = [r for r in rs if r["cik"]]
        sec = {"names": len(rs), "resolved": len(res)}
        for field in FIELDS:
            vals = sorted(r["coverage"][field] for r in res)
            sec[field] = {"median": vals[len(vals) // 2] if vals else None,
                          "share_ge_80": round(sum(v >= 0.8 for v in vals) / len(vals), 3) if vals else None}
        summary["sectors"][s] = sec
    # Calendar-quarter coverage over all resolved names, per field: shows the fiscal-Q4 gap of flow frames.
    res = [r for r in recs if r["cik"]]
    summary["by_calendar_quarter"] = {
        f: {f"Q{k}": round(sum(int(r["by_quarter"][f][i]) for r in res for i in range(len(qs)) if qs[i].endswith(f"Q{k}"))
                         / max(1, len(res) * sum(1 for q in qs if q.endswith(f"Q{k}"))), 3) for k in range(1, 5)}
        for f in FIELDS}
    (out_dir / "s6-inventory-summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps({k: summary[k] for k in ("names", "resolved")}), flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:5])
