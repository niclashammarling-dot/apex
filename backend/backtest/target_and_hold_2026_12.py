"""M2, part 2: the target and the longest hold together, chosen on some names and years and asked on others.

    venv/bin/python -u -m backend.backtest.target_and_hold_2026_12 OUTDIR --high HIGHDIR --s30 S30DIR --index INDEXDIR --plateau PLATEAUDIR [--workers 4]
    venv/bin/python -m backend.backtest.target_and_hold_2026_12 OUTDIR --read                                              # target_and_hold.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-m2-part-2-target-and-hold-together-chosen-where-it-is-
not-asked-preregistration.md. Sixteen forms of demo's book of Saturday (saturday_2026_12), PLATEAUDIR holding M2's for the control.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

import numpy as np

from backend.backtest import archive
from backend.backtest import lock_path_2026_12 as lp
from backend.backtest import odds_2026_12 as od
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd

WHY = "raw/notes/2026-12/2026-12-24-apex-m2-part-2-target-and-hold-together-chosen-where-it-is-not-asked-preregistration.md"
TARGETS = [0.06, 0.07, 0.08, 0.10]
HOLDS = [15, 20, 25, 30]
SATURDAYS = [0.06, 25]
NOW = tuple(SATURDAYS)
LATER = 2                                    # windows of our own list that must lie behind before a pick is asked
ENOUGH = 80                                  # odds of 100 where it was not chosen
DEEPER = 0.02                                # the most the worst window may fall more

FORMS = {(t, h): sa.TODAY if (t, h) == NOW else f"target {t:.0%}, {h} sessions" for t in TARGETS for h in HOLDS}
PICKED = "the form picked"


def _job(job: tuple[tuple[float, int], int]) -> dict:
    (target, hold), draw = job
    with lp.beyond_the_measured("the grid's targets, asked on real prices in part 3"):
        return {"arm": FORMS[target, hold], "draw": draw, **sa.kept(sa.book(draw, {"take_profit_pct": target, "max_hold_days": hold}))}


def run_all(outdir: Path, high: Path, s30: Path, index: Path, plateau: Path, workers: int, log) -> None:
    from backend.backtest.excluded_sectors_2026_12 import _map
    started = archive.producer(WHY)
    for w in sa.each_window(outdir, high, s30, index, lambda w: (outdir / f"grid_{w}.json").exists()):
        rows = list(_map(_job, [(f, n) for f in FORMS for n in sa.draws(w)], workers))
        same = sa.as_m2s(rows, plateau, w)
        (outdir / f"grid_{w}.json").write_text(json.dumps({"producer": started, "books": rows}))
        log(f"{w}: {len(rows)} books, the reference is M2's in {same} draws")


# ── the reads ─────────────────────────────────────────────────────────────────

def gains(runs: dict[str, list[dict]]) -> dict[tuple[float, int], float]:
    """Each form's lead a year over Saturday's at an equal swing; Saturday's own is nothing."""
    return {f: 0.0 if f == NOW else od.of_books(runs, name, sa.TODAY)["gain a year at an equal swing"] for f, name in FORMS.items()}


def best(runs: dict[str, list[dict]]) -> tuple[float, int]:
    g = gains(runs)
    return max(g, key=g.get)


def asked(runs: dict[str, list[dict]], form: tuple[float, int]) -> dict:
    """A form against Saturday's where it was not chosen; Saturday's own cannot be better than itself."""
    if form == NOW:
        return {"form": FORMS[form], "odds of 100 a year is better": 0, "the same at an equal swing": 0, "gain a year": 0.0, "deeper by": 0.0}
    o = od.of_books(runs, FORMS[form], sa.TODAY)
    fall = {a: max(float(np.mean([rb.figures(r, rb.FALLS)["fall"] for r in rows if r["arm"] == a])) for rows in runs.values()) for a in (FORMS[form], sa.TODAY)}
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows", "leads after")
    return {"form": FORMS[form], **{k: o[k] for k in keep}, "worst window's fall": fall[FORMS[form]], "deeper by": fall[FORMS[form]] - fall[sa.TODAY]}


