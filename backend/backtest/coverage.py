"""
Coverage census of a backtest window (built 2026-12-07; ruled 2026-12-04, strong form).

A window can start before an input has history: a sector ETF launched inside it (XLC 2018-06, XLRE 2015-10), a
roster ticker that listed later. The caches still hold every day, and a producer computing through the missing value
writes something valid-looking there (PRODUCTION_GAP row 35: `NaN >= NaN` is False, so the ETF multiplier read 0.85,
the below-trend penalty, on 890 OOS days). Key presence says nothing; the value each consumer writes on those days is
what a result rests on.

`census(pre)` finds, per input, the window's gap days: sessions before the input's first close, plus the warm-up
sessions its consumers' longest lookback needs. `measure(pre, gaps)` reads what each consumer holds on those days.
`precompute` attaches both and writes `data/backtest_coverage/<start>_<end>.json`; CHECK 106 reads that file for the
battery windows and compares every measured value with the treatment stated in `coverage_treatments.json`, where
each entry cites the PRODUCTION_GAP row that owns it. A gap with no stated treatment, a consumer the statement leaves
out, or a measured value that differs from the statement is a WARNING: a row that only names a gap does not silence
it (vault raw/notes/2026-12/2026-12-04-apex-a-known-gap-traced-to-one-consumer-the-other-wrote-a-penalty.md).
"""
from __future__ import annotations

import ast
import hashlib
import json
from datetime import date
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
CENSUS_DIR = ROOT / "data" / "backtest_coverage"
TREATMENTS = Path(__file__).with_name("coverage_treatments.json")
ENGINE = "backend/backtest/engine_fast.py"
ENGINE_FILES = (ENGINE, "backend/backtest/live_shape.py", "backend/backtest/coverage.py")

# Longest lookback (sessions) of any consumer of the input kind, counted from its first close: the ETF multiplier's
# MA20 and the RS filter's 5-day return; SPY's MA50 and 19-session return; VIX is read as the day's close; a
# ticker's signal needs 55 of its own bars (`_build_signal_cache`). Each is below the ~88 sessions precompute loads
# before the window, so an input with full history shows no gap day.
WARMUP = {"sector_etf": 19, "spy": 49, "vix": 0, "ticker": 54}


def _closes(raw: pd.DataFrame, t: str) -> pd.Series | None:
    if t not in raw.columns.get_level_values(0):
        return None
    return raw[t]["Close"].dropna()


def census(pre: dict) -> dict[str, dict]:
    """{input: {"kind", "first_close", "gap_days": [iso, ...]}} for every input with a gap day in the window. An input
    absent from the download has every window day as a gap day (`first_close` None)."""
    raw, days = pre["raw_data"], pre["trading_days"]
    inputs = {e: "sector_etf" for e in set(pre["sector_etf"].values()) if e}
    inputs |= {"SPY": "spy", "^VIX": "vix"}
    inputs |= {t: "ticker" for t in pre["ticker_sector"]}
    out = {}
    for t, kind in sorted(inputs.items()):
        c = _closes(raw, t)
        if c is None or c.empty:
            gap = list(days)
            first = None
        else:
            first = c.index[0].date()
            sessions = [ts.date() for ts in c.index]
            warm_end = sessions[min(WARMUP[kind], len(sessions) - 1)]
            gap = [d for d in days if d < warm_end]
        if gap:
            out[t] = {"kind": kind, "first_close": first.isoformat() if first else None,
                      "gap_days": [d.isoformat() for d in gap]}
    return out


def _consumers(pre: dict) -> dict[str, dict]:
    """Per input kind: consumer -> f(input, iso day) -> the value it holds there (JSON-able)."""
    from backend.backtest.live_shape import etf_return_as_live
    raw = pre["raw_data"]

    def rs(etf, d):
        sectors = {s for s, e in pre["sector_etf"].items() if e == etf}
        vals = {pre["rs_cache"].get((t, d)) for t, s in pre["ticker_sector"].items() if s in sectors}
        return sorted(vals, key=str)

    def etf_ret(etf, d):
        c = _closes(raw, etf)
        v = None if c is None else etf_return_as_live(c, date.fromisoformat(d))
        return None if v is None else "value"

    return {
        "sector_etf": {"etf_cache": lambda e, d: pre["etf_cache"].get((e, d)),   # signal score multiplier (row 35)
                       "rs_cache": rs,                                            # leading-RS filter of its tickers
                       "etf_return_live": etf_ret},                               # L2 ETF penalty input (row 11)
        "spy": {"spy_cache": lambda _t, d: pre["spy_cache"].get(d)},
        "vix": {"vix_cache": lambda _t, d: pre["vix_cache"].get(d)},
        "ticker": {"signal_cache": lambda t, d: "present" if (t, d) in pre["signal_cache"] else "absent"},
    }


