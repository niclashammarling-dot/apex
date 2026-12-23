"""Demo as it starts on Monday 2026-12-28, three changes together: no regime layer (R225 a), half-size buys while SPY is under
its 50-day average (R226 a), Utilities and ConsumerStaples open (R220 b).

    venv/bin/python -u -m backend.backtest.demo_start_2026_12 OUTDIR [--workers 3]     # the books and the short starts, six windows
    venv/bin/python -m backend.backtest.demo_start_2026_12 OUTDIR --read               # demo_start.json

Pre-registered before any run: vault raw/notes/2026-12/2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md.

The book is real_book_2026_12's, its chance and its draws unchanged. Five reads: the brake for the two sectors; demo against
live, over all starts and over those begun with SPY under its average; what demo's first twenty closed trades look like when
the build is right, which is what R223 a lets live follow on; and the count against live after a month, start by start. Every
demo arm is run on the test's 10,000 dollars and on demo's own 2,051, since the smallest order is 50 dollars on both.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import conditions_2026_12 as co
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

PREREG = "vault raw/notes/2026-12/2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md"
CHANCE = 0.239                               # real_book_2026_12's calibration, 2026-12-22
OPENED = ("ConsumerStaples", "Utilities")    # R220 b
LIVE, TODAY, BESIDE, MONDAY = "live from Saturday", "demo today", "R225 and R226", "from Monday"
# name -> (whose file, regime layer on, what happens under SPY's average, the closed sectors opened)
ARMS = {LIVE: ("live", True, "stop", ()), TODAY: ("demo", True, "stop", ()), "R225": ("demo", False, "stop", ()), BESIDE: ("demo", False, "half", ()),
        "with Utilities": ("demo", False, "half", ("Utilities",)), MONDAY: ("demo", False, "half", OPENED),
        "with all four": ("demo", False, "half", ("ConsumerStaples", "Financials", "Materials", "Utilities"))}
DEMO_DOLLARS = 2051.0                        # demo's cash and open positions at cost, data/apex.db 2026-12-22
OWN = ", own account"                        # the same arm begun with DEMO_DOLLARS
ACCOUNTS = [*ARMS, *(a + OWN for a in ARMS if a != LIVE)]
TWENTY = 20                                  # closed trades before live may follow (R223 a)
SHORT = 84                                   # sessions a short start is read over
SHORT_DRAWS = [1, 2]
AFTER = 21                                   # sessions after which the positions are counted
BAND = [5, 95]                               # percentiles
WRONG_AT_MOST = 0.10                         # of the test's own starts the check may call misbehaving
KINDS = {"by target": "TP", "by stop": "SL", "by lock": "TSL", "by time": "TIME"}

_SHARED: dict = {}


# ── the runs ──────────────────────────────────────────────────────────────────

def book(name: str, draw: int, start: str | None = None, end: str | None = None) -> dict:
    """One arm's book, its closed sectors open in this block only."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    whose, regime, way, opened = ARMS[name.removesuffix(OWN)]
    s = _SHARED
    with only_open(*opened):
        return rb.one_run(s["pre"], s["closed"], s["files"][whose], (regime, True, way), CHANCE, draw, start=start, end=end,
                          **({"begin": DEMO_DOLLARS} if name.endswith(OWN) else {}))


def twenty(got: dict) -> dict:
    """A start once its twentieth trade has closed. A start that never gets there has the run's length plus one as its sessions
    and nothing else to read."""
    at = {d: k for k, d in enumerate(got["days"])}
    done = sorted((out, entry, why, *rest) for (entry, out, why), (_, *rest) in zip(got["exits"], got["log"]) if why != "END_OF_BACKTEST")
    held = got["book"]["positions"].to_numpy()
    row = {"sessions": len(got["days"]) + 1, "positions after a month": float(held[AFTER - 1]) if len(held) >= AFTER else None}
    if len(done) < TWENTY:
        return row
    d = pd.DataFrame(done[:TWENTY], columns=["out", "entry", "why", "sector", "pnl", "days"])
    mean = {k: d.loc[d["why"] == code, "pnl"].mean() for k, code in (("a target exit's result", "TP"), ("a stop exit's result", "SL"))}
    return {**row, "sessions": at[d["out"].iloc[-1]] + 1, **{k: int((d["why"] == code).sum()) for k, code in KINDS.items()},
            "winners": int((d["pnl"] > 0).sum()), "days held": float(d["days"].mean()), "in the opened sectors": int(d["sector"].isin(OPENED).sum()),
            **{k: None if np.isnan(v) else float(v) for k, v in mean.items()}}


def _long(job: tuple[str, int]) -> dict:
    name, draw = job
    got = book(name, draw)
    b, log = got["book"], got["log"]
    return {"arm": name, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean()), "highest": float(b["invested"].max()), "at_limit": float((b["positions"] >= got["limit"]).mean()),
            "hold": float(np.mean([h for *_, h in log])), "opened": float(np.mean([s in OPENED for _, s, *_ in log]))}


