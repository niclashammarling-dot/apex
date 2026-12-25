"""Does the sentiment score choose names? Every answer the two books have stored since May, passed or stopped, beside what the name did.

    venv/bin/python -m backend.backtest.sentiment_answers_2026_12 OUT.json [--db data/apex.db] [--end 2026-12-24]

Written before the run: vault raw/notes/2026-12/2026-12-25-apex-s9-does-the-sentiment-score-choose-names-preregistration.md. The first answer a
name and day (the books share an answer for an hour), a trade from that day's close with live's exits (the monthly read's simulator) and the
plain change over five and ten sessions, each less the mean of the day's other answers. Odds: of 100 draws of whole weeks. Reads the
database mode=ro.
"""
from __future__ import annotations

import argparse
import functools
import sqlite3
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive

ROOT = Path(__file__).resolve().parents[2]
WHY = "raw/notes/2026-12/2026-12-25-apex-s9-does-the-sentiment-score-choose-names-preregistration.md"
LINES = {"demo": 0.3, "live": 0.1}          # l4_sentiment_grok_min in each book
MEASURES = ("trade", "five", "ten")
DRAWS = 10_000
SEED = 20261225


def answers(con: sqlite3.Connection) -> pd.DataFrame:
    """The first answer of each name and day in either book: ticker, d, score, certainty."""
    sql = " UNION ALL ".join(f"SELECT ticker, timestamp, l4_sentiment_score AS score, l4_sentiment_conviction AS certainty FROM {t} "
                             "WHERE l4_sentiment_score IS NOT NULL" for t in ("live_gate_history", "demo_gate_history"))
    a = pd.read_sql(sql, con).sort_values("timestamp")
    a["d"] = a.timestamp.str[:10]
    return a.drop_duplicates(["ticker", "d"]).drop(columns="timestamp").reset_index(drop=True)


def between_names(a: pd.DataFrame) -> dict:
    """How much of the scores' spread is the name's own level, and what names dealt at random over the same answers would show."""
    total = ((a.score - a.score.mean()) ** 2).sum()
    level = a.groupby("ticker").score.transform("mean")
    return {"share": float(((level - a.score.mean()) ** 2).sum() / total), "by chance": float((a.ticker.nunique() - 1) / (len(a) - 1))}


def outcomes(a: pd.DataFrame, P: dict, pre: dict, exits: dict, simulate) -> pd.DataFrame:
    """`a` with each answer's trade and plain changes, less the mean of the day's other answers; a day with one answer says nothing."""
    days, names, close = {d: k for k, d in enumerate(P["days"])}, {t: k for k, t in enumerate(P["tickers"])}, P["close"].to_numpy()
    rows = []
    for r in a.itertuples():
        i, j = days.get(r.d), names.get(r.ticker)
        if i is None or j is None or not np.isfinite(close[i, j]) or i + 5 >= len(days):
            continue
        rows.append({"ticker": r.ticker, "d": r.d, "score": r.score, "certainty": r.certainty, "trade": simulate(P, pre, i, j, exits)["pnl"],
                     "five": close[i + 5, j] / close[i, j] - 1, "ten": close[i + 10, j] / close[i, j] - 1 if i + 10 < len(days) else np.nan})
    m = pd.DataFrame(rows)
    for k in MEASURES:
        g = m.groupby("d")[k]
        others = (g.transform("sum") - m[k].fillna(0)) / (g.transform("count") - m[k].notna())
        m[k] = 100 * (m[k] - others.where(np.isfinite(others)))
    return m


def difference(m: pd.DataFrame, yes: pd.Series, k: str) -> float:
    return float(m.loc[yes, k].mean() - m.loc[~yes, k].mean()) if m.loc[yes, k].any() and m.loc[~yes, k].any() else np.nan


def scale(m: pd.DataFrame, by: str, k: str) -> float:
    x = m[[by, k]].dropna()
    return float(x[by].rank().corr(x[k].rank())) if x[by].nunique() > 1 else np.nan


def odds(m: pd.DataFrame, figure, rng: np.random.Generator, draws: int) -> dict:
    """`figure` on the answers, and how many of 100 draws of whole weeks give it over zero."""
    week = pd.to_datetime(m.d).dt.strftime("%G-%V").to_numpy()
    rows_of = [np.flatnonzero(week == w) for w in np.unique(week)]
    got = []
    for _ in range(draws):
        x = m.iloc[np.concatenate([rows_of[k] for k in rng.integers(len(rows_of), size=len(rows_of))])]
        got.append(figure(x))
    got = np.array([g for g in got if np.isfinite(g)])
    if not len(got):
        return {"figure": None, "of 100": None, "one in twenty": None}                      # one group alone, or a score that never moves
    return {"figure": figure(m), "of 100": round(100 * float((got > 0).mean())), "one in twenty": [float(np.quantile(got, q)) for q in (0.05, 0.95)]}


