"""The regime layer's alternatives, the score's parts, the exits as one package, and the whole book at 10 % drawdown
(Niclas 2026-12-22: "Hypotesen är då att stänga av regimlagret, alternativt modifiera allokeringen eller inträden/golv"; "Det är
flera signaler - går de att separera och testa individuellt?"; "Även små förbättringar gör skillnad"; "runt 10% just nu").

    venv/bin/python -u -m backend.backtest.conditions_2026_12 OUTDIR --values [--windows OLD1,...]  # the layer's and the score's values
    venv/bin/python -m backend.backtest.conditions_2026_12 OUTDIR --control                         # planted effects, before the read
    venv/bin/python -u -m backend.backtest.conditions_2026_12 OUTDIR --package [--workers 3]         # cell S
    venv/bin/python -u -m backend.backtest.conditions_2026_12 OUTDIR --book [--workers 3]            # cell B
    venv/bin/python -u -m backend.backtest.conditions_2026_12 OUTDIR --book-lock [--workers 3]       # its lock as cell P found it
    venv/bin/python -u -m backend.backtest.conditions_2026_12 OUTDIR --stop [--workers 3]            # cell D
    venv/bin/python -m backend.backtest.conditions_2026_12 OUTDIR --read                             # conditions.json

Pre-registered before any run: vault raw/notes/2026-12/2026-12-22-apex-improvement-and-noise-defined-five-cells-preregistration.md,
cells R, F, S, B and D. The trades are the stored rows of wider_history_2026_12.py; no price is fetched.
"""
from __future__ import annotations

import argparse
import json
import pickle
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import wider_history_2026_12 as wh
from backend.backtest.lock_path_2026_12 import MODELS, PREREG, ROWS, sells_the_same_day

LOOSER = 0.25                                # a lower floor on the adjusted score; today's is 0.37 (ALLOCATION_ENTRY_THRESHOLD)
TIGHTER = 0.50                               # and a higher
TOP = 3                                      # the highest, and the lowest, adjusted scores
RISING = 5                                   # sessions back for "the posterior is higher than"
OWN_AVERAGE = 50                             # sessions in the fund's own average, as the market lock's
LONG_LOOK = 126                              # sessions of the fund's longer return: half a year
FIFTH = 0.2
DAY_NAMES = 10                               # names on a day for its fifths to be read
OWN_YEAR = 252                               # sessions a name's part is placed among
PARTS = ("momentum", "volume", "trend", "relative strength", "fund factor")
KEYS = {"stop": {"stop 6 %": {"sl": 0.06}, "stop 10 %": {"sl": 0.10}},
        "target": {"target 4 %": {"tp": 0.04}, "target 8 %": {"tp": 0.08}, "target 12 %": {"tp": 0.12}, "no target": {"tp": wh.NONE}},
        "lock": {"no lock": {"pl": None}, "lock 4/2 %": {"pl": [0.04, 0.02]}},
        "days": {"10 days": {"tdays": 10}, "40 days": {"tdays": 40}}}
STARTS = [0, 4, 8, 12, 16]                   # sessions into the window each whole-book run begins
FALL = 0.10                                  # the deepest fall we accept now (Niclas 2026-12-22)
BRAKE_WINDOWS = 4                            # of six
SWITCHES = ("regime", "lock", "market")
STOPS = [0.06, 0.10]                         # M4's fall of realised equity: today's, and what we accept now
SIZES = [0.15, 0.10]                         # a position's share of the account: today's, and what a 10 % fall asks for
RESET = 21                                   # sessions a halt stands before the stand-in reset

_SHARED: dict = {}


# ── the values each condition reads ───────────────────────────────────────────