def month(got: dict) -> dict:
    """What a start holds, and has bought, AFTER sessions in."""
    last = got["days"][min(AFTER, len(got["days"])) - 1]
    return {"held": int(got["book"]["positions"].loc[last]), "bought": sum(entry <= last for entry, *_ in got["exits"])}


def _short(job: tuple[str, int, str, str]) -> dict:
    name, draw, start, end = job
    got = book(name, draw, start, end)
    return {"arm": name, "draw": draw, "start": start, "under": start in _SHARED["closed"], "month": month(got), **twenty(got)}


def starts(days: list[str]) -> list[tuple[str, str]]:
    """Every rb.STEP-th session with SHORT sessions left, and the last of them."""
    return [(days[k], days[k + SHORT - 1]) for k in range(0, len(days) - SHORT + 1, rb.STEP)]


def run_all(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, live = rb.files()
    for w in wh.RUNS:
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "files": {"demo": demo, "live": {**live, "stop_loss_pct": rb.LIVE_STOP_FROM_SATURDAY}}}
        long = list(_map(_long, [(a, d) for a in ACCOUNTS for d in rb.DRAWS], workers))
        log(f"{w}: {len(long)} books")
        days = [d.isoformat() for d in pre["trading_days"]]
        short = list(_map(_short, [(a, d, *x) for a in (MONDAY, TODAY, LIVE, MONDAY + OWN, TODAY + OWN) for d in SHORT_DRAWS for x in starts(days)], workers))
        path.write_text(json.dumps({"long": long, "short": short, "under": sorted(_SHARED["closed"])}))
        log(f"{w}: {len(short)} short starts")


# ── the read ──────────────────────────────────────────────────────────────────

def lead(d: pd.DataFrame, a: str, b: str, under: dict[str, set[str]]) -> dict:
    """Arm `a` less arm `b` over every period of a length, in steps of rb.STEP: over all starts, and over those begun on a day
    whose market lock is closed (SPY's last close under its average)."""
    out: dict = {}
    for name, n in rb.PERIODS.items():
        diff, weak = [], []
        for (w, _), g in d[d["arm"].isin((a, b))].groupby(["window", "draw"]):
            x, y = (np.array(g.loc[g["arm"] == k, "returns"].iloc[0]) for k in (a, b))
            days = g["days"].iloc[0]
            for i in range(0, min(len(x), len(y)) - n, rb.STEP):
                diff.append(np.prod(1 + x[i:i + n]) - np.prod(1 + y[i:i + n]))
                weak.append(days[len(days) - len(x) + i] in under[w])
        q, m = np.array(diff), np.array(weak, dtype=bool)
        out[name] = {k: {"periods": len(v), "mean": float(v.mean()), "ahead": float((v > 0).mean()), "band": [float(z) for z in np.percentile(v, BAND)]}
                     for k, v in (("all starts", q), ("SPY under its average", q[m]))}
    return out


def bands(own: pd.DataFrame) -> dict[str, tuple[float, float]]:
    """Per measure the band nine starts of ten lie in, over the starts that have the measure."""
    return {c: tuple(float(v) for v in np.percentile(own[c].dropna(), BAND)) for c in measures(own)}


def measures(d: pd.DataFrame) -> list[str]:
    return [c for c in d.columns if c not in ("arm", "draw", "start", "under", "window", "month")]


def outside(d: pd.DataFrame, band: dict[str, tuple[float, float]]) -> pd.Series:
    """How many of the measures lie outside their band; a measure the start does not have (no stop exit among the twenty) is none."""
    return sum(((d[c] < lo) | (d[c] > hi)).astype(int) for c, (lo, hi) in band.items())


def misbehaves(d: pd.DataFrame, band: dict[str, tuple[float, float]], k: int) -> pd.Series:
    """The twentieth trade later than its band allows, or more than `k` measures outside theirs."""
    return (d["sessions"] > band["sessions"][1]) | (outside(d, band) > k)


def allowed(own: pd.DataFrame, band: dict[str, tuple[float, float]]) -> int:
    """The smallest number of measures outside that calls at most WRONG_AT_MOST of the test's own starts misbehaving."""
    for k in range(len(band) + 1):
        if misbehaves(own, band, k).mean() <= WRONG_AT_MOST:
            return k
    raise ValueError("no number of measures outside keeps the test's own starts under the limit")


def twenty_trades(s: pd.DataFrame, account: str = "") -> dict:
    own, control = s[s["arm"] == MONDAY + account], s[s["arm"] == TODAY + account]
    band = bands(own)
    k = allowed(own, band)
    return {"starts": len(own), "bands": band, "middle": {c: float(own[c].median()) for c in band}, "outside allowed": k,
            "own starts called wrong": float(misbehaves(own, band, k).mean()), "layer still on, caught": float(misbehaves(control, band, k).mean()),
            "own starts that never closed twenty": float((own["sessions"] > SHORT).mean()),
            "SPY under its average at the start": {"starts": int(own["under"].sum()), "middle": {c: float(own.loc[own["under"], c].median()) for c in band}}}


