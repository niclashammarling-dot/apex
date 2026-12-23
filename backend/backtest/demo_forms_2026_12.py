"""Demo against live as it will start on 2026-12-28, for every form R230 can give it: the lead a year with its bands, and the purchases
after a month (Niclas 2026-12-22: "Ställ hypoteserna innan testet"; 2026-12-23, 12:48: "Bygg i demo").

    venv/bin/python -u -m backend.backtest.demo_forms_2026_12 OUTDIR --s30 S30DIR --groups GROUPDIR [--workers 3]     # books and short starts, six windows
    venv/bin/python -m backend.backtest.demo_forms_2026_12 OUTDIR --read [--wide S35DIR]                              # demo_forms.json

Pre-registered: vault raw/notes/2026-12/2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md, Changes after
the start, 3 (Read 6), written before this file. The reads are demo_start_2026_12's own (Read 2 and Read 4). S30DIR gives the new order,
GROUPDIR the days L5's price checks let a name through (price_group_2026_12).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import demo_start_2026_12 as ds
from backend.backtest import package_2026_12 as pk
from backend.backtest import price_group_2026_12 as pg
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md"
FIVE, NEW, KEPT = "demo with the five changes", "the new entries", "the new entries, L5's price checks kept"
FORMS = (FIVE, NEW, KEPT)
WITHOUT = 0.258                                                            # the chance where L5's price checks are a rule or gone: 0.239 / 0.926
# arm -> (demo_start's arm, the package's parts, the price checks stand as a rule, the other locks' chance)
ARMS = {ds.LIVE: (ds.LIVE, (), False, ds.CHANCE), ds.TODAY: (ds.TODAY, (), False, ds.CHANCE), FIVE: (ds.MONDAY, (pk.ADD,), False, ds.CHANCE),
        NEW: (ds.MONDAY, pg.THREE, False, WITHOUT), KEPT: (ds.MONDAY, pg.THREE, True, WITHOUT)}

MONTHS = [1, 2, 3, 6, 9, 12]                                               # waits before live may follow
SEEN = 2.487                                                               # 1.645 + 0.842: one false alarm in twenty, eighty of a hundred seen

_SHARED: dict = {}


def book(arm: str, draw: int, start: str | None = None, end: str | None = None) -> dict:
    """One arm's book on its own account: live's on 10,000 dollars as in Read 1, demo's on demo's own."""
    from backend.backtest.excluded_sectors_2026_12 import only_open
    s, (base, parts, stands, chance) = _SHARED, ARMS[arm]
    whose, regime, way, opened = ds.ARMS[base]
    cfg = pk.values(parts, s["window"], s["files"][whose])
    ordered = pk.ORDER in parts and s["place"] is not None
    with only_open(*opened), pk.ordered_by(s["place"], cfg) if ordered else nullcontext(), pg.stands(s["let"]) if stands else nullcontext():
        return rb.one_run(s["pre"], s["closed"], cfg, (regime, True, way), chance, draw, start=start, end=end, add="down" if pk.ADD in parts else None,
                          engine={"l2_risk_overflow_step": math.inf}, **({} if arm == ds.LIVE else {"begin": ds.DEMO_DOLLARS}))


def _long(job: tuple[str, int]) -> dict:
    arm, draw = job
    got = book(arm, draw)
    b = got["book"]
    return {"arm": arm, "draw": draw, **{k: got[k] for k in ("days", "returns", "trades", "closed_fall")}, "positions": float(b["positions"].mean()),
            "invested": float(b["invested"].mean())}


def _short(job: tuple[str, int, str, str]) -> dict:
    arm, draw, start, end = job
    return {"arm": arm, "draw": draw, "start": start, "under": start in _SHARED["closed"], "month": ds.month(book(arm, draw, start, end))}


def run_all(outdir: Path, s30: Path, groups: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest.excluded_sectors_2026_12 import _map
    demo, live = rb.files()
    started = archive.producer(WHY)
    place = pk.order_scores(s30)
    for w, (a, b) in wh.RUNS.items():
        path = outdir / f"runs_{w}.json"
        if path.exists():
            continue
        pre = rb._prepare(w, outdir)
        g = pd.read_parquet(groups / f"group_{w}.parquet").stack()
        _SHARED = {"pre": pre, "closed": co.closed_market_days(pre), "window": w, "place": {k: v for k, v in place.items() if a <= k[1] <= b} or None,
                   "let": {(t, d) for d, t in g[g].index}, "files": {"demo": demo, "live": {**live, "stop_loss_pct": rb.LIVE_STOP_FROM_SATURDAY}}}
        long = list(_map(_long, [(x, n) for x in ARMS for n in rb.DRAWS], workers))
        log(f"{w}: {len(long)} books")
        days = [d.isoformat() for d in pre["trading_days"]]
        # a month is read, so a start needs no more than its AFTER sessions and the one it is counted on
        short = list(_map(_short, [(x, n, days[k], days[k + ds.AFTER]) for x in ARMS for n in ds.SHORT_DRAWS for k in range(0, len(days) - ds.SHORT + 1, rb.STEP)], workers))
        path.write_text(json.dumps({"producer": started, "long": long, "short": short, "under": sorted(_SHARED["closed"])}))
        log(f"{w}: {len(short)} short starts")


# ── the read ──────────────────────────────────────────────────────────────────

def purchases(s: pd.DataFrame, form: str) -> dict:
    """After a month, the form's purchases less live's on the same start and draw, over the months in which it could buy: the mark nine
    right builds of ten reach, and how many of the builds that did not take (demo today) reach it."""
    out = {}
    for label, g in (("SPY under its average", s[s["under"]]), ("SPY over its average", s[~s["under"]])):
        wide = g.assign(n=[m["bought"] for m in g["month"]]).pivot(index=["window", "start", "draw"], columns="arm", values="n")
        wide = wide[wide[form] > 0]
        right, wrong = wide[form] - wide[ds.LIVE], wide[ds.TODAY] - wide[ds.LIVE]
        mark = float(np.percentile(right, 10))
        out[label] = {"starts": len(wide), "bought": float(wide[form].mean()), "live": float(wide[ds.LIVE].mean()), "mark": mark,
                      "right builds that reach it": float((right >= mark).mean()), "builds that did not take and reach it": float((wrong >= mark).mean())}
    return out


def what_months_can_say(d: pd.DataFrame, form: str, base: str) -> dict:
    """What a wait of so many months tells about the form (R230 a: "Stämmer vår hypotes inom x månader så får strategin en promote till
    live"): over every start, how much it is ahead of `base` in the middle, how often it is ahead at all if the test is right, how often
    it would be if it were no better (the same leads less their mean), and how far behind it falls once in twenty although it is right."""
    out = {}
    for months in MONTHS:
        n, lead = months * rb.STEP, []
        for _, g in d[d["arm"].isin((form, base))].groupby(["window", "draw"]):
            x, y = (np.array(g.loc[g["arm"] == a, "returns"].iloc[0], float) for a in (form, base))
            m = min(len(x), len(y))
            x, y = x[-m:], y[-m:]
            lead += [np.prod(1 + x[i:i + n]) - np.prod(1 + y[i:i + n]) for i in range(0, m - n, rb.STEP)]
        q = np.array(lead)
        out[f"{months} months"] = {"starts": len(q), "expected": float(q.mean()), "ahead if right": float((q > 0).mean()), "ahead if no better": float((q - q.mean() > 0).mean()),
                                   "one in twenty behind by": float(np.percentile(q, 5)), "no better, and not behind by that": float((q - q.mean() >= np.percentile(q, 5)).mean())}
    return out


def beside_its_model(d: pd.DataFrame, form: str) -> dict:
    """Demo beside a book of its own rules on the same days, in place of live: one draw of the other locks less the mean of the rest, over
    every start. Both meet the same market, so what is left is which names got past, and the band is what a sound demo keeps within."""
    out = {}
    for months in MONTHS:
        n, apart = months * rb.STEP, []
        for _, g in d[d["arm"] == form].groupby("window"):
            books = [np.array(r, float) for r in g["returns"]]
            for i, x in enumerate(books):
                rest = np.mean([y for j, y in enumerate(books) if j != i], axis=0)
                apart += [np.prod(1 + x[k:k + n]) - np.prod(1 + rest[k:k + n]) for k in range(0, len(x) - n, rb.STEP)]
        out[f"{months} months"] = {"starts": len(apart), "band": [float(v) for v in np.percentile(apart, ds.BAND)]}
    return out


def months_to_see(wide: Path) -> dict:
    """How long the new entries' lead over demo's old form would have to be watched before it could be told from none: the lead a month on
    the index as it was (wide_2026_12's books), and the months for eighty chances of a hundred at one false alarm in twenty."""
    from backend.backtest import wide_2026_12 as wd
    lead = []
    for w in wd.WINDOWS:
        books = json.loads((wide / f"runs_{w}.json").read_text())["books"]
        a, b = (np.mean([np.log1p(np.array(r["returns"], float)) for r in books if r["arm"] == arm], axis=0) for arm in (wd.WHOLE, wd.MONDAY))
        days = next(r["days"] for r in books if r["arm"] == wd.WHOLE)[-len(a):]
        lead += pd.Series(a - b, index=pd.Index(days).str[:7]).groupby(level=0).sum().tolist()
    x = np.array(lead)
    return {"months read": len(x), "lead a month": float(x.mean()), "swing of a month": float(x.std(ddof=1)), "months it is ahead": float((x > 0).mean()),
            "months to see it": int(np.ceil((SEEN * x.std(ddof=1) / x.mean()) ** 2)) if x.mean() > 0 else None}


def read(outdir: Path, wide: Path | None = None) -> dict:
    raw = {w: json.loads((outdir / f"runs_{w}.json").read_text()) for w in wh.RUNS}
    commits = {x["producer"]["commit"] for x in raw.values()}
    if len(commits) != 1:
        raise ValueError(f"the windows were run on more than one commit: {sorted(commits)}")
    d = pd.DataFrame([{**r, "window": w} for w, x in raw.items() for r in x["long"]])
    d = pd.concat([d, pd.DataFrame([rb.figures(r, rb.FALLS) for r in d.to_dict("records")])], axis=1)
    slim, under = d.drop(columns=["days", "returns"]), {w: set(x["under"]) for w, x in raw.items()}
    short = pd.DataFrame([{**r, "window": w} for w, x in raw.items() for r in x["short"]])
    show = ["cagr", "fall", "positions", "invested", "trades", "closed_fall"]
    return {"run at commit": commits.pop(), "arms": {a: {k: float(v) for k, v in g.groupby("window")[show].mean().mean().items()} for a, g in slim.groupby("arm", sort=False)},
            "against live": {f: {"yearly": rb.against(slim[slim["arm"].isin((f, ds.LIVE))], ds.LIVE, rb.FALLS)[f], "periods": ds.lead(d, f, ds.LIVE, under),
                                 "purchases after a month": purchases(short, f)} for f in FORMS},
            "what months can say": {f"{NEW} over {b}": what_months_can_say(d, NEW, b) for b in (ds.LIVE, ds.TODAY)},
            "beside its own model": beside_its_model(d, NEW), **({"the lead itself": months_to_see(wide)} if wide else {})}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--s30", type=Path, help="S30's stored names and moves; needed to run")
    ap.add_argument("--groups", type=Path, help="price_group_2026_12's stored answers; needed to run")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--wide", type=Path, help="S35's stored books, for how long the lead would take to see")
    ap.add_argument("--read", action="store_true", help="read the stored runs, run nothing")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if not a.read:
        if a.s30 is None or a.groups is None:
            ap.error("--s30 and --groups are needed to run")
        run_all(a.outdir, a.s30, a.groups, a.workers, log)
        return 0
    archive.write(a.outdir / "demo_forms.json", read(a.outdir, a.wide), why=WHY)
    log("demo_forms.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