def run_values(w: str, outdir: Path, log) -> None:
    """Per day and sector what the regime layer saw the evening before; per day the funds' closes; per name the score's parts."""
    import backend.sector_caps as caps
    from backend.backtest import coverage
    from backend.backtest.engine_fast import build_regime_timeline, precompute
    from backend.backtest.excluded_sectors_2026_12 import only_open
    coverage.CENSUS_DIR = outdir / "coverage"
    seen: list[tuple] = []
    plain = caps.cap_factors

    def recorded(snapshot, stats, prev):
        if prev is not None:
            seen.extend((prev.date, e.sector, e.aggregate_score, e.posterior, e.adjusted_score, e.allocation) for e in prev.leaderboard)
        return plain(snapshot, stats, prev)
    with wh.caches_in(ROWS / "cache" if w in wh.OLD else None):
        with only_open(all_open=True):
            pre = precompute(*wh.RUNS[w])
        caps.cap_factors = recorded
        try:
            timeline = build_regime_timeline(pre)["days"]
        finally:
            caps.cap_factors = plain
    if timeline != pickle.loads((ROWS / f"timeline_{w}.pkl").read_bytes())["days"]:
        raise ValueError(f"{w}: the timeline differs from the one the stored rows were made with")
    leaders = pd.DataFrame(seen, columns=["regime_from", "sector", "aggregate", "posterior", "adjusted", "allocation"]).drop_duplicates(["regime_from", "sector"])
    day_of = pd.DataFrame([(d, v["regime_from"]) for d, v in timeline.items() if v["regime_from"]], columns=["date", "regime_from"])
    day_of.merge(leaders, on="regime_from").to_parquet(outdir / f"leaders_{w}.parquet", index=False)
    funds = {e: pre["raw_data"][e]["Close"] for e in sorted(set(pre["sector_etf"].values())) if e in pre["raw_data"].columns.get_level_values(0)}
    pd.DataFrame(funds).to_parquet(outdir / f"funds_{w}.parquet")
    parts = pd.DataFrame([(d, t, *s["components"]) for (t, d), s in pre["signal_cache"].items()], columns=["date", "ticker", *PARTS])
    names = sorted(parts["ticker"].unique())
    five = pd.DataFrame({t: pre["raw_data"][t]["Close"].dropna().pct_change(5) for t in names})
    five.index = five.index.strftime("%Y-%m-%d")
    long = five.stack().rename("last five sessions").rename_axis(["date", "ticker"]).reset_index()
    parts.merge(long, on=["date", "ticker"], how="left").to_parquet(outdir / f"parts_{w}.parquet", index=False)
    log(f"{w}: {len(day_of)} days of the layer, {len(funds)} funds, {len(parts)} sessions of the score's parts")


