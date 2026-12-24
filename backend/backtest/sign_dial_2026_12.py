"""S47: the signs of a fall as a dial: chosen on some years and asked on others.

    venv/bin/python -m backend.backtest.sign_dial_2026_12 OUTDIR --falls S41DIR          # sign_dial.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-s47-the-signs-as-a-dial-chosen-on-some-falls-and-asked-on-
others-preregistration.md. S41DIR is falls_2026_12's: its signs and demo's books as on Saturday. A rule scales the book's own days, and what
it moves costs; a real book comes back in more slowly than that, so this is the kind side.
"""
from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import conditions_2026_12 as co
from backend.backtest import falls_2026_12 as fa
from backend.backtest import halt_2026_12 as ht
from backend.backtest import odds_2026_12 as od
from backend.backtest import profit_metrics as pm
from backend.backtest import real_book_2026_12 as rb
from backend.backtest import saturday_2026_12 as sa
from backend.backtest import wide_2026_12 as wd
from backend.backtest import wider_history_2026_12 as wh

WHY = "raw/notes/2026-12/2026-12-24-apex-s47-the-signs-as-a-dial-chosen-on-some-falls-and-asked-on-others-preregistration.md"
PARTS_ON = [0.3333333, 0.5, 0.6666666]       # of the signs known that day
IN_A_ROW = [1, 3, 5]                         # sessions it is on before the money goes out
OFF_FOR = [1, 5, 10]                         # and off before it comes back
LEFT_IN = [0.0, 0.5]                         # of the book
COST = 0.001                                 # of what is moved
DEAREST = 0.005                              # a year, what the careful choice may cost where it is made
OFF_WORST = 0.03                             # and must take off the worst window's fall where it is asked
SURE = 80                                    # odds of 100
CAREFUL, GREEDY = "the careful choice", "the greedy choice"
UNDER = "half of them while SPY is under its average"


# ── the rules ─────────────────────────────────────────────────────────────────

def states(signs: pd.DataFrame, under: set[str]) -> dict[str, np.ndarray]:
    """What can be on, session by session: each sign, a part of those known, half of them under SPY's average. Not known is off."""
    s = signs[list(fa.SIGNS)]
    known, many = s.notna().sum(axis=1).to_numpy(), s.sum(axis=1).to_numpy()
    out = {c: (s[c] == 1.0).to_numpy() for c in s}
    out |= {f"{p:.0%} of them": (known > 0) & (many >= p * known) for p in PARTS_ON}
    return {**out, UNDER: out[f"{PARTS_ON[1]:.0%} of them"] & np.array([d in under for d in s.index])}


def share(on: np.ndarray, first: int, back: int, left: float) -> np.ndarray:
    """The part of the book that is in, a session each."""
    out, away, ons, offs = np.ones(len(on)), False, 0, 0
    for k, x in enumerate(on):
        ons, offs = (ons + 1, 0) if x else (0, offs + 1)
        away = ons >= first if not away else offs < back
        out[k] = left if away else 1.0
    return out


def rules(signs: pd.DataFrame, under: set[str]) -> dict[str, pd.Series]:
    return {f"{name}, {n} in a row, back after {m}, {left:.0%} left in": pd.Series(share(on, n, m, left), index=signs.index)
            for (name, on), n, m, left in itertools.product(states(signs, under).items(), IN_A_ROW, OFF_FOR, LEFT_IN)}


def steered(row: dict, part: pd.Series) -> list[float]:
    """The book's days with only that part of it in, less what the moves cost."""
    days = row["days"][-len(row["returns"]):]
    p = part.reindex(days).fillna(1.0).to_numpy(float)
    return (np.asarray(row["returns"], float) * p - COST * row["invested"] * np.abs(np.diff(np.r_[1.0, p]))).tolist()


# ── where it is chosen, and where it is asked ─────────────────────────────────

def by_years(runs: dict[str, list[dict]]) -> dict[str, list[dict]]:
    """Demo's own books cut into the reading's seven windows of years."""
    out: dict[str, list[dict]] = {}
    for rows in runs.values():
        for r in rows:
            if r["arm"] != sa.TODAY:
                continue
            days = r["days"][-len(r["returns"]):]
            for y, (a, b) in wh.READ.items():
                mine = [k for k, d in enumerate(days) if a <= d[:4] <= b]
                if mine:
                    out.setdefault(y, []).append({"arm": sa.TODAY, "draw": r["draw"], "days": [days[k] for k in mine], "returns": [r["returns"][k] for k in mine], "invested": r["invested"]})
    return dict(sorted(out.items()))


def measured(rows: list[dict], part: pd.Series | None) -> dict:
    """One window under one rule: the mean of the draws' days, the growth and the fall."""
    x = np.array([r["returns"] if part is None else steered(r, part) for r in rows])
    return {"days": x.mean(axis=0), "grown": float(np.log1p(x).mean(axis=0).sum()), "n": x.shape[1], "fall": float(np.mean([pm.max_drawdown(pd.Series(v)) for v in x]))}


def figures(cells: list[dict], base: list[dict]) -> dict:
    """A rule over several windows against the book as it is there."""
    n = sum(c["n"] for c in cells)
    a, b = (np.concatenate([c["days"] for c in x]) for x in (cells, base))
    even = np.log1p(a * b.std() / a.std()) - np.log1p(b) if a.std() else np.full(len(b), -1.0)
    return {"gain a year": sum(c["grown"] - d["grown"] for c, d in zip(cells, base)) / n * od.YEAR, "gain a year at an equal swing": float(even.mean() * od.YEAR),
            "worst window's fall": max(c["fall"] for c in cells), "off the worst window's fall": max(d["fall"] for d in base) - max(c["fall"] for c in cells)}