def read(m: pd.DataFrame, rng: np.random.Generator, draws: int = DRAWS) -> dict:
    level = m.groupby("ticker").score.transform("mean")
    m = m.assign(level=level, change=m.score - level)
    out = {"answers": len(m), "names": int(m.ticker.nunique()), "days": int(m.d.nunique()), "weeks": int(pd.to_datetime(m.d).dt.strftime("%G-%V").nunique())}
    for k in MEASURES:
        rows = {f"over {book}'s line": odds(m, lambda x, v=v: difference(x, x.score > v, k), rng, draws) for book, v in LINES.items()}
        rows |= {name: odds(m, lambda x, by=by: scale(x, by, k), rng, draws) for name, by in (("the score", "score"), ("the name's level", "level"), ("its change", "change"))}
        sure = m[m.certainty.isin(["high", "medium"])]
        rows["certain against half certain"] = odds(sure, lambda x: difference(x, x.certainty == "high", k), rng, draws)
        out[k] = rows
    out["groups"] = {name: {"n": int(on.sum()), "names": int(m[on].ticker.nunique()), **{k: float(m.loc[on, k].mean()) for k in MEASURES}} for name, on in
                     (("to 0.1", m.score <= 0.1), ("0.1 to 0.3", m.score.between(0.1, 0.3, inclusive="right")), ("0.3 to 0.6", m.score.between(0.3, 0.6, inclusive="right")), ("over 0.6", m.score > 0.6))}
    return out


def dealt(m: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """The control: the day's scores dealt out among the day's names."""
    x = m.copy()
    for _, on in x.groupby("d").groups.items():
        k = rng.permutation(len(on))
        x.loc[on, ["score", "certainty"]] = x.loc[on, ["score", "certainty"]].to_numpy()[k]
    return x.astype({"score": float})


def control(m: pd.DataFrame, rng: np.random.Generator, rounds: int = 200) -> dict:
    """How often a dealt score leads as clearly as the real one, on the primary figure."""
    real = difference(m, m.score > LINES["demo"], "trade")
    got = [difference(x, x.score > LINES["demo"], "trade") for x in (dealt(m, rng) for _ in range(rounds))]
    return {"dealt scores, mean": float(np.mean(got)), "dealt scores as high as the real one, of 100": round(100 * float(np.mean(np.array(got) >= real)))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--db", type=Path, default=ROOT / "data/apex.db")
    ap.add_argument("--end", default="latest")
    ap.add_argument("--draws", type=int, default=DRAWS)
    a = ap.parse_args(argv)
    import backend.backtest.engine_fast as ef
    import backend.backtest.ladder_2026_10 as ld
    from backend.backtest.rejected_candidates_2026_10 import EXIT, dated_window
    ef._trading_days_count = functools.lru_cache(maxsize=None)(ef._trading_days_count)
    pre = dated_window(a.end)
    P = ld.panels(pre)
    con = sqlite3.connect(f"file:{a.db}?mode=ro", uri=True)
    asked = answers(con)
    m = outcomes(asked, P, pre, EXIT, ld._simulate)
    rng = np.random.default_rng(SEED)
    result = {"asked": len(asked), "between names": between_names(asked), "exits": EXIT, "prices to": P["days"][-1],
              "all": read(m, rng, a.draws), "without MRNA": read(m[m.ticker != "MRNA"].reset_index(drop=True), rng, a.draws), "control": control(m, rng)}
    archive.write(a.out, result, why=WHY)
    for part in ("all", "without MRNA"):
        print(part, {k: v for k, v in result[part].items() if not isinstance(v, dict)}, result[part]["groups"])
        for k in MEASURES:
            for name, v in result[part][k].items():
                if v["figure"] is None:
                    print(f"  {k:6} {name:30} nothing to ask")
                    continue
                print(f"  {k:6} {name:30} {v['figure']:+.2f}  {v['of 100']:3d} of 100  {v['one in twenty'][0]:+.2f} to {v['one in twenty'][1]:+.2f}")
    print(result["between names"], result["control"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