def fund_tables(outdir: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Each fund over its own average, and its return over LONG_LOOK sessions, both at the close before the day. The windows
    were fetched apart, so their adjusted levels differ: the series are chained from daily returns."""
    rets = pd.concat([pd.read_parquet(outdir / f"funds_{w}.parquet").pct_change(fill_method=None).iloc[1:] for w in wh.RUNS])
    rets = rets[~rets.index.duplicated(keep="last")].sort_index()
    level = (1 + rets.fillna(0)).cumprod().where(rets.notna().cumsum() > 0)
    above = (level > level.rolling(OWN_AVERAGE).mean()).where(level.rolling(OWN_AVERAGE).count() >= OWN_AVERAGE)
    look = level / level.shift(LONG_LOOK) - 1
    for t in (above, look):
        t.index = t.index.strftime("%Y-%m-%d")
    return above.shift(1), look.shift(1)


# ── cell R: which sectors a rule opens ────────────────────────────────────────

def upper_half(t: pd.DataFrame) -> pd.DataFrame:
    """True over the day's median, None where the value is missing."""
    return t.gt(t.median(axis=1), axis=0).astype(object).where(t.notna())


def rules(leaders: pd.DataFrame, above: pd.DataFrame, look: pd.DataFrame, fund_of: dict[str, str]) -> dict[str, pd.DataFrame]:
    """{rule: days x sectors, True open, False closed, None no opinion}."""
    def table(col: str) -> pd.DataFrame:
        return leaders.pivot(index="date", columns="sector", values=col).sort_index()
    adj, post, agg = table("adjusted"), table("posterior"), table("aggregate")
    rank = adj.rank(axis=1, ascending=False, method="first")

    def of_fund(t: pd.DataFrame) -> pd.DataFrame:
        return pd.DataFrame({s: t.get(fund_of[s]) for s in adj.columns}).reindex(adj.index)
    own, far = of_fund(above).astype(object), of_fund(look).astype(float)
    return {"today's layer": table("allocation") > 0, "looser floor": adj >= LOOSER, "tighter floor": adj >= TIGHTER,
            "the three highest": rank <= TOP, "the three lowest": rank > rank.max(axis=1).iloc[0] - TOP,
            "posterior, upper half": upper_half(post), "sector score, upper half": upper_half(agg),
            "posterior rising": (post > post.shift(RISING)).astype(object).where(post.shift(RISING).notna()),
            "fund over its own average": own.where(own.notna(), None), "fund's half year, upper half": upper_half(far)}


def same_day(e: pd.DataFrame, opened: pd.Series, value: str = "pnl_base") -> pd.Series:
    """Per day the mean trade where the rule is open less the mean where it is closed; days with both only."""
    known = opened.notna()
    g = e.loc[known, [value]].assign(o=opened[known].astype(bool), d=e.loc[known, "date"]).groupby(["d", "o"])[value].mean().unstack()
    return (g[True] - g[False]).dropna() if {True, False} <= set(g.columns) else pd.Series(dtype=float)


def _daily(d: pd.Series) -> dict:
    """A mean over days with the month draws and the seven windows."""
    r = wh.mean_ci(d.to_numpy(float), d.index.str[:7].to_numpy())
    y = d.index.str[:4]
    r["windows"] = {w: float(d[(y >= a) & (y <= b)].mean()) for w, (a, b) in wh.READ.items() if ((y >= a) & (y <= b)).any()}
    return r


def judge(cells: dict[str, dict]) -> dict[str, dict]:
    """The note's four answers over one family: sure, probable, not seen, worse."""
    better, worse = (wh.holm({k: r[p] for k, r in cells.items()}) for p in ("p_better", "p_worse"))
    for k, r in cells.items():
        signs = list(r["windows"].values())
        v = wh.verdict(better[k], worse[k], signs)
        probable = r["mean"] > 0 and sum(s > 0 for s in signs) >= wh.SIGN_WINDOWS
        r.update(p_better_holm=better[k], p_worse_holm=worse[k],
                 answer={"better": "sure", "worse": "worse"}.get(v, "probable" if probable else "not seen"))
    return cells


def population(df: pd.DataFrame, score: bool) -> pd.DataFrame:
    """Sessions the market conditions let through, with a closed trade; `score`: at demo's bar and in the open sectors."""
    from backend.config import EXCLUDED_SECTORS
    d = df[(df["reason_base"] != "END") & df["pnl_base"].notna() & wh.market_ok(df)]
    return d[(d["score"] >= wh.THR) & ~d["sector"].isin(EXCLUDED_SECTORS)] if score else d


def open_on(e: pd.DataFrame, rule: pd.DataFrame) -> pd.Series:
    """The rule's word on each row, None where it has none."""
    s = rule.stack(future_stack=True)
    s.index = s.index.set_names(["date", "sector"])
    return pd.Series(s.reindex(pd.MultiIndex.from_frame(e[["date", "sector"]])).to_numpy(object), index=e.index)


def read_rules(df: pd.DataFrame, outdir: Path) -> dict:
    from backend.ticker_config import get_sectors
    e = population(df, score=True)
    leaders = pd.concat([pd.read_parquet(outdir / f"leaders_{w}.parquet") for w in wh.RUNS], ignore_index=True)
    out = {}
    for k, rule in rules(leaders, *fund_tables(outdir), {s: c["etf"] for s, c in get_sectors().items()}).items():
        o = open_on(e, rule)
        r = _daily(same_day(e, o))
        x = e["pnl_base"] - e["spy_base"]
        r["lets_through"] = {"share": float(o[o.notna()].astype(bool).mean()), "less_spy": float(x[o == True].mean()),
                             "stopped_less_spy": float(x[o == False].mean())}
        out[k] = r
    return judge(out)


# ── cell F: the score's parts ─────────────────────────────────────────────────

def fifths(e: pd.DataFrame, part: str) -> pd.Series:
    """Per day the mean trade in the top fifth of names by the part less the bottom fifth. A part with two values: the
    higher less the lower."""
    d = e[["date", part, "pnl_base"]].dropna()
    if d[part].nunique() <= 2:
        return same_day(d, d[part] == d[part].max())
    n = d.groupby("date")[part].transform("size")
    d = d[n >= DAY_NAMES]
    pct = d.groupby("date")[part].rank(pct=True)
    side = pd.Series(np.where(pct > 1 - FIFTH, True, np.where(pct <= FIFTH, False, None)), index=d.index, dtype=object)
    return same_day(d, side)


def own_places(parts: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    """Beside each part, its place among the same name's last OWN_YEAR sessions, today included: what was known that day."""
    parts = parts.sort_values(["ticker", "date"]).reset_index(drop=True)
    g = parts.groupby("ticker", sort=False)
    return parts.assign(**{f"{p}|place": g[p].transform(lambda s: s.rolling(OWN_YEAR, min_periods=OWN_YEAR // 2).rank(pct=True)) for p in names})


def _two_sided(d: pd.DataFrame, up: pd.Series, x: pd.Series) -> dict:
    r = wh.split_ci(x.to_numpy(float), up.to_numpy(bool), d["date"].str[:7].to_numpy())
    y = d["date"].str[:4]
    r["windows"] = {w: float(x[up & m].mean() - x[~up & m].mean()) for w, (a, b) in wh.READ.items() if (up & (m := (y >= a) & (y <= b))).any() and (~up & m).any()}
    return r


def other_days(e: pd.DataFrame, part: str) -> dict:
    """The same name's days with the part in the upper half of its own last year less its days in the lower. A part with two
    values: its days at the higher less its days at the lower."""
    if e[part].nunique() <= 2:
        d = e[["date", part, "pnl_base"]].dropna()
        return _two_sided(d, d[part] == d[part].max(), d["pnl_base"])
    d = e[["date", f"{part}|place", "pnl_base"]].dropna()
    return _two_sided(d, d[f"{part}|place"] > 0.5, d["pnl_base"])


def other_days_registered(e: pd.DataFrame, part: str) -> dict:
    """The registered form: over the name's middle in the whole window, its mean in the window taken away. It looks ahead: in a
    window whose sum is given, what was earned before a day cannot be earned after it. On random walks it reads about -0.2
    points with nothing there (`control`), so it is kept only to show that."""
    d = e[["date", "ticker", part, "pnl_base"]].dropna().copy()
    d["w"] = pd.cut(d["date"].str[:4].astype(int), [int(a) - 1 for a, _ in wh.READ.values()] + [9999], labels=list(wh.READ))
    g = d.groupby(["ticker", "w"], observed=True)
    x = d["pnl_base"] - g["pnl_base"].transform("mean")
    return _two_sided(d, d[part] == d[part].max() if d[part].nunique() <= 2 else d[part] > g[part].transform("median"), x)


def read_parts(df: pd.DataFrame, outdir: Path) -> dict:
    ref = "last five sessions"
    parts = own_places(pd.concat([pd.read_parquet(outdir / f"parts_{w}.parquet") for w in wh.RUNS], ignore_index=True), [*PARTS, ref])
    e = population(df, score=False)[["date", "ticker", "pnl_base", "score"]]          # the rows' own "trend" is the market's
    e = e.merge(parts, on=["date", "ticker"], how="left", validate="one_to_one")
    if e["momentum"].isna().any():
        raise ValueError(f"{int(e['momentum'].isna().sum())} rows without the score's parts")
    cells = {f"{p}, {how}": _daily(fifths(e, p)) if how == "same day" else other_days(e, p) for p in PARTS for how in ("same day", "other days")}
    out = {"rows": len(e), "parts": judge(cells), "as_registered_other_days": {p: other_days_registered(e, p) for p in (*PARTS, ref)}}
    out["reference"] = {f"{ref}, same day": _daily(fifths(e, ref)), f"{ref}, other days": other_days(e, ref)}
    ranks = e[list(PARTS[:4]) + [ref, "score"]].rank()
    out["rank_correlation"] = {a: {b: round(float(v), 2) for b, v in row.items()} for a, row in ranks.corr().iterrows()}
    return out


# ── cell S: the exits as one package ──────────────────────────────────────────

def gains(ent: pd.DataFrame, arm: str) -> pd.Series:
    """The arm less the base per trade, NaN where either was still open at the end."""
    ok = (ent[f"reason_{arm}"] != "END") & (ent["reason_base"] != "END")
    return (ent[f"pnl_{arm}"] - ent["pnl_base"]).where(ok)


def choose(ent: pd.DataFrame, left_out: str) -> dict[str, str]:
    """For every key the value that did best on the six other windows; a key whose best is the base keeps the base."""
    rest = ent.drop(wh.in_window(ent, left_out).index)
    best = {}
    for key, arms in KEYS.items():
        means = {a: float(gains(rest, a).mean()) for a in arms}
        top = max(means, key=means.get)
        if means[top] > 0:
            best[key] = top
    return best


def package_cfg(chosen: dict[str, str]) -> dict:
    cfg = dict(wh.BASE)
    for key, arm in chosen.items():
        cfg.update(KEYS[key][arm])
    return cfg


def _package_job(job: tuple[dict, list]) -> list[tuple]:
    from backend.backtest.excluded_sectors_2026_12 import polled_peak
    cfg, cells = job
    with polled_peak() as ld:
        return [(i, j, float(r["pnl"]), r["reason"], int(r["hold"])) for i, j in cells
                for r in [ld._simulate(_SHARED["P"], _SHARED["pre"], i, j, cfg)]]


def run_package(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest import ladder_2026_10 as ld
    from backend.backtest.engine_fast import precompute
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    coverage.CENSUS_DIR = outdir / "coverage"
    df = wh.load(ROWS)
    ent = df[df["entry"]]
    chosen = {w: choose(ent, w) for w in wh.READ}
    (outdir / "package_chosen.json").write_text(json.dumps(chosen, indent=1))
    log(f"chosen: {chosen}")
    for run in wh.RUNS:
        path = outdir / f"package_{run}.parquet"
        if path.exists():
            continue
        with wh.caches_in(ROWS / "cache" if run in wh.OLD else None), only_open(all_open=True):
            pre = precompute(*wh.RUNS[run])
            P = ld.panels(pre)
        _SHARED = {"pre": pre, "P": P}
        a, b = wh.RUNS[run]
        e = ent[(ent["date"] >= a) & (ent["date"] <= b)]
        di, dj = {d: i for i, d in enumerate(P["days"])}, {t: j for j, t in enumerate(P["tickers"])}
        rows = []
        for w in wh.READ:
            g = wh.in_window(e, w)
            if not len(g):
                continue
            cells = [(di[d], dj[t]) for d, t in zip(g["date"], g["ticker"])]
            cfg = package_cfg(chosen[w])
            got = {(i, j): r for part in _map(_package_job, [(cfg, cells[k:k + 1500]) for k in range(0, len(cells), 1500)], workers) for i, j, *r in part}
            rows.append(g[["date", "ticker"]].assign(window=w, pnl_package=[got[c][0] for c in cells], reason_package=[got[c][1] for c in cells],
                                                     hold_package=[got[c][2] for c in cells]))
        pd.concat(rows).to_parquet(path, index=False)
        log(f"{run}: {sum(len(r) for r in rows)} trades under the package")


def read_package(df: pd.DataFrame, outdir: Path) -> dict:
    pk = pd.concat([pd.read_parquet(outdir / f"package_{w}.parquet") for w in wh.RUNS], ignore_index=True)
    chosen = json.loads((outdir / "package_chosen.json").read_text())
    e = df[df["entry"]].merge(pk, on=["date", "ticker"], validate="one_to_one")
    e = e[(e["reason_package"] != "END") & (e["reason_base"] != "END")].reset_index(drop=True)
    months = e["date"].str[:7].to_numpy()
    d = e["pnl_package"] - e["pnl_base"]
    out = {"chosen": chosen, "per_trade": wh.mean_ci(d.to_numpy(float), months)}
    out["per_trade"]["windows"] = {w: float(d[e["window"] == w].mean()) for w in wh.READ}
    part_sum = pd.Series(0.0, index=e.index)
    singles: dict[str, float] = {}
    for key in KEYS:
        g = pd.Series(0.0, index=e.index)
        for w, c in chosen.items():
            if key in c:
                m = e["window"] == w
                g[m] = gains(e[m], c[key]).fillna(0.0)
        singles[key], part_sum = float(g.mean()), part_sum + g
    out["single_gains"], out["sum_of_single_gains"] = singles, float(part_sum.mean())
    out["largest_single"] = max(singles, key=singles.get)
    out["per_day_held"] = {"package": float(e["pnl_package"].sum() / e["hold_package"].sum()), "base": float(e["pnl_base"].sum() / e["hold_base"].sum())}
    codes, W = wh.month_draws(months)
    pa, ha, pb, hb = (W @ np.bincount(codes, e[c].to_numpy(float)) for c in ("pnl_package", "hold_package", "pnl_base", "hold_base"))
    out["per_day_held"]["difference"] = wh._summary(out["per_day_held"]["package"] - out["per_day_held"]["base"], pa / ha - pb / hb, len(e))
    out["hold"] = {"package": float(e["hold_package"].mean()), "base": float(e["hold_base"].mean())}
    out["worst_5pct"] = {"package": wh._tail(e["pnl_package"]), "base": wh._tail(e["pnl_base"])}
    out["win_rate"] = {"package": float((e["pnl_package"] > 0).mean()), "base": float((e["pnl_base"] > 0).mean())}
    return out


# ── cell B: the whole book ────────────────────────────────────────────────────

def at_fall(r: pd.Series, fall: float = FALL) -> dict:
    """The yearly return when every day's result is scaled so that the deepest fall is `fall`, and the scale."""
    from backend.backtest import profit_metrics as pm
    lo, hi = 0.0, 1.0
    while pm.max_drawdown(hi * r) < fall and hi < 64:
        hi *= 2
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if pm.max_drawdown(mid * r) < fall else (lo, mid)
    return {"scale": lo, "cagr": pm.cagr(lo * r)}


def closed_market_days(pre: dict) -> set[str]:
    """Days on which L1's market lock lets nothing new in: SPY's last close under its 50-day average, or unreadable."""
    from backend.gate.l1_eligibility import market_trend_from_closes
    spy = pre["raw_data"]["SPY"]["Close"].dropna()
    out = set()
    for d in pre["trading_days"]:
        t = market_trend_from_closes(spy, d)
        if t is None or t["close"] < t["sma"]:
            out.add(d.isoformat())
    return out


def book_kwargs(cfg: dict, regime: bool, lock: bool) -> dict:
    from backend.backtest.config_keys_2026_12 import demo_kwargs
    return {**demo_kwargs(cfg), "regime_layer": regime, **({} if lock else {"profit_lock_trigger_pct": None, "profit_lock_trail_pct": None})}


def _book_job(job: tuple[bool, bool, bool, int]) -> dict:
    """One run. The engine has no market lock, so its closed days are given a fear index over the VIX lock's limit: the
    same effect, no new entry that day (engine_fast.run reads vix_cache for nothing else without a ledger)."""
    from backend.backtest import profit_metrics as pm
    from backend.backtest.config_keys_2026_12 import size_cap
    from backend.backtest.engine_fast import run
    from backend.backtest.exit_rules import POLLED_PEAK_GAP
    regime, lock, market, start = job
    model = _SHARED.get("lock_model")
    pre, cfg = _SHARED["pre"], _SHARED["cfg"]
    if market:
        pre = {**pre, "vix_cache": {**pre["vix_cache"], **dict.fromkeys(_SHARED["closed"], 1000.0)}}
    days = pre["trading_days"][start:]
    with size_cap(cfg["max_position_size"]), sells_the_same_day(MODELS[model]) if model else nullcontext():
        res = run(days[0].isoformat(), days[-1].isoformat(), initial_balance=10_000.0, precomputed=pre, **book_kwargs(cfg, regime, lock),
                  **({"peak_haircut": POLLED_PEAK_GAP} if model else {}))
    r = pm.daily_returns(res["equity_curve"])
    closed = [t for t in res["trade_log"] if t.get("pnl") is not None]
    late = {t["entry_date"] for t in res["trade_log"]} & _SHARED["closed"] if market else set()
    if late:
        raise ValueError(f"entries on days the market lock is closed: {sorted(late)[:3]}")
    scaled = at_fall(r)
    return {"regime": regime, "lock": lock, "market": market, "start": start, "cagr": pm.cagr(r), "max_drawdown": pm.max_drawdown(r), "calmar": pm.calmar(r),
            "cagr_at_10": scaled["cagr"], "scale_at_10": scaled["scale"], "trades": len(closed), "win_rate": float(np.mean([t["pnl"] > 0 for t in closed])),
            "yearly_sd": float(r.std() * np.sqrt(252)), "deployed": res["summary"].get("mean_deployed") if isinstance(res.get("summary"), dict) else None}


def book_name(model: str | None) -> str:
    return f"book_{model.replace(' ', '_')}" if model else "book"


def run_book(outdir: Path, workers: int, log, model: str | None = None) -> None:
    """Every arm on the stored lock; with a `model` of lock_path_2026_12.MODELS only the arms that hold the lock, sold as it says."""
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest.config_keys_2026_12 import DEMO_CONFIG
    from backend.backtest.engine_fast import precompute
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    coverage.CENSUS_DIR = outdir / "coverage"
    jobs = [(g, k, m, s) for m in (True, False) for g in (True, False) for k in ((True,) if model else (True, False)) for s in STARTS]
    for w in wh.RUNS:
        path = outdir / f"{book_name(model)}_{w}.json"
        if path.exists():
            continue
        with wh.caches_in(ROWS / "cache" if w in wh.OLD else None), only_open(all_open=True):
            pre = precompute(*wh.RUNS[w])
        pre["regime_timeline"] = pickle.loads((ROWS / f"timeline_{w}.pkl").read_bytes())
        _SHARED = {"pre": pre, "cfg": json.loads(DEMO_CONFIG.read_text()), "closed": closed_market_days(pre), "lock_model": model}
        rows = list(_map(_book_job, jobs, workers))
        path.write_text(json.dumps(rows, indent=1))
        log(f"{w}: whole book, {len(rows)} runs, market lock closed on {len(_SHARED['closed'])} of {len(pre['trading_days'])} days")


def read_book(outdir: Path, model: str | None = None) -> dict:
    """Every arm against today's. With a `model` the arms that hold the lock come from its runs."""
    def rows(name: str) -> pd.DataFrame:
        return pd.concat([pd.DataFrame(json.loads((outdir / f"{name}_{w}.json").read_text())).assign(window=w) for w in wh.RUNS], ignore_index=True)
    d = rows("book")
    if model:
        d = pd.concat([d[~d["lock"]], rows(book_name(model))], ignore_index=True)
    figures = ["cagr", "max_drawdown", "calmar", "cagr_at_10", "scale_at_10", "trades", "win_rate"]
    out: dict = {"arms": {}, "against_today": {}}
    for arm, g in d.groupby(list(SWITCHES)):
        name = ", ".join(f"{s} {'on' if v else 'off'}" for s, v in zip(SWITCHES, arm))
        per = g.groupby("window")[figures].mean()
        out["arms"][name] = {"mean": {k: float(v) for k, v in per.mean().items()}, "windows": {w: {k: float(per.loc[w, k]) for k in figures} for w in wh.RUNS},
                             "deepest": float(g["max_drawdown"].max())}
    key = [*SWITCHES, "window", "start"]
    base = d[d["regime"] & d["lock"] & d["market"]].set_index(["window", "start"])
    for arm, g in d.groupby(list(SWITCHES)):
        if all(arm):
            continue
        g = g.set_index(["window", "start"])
        diff = {k: (g[k] - base[k]).groupby(level="window").mean() for k in ("cagr", "cagr_at_10", "max_drawdown")}
        ahead = int((diff["cagr_at_10"] > 0).sum())
        name = ", ".join(f"{s} {'on' if v else 'off'}" for s, v in zip(SWITCHES, arm))
        out["against_today"][name] = {**{k: {"mean": float(v.mean()), "windows": {w: float(v[w]) for w in wh.RUNS}} for k, v in diff.items()},
                                      "ahead_at_10": ahead, "may_go_to_demo": bool(ahead >= BRAKE_WINDOWS and diff["cagr_at_10"].mean() > 0)}
    out["runs"] = len(d.drop_duplicates(key))
    return out


# ── cell D: the stop and the size ─────────────────────────────────────────────

def _stop_job(job: tuple[bool, float, float, int]) -> dict:
    """One run with L0's drawdown stop in the engine and every position at `size` of the account; market lock on."""
    from backend.backtest import profit_metrics as pm
    from backend.backtest.config_keys_2026_12 import size_cap
    from backend.backtest.engine_fast import run
    layers, stop, size, start = job
    pre = {**_SHARED["pre"], "vix_cache": {**_SHARED["pre"]["vix_cache"], **dict.fromkeys(_SHARED["closed"], 1000.0)}}
    days = pre["trading_days"][start:]
    kw = {**book_kwargs(_SHARED["cfg"], layers, layers), "size_fixed": size, "l0_portfolio_halt_m4_drawdown": stop, "m4_reset_sessions": RESET}
    with size_cap(size):
        res = run(days[0].isoformat(), days[-1].isoformat(), initial_balance=10_000.0, precomputed=pre, **kw)
    r = pm.daily_returns(res["equity_curve"])
    halts = res["m4"]["halts"]
    return {"layers": layers, "stop": stop, "size": size, "start": start, "cagr": pm.cagr(r), "max_drawdown": pm.max_drawdown(r), "cagr_at_10": at_fall(r)["cagr"],
            "halts_a_year": len(halts) / (len(days) / 252), "halted": sum(h["sessions"] for h in halts) / len(days)}


def run_stop(outdir: Path, workers: int, log) -> None:
    global _SHARED
    from backend.backtest import coverage
    from backend.backtest.config_keys_2026_12 import DEMO_CONFIG
    from backend.backtest.engine_fast import precompute
    from backend.backtest.excluded_sectors_2026_12 import _map, only_open
    coverage.CENSUS_DIR = outdir / "coverage"
    jobs = [(g, stop, size, s) for g in (True, False) for stop in STOPS for size in SIZES for s in STARTS]
    for w in wh.RUNS:
        path = outdir / f"stop_{w}.json"
        if path.exists():
            continue
        with wh.caches_in(ROWS / "cache" if w in wh.OLD else None), only_open(all_open=True):
            pre = precompute(*wh.RUNS[w])
        pre["regime_timeline"] = pickle.loads((ROWS / f"timeline_{w}.pkl").read_bytes())
        _SHARED = {"pre": pre, "cfg": json.loads(DEMO_CONFIG.read_text()), "closed": closed_market_days(pre)}
        path.write_text(json.dumps(list(_map(_stop_job, jobs, workers)), indent=1))
        log(f"{w}: the stop and the size, {len(jobs)} runs")


def read_stop(outdir: Path) -> dict:
    """Per arm the mean over the windows, and against today's stop and size with the same layers."""
    d = pd.concat([pd.DataFrame(json.loads((outdir / f"stop_{w}.json").read_text())).assign(window=w) for w in wh.RUNS], ignore_index=True)
    figures = ["cagr", "max_drawdown", "cagr_at_10", "halts_a_year", "halted"]
    out: dict = {}
    for (layers, stop, size), g in d.groupby(["layers", "stop", "size"]):
        per = g.groupby("window")[figures].mean()
        today = d[(d["layers"] == layers) & (d["stop"] == min(STOPS)) & (d["size"] == max(SIZES))].groupby("window")["cagr"].mean()
        out[f"{'today' if layers else 'without the two layers'}, stop {stop:.0%}, size {size:.0%}"] = {
            **{k: float(v) for k, v in per.mean().items()}, "deepest": float(g["max_drawdown"].max()),
            "windows_ahead": int((per["cagr"] > today).sum()), "windows": {w: float(per.loc[w, "cagr"]) for w in wh.RUNS}}
    return out


# ── the control before the read ───────────────────────────────────────────────

def synthetic_days(effect: float, seed: int, days: int = 3900, names: int = 30, shock: float = 0.02, own: float = 0.055) -> pd.DataFrame:
    """Trades with a shock every name shares each day and one each month, and a part that lifts the outcome by `effect`
    from its bottom to its top."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2004-01-01", periods=days).strftime("%Y-%m-%d")
    d = np.repeat(np.arange(days), names)
    month = np.unique(dates.str[:7], return_inverse=True)[1]
    part = rng.random(days * names)
    pnl = (0.005 + shock * rng.standard_normal(days)[d] + 0.01 * rng.standard_normal(month.max() + 1)[month][d]
           + own * rng.standard_normal(days * names) + effect * (part - 0.5))
    return pd.DataFrame({"date": dates[d], "ticker": np.tile([f"N{k}" for k in range(names)], days), "part": part, "pnl_base": pnl})


def random_walks(seed: int, days: int = 1300, names: int = 80, look: int = 20, hold: int = 12) -> pd.DataFrame:
    """Prices with nothing to find in them, and a part built from their own past as the score's parts are: its last `look`
    sessions; the outcome is the next `hold`."""
    rng = np.random.default_rng(seed)
    level = np.cumsum(0.0004 + 0.009 * rng.standard_normal(days)[:, None] + 0.016 * rng.standard_normal((days, names)), axis=0)
    past, ahead = np.full(level.shape, np.nan), np.full(level.shape, np.nan)
    past[look:], ahead[:-hold] = level[look:] - level[:-look], level[hold:] - level[:-hold]
    dates = pd.bdate_range("2014-01-02", periods=days).strftime("%Y-%m-%d")
    long = pd.DataFrame({"date": np.repeat(dates, names), "ticker": np.tile([f"N{k}" for k in range(names)], days), "part": past.ravel(), "pnl_base": ahead.ravel()})
    return own_places(long, ["part"])[lambda d: d["date"] >= "2015"]


def control(reps: int = 20, effect: float = 0.004) -> dict:
    """How often a planted +0.40 points from bottom to top is found by each measure, how often nothing is, and what each form
    of 'other days' reads on random walks, where the answer is zero."""
    out = {}
    for how, f in (("same day", lambda e: _daily(fifths(e, "part"))), ("other days", lambda e: other_days(own_places(e, ["part"]), "part"))):
        hit = [f(synthetic_days(effect, s)) for s in range(reps)]
        null = [f(synthetic_days(0.0, 500 + s)) for s in range(reps)]
        out[how] = {"found": float(np.mean([r["p_better"] <= wh.ALPHA for r in hit])), "mean": float(np.mean([r["mean"] for r in hit])),
                    "false": float(np.mean([min(r["p_better"], r["p_worse"]) <= wh.ALPHA for r in null]))}
    walks = [random_walks(900 + s) for s in range(3 * reps)]
    for how, f in (("other days", other_days), ("other days, as registered", other_days_registered)):
        got = np.array([f(e, "part")["mean"] for e in walks])
        out[f"random walks, {how}"] = {"mean": float(got.mean()), "se": float(got.std(ddof=1) / np.sqrt(len(got)))}
    return {"reps": reps, "planted": effect, **out}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--windows", default=",".join(wh.RUNS))
    ap.add_argument("--workers", type=int, default=3)
    for flag in ("values", "control", "package", "book", "book-lock", "stop", "read"):
        ap.add_argument(f"--{flag}", action="store_true")
    a = ap.parse_args(argv)
    a.outdir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()

    def log(msg: str) -> None:
        print(f"[{timedelta(seconds=int(time.time() - t0))}] {msg}", flush=True)

    if a.control:
        print(json.dumps(control(), indent=1))
    if a.values:
        for w in a.windows.split(","):
            if not (a.outdir / f"parts_{w}.parquet").exists():
                run_values(w, a.outdir, log)
    if a.package:
        run_package(a.outdir, a.workers, log)
    if a.book:
        run_book(a.outdir, a.workers, log)
    if a.book_lock:
        for model in MODELS:
            run_book(a.outdir, a.workers, log, model)
    if a.stop:
        run_stop(a.outdir, a.workers, log)
    if a.read:
        df = wh.load(ROWS)
        out: dict = {"prereg": PREREG, "R_rules": read_rules(df, a.outdir), "F_parts": read_parts(df, a.outdir)}
        if all((a.outdir / f"package_{w}.parquet").exists() for w in wh.RUNS):
            out["S_package"] = read_package(df, a.outdir)
        if all((a.outdir / f"book_{w}.json").exists() for w in wh.RUNS):
            out["B_book"] = read_book(a.outdir)
        for model in MODELS:
            if all((a.outdir / f"{book_name(model)}_{w}.json").exists() for w in wh.RUNS):
                out[f"B_book_lock_{model}"] = read_book(a.outdir, model)
        if all((a.outdir / f"stop_{w}.json").exists() for w in wh.RUNS):
            out["D_stop_and_size"] = read_stop(a.outdir)
        out["read_at_commit"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=False).stdout.strip()
        (a.outdir / "conditions.json").write_text(json.dumps(out, indent=1))
        log("conditions.json written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
