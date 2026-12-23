"""The odds and the risk of a change, from runs already stored (Niclas 2026-12-23: "marknaden kan aldrig bli helt säker. Det hela
hänger alltid på vilken risk vi vill ta med oddsen vi har. Testa först, visa ärliga odds och risk, sedan fatta beslut").

    from backend.backtest import odds_2026_12 as od
    od.of_trades(cell, looked_at=2)                      # a mean per trade with its month draws (wider_history.mean_ci, split_ci)
    od.of_books(runs, "with it", "without")              # whole books, paired by window and draw: {window: [{"arm", "draw", "days", "returns"}]}
    od.tail(pnl)                                         # what the worst trades cost

The odds are out of 100 and count whole months drawn with replacement, 4,000 times: how often the change comes out ahead. They
say what the history says, not what the next year will do, and they inherit its lean (today's roster).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.backtest import profit_metrics as pm
from backend.backtest import wider_history_2026_12 as wh

YEAR = 252
AHEAD_AFTER = {"6 months": 6, "12 months": 12, "36 months": 36}
LOWER = 5                       # the lower end is the draw that one in twenty falls under
SAME = 1e-9                     # a lead a year no larger than this is one book against itself, rounded: it is never "ahead"


def of_trades(cell: dict, looked_at: int = 1) -> dict:
    """The odds that the mean trade is better at all, alone and as one of `looked_at` looks (Bonferroni, the plain form of what the
    verdicts do), what it gains, and the lower end."""
    wrong = cell["p_better"]
    return {"odds of 100": round(100 * (1 - wrong)), "of the looks taken together": round(100 * max(0.0, 1 - looked_at * wrong)),
            "gain a trade": cell["mean"], "lower end": cell["mean"] - 1.645 * cell["se"], "n": cell["n"]}


def _daily_lead(runs: dict[str, list[dict]], arm: str, base: str) -> pd.DataFrame:
    """Per session and window the change's lead in log return, the mean over the draws, and each side's own mean return."""
    out = []
    for w, rows in runs.items():
        by = {(r["arm"], r["draw"]): r for r in rows}
        draws = sorted(d for a, d in by if a == arm and (base, d) in by)
        if not draws:
            raise ValueError(f"{w}: no draw holds both {arm!r} and {base!r}")
        a, b = (np.array([by[side, d]["returns"] for d in draws], float) for side in (arm, base))
        out.append(pd.DataFrame({"window": w, "date": by[arm, draws[0]]["days"][-a.shape[1]:], "lead": (np.log1p(a) - np.log1p(b)).mean(axis=0),
                                 "with": a.mean(axis=0), "without": b.mean(axis=0)}))
    return pd.concat(out, ignore_index=True)


def _drawn(x: np.ndarray, months: np.ndarray, n_months: int | None = None) -> np.ndarray:
    """The mean over whole months drawn with replacement; `n_months`: as many months a draw, for a horizon."""
    codes = pd.factorize(months)[0]
    s, n = np.bincount(codes, x), np.bincount(codes)
    k = len(s)
    rng = np.random.default_rng(wh.SEED)
    pick = rng.integers(0, k, (wh.DRAWS, n_months or k))
    return s[pick].sum(axis=1) / n[pick].sum(axis=1)


def of_books(runs: dict[str, list[dict]], arm: str, base: str) -> dict:
    """The change's book against the same book without it: the odds that a year is better, plain and with both books swinging as much,
    what a year gains, what it costs if it is one of the bad draws, how often it leads after half a year to three years, and the falls."""
    d = _daily_lead(runs, arm, base)
    months = (d["window"] + d["date"].str[:7]).to_numpy()
    lead = d["lead"].to_numpy(float)
    even = np.log1p(d["with"] * d["without"].std() / d["with"].std()) - np.log1p(d["without"])
    drawn, level = _drawn(lead, months) * YEAR, _drawn(even.to_numpy(float), months) * YEAR
    falls = {w: [float(np.mean([pm.max_drawdown(pd.Series(r["returns"])) for r in rows if r["arm"] == side])) for side in (arm, base)] for w, rows in runs.items()}
    worst = max(falls, key=lambda w: falls[w][0] - falls[w][1])
    by_month = pd.Series(lead).groupby(months).sum()
    return {"odds of 100 a year is better": round(100 * float((drawn > SAME).mean())), "the same at an equal swing": round(100 * float((level > SAME).mean())),
            "gain a year": float(lead.mean() * YEAR), "gain a year at an equal swing": float(even.mean() * YEAR), "lower end a year": float(np.percentile(drawn, LOWER)),
            "windows ahead": int(sum(g["lead"].mean() > 0 for _, g in d.groupby("window"))), "windows": len(runs),
            "leads after": {k: round(100 * float((_drawn(lead, months, n) > 0).mean())) for k, n in AHEAD_AFTER.items()},
            "worst month against it": float(by_month.min()), "swing, with and without": [float(d[c].std() * YEAR ** 0.5) for c in ("with", "without")],
            "fall, with and without": [float(np.mean([v[k] for v in falls.values()])) for k in (0, 1)],
            "the window it deepened most": {"window": worst, "with": falls[worst][0], "without": falls[worst][1]}}


def tail(pnl: np.ndarray, share: float = 0.05) -> dict:
    """What the losing side looks like: how many trades lose, what a loser costs, and the mean of the worst twentieth."""
    x = np.sort(np.asarray(pnl, float))
    k = max(1, round(len(x) * share))
    return {"n": len(x), "losers of 100": round(100 * float((x < 0).mean())), "a loser": float(x[x < 0].mean()) if (x < 0).any() else 0.0, "worst twentieth": float(x[:k].mean())}