def measure(pre: dict, gaps: dict[str, dict]) -> dict[str, dict[str, list]]:
    """{input: {consumer: distinct values on its gap days}}; values are JSON-encoded so lists and dicts compare."""
    cons = _consumers(pre)
    out = {}
    for t, g in gaps.items():
        out[t] = {}
        for name, f in cons[g["kind"]].items():
            vals = {json.dumps(f(t, d), sort_keys=True) for d in g["gap_days"]}
            out[t][name] = sorted(vals)
    return out


def builders(source: str, start: str = "precompute") -> dict[str, str]:
    """`start` and every function and constant of the same file it reaches, as code alone (no comment, no docstring)."""
    at_top = {}
    for n in ast.parse(source).body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if ast.get_docstring(n) is not None:
                n.body = n.body[1:] or [ast.Pass()]
            at_top[n.name] = n
        elif isinstance(n, (ast.Assign, ast.AnnAssign)):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target]
            at_top |= {x.id: n for t in targets for x in ast.walk(t) if isinstance(x, ast.Name)}
    out, todo = {}, [start]
    while todo:
        name = todo.pop()
        if name in at_top and name not in out:
            out[name] = ast.dump(at_top[name])
            todo += [x.id for x in ast.walk(at_top[name]) if isinstance(x, ast.Name)]
    return out


def engine_digest() -> str:
    """What a census rests on: the part of the engine that builds the caches, and the two files that read them for it. Until
    2026-12-25 the whole engine file: four of its five changes since 12-18 were in run(), which no census reads, and each made both
    windows' censuses stale (CHECK 106, 12-21 and 12-24)."""
    h = hashlib.sha256()
    for f in ENGINE_FILES:
        text = (ROOT / f).read_text(encoding="utf-8")
        h.update((json.dumps(builders(text), sort_keys=True) if f == ENGINE else text).encode())
    return h.hexdigest()[:16]


def attach(pre: dict, write: bool = True) -> dict:
    """Census and measurement onto `pre["coverage"]`; with `write`, also the window's file for CHECK 106."""
    gaps = census(pre)
    cov = {"window": list(pre["window"]), "engine_digest": engine_digest(), "gaps": gaps,
           "measured": measure(pre, gaps), "handled_exceptions": pre.get("handled_exceptions")}
    pre["coverage"] = cov
    if write:
        CENSUS_DIR.mkdir(parents=True, exist_ok=True)
        path = CENSUS_DIR / f"{pre['window'][0]}_{pre['window'][1]}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cov, indent=1, sort_keys=True))
        tmp.replace(path)
    return cov


def gap_summary(pre: dict, from_day: str | None = None) -> dict[str, dict] | None:
    """What a result carries: per input with gap days on or after `from_day` (the result's first session), the first
    close and the count and span of those days. None when the precompute has no census (built before 2026-12-07)."""
    cov = pre.get("coverage")
    if cov is None:
        return None
    out = {}
    for t, g in cov["gaps"].items():
        days = [d for d in g["gap_days"] if from_day is None or d >= from_day]
        if days:
            out[t] = {"first_close": g["first_close"], "gap_days": len(days), "from": days[0], "through": days[-1]}
    return out


def compare(cov: dict, treatments: list[dict]) -> list[str]:
    """Every disagreement between a window's measured values and the stated treatments, as one line each. A
    treatment applies to an input by name, or to every input of its kind; the input's own entry wins. A statement is
    {"values": [...]}: the exact set of distinct values the consumer holds on the gap days."""
    out = []
    by_input = {t["input"]: t for t in treatments if t.get("input")}
    by_kind = {t["kind"]: t for t in treatments if t.get("kind") and not t.get("input")}
    for t, g in sorted(cov["gaps"].items()):
        tr = by_input.get(t) or by_kind.get(g["kind"])
        n = len(g["gap_days"])
        if tr is None:
            out.append(f"{t} ({g['kind']}): {n} gap days {g['gap_days'][0]}..{g['gap_days'][-1]}, no stated treatment")
            continue
        for consumer, vals in sorted(cov["measured"].get(t, {}).items()):
            if consumer not in tr["consumers"]:
                out.append(f"{t}: consumer {consumer} on {n} gap days is not stated in row {tr['row']}'s treatment "
                           f"(measured {', '.join(vals)})")
                continue
            stated = tr["consumers"][consumer]["values"]
            want = sorted({json.dumps(v, sort_keys=True) for v in stated})
            if vals != want:
                out.append(f"{t}: {consumer} on {n} gap days measured {', '.join(vals)}, row {tr['row']} states "
                           f"[{', '.join(want)}]")
    return out
