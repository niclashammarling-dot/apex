"""Should the exits be other ones when VIX stands at 20 to 30 at the purchase? What is left of the time-stop card and the exit-levels card.

    venv/bin/python -u -m backend.backtest.exits_by_vix_2026_12 OUTDIR --paths PATHDIR --vix RULESDIR --part4 PART4.json     # exits_by_vix.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-29-apex-the-exit-cards-read-and-the-one-question-left-exits-by-vix-
preregistration.md. PATHDIR is target_path_2026_12's (the trades and their five-minute bars), RULESDIR old_rules_2026_12's (VIX by day), PART4
exit_grid_2026_12's result: the arms it held must come out the same here on all trades together. The arms are eleven, in two classes of VIX.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import exit_grid_2026_12 as eg

WHY = "raw/notes/2026-12/2026-12-29-apex-the-exit-cards-read-and-the-one-question-left-exits-by-vix-preregistration.md"
HOLDS = [5, 10, 15, 20]
LEVELS = [[0.04, 0.04], [0.04, 0.05], [0.04, 0.06], [0.05, 0.05], [0.05, 0.06], [0.06, 0.06], [0.05, 0.08]]      # target, stop
CLASSES = {"VIX under 20": [0.0, 20.0], "VIX 20 to 30": [20.0, 30.0]}
CALM, HIGH = CLASSES
T, S, LOCK, HOLD = eg.SATURDAY
ARMS = [(T, S, LOCK, h) for h in HOLDS] + [(t, s, LOCK, HOLD) for t, s in LEVELS]
LOOKS = len(ARMS) * len(CLASSES)
AHEAD = 80                                   # odds of 100: enough in the class
NOT_THERE = 60                               # and too much in the other for it to be VIX
SAME = 1e-9
GAIN = "a day held, more at an equal swing"


@contextmanager
def the_forms() -> Iterator[None]:
    """The exit grid with the numbers asked for here and no others: 4 % is new, and the locks not asked about are left out."""
    kept = {k: getattr(eg, k) for k in ("TARGETS", "STOPS", "LOCKS")}
    eg.TARGETS, eg.STOPS, eg.LOCKS = sorted({a[0] for a in ARMS}), sorted({a[1] for a in ARMS}), [LOCK]
    try:
        yield
    finally:
        for k, v in kept.items():
            setattr(eg, k, v)


def vix_by_day(folder: Path) -> dict[str, float]:
    return {d: float(v) for f in sorted(folder.glob("rules_*.json")) for d, v in json.loads(f.read_text()).get("vix", {}).items() if v is not None}


def after_the_looks(wrong: float, looks: int = LOOKS) -> int:
    return round(100 * max(0.0, 1 - looks * wrong))


def same_as_part_four(picks: pd.DataFrame, pnl: np.ndarray, held: np.ndarray, every: list[tuple], part4: dict) -> int:
    """How many of part 4's own arms came out the same here, all trades together; raises where one did not."""
    then = {k: v["both lists"] for part in part4["each number by itself"].values() for k, v in part.items()}
    mine, months, n = every.index(eg.SATURDAY), picks["date"].str[:7].to_numpy(), 0
    for arm in ARMS:
        if (was := then.get(eg.label(arm))) is None:
            continue
        got = eg.lead(pnl[:, every.index(arm)], held[:, every.index(arm)], pnl[:, mine], held[:, mine], months)
        if abs(got[GAIN] - was[GAIN]) > SAME or got["odds of 100"] != was["odds of 100"] or got["trades"] != was["trades"]:
            raise RuntimeError(f"{eg.label(arm)} is another here than in part 4: {got[GAIN]} against {was[GAIN]}")
        n += 1
    if not n:
        raise RuntimeError("part 4 holds none of the arms, so nothing was held against it")
    return n


def passes(high: dict[str, dict], calm: dict[str, dict]) -> bool:
    """The table's first row: ahead in the class after the looks and on each list, and not in the other class."""
    both = "both lists"
    return high[both]["after the looks"] >= AHEAD and all(v["odds of 100"] >= AHEAD for k, v in high.items() if k != both) and calm[both]["odds of 100"] < NOT_THERE


def read(picks: pd.DataFrame, pnl: np.ndarray, held: np.ndarray, every: list[tuple], vix: dict[str, float]) -> dict:
    at = picks["date"].map(vix).to_numpy(float)
    if np.isnan(at).any():
        raise RuntimeError(f"{int(np.isnan(at).sum())} trades lie on a day without a VIX")
    months, mine = picks["date"].str[:7].to_numpy(), every.index(eg.SATURDAY)
    lists = {"both lists": np.ones(len(picks), bool), **{k: (picks["list"] == v).to_numpy() for k, v in eg.LISTS.items()}}
    arms: dict[str, dict] = {}
    for arm in ARMS:
        n = every.index(arm)
        arms[eg.label(arm)] = {}
        for name, (low, high) in CLASSES.items():
            inside = (at >= low) & (at < high)
            got = {k: eg.lead(pnl[m & inside, n], held[m & inside, n], pnl[m & inside, mine], held[m & inside, mine], months[m & inside]) for k, m in lists.items()}
            arms[eg.label(arm)][name] = {k: {**v, "after the looks": after_the_looks(v["wrong"])} for k, v in got.items()}
    through = [k for k, v in arms.items() if passes(v[HIGH], v[CALM])]
    return {"trades": len(picks), "in each class": {k: int(((at >= a) & (at < b)).sum()) for k, (a, b) in CLASSES.items()}, "looks": LOOKS, "today's": eg.label(eg.SATURDAY),
            "the answer": f"asked again in whole books: {', '.join(through)}" if through else "the exits are the same at every VIX", "arms": arms}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--paths", type=Path, required=True, help="target_path_2026_12's folder")
    ap.add_argument("--vix", type=Path, required=True, help="old_rules_2026_12's folder")
    ap.add_argument("--part4", type=Path, required=True, help="exit_grid_2026_12's result")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    archive.producer(WHY)                                                      # a changed tree is refused before the trades are followed, not after
    with the_forms():
        every = eg.forms()
        picks, pnl, held = eg.follow(a.paths, lambda m: print(m, flush=True))
    n = same_as_part_four(picks, pnl, held, every, json.loads(a.part4.read_text()))
    out = {"arms the same as in part 4, all trades together": n, **read(picks, pnl, held, every, vix_by_day(a.vix))}
    archive.write(a.outdir / "exits_by_vix.json", out, why=WHY)
    print("exits_by_vix.json written:", out["the answer"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