def choose(table: dict[str, dict[str, dict]], base: dict[str, dict], years: list[str]) -> dict[str, tuple[str, dict]]:
    """{choice: (the rule, how it looked)} on those windows."""
    there = {k: figures([c[y] for y in years], [base[y] for y in years]) for k, c in table.items()}
    cheap = {k: f for k, f in there.items() if f["gain a year"] >= -DEAREST}
    careful = min(cheap or there, key=lambda k: (there[k]["worst window's fall"], -there[k]["gain a year"]))
    greedy = max(there, key=lambda k: there[k]["gain a year at an equal swing"])
    return {CAREFUL: (careful, there[careful]), GREEDY: (greedy, there[greedy])}


def against(runs: dict[str, list[dict]], arm: str) -> dict:
    def worst(a: str) -> float:
        return max(float(np.mean([pm.max_drawdown(pd.Series(r["returns"])) for r in rows if r["arm"] == a])) for rows in runs.values())
    o = od.of_books(runs, arm, sa.TODAY)
    keep = ("odds of 100 a year is better", "the same at an equal swing", "gain a year", "gain a year at an equal swing", "lower end a year", "windows ahead", "windows")
    return {"a year": wd.growth(runs, arm), "a year as it is": wd.growth(runs, sa.TODAY), **{k: o[k] for k in keep}, "worst window's fall": worst(arm), "off the worst window's fall": worst(sa.TODAY) - worst(arm)}


def in_the_falls(runs: dict[str, list[dict]], found: list[dict]) -> list[dict]:
    """What the book made from each fall's high to its low, as it is and under each choice."""
    out = []
    for f in found:
        row = {"high": f["high"], "low": f["low"], "SPY fell": f["depth"]}
        for arm in (sa.TODAY, CAREFUL, GREEDY):
            by_draw: dict[int, float] = {}
            for rows in runs.values():
                for r in rows:
                    if r["arm"] == arm:
                        x = [v for d, v in zip(r["days"], r["returns"]) if f["high"] < d <= f["low"]]
                        by_draw[r["draw"]] = (1 + by_draw.get(r["draw"], 0.0)) * float(np.prod(1 + np.array(x))) - 1
            row[arm] = float(np.mean(list(by_draw.values())))
        out.append(row)
    return out


def answer(asked: dict) -> str:
    careful, greedy = asked[CAREFUL], asked[GREEDY]
    if careful["gain a year"] >= -DEAREST and careful["off the worst window's fall"] >= OFF_WORST:
        return "the careful choice: a whole book of its own"
    if greedy["the same at an equal swing"] >= SURE:
        return "the greedy choice: a whole book of its own"
    return "the balance cannot be tuned from these signs: how much is out is the only dial"


def read(ours: dict[str, list[dict]], index: dict[str, list[dict]], signs: pd.DataFrame, under: set[str], found: list[dict]) -> dict:
    books, every = by_years(ours), rules(signs, under)
    base = {y: measured(rows, None) for y, rows in books.items()}
    table = {k: {y: measured(rows, p) for y, rows in books.items()} for k, p in every.items()}
    asked, chosen = {y: list(rows) for y, rows in books.items()}, {}
    for y, rows in books.items():
        chosen[y] = choose(table, base, [x for x in books if x != y])
        for name, (rule, _) in chosen[y].items():
            asked[y] = asked[y] + [{**r, "arm": name, "returns": steered(r, every[rule])} for r in rows]
    final = choose(table, base, list(books))
    others = {}
    for w, rows in index.items():
        mine = [r for r in rows if r["arm"] == sa.TODAY]
        others[w] = mine + [{**r, "arm": name, "returns": steered(r, every[rule])} for r in mine for name, (rule, _) in final.items()]
    where_asked = {k: against(asked, k) for k in (CAREFUL, GREEDY)}
    ahead = [figures(list(c.values()), list(base.values()))["gain a year at an equal swing"] for c in table.values()]
    return {"the answer": answer(where_asked), "rules": len(every), "asked where it was not chosen": where_asked, "chosen without each window": {y: {k: {"rule": r, "there": f} for k, (r, f) in c.items()} for y, c in chosen.items()},
            "chosen on every window": {k: {"rule": r, "there": f, "on the index": against(others, k)} for k, (r, f) in final.items()}, "of all rules, ahead at an equal swing over every window": float(np.mean([v > 0 for v in ahead])),
            "through each fall": in_the_falls(asked, found)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--falls", type=Path, required=True, help="S41's folder")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    ours, one = sa.stored_books(a.falls, "falls", sa.WINDOWS[sa.OURS])
    index, two = sa.stored_books(a.falls, "falls", sa.WINDOWS[sa.INDEX])
    if one != two:
        raise ValueError(f"our list was run at {one}, the index at {two}")
    under = {d for w in wh.RUNS for d in co.closed_market_days(rb._prepare(w, a.outdir))}
    found = [f for f in fa.falls(ht.spy_closes(a.outdir)) if f["low"] >= wh.RUNS["OLD1"][0]]
    archive.write(a.outdir / "sign_dial.json", {"the books were run at": one, **read(ours, index, pd.read_parquet(a.falls / "signs.parquet"), under, found)}, why=WHY)
    print("sign_dial.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