def beside(form: tuple[float, int]) -> list[tuple[float, int]]:
    """The forms one step away in one of the two, Saturday's left out."""
    i, j = TARGETS.index(form[0]), HOLDS.index(form[1])
    near = [(a, b) for a, b in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)) if 0 <= a < len(TARGETS) and 0 <= b < len(HOLDS)]
    return [(TARGETS[a], HOLDS[b]) for a, b in near if (TARGETS[a], HOLDS[b]) != NOW]


def later_years(runs: dict[str, list[dict]]) -> dict:
    """Chosen on every window before, asked on the next, and the picks' windows read together as one book."""
    order, picks, together = list(runs), {}, {}
    for k in range(LATER, len(order)):
        w = order[k]
        f = best({v: runs[v] for v in order[:k]})
        picks[w] = asked({w: runs[w]}, f)
        together[w] = [{**r, "arm": PICKED} for r in runs[w] if r["arm"] == FORMS[f]] + [r for r in runs[w] if r["arm"] == sa.TODAY]
    o = od.of_books(together, PICKED, sa.TODAY)
    return {"picks": picks, "together": {k: o[k] for k in ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows")}}


def read(outdir: Path) -> dict:
    ours, a = sa.stored_books(outdir, "grid", sa.WINDOWS[sa.OURS])
    index, b = sa.stored_books(outdir, "grid", sa.WINDOWS[sa.INDEX])
    if a != b:
        raise ValueError(f"our list was run at {a}, the index at {b}")
    lists = {sa.OURS: ours, sa.INDEX: index}
    table = {k: {FORMS[f]: asked(r, f) for f in FORMS if f != NOW} for k, r in lists.items()}
    chosen = {k: best(r) for k, r in lists.items()}
    names = {"chosen on our own list, asked on the index": asked(index, chosen[sa.OURS]), "chosen on the index, asked on our own list": asked(ours, chosen[sa.INDEX])}
    near = {k: {FORMS[f]: table[k][FORMS[f]]["the same at an equal swing"] for f in beside(chosen[sa.OURS])} for k in lists}
    years = later_years(ours)
    first, second = names["chosen on our own list, asked on the index"], years["together"]
    both = [first["odds of 100 a year is better"] >= ENOUGH and first["deeper by"] <= DEEPER, second["odds of 100 a year is better"] >= ENOUGH]
    ahead = all(np.mean(list(v.values()) or [0]) > 50 for v in near.values())
    answer = "put to him" if all(both) and ahead else "asked again on the unread quarter" if any(both) else "6 % and 25 sessions stay"
    return {"run at commit": a, "the answer": answer, "a year as on Saturday": {k: wd.growth(r, sa.TODAY) for k, r in lists.items()}, "1, other names": names, "2, later years": years,
            "3, the neighbours of the pick, odds at an equal swing": near, "every form": table}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--high", type=Path, help="the tables with the days of a high VIX")
    ap.add_argument("--s30", type=Path)
    ap.add_argument("--index", type=Path)
    ap.add_argument("--plateau", type=Path, help="M2's books, which the reference must equal")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--read", action="store_true")
    a = ap.parse_args(argv)
    if not a.read and not (a.high and a.s30 and a.index and a.plateau):
        ap.error("a run needs --high, --s30, --index and --plateau")
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(text: str) -> None:
        print(f"[{timedelta(seconds=round(time.time() - t0))}] {text}", flush=True)
    if a.read:
        archive.write(a.outdir / "target_and_hold.json", read(a.outdir), why=WHY)
        log("target_and_hold.json written")
    else:
        run_all(a.outdir, a.high, a.s30, a.index, a.plateau, a.workers, log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
