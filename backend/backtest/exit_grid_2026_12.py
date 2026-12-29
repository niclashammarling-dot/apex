"""M2, part 4: every number of the exits at once on real five-minute prices, chosen on one part of the trades and asked on another.

    venv/bin/python -m backend.backtest.exit_grid_2026_12 OUTDIR --paths PATHDIR          # exit_grid.json

Pre-registered before this file was written: vault raw/notes/2026-12/2026-12-24-apex-m2-part-4-the-exits-on-real-prices-every-number-at-once-
preregistration.md. PATHDIR is target_path_2026_12's (part 3): its trades and their five-minute bars. A trade is followed as live runs it
(lock_path_2026_12.replay); here all 3,150 forms at once, and Saturday's must give replay's own end trade by trade.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive
from backend.backtest import odds_2026_12 as od
from backend.backtest import target_path_2026_12 as tp
from backend.backtest import wider_history_2026_12 as wh
from backend.backtest.exit_rules import STOP_SLIP_GAP_PCT, STOP_SLIP_INTRADAY_PCT

WHY = "raw/notes/2026-12/2026-12-24-apex-m2-part-4-the-exits-on-real-prices-every-number-at-once-preregistration.md"
TARGETS = [0.05, 0.06, 0.07, 0.08, 0.10]     # and none
STOPS = [0.05, 0.06, 0.08, 0.10, 0.12]       # under what was paid
FROM = [0.03, 0.04, 0.05, 0.06]              # the profit the lock begins at
UNDER = [0.005, 0.010, 0.015, 0.020, 0.030]  # and how far under the highest it sells
HOLDS = [5, 10, 15, 20, 25]                  # sessions
COST = 0.0005                                # of a position, a trade (estimated)
CHANGE = 1                                   # sessions the money waits between two trades
AHEAD = 80                                   # odds of 100
OF_FOUR = 3
LAST_EARLY = "2021"                          # the last year of the early part
LOCKS = [(a, b) for a in FROM for b in UNDER]
DEMOS = [0.06, 0.08, [0.04, 0.01], 25]       # its form from 2026-12-26: target, stop, lock, sessions
SATURDAY = (DEMOS[0], DEMOS[1], tuple(DEMOS[2]), DEMOS[3])
LISTS = {"our own list": tp.OURS, "the index outside our list": tp.INDEX}


def forms() -> list[tuple]:
    """(target, stop, lock, hold); None where there is no target or no lock."""
    return [(t, s, k, h) for t in (*TARGETS, None) for s in STOPS for k in (*LOCKS, None) for h in HOLDS]


def label(f: tuple) -> str:
    t, s, k, h = f
    return f"target {f'{t:.0%}' if t else 'none'}, stop {s:.0%}, lock {f'{k[0]:.0%} less {k[1]:.1%}' if k else 'none'}, {h} sessions"


# ── a trade under every form ──────────────────────────────────────────────────

def every_end(bars: np.ndarray, session: np.ndarray, first: np.ndarray, entry: float) -> tuple[np.ndarray, np.ndarray]:
    """(what it made, the session it ended), each targets x stops x locks x holds. `bars`: open, high, low, close from the session after the
    purchase; `session`: 1, 2, … ; `first`: the day's first bar. The stop is asked before the target within a bar, as replay does."""
    o, h, low, c = bars.T
    n = len(c)
    peak = np.maximum.accumulate(np.r_[entry, c[:-1]])
    fixed = entry * (1 - np.array(STOPS))[:, None]
    level = np.stack([np.where(peak >= entry * (1 + a), np.maximum(fixed, peak * (1 - b)), fixed) for a, b in LOCKS] + [np.broadcast_to(fixed, (len(STOPS), n))], axis=1)      # stops x locks x bars
    hit = (o <= level) | (low <= level)
    at = np.where(hit.any(axis=2), hit.argmax(axis=2), n)                                          # stops x locks
    k = np.minimum(at, n - 1)
    stop = np.take_along_axis(level, k[..., None], axis=2)[..., 0]
    gap = o[k] <= stop
    sold = np.maximum(np.where(gap, o[k], stop) * (1 - np.where(gap & first[k], STOP_SLIP_GAP_PCT, STOP_SLIP_INTRADAY_PCT)), low[k])
    goals = np.array([entry * (1 + t) for t in TARGETS] + [np.inf])
    met = h[None, :] >= goals[:, None]
    there = np.where(met.any(axis=1), met.argmax(axis=1), n)                                       # targets
    j = np.minimum(there, n - 1)
    taken = np.maximum(o[j], np.where(np.isfinite(goals), goals, 0.0))
    last = np.searchsorted(session, HOLDS, side="right") - 1                                       # holds
    T, S, L, H = len(goals), len(STOPS), len(LOCKS) + 1, len(HOLDS)
    a, b, e = np.broadcast_to(at[None, :, :, None], (T, S, L, H)), np.broadcast_to(there[:, None, None, None], (T, S, L, H)), np.broadcast_to(last, (T, S, L, H))
    by_stop, by_target = (a <= b) & (a <= e), (b < a) & (b <= e)
    price = np.where(by_stop, sold[None, :, :, None], np.where(by_target, taken[:, None, None, None], c[e]))
    end = session[np.where(by_stop, a, np.where(by_target, b, e)).clip(0, n - 1)]
    return price / entry - 1, end