def count_against_live(s: pd.DataFrame, account: str = "") -> dict:
    """After a month, demo less live on the same start and draw: the mark nine right builds of ten reach, and how many of the
    builds that did not take reach it too. "Somebody could buy" leaves out the months demo bought nothing in (VIX at 30 or more
    from the first day to the last): looked at after the registered read, and what the dashboard's mark is taken from."""
    key = ["window", "start", "draw"]
    demo_bought = s[(s["arm"] == MONDAY + account) & s["month"].map(lambda m: m["bought"] > 0)].set_index(key).index
    open_months = s[s.set_index(key).index.isin(demo_bought)]
    out: dict = {}
    for label, g in (("all starts", s), ("SPY under its average", s[s["under"]]), ("all starts, somebody could buy", open_months),
                     ("SPY under its average, somebody could buy", open_months[open_months["under"]])):
        for what in ("held", "bought") if len(g) else ():
            wide = g.assign(n=[m[what] for m in g["month"]]).pivot(index=key, columns="arm", values="n")
            demo, still_on = wide[MONDAY + account], wide[TODAY + account]
            right, wrong = demo - wide[LIVE], still_on - wide[LIVE]
            mark = float(np.percentile(right, 10))
            out.setdefault(label, {})[what] = {"starts": len(wide), "demo": float(demo.mean()), "live": float(wide[LIVE].mean()), "layer still on": float(still_on.mean()),
                                               "mark": mark, "right builds that reach it": float((right >= mark).mean()), "builds that did not take and reach it": float((wrong >= mark).mean())}
    return out


def brake(slim: pd.DataFrame, account: str, falls: list[float]) -> tuple[dict, dict[str, bool]]:
    """Every way of opening closed sectors against none, and whether the registered brake stops it: behind at the accepted fall
    in co.BRAKE_WINDOWS of the six windows and on average."""
    base, k = BESIDE + account, f"cagr at {falls[0]:.0%}"
    got = rb.against(slim[slim["arm"].isin([base, *(a + account for a in ("with Utilities", MONDAY, "with all four"))])], base, falls)
    return got, {a: bool(sum(v < 0 for v in x[k]["windows"].values()) >= co.BRAKE_WINDOWS and x[k]["mean"] < 0) for a, x in got.items()}


def read(outdir: Path, falls: list[float]) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    d = pd.DataFrame([{**r, "window": w} for w, x in raw.items() for r in x["long"]])
    d = pd.concat([d, pd.DataFrame([rb.figures(r, falls) for r in d.to_dict("records")])], axis=1)
    show = ["cagr", "fall", *(f"cagr at {f:.0%}" for f in falls), "positions", "invested", "at_limit", "trades", "hold", "closed_fall", "opened"]
    slim = d.drop(columns=["days", "returns"])
    out: dict = {"prereg": PREREG, "chance": CHANCE, "falls": falls,
                 "arms": {a: {k: float(v) for k, v in g.groupby("window")[show].mean().mean().items()} | {"worst_fall": float(g["fall"].max())} for a, g in slim.groupby("arm", sort=False)},
                 "by window, a year": {a: {w: float(v) for w, v in g.groupby("window")["cagr"].mean().items()} for a, g in slim.groupby("arm", sort=False)}}
    under = {w: set(x["under"]) for w, x in raw.items()}
    short = pd.DataFrame([{**r, "window": w} for w, x in raw.items() for r in x["short"]])
    for account in ("", OWN):
        out[f"the brake, against R225 and R226{account}"], out[f"the brake stops{account}"] = brake(slim, account, falls)
        out[f"demo against live{account}"] = {"yearly": rb.against(slim[slim["arm"].isin((MONDAY + account, LIVE))], LIVE, falls)[MONDAY + account],
                                              "periods": lead(d, MONDAY + account, LIVE, under)}
        out[f"the first twenty trades{account}"] = twenty_trades(short, account)
        out[f"the count against live after a month{account}"] = count_against_live(short, account)
    out["what the smallest order costs"] = {a: rb.against(slim[slim["arm"].isin((a, a + OWN))], a, falls)[a + OWN] for a in ARMS if a != LIVE}
    out["closed trades fall past"] = {a: {f"{x:.0%}": float((g["closed_fall"] >= x).mean()) for x in (0.06, 0.10, 0.16, 0.20)} for a, g in slim.groupby("arm", sort=False)}
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if not a.read:
        run_all(a.outdir, a.workers, log)
        return 0
    out = read(a.outdir, rb.FALLS)
    out["read_at_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
    (a.outdir / "demo_start.json").write_text(json.dumps(out, indent=1))
    log("demo_start.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