def of_trade(rows: pd.DataFrame, date: str, days: list[str], at: dict[str, int]) -> tuple[np.ndarray, np.ndarray] | None:
    """A stored trade's bars under every form; None by target_path_2026_12.followed's own rule: its first day not whole, or nothing after."""
    day = rows["at"].str[:10].to_numpy()
    own = day == date
    if own.sum() < tp.FEW_BARS and not (own.sum() >= tp.FEW_BARS // 2 and rows["at"].to_numpy()[own][-1][11:] == "12:55"):
        return None
    k = at[date]
    after = (day > date) & (day <= days[k + max(HOLDS)])
    if not (after & (day <= days[k + min(HOLDS)])).any():
        return None
    d = day[after]
    session = np.array([at[x] - k for x in d])
    v = rows[["open", "high", "low", "close"]].to_numpy(float)
    return every_end(v[after], session, np.r_[True, d[1:] != d[:-1]], float(v[own][-1, 3]))


def follow(paths: Path, log) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """(the trades, what each made and how long it lasted: trades x forms), and the control: Saturday's form is replay's own, every trade."""
    picks, days, model = pd.read_parquet(paths / "picks.parquet"), tp.sessions(), pd.read_parquet(paths / "model.parquet")
    known = set(model["trade"]) - set(model.loc[model["reason"] == "END", "trade"])
    at, kept, pnl, held, apart = {d: n for n, d in enumerate(days)}, [], [], [], 0
    mine = forms().index(SATURDAY)
    for f in sorted(paths.glob("bars_*.parquet")):
        for n, g in pd.read_parquet(f).groupby("trade", sort=False):
            if n not in known or (got := of_trade(g, picks.loc[n, "date"], days, at)) is None:
                continue
            same = tp.followed(list(g[["at", "open", "high", "low", "close"]].itertuples(index=False, name=None)), picks.loc[n, "date"], days, {"it": (SATURDAY[0], SATURDAY[3])})["it"]
            x, e = (v.reshape(-1) for v in got)
            apart += abs(x[mine] - same[0]) > od.SAME or e[mine] != same[2]
            kept.append(n)
            pnl.append(x.astype(np.float32))
            held.append(e.astype(np.int8))
        log(f"{f.name}: {len(kept)} trades")
    if apart:
        raise RuntimeError(f"Saturday's form ends otherwise than replay in {apart} trades")
    return picks.loc[kept].reset_index(drop=True), np.stack(pnl), np.stack(held)


# ── what a day of tied-up money earns ─────────────────────────────────────────

def a_day(pnl: np.ndarray, held: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(what a day earns after the cost, how much it swings), a form each."""
    x, d = pnl.astype(float) - COST, held.astype(float) + CHANGE
    return x.sum(axis=0) / d.sum(axis=0), np.sqrt(((x - x.mean(axis=0)) ** 2).sum(axis=0) / d.sum(axis=0))


def level(pnl: np.ndarray, held: np.ndarray, mine: int) -> np.ndarray:
    """What a day earns when every form swings as Saturday's."""
    r, s = a_day(pnl, held)
    return r * s[mine] / np.maximum(s, 1e-12)


def lead(pnl: np.ndarray, held: np.ndarray, base_pnl: np.ndarray, base_held: np.ndarray, months: np.ndarray) -> dict:
    """One form less Saturday's, a day held at an equal swing, whole months drawn."""
    codes, W = wh.month_draws(months)

    def side(x: np.ndarray, h: np.ndarray, w: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        x, h = x.astype(float) - COST, h.astype(float) + CHANGE
        s, q, d, n = (w @ np.bincount(codes, v, W.shape[1]) for v in (x, x * x, h, np.ones(len(x))))
        return s / d, np.sqrt(np.maximum(q - s * s / n, 0.0) / d)

    def lead_of(w: np.ndarray) -> np.ndarray:
        (r, s), (r0, s0) = side(pnl, held, w), side(base_pnl, base_held, w)
        return r * s0 / s - r0
    drawn, now = lead_of(W), float(lead_of(np.ones((1, W.shape[1])))[0])
    (r, _), (r0, _) = side(pnl, held, np.ones((1, W.shape[1]))), side(base_pnl, base_held, np.ones((1, W.shape[1])))
    return {"odds of 100": round(100 * float((drawn > 0).mean())), "wrong": float((drawn <= 0).mean()), "a day held, more at an equal swing": now, "lower end": float(np.percentile(drawn, od.LOWER)), "ci95": [float(v) for v in np.percentile(drawn, [2.5, 97.5])],
            "a day held": float(r[0]), "a day held, Saturday's": float(r0[0]), "a trade": float(pnl.mean()), "a trade, Saturday's": float(base_pnl.mean()), "sessions held": float(held.mean()),
            "worst twentieth": od.tail(pnl.astype(float))["worst twentieth"], "worst twentieth, Saturday's": od.tail(base_pnl.astype(float))["worst twentieth"], "trades": len(pnl)}


# ── the read ──────────────────────────────────────────────────────────────────

def parts(picks: pd.DataFrame) -> dict[str, tuple[np.ndarray, np.ndarray]]:
    """The four ways: (where it is chosen, where it is asked)."""
    ours, early = (picks["list"] == tp.OURS).to_numpy(), (picks["date"].str[:4] <= LAST_EARLY).to_numpy()
    return {"chosen on our own list, asked on the index": (ours, ~ours), "chosen on the index, asked on our own list": (~ours, ours),
            f"chosen to {LAST_EARLY}, asked after": (early, ~early), f"chosen after {LAST_EARLY}, asked to it": (~early, early)}


def by_itself(picks: pd.DataFrame, pnl: np.ndarray, held: np.ndarray, mine: int, months: np.ndarray) -> dict:
    """Each number by itself with the others as on Saturday, on each list."""
    every, out = forms(), {}
    where = {"both lists": np.ones(len(picks), bool), **{k: (picks["list"] == v).to_numpy() for k, v in LISTS.items()}}
    for i, name in enumerate(("target", "stop", "lock", "sessions")):
        same = [n for n, f in enumerate(every) if all(f[j] == SATURDAY[j] for j in range(4) if j != i)]
        out[name] = {label(every[n]): {w: lead(pnl[m, n], held[m, n], pnl[m, mine], held[m, mine], months[m]) for w, m in where.items()} for n in same if n != mine}
    return out


def answer(ways: dict) -> str:
    odds = [w["asked"]["odds of 100"] for w in ways.values()]
    ahead = sum(v >= AHEAD for v in odds) >= OF_FOUR and all(w["asked"]["a day held, more at an equal swing"] >= 0 for w in ways.values())
    return "put to him for demo" if ahead else "the exits stand on a plateau on real prices too: left alone until the unread quarter"


def read(paths: Path, log) -> dict:
    picks, pnl, held = follow(paths, log)
    every, months = forms(), picks["date"].str[:7].to_numpy()
    mine, ways = every.index(SATURDAY), {}
    for name, (a, b) in parts(picks).items():
        there = level(pnl[a], held[a], mine)
        best, asked = int(there.argmax()), level(pnl[b], held[b], mine)
        two = (lead(pnl[m, best], held[m, best], pnl[m, mine], held[m, mine], months[m]) for m in (a, b))
        ways[name] = {"the best": label(every[best]), "where it was chosen": next(two), "asked": next(two), "Saturday's place where it was chosen, of all": int((there > there[mine]).sum()) + 1,
                      "Saturday's place where it is asked": int((asked > asked[mine]).sum()) + 1, "the best one's place where it is asked": int((asked > asked[best]).sum()) + 1}
    return {"trades": len(picks), "forms": len(every), "the answer": answer(ways), "Saturday's": label(SATURDAY), "chosen and asked": ways, "each number by itself": by_itself(picks, pnl, held, mine, months)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--paths", type=Path, required=True, help="target_path_2026_12's folder")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    archive.producer(WHY)                                                      # a changed tree is refused before the trades are followed, not after
    archive.write(a.outdir / "exit_grid.json", read(a.paths, lambda m: print(m, flush=True)), why=WHY)
    print("exit_grid.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
