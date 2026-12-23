"""Rerun battery after PRODUCTION_GAP class 1 (written 2026-10-19; run only on a ruling).

Every result before 2026-10-18 ran on an engine that later turned out to differ from
live (the defect list in the 10-18 audit), so none of it is read as evidence until
it is rerun. This is the rerun, as one script. Only the profit read's runner was in
the repo; the other 10-17 runners lived in a session scratchpad and are gone, so each
cell here is rebuilt from its pre-registration note (path on the cell) and the
results archived in the vault (`raw/notes/2026-10/data/2026-10-17-*.json`) are the
before-numbers, not a reproduction target: the engine has changed since.

Structure:
  Unit   one engine run (window, start shift, overrides on the incumbent, regime
         constants patched for the timeline, RND seed). Its key is a hash of all of
         that, so a unit shared by several cells (R2 at start 0 is in six) runs once.
  Cell   the units a pre-registered test needs and the reader that applies its rule.
         A cell that cannot run says why (`blocked`) and is never silently skipped.
  Store  one JSON per unit, written as soon as the unit finishes: a killed run
         resumes where it stopped.

Start shifts: start k passes the window's k-th session as start_date on the full
precompute; run() slices its days to the window (engine_fast.window_days, 2026-10-19;
before that it looped over every precomputed day whatever dates it was given). The
regime timeline is built once on the full window and shared (the regime is a market
state; only the portfolio path moves, as in the 10-17 noise floor).

Run from apex-port-regime/ (prints the plan; nothing runs without --run):
    venv/bin/python -u -m backend.backtest.battery_2026_10 <outdir> [--cells a,b]
    venv/bin/python -u -m backend.backtest.battery_2026_10 <outdir> --run --ruling "<Niclas's words>"
    venv/bin/python -u -m backend.backtest.battery_2026_10 <outdir> --read
    venv/bin/python -u -m backend.backtest.battery_2026_10 <outdir> --explain <cell> --ruling "<words>"

Ruled 2026-10-19 (Niclas: "Ja på alla", on the seven choices in the 10-19 note):
  1C  the signal edge reads RND at RND_STARTS and needs >= RND_PASS_STARTS of them; RND keeps
      R's non-score constraints and gets the reference's open slots in place of row 14's bar.
  6C  ETF arms at 20 paired starts: the 07-17 criterion at start 0 and at >= 11 of 20.
  7C  `_flips` lists every archived rule whose outcome reversed; it is used only once
      --explain attributes it to exactly one fix in FIXES by revert and trade-log diff.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import math
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from backend.backtest.archive_guard import IdenticalArms
from backend.gate.lock_codes import legacy_keys, upgrade_keys

REPO = Path(__file__).resolve().parents[2]
WINDOWS = {"IS": ("2019-01-02", "2026-10-16"), "OOS": ("2015-01-02", "2018-12-31")}
N_STARTS = 20
RND_SEEDS = range(1, 301)   # ruled 2026-10-19: >= 300 so the edge test can reach p <= 0.0033 (1/301)
RND_STARTS = [0, 4, 8, 12, 16]        # 1C (ruled 2026-10-19): the signal-edge rule reads RND at five starts
RND_PASS_STARTS = 4                   # ... and needs R above RND's 95th percentile at >= 4 of them
EDGE_ALPHA = 0.05                     # ruled 2026-10-19: edge is the primary hypothesis, tested alone first
FAMILY_ALPHA = 0.05                   # ruled 2026-10-19: Holm over the configuration questions that are significance tests
BLOCK_FIXED = 21                      # reported beside the PW length on |r| (ruled 2026-10-19)
EVENT_FOLDS = {
    "IS": {"F1": ("2026-03-02", "2026-04-30"), "F2": ("2026-05-01", "2026-06-30"),
           "F3": ("2026-07-01", "2026-09-11"), "COVID": ("2020-02-03", "2020-06-30"),
           "Y2022": ("2022-01-03", "2022-12-30")},
    "OOS": {"CRISIS_2015": ("2015-08-03", "2016-02-11"), "Q4_2018": ("2018-10-01", "2018-12-24")},
}
CAP_FOLDS = ("F1", "F2", "F3", "COVID", "Y2022")      # the 10-17 sweep's five folds
VIX9D_WINDOW = 63                                     # H-V1, locked 10-17

R0 = {"sl_cooldown_days": 5, "tp_cooldown_days": 0, "regime_layer": False}
R1 = {"regime_layer": False}
R2 = {"regime_layer": True}
VAULT_NOTES = "raw/notes/2026-10/"


# ── Units and their store ─────────────────────────────────────────────────────

def _frozen(d: dict | None) -> tuple:
    return tuple(sorted((d or {}).items()))


@dataclass(frozen=True)
class Unit:
    window: str
    start: int = 0
    kw: tuple = ()                 # overrides on the incumbent, _frozen(dict)
    regime: tuple = ()             # regime_bayes constants patched for the timeline
    rnd_ref: "Unit | None" = None  # RND: the unit whose per-day entry counts it copies
    seed: int | None = None
    vix9d_kelly: bool = False      # H-V1 scaler replaces half-Kelly's 0.50
    book_ref: "Unit | None" = None # size cell rule 4: the run whose returns set the book multiplier
    book_c: float | None = None    # ... the Kelly fraction c
    book_window: int | None = None # ... trailing sessions, 0 = all prior history in the window

    @property
    def kwargs(self) -> dict:
        return dict(self.kw)

    @property
    def regime_layer(self) -> bool:
        return bool(self.kwargs.get("regime_layer", False))

    def key(self) -> str:
        ref = self.rnd_ref.key() if self.rnd_ref else None
        # Hashed under the pre-phase-3 keyword names, so every unit stored before the rename keeps its key.
        parts = [self.window, self.start, _frozen(legacy_keys(dict(self.kw))), self.regime, ref, self.seed,
                 self.vix9d_kelly]
        if self.book_ref is not None:          # appended only when set: existing keys are unchanged
            parts += [self.book_ref.key(), self.book_c, self.book_window]
        if self.kwargs.get("earnings_filter_days") is not None:
            # The fetched earnings set (Niclas 2026-11-23, condition 1): a filled source changes every result with no
            # code line changed, so a stored unit must miss when the set does. Appended only when set: keys hold.
            from backend.backtest.earnings_source import load
            from backend.ticker_config import get_sectors
            parts.append(load([t for c in get_sectors().values() for t in c["tickers"]]).digest())
        raw = json.dumps(parts, default=str)
        return hashlib.sha1(raw.encode()).hexdigest()[:12]


def unit(window: str, base: dict, start: int = 0, regime: dict | None = None,
         vix9d_kelly: bool = False, **over) -> Unit:
    return Unit(window, start, _frozen(upgrade_keys({**base, **over})), _frozen(regime), vix9d_kelly=vix9d_kelly)


def rnd_units(ref: Unit) -> list[Unit]:
    return [Unit(ref.window, ref.start, ref.kw, ref.regime, rnd_ref=ref, seed=s) for s in RND_SEEDS]


class Store:
    def __init__(self, outdir: Path):
        self.dir = outdir / "units"
        self.dir.mkdir(parents=True, exist_ok=True)

    def path(self, u: Unit) -> Path:
        return self.dir / f"{u.window}_{u.key()}.json"

    def has(self, u: Unit) -> bool:
        return self.path(u).exists()

    def get(self, u: Unit) -> dict:
        p = self.path(u)
        if not p.exists():
            raise MissingUnit(u)
        return upgrade_keys(json.loads(p.read_text()))

    def put(self, u: Unit, rec: dict) -> None:
        tmp = self.path(u).with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, default=str))
        tmp.replace(self.path(u))


class MissingUnit(Exception):
    """A reader asked for a unit that has not run: the verdict says so, never a pass."""


# ── Cells ─────────────────────────────────────────────────────────────────────

@dataclass
class Cell:
    name: str
    note: str                                  # the pre-registration the rule comes from
    units: list[Unit] = field(default_factory=list)
    read: Callable[["Store"], dict] | None = None
    blocked: str | None = None                 # why it cannot run; reported, never skipped silently


def starts(n: int = N_STARTS) -> range:
    return range(n)


def book_unit(w: str, s: int, c: float, window: int) -> Unit:
    base = unit(w, R2, s, size_fixed=SIZE_FIXED["F10"])
    return Unit(w, s, base.kw, (), book_ref=base, book_c=c, book_window=window)


def _size_units() -> list[Unit]:
    out = [unit(w, R2, s, size_fixed=f) for w in WINDOWS for f in SIZE_FIXED.values() for s in starts()]
    out += [unit(w, R2, s) for w in WINDOWS for s in starts()]                      # ev_kelly half (incumbent)
    return out + [book_unit(w, s, c, win) for w in WINDOWS for s in starts() for c in SIZE_BOOK_C for win in SIZE_BOOK_WINDOWS]


def _profit_read_units(w: str) -> list[Unit]:
    out = [unit(w, b, s) for b in (R0, R1, R2) for s in starts()]
    return out + [u for b in (R2, R1) for s in RND_STARTS for u in rnd_units(unit(w, b, s))]


CAP_GRID = [0.15, 0.20, 0.25, 0.26, 0.27, 0.28, 0.29, 0.30, 0.35, 0.40, 0.50]   # lists: the registry pins JSON lists
RECOVERY = {"BASE": {}, "F10": {"POSTERIOR_CLAMP_FLOOR": 0.10}, "F15": {"POSTERIOR_CLAMP_FLOOR": 0.15},
            "D80": {"POSTERIOR_DECAY": 0.80}}
HV1_ARMS = {"V1a": {}, "V1b": {"l1_eligibility_vix_max": None}}
ETF_RATES = [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]
ETF_FLOORS = [-0.5, -1.0, -1.5, -2.0]
COOLOFF_00 = {"sl_cooldown_days": 0, "tp_cooldown_days": 0}
MACRO_OFF = {"macro_blackout": False}
SIZE_FIXED = {"F15": 0.15, "F10": 0.10}   # ruled 2026-10-19: F15 stands for live (L5 sits on the cap; L5 cannot be backtested)
SIZE_BOOK_C = [0.25, 0.5]
SIZE_BOOK_WINDOWS = [252, 0]              # 0: all prior history in the window
SIZE_MIN_OBS = 252                        # sessions before the book multiplier can be non-zero
SIZE_GATE_STARTS = 16                     # of 20 paired starts (pre-registered 2026-10-19, vault 9c9ebe84)
SIZE_Z = 1.645                            # one-sided 95 % lower bound on the mean (Thorp 7.3: assume m_t < m_e)
MACRO_GATE_STARTS = 16                # of 20 paired starts (pre-registered 2026-10-19; a consistency choice, not a p-value)


def build_cells() -> dict[str, Cell]:
    cells = [
        Cell("profit_read", VAULT_NOTES + "2026-10-16-apex-profit-read-preregistration.md + "
             "2026-10-17-apex-oos-profit-read-2015-2018-preregistration.md",
             _profit_read_units("IS") + _profit_read_units("OOS"), read_profit_read),
        Cell("profit_read_pit_a", "raw/notes/2026-11/2026-11-29-apex-m5-a-code-probe-two-masks-and-the-universe-in-every-key.md "
             "(R156 d: the edge-rule cells on today's list and on M5 (A))",
             _profit_read_pit_a_units() if (REPO / "data" / "m5_universe_a.json").exists() else [],
             read_profit_read_pit_a,
             blocked=None if (REPO / "data" / "m5_universe_a.json").exists() else "data/m5_universe_a.json missing: run scripts/m5_universe_a.py"),
        Cell("noise_floor", VAULT_NOTES + "2026-10-17-apex-noise-floor-start-shift-and-vix-without-the-cut.md",
             [unit(w, b, s) for w in WINDOWS for b in (R1, R2) for s in starts()], read_noise_floor),
        Cell("sector_cap", VAULT_NOTES + "2026-10-17-apex-sector-cap-sweep-preregistration.md",
             [unit("IS", b, l2_risk_sector_cap_max=c) for b in (R2, R1) for c in CAP_GRID]
             + [unit("OOS", b, l2_risk_sector_cap_max=c) for b in (R2, R1) for c in (0.25, 0.30)], read_sector_cap),
        Cell("regime_weights_3b", VAULT_NOTES + "2026-10-17-apex-regime-weights-hypothesis-3b.md",
             [unit(w, R2, row2_neutral=n) for w in WINDOWS for n in (False, True)], read_3b),
        Cell("regime_recovery", VAULT_NOTES + "2026-10-17-apex-regime-slow-reopening-mechanism-test.md",
             [unit("IS", R2, s, regime=v) for v in RECOVERY.values() for s in starts()]
             + [unit("OOS", R2, regime=v) for v in RECOVERY.values()] + [unit("IS", R1)], read_recovery),
        Cell("vix_scaler_hv1", VAULT_NOTES + "2026-10-17-apex-vix-sizing-and-holdings-hypotheses.md",
             [unit("IS", R2, s, vix9d_kelly=bool(a), **arm) for a, arm in ((0, {}), *((1, x) for x in HV1_ARMS.values()))
              for s in starts()]
             + [unit("OOS", R2, vix9d_kelly=bool(a), **arm) for a, arm in ((0, {}), *((1, x) for x in HV1_ARMS.values()))],
             read_hv1),
        Cell("cooloff_mechanism", VAULT_NOTES + "2026-10-17-apex-cooloff-mechanism-and-exits-baseline-hypotheses.md",
             [unit(w, b, **COOLOFF_00) for w in WINDOWS for b in (R1, R2)]
             + rnd_units(unit("IS", R1)) + rnd_units(unit("OOS", R1)), read_cooloff),
        Cell("etf_penalty", VAULT_NOTES + "2026-10-17-apex-scope-for-sunday-2026-10-18.md (ETF 0.15 cell); "
             "criterion: etf_penalty_sweep._meets_criterion",
             [unit("IS", R2, s, l2_risk_etf_penalty=None) for s in starts()]
             + [unit("IS", R2, s, l2_risk_etf_penalty=r, l2_risk_etf_floor=f)
                for r in ETF_RATES for f in ETF_FLOORS for s in starts()],
             read_etf),
        Cell("macro_blackout_gate", VAULT_NOTES + "2026-10-19-apex-macro-blackout-gate-preregistration.md",
             [unit(w, b, s, **m) for w in WINDOWS for b in (R2, R1) for s in starts() for m in ({}, MACRO_OFF)],
             read_macro_gate),
        Cell("check80_counterfactual", VAULT_NOTES + "2026-10-15-apex-check80-first-read-rows-are-not-ticker-days.md",
             blocked="not an engine run: four threshold rules on gate-reached rows with simulated exits; "
                     "its reader is not written yet (battery step 2)"),
        Cell("position_size", VAULT_NOTES + "2026-10-19-apex-kelly-och-positionsstorlek-kalldokument.md",
             _size_units(), read_size),
        Cell("earnings_on_off", VAULT_NOTES + "2026-10-18-apex-earnings-rules-dead-in-live-since-install.md",
             blocked="historical earnings-date source 2015-2026 (row 9)"),
    ]
    return {c.name: c for c in cells}


# ── Metrics shared by the readers ─────────────────────────────────────────────

def _returns(rec: dict) -> pd.Series:
    from backend.backtest import profit_metrics as pm
    return pm.daily_returns(rec["equity_curve"])


def period(r: pd.Series, a: str, b: str) -> dict:
    from backend.backtest import profit_metrics as pm
    rr = pm.window(r, a, b)
    return {"total_return": float((1 + rr).prod() - 1) if len(rr) else None,
            "max_drawdown": pm.max_drawdown(rr) if len(rr) else None,
            "calmar": pm.calmar(rr) if len(rr) else None}


def years_of(r: pd.Series) -> dict[str, dict]:
    return {str(y): period(r, f"{y}-01-01", f"{y}-12-31") for y in sorted({d.year for d in r.index})}


def folds_of(r: pd.Series, window: str) -> dict[str, dict]:
    return {n: period(r, a, b) for n, (a, b) in EVENT_FOLDS[window].items()}


def _cal(rec: dict) -> float:
    c = rec["summary"]["calmar"]
    return float("nan") if c is None else float(c)


def _gt(a, b) -> bool:
    return a is not None and b is not None and not (math.isnan(a) or math.isnan(b)) and a > b


def years_ahead(a: dict, b: dict, metric: str = "calmar") -> tuple[int, int]:
    """Calendar years in which run a beats run b on `metric`, of the years both have."""
    ys = sorted(set(a["years"]) & set(b["years"]))
    return sum(_gt(a["years"][y][metric], b["years"][y][metric]) for y in ys), len(ys)


def paired(store: "Store", arm: Callable[[int], Unit], base: Callable[[int], Unit],
           metric: Callable[[dict], float] = _cal, n: int = N_STARTS, ss=None) -> dict:
    ss = list(range(n)) if ss is None else list(ss)
    n = len(ss)
    d = np.array([metric(store.get(arm(s))) - metric(store.get(base(s))) for s in ss])
    se = float(d.std(ddof=1) / math.sqrt(n))
    return {"mean": float(d.mean()), "se": se, "t": float(d.mean() / se) if se > 0 else None,
            "better_in": int((d > 0).sum()), "n": n}


def block_bootstrap_calmar_diff(ra: pd.Series, rb: pd.Series, block: int = 21, draws: int = 2000,
                                seed: int = 0) -> dict:
    """Both series resampled jointly in circular blocks of `block` sessions (H-V1 rule 1b; circular
    from 2026-10-19, the form PW's length is derived for). p_le0: share of draws <= 0."""
    from backend.backtest import profit_metrics as pm
    df = pd.concat({"a": ra, "b": rb}, axis=1, join="inner").dropna()
    n, rng = len(df), np.random.default_rng(seed)
    starts_ = np.arange(n)
    out = []
    for _ in range(draws):
        idx = np.concatenate([np.arange(s, s + block) % n for s in rng.choice(starts_, size=math.ceil(n / block))])[:n]
        s = df.iloc[idx].reset_index(drop=True)
        s.index = df.index                                   # calendar only sets the annualisation
        ca, cb = pm.calmar(s["a"]), pm.calmar(s["b"])
        if ca is not None and cb is not None:
            out.append(ca - cb)
    lo, hi = np.percentile(out, [2.5, 97.5])
    return {"block": block, "draws": len(out), "ci95": [float(lo), float(hi)], "mean": float(np.mean(out)),
            "lo95_one_sided": float(np.percentile(out, 5)),
            "p_le0": float((np.sum(np.asarray(out) <= 0) + 1) / (len(out) + 1))}


def bootstrap_two_lengths(ra: pd.Series, rb: pd.Series, draws: int = 2000) -> dict:
    """Ruled 2026-10-19: the decisive block is PW on |r| (circular length, the longer of the two
    series, rounded up); BLOCK_FIXED beside. When the two lengths fall on opposite sides of
    FAMILY_ALPHA the result is block-length dependent: undecided, not either length's verdict."""
    df = pd.concat({"a": ra, "b": rb}, axis=1, join="inner").dropna()
    pw = max(1, math.ceil(max(pw_block_length(np.abs(df["a"].values))["circular"],
                              pw_block_length(np.abs(df["b"].values))["circular"])))
    main, beside = block_bootstrap_calmar_diff(df["a"], df["b"], pw, draws), block_bootstrap_calmar_diff(df["a"], df["b"], BLOCK_FIXED, draws)
    split = (main["p_le0"] <= FAMILY_ALPHA) != (beside["p_le0"] <= FAMILY_ALPHA)
    return {"pw_abs_r": main, "fixed": beside, "undecided": split, "p": None if split else main["p_le0"]}


def r211_floors(store: "Store") -> dict[str, float]:
    """R211 a's floor per window: the larger of R2's and R1's readable single-run differences, 2*sqrt(2)*sd of the
    Calmar over the N_STARTS start shifts on today's list (the noise_floor cell's units)."""
    out = {}
    for w in WINDOWS:
        sds = [np.array([_cal(store.get(unit(w, b, s))) for s in starts()]).std(ddof=1) for b in (R2, R1)]
        out[w] = float(2 * math.sqrt(2) * max(sds))
    return out


def r211_evidence(store: "Store", arm: dict, base: dict, floors: dict[str, float], draws: int = 2000,
                  expected_oos_opposite: str | None = None, starts_=None) -> dict:
    """Whether `arm` is evidence of an improvement over `base` under R211 a (vault, ruled 2026-12-20, Niclas: "211: kör a";
    "Här måste vi bestämma på förhand vad som räknas som bevis. Mycket noga"), fixed before this read:
      IS: the mean paired Calmar difference over the N_STARTS starts is above the IS noise floor, AND the block-bootstrap
          one-sided 95 % interval of the start-0 difference lies above 0 (bootstrap_two_lengths: PW on |r| decides, the
          fixed 21 beside; split across FAMILY_ALPHA is undecided, never a pass);
      OOS: no opposite sign beyond the OOS floor, unless `expected_oos_opposite` (the pre-registered reason) is given;
          an OOS sign inside its floor is no counter-evidence and no evidence.
    The floor per window is the larger of the two arms' readable single-run differences (2*sqrt(2)*sd over starts), the
    conservative reading. Reported beside (R211 b): whether IS and OOS share a sign. Evidence sends a change to demo;
    live needs demo's forward criterion, named before the demo period (R210 c)."""
    def u(w):
        return lambda s: unit(w, arm, s)

    def v(w):
        return lambda s: unit(w, base, s)
    pis, poos = paired(store, u("IS"), v("IS"), ss=starts_), paired(store, u("OOS"), v("OOS"), ss=starts_)
    bs = bootstrap_two_lengths(_returns(store.get(unit("IS", arm))), _returns(store.get(unit("IS", base))), draws)
    above = pis["mean"] > floors["IS"]
    boot = (not bs["undecided"]) and bs["p"] is not None and bs["p"] <= FAMILY_ALPHA
    opposite = (pis["mean"] > 0) != (poos["mean"] > 0) and poos["mean"] != 0
    veto = opposite and abs(poos["mean"]) > floors["OOS"] and not expected_oos_opposite
    evidence = above and boot and not veto
    why = ("evidence: to demo; live needs demo's forward criterion (R210 c)" if evidence else
           "not evidence: " + "; ".join(x for x, bad in (
               (f"IS mean {pis['mean']:+.3f} not above the floor {floors['IS']:.3f}", not above),
               ("bootstrap undecided (the two block lengths disagree)" if bs["undecided"] else
                f"bootstrap p {bs['p']} > {FAMILY_ALPHA}", not boot),
               (f"OOS opposite sign {poos['mean']:+.3f} beyond its floor {floors['OOS']:.3f}", veto)) if bad))
    return {"rule": "R211 a", "IS": {**pis, "floor": floors["IS"], "above_floor": above},
            "bootstrap_start0": {**bs, "lo95_one_sided": bs["pw_abs_r"]["lo95_one_sided"], "passes": boot},
            "OOS": {**poos, "floor": floors["OOS"], "opposite_sign": opposite, "veto": veto,
                    "expected_opposite": expected_oos_opposite},
            "same_sign_IS_OOS": not opposite, "evidence": evidence, "read": why}


def pw_block_length(x) -> dict:
    """Politis & White (2004) automatic block length with the Patton, Politis & White (2009)
    correction (D_SB = 2 g(0)^2, D_CB = 4/3 g(0)^2), as `arch.bootstrap.optimal_block_length`
    implements it (bashtage/arch base.py, read 2026-10-19): m is the first lag after which
    k_n = max(5, log10 n) autocorrelations sit inside +-2 sqrt(log10 n / n); M = 2m; flat-top
    window; b = (2 G^2 / D)^(1/3) n^(1/3), capped at min(3 sqrt n, n / 3). Derived for the
    variance of a mean: for a Calmar difference it is a reasoned choice, not an optimum."""
    x = np.asarray(x, float)
    n = len(x)
    eps = x - x.mean()
    b_max = math.ceil(min(3 * math.sqrt(n), n / 3))
    kn = max(5, int(math.log10(n)))
    m_max = int(math.ceil(math.sqrt(n))) + kn
    cv = 2 * math.sqrt(math.log10(n) / n)
    acv, acorr, opt_m = np.zeros(m_max + 1), np.zeros(m_max + 1), None
    for i in range(m_max + 1):
        v1, v2 = eps[i + 1:] @ eps[i + 1:], eps[:-(i + 1)] @ eps[:-(i + 1)]
        cross = eps[i:] @ eps[:n - i]
        acv[i], acorr[i] = cross / n, abs(cross) / math.sqrt(v1 * v2)
        if i >= kn and opt_m is None and np.all(acorr[i - kn:i] < cv):
            opt_m = i - kn
    m = min(2 * max(opt_m, 1) if opt_m is not None else m_max, m_max)
    g, lr = 0.0, acv[0]
    for k in range(1, m + 1):
        lam = 1.0 if k / m <= 0.5 else 2 * (1 - k / m)
        g += 2 * lam * k * acv[k]
        lr += 2 * lam * acv[k]
    b = lambda d: min(((2 * g ** 2) / d) ** (1 / 3) * n ** (1 / 3), b_max)
    return {"n": n, "m": m, "stationary": float(b(2 * lr ** 2)), "circular": float(b(4 / 3 * lr ** 2)),
            "b_max": b_max}


def portfolio_kelly(r: pd.Series, rf: pd.Series | None = None, days: int = 252) -> dict:
    """The book's continuous-time Kelly leverage f* = (m - r)/s^2 (Thorp 2006, eq. 7.3 / 8.2),
    m and s^2 annualised from daily returns. f* > 1 means the measured mean would carry more
    exposure than the book has; it rests entirely on the mean, which is the input Kelly is
    most sensitive to (MacLean, Thorp & Ziemba 2010), so it is reported, never used to size."""
    r = r.dropna()
    m, v = float(r.mean() * days), float(r.var() * days)
    rr = float(rf.reindex(r.index).fillna(0.0).mean() * days) if rf is not None and len(rf) else 0.0
    return {"m": m, "s": math.sqrt(v), "r": rr, "kelly_r0": m / v if v > 0 else None,
            "kelly_rf": (m - rr) / v if v > 0 else None}


def book_exposure_factor(r: pd.Series, rf: pd.Series, c: float, window: int) -> dict[str, float]:
    """Size rule 4 (ruled 2026-10-19): day t's multiplier on the base book is c * max(0, (m_lo - r)/s^2)
    from the base run's returns strictly before t: m_lo is the one-sided 95 % lower bound on the
    annualised mean (iid standard error), s^2 the annualised variance, r the window's mean T-bill
    rate over the same days. window 0 uses all prior days. Fewer than SIZE_MIN_OBS days: 0."""
    r = r.dropna()
    rfa = rf.reindex(r.index).ffill().fillna(0.0)
    out, vals = {}, r.values
    for i, d in enumerate(r.index):
        lo = 0 if not window else max(0, i - window)
        x = vals[lo:i]
        if len(x) < SIZE_MIN_OBS:
            out[d.date().isoformat()] = 0.0
            continue
        mu, sd = x.mean(), x.std(ddof=1)
        m_lo = 252 * mu - SIZE_Z * 252 * sd / math.sqrt(len(x))
        v = 252 * sd ** 2
        rr = 252 * float(rfa.values[lo:i].mean())
        out[d.date().isoformat()] = float(c * max(0.0, (m_lo - rr) / v)) if v > 0 else 0.0
    return out


def kelly_general(trade_log: list[dict]) -> dict:
    """Thorp (2006) sec. 2: a unit wins b with p, loses a with q; f* = (bp - aq)/(ab). a is the
    realised mean loss fraction (fills at or under the stop, gaps, slippage), not the stop level;
    the loss tail is reported beside."""
    pct = np.array([t["pnl_pct"] for t in trade_log if t.get("pnl_pct") is not None])   # a fraction (-0.0602 = -6.02 %)
    wins, losses = pct[pct > 0], -pct[pct <= 0]
    if not len(wins) or not len(losses):
        return {"n": int(len(pct))}
    p, b, a = len(wins) / len(pct), float(wins.mean()), float(losses.mean())
    q = 1 - p
    return {"n": int(len(pct)), "p": p, "b": b, "a": a, "f_star": (b * p - a * q) / (a * b),
            "gambler_f_star": (p * (b / a) - q) / (b / a),
            "loss_p95": float(np.percentile(losses, 95)), "loss_max": float(losses.max())}


def welch(a: list[float], b: list[float]) -> dict:
    a_, b_ = np.asarray(a, float), np.asarray(b, float)
    if len(a_) < 2 or len(b_) < 2:
        return {"n": len(a_), "diff": None, "ci95": None}
    d = a_.mean() - b_.mean()
    se = math.sqrt(a_.var(ddof=1) / len(a_) + b_.var(ddof=1) / len(b_))
    return {"n": len(a_), "diff": float(d), "se": float(se), "ci95": [float(d - 1.96 * se), float(d + 1.96 * se)],
            "p_below_0": float(1 - _norm_sf(d / se)) if se > 0 else None}


def _rule(name: str, passed: bool | None, rid: str | None = None, kind: str = "robustness", **detail) -> dict:
    """`rid` names the rule for the flip check (7C): stable across wording edits. `kind` (ruled
    2026-10-19): "primary" (edge, tested alone at EDGE_ALPHA), "family" (a significance test with a
    sampled null; carries `p` and enters Holm at FAMILY_ALPHA), "robustness" (paired starts, folds,
    counts: a gate, outside the family), "reading" (no rule)."""
    return {"rule": name, "id": rid, "kind": kind, "passed": passed, **detail}


def holm(ps: dict[str, float], alpha: float = FAMILY_ALPHA) -> dict[str, bool]:
    """Holm (1979) as Harvey, Liu & Zhu (2014) sec. 4.4.2 give it: order the p-values, find the
    first k with p_(k) > alpha / (M + 1 - k), reject the hypotheses before it. FWER <= alpha under
    any dependence."""
    order = sorted(ps, key=lambda k: ps[k])
    m, out, stop = len(order), {}, False
    for i, k in enumerate(order, 1):
        stop = stop or ps[k] > alpha / (m + 1 - i)
        out[k] = not stop
    return out


def _norm_sf(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


# ── Readers: each applies its note's rule, as written before the run ──────────

def _expectancy(rec: dict) -> float:
    return rec["expectancy"]["usd"]["mean"] if "seed" in rec else rec["summary"]["expectancy"]["usd"]["mean"]


def _signal_edge(store: Store, w: str, name: str, base: dict) -> dict:
    """1C (ruled 2026-10-19): R's expectancy above its RND's 95th percentile at >= 4 of the five
    RND_STARTS; one start's path cannot carry the go/no-go. The pre-registered start-0 reading is
    reported beside. RND keeps R's cooloffs, caps, loss cap, macro blackout and per-day counts;
    the score-relative pieces (threshold, pre-event and ETF penalties, row 20 multiplier, row
    14's bar) are the signal's and are left out, row 14 replaced by the reference's open slots."""
    by_start = {}
    for s in RND_STARTS:
        p95 = float(np.percentile([_expectancy(store.get(u)) for u in rnd_units(unit(w, base, s))], 95))
        e = _expectancy(store.get(unit(w, base, s)))
        by_start[str(s)] = {"expectancy": e, "rnd_p95": p95, "above": e > p95}
    n = sum(v["above"] for v in by_start.values())
    seeds0 = [_expectancy(store.get(u)) for u in rnd_units(unit(w, base, 0))]
    e0 = by_start["0"]["expectancy"]
    p = (sum(x >= e0 for x in seeds0) + 1) / (len(seeds0) + 1)
    return _rule(f"signal edge {name} (primary, alone at {EDGE_ALPHA}): RND rank p at start 0 <= {EDGE_ALPHA} and "
                 f"above RND p95 at >= {RND_PASS_STARTS} of {len(RND_STARTS)} starts (robustness)",
                 n >= RND_PASS_STARTS and p <= EDGE_ALPHA, rid=f"edge_{name}", kind="primary", p=p,
                 starts_above=f"{n}/{len(RND_STARTS)}", by_start=by_start, start0_as_preregistered=by_start["0"]["above"])


def pit_a_spec() -> str:
    """The point-in-time universe's spec, read from data/m5_universe_a.json (M5 (A), R156): its digest keys the units, so a
    re-produced file can never be read under an old key."""
    from backend.backtest.universe import load
    return load("pit-A").spec


def _profit_read_pit_a_units() -> list[Unit]:
    """R156 (d): the profit read's edge-rule cells (R2 and R1 against their RND, five starts, IS and OOS) on today's list and
    on the point-in-time universe, both run on the same commit, so the difference is the universe and nothing else."""
    out: list[Unit] = []
    spec = pit_a_spec()
    for w in WINDOWS:
        for b in (R2, R1):
            for arm in (b, {**b, "universe": spec}):
                for s in RND_STARTS:
                    out.append(unit(w, arm, s))
                    out += rnd_units(unit(w, arm, s))
    return out


def _pre_entry_share(rec: dict, pit) -> dict:
    """Of a today's-list run's closed trades: how many, and how much P&L, were on names before their index entry."""
    closed = [t for t in rec["trade_log"] if t.get("pnl") is not None]
    pre = [t for t in closed if not pit.eligible(t["ticker"], t["entry_date"])]
    return {"trades": len(closed), "pre_entry_trades": len(pre),
            "pre_entry_pnl": round(sum(t["pnl"] for t in pre), 2), "pnl": round(sum(t["pnl"] for t in closed), 2),
            "names": sorted({t["ticker"] for t in pre})}


def read_profit_read_pit_a(store: Store) -> dict:
    """R156 (d), a bound, not a verdict: the edge rule on today's list beside the same rule on the point-in-time universe
    (look-ahead removed, survivorship kept), with the share of today's trades taken on names before their entry."""
    from backend.backtest.universe import describe, load
    spec = pit_a_spec()
    pit = load(spec)
    out: dict = {"universe": describe(pit)}
    for w in WINDOWS:
        row = {}
        for name, b in (("R2", R2), ("R1", R1)):
            today = _signal_edge(store, w, name, b)
            pita = _signal_edge(store, w, f"{name}_pitA", {**b, "universe": spec})
            row[name] = {"today": today, "pit_a": pita,
                         "expectancy_start0": [today["by_start"]["0"]["expectancy"], pita["by_start"]["0"]["expectancy"]],
                         "pre_entry_in_today": _pre_entry_share(store.get(unit(w, b, 0)), pit)}
        out[w] = row
    # R211 a on the members-only universe (2026-12-20, Niclas: "Bör vi invänta det andra oos urvalet innan vi beslutar
    # om 216?"): the same rule on the second sample the battery already holds, the five RND starts, today's-list floors.
    try:
        out["r211_regime_layer_pit_a"] = r211_evidence(store, {**R2, "universe": spec}, {**R1, "universe": spec},
                                                       r211_floors(store), starts_=list(RND_STARTS))
    except (MissingUnit, KeyError) as e:          # a unit or a unit's summary missing: a visible state, never skipped
        out["r211_regime_layer_pit_a"] = {"blocked": f"R211 a not readable: {type(e).__name__} {e}"}
    return out


def read_profit_read(store: Store) -> dict:
    out: dict = {}
    for w in WINDOWS:
        r0, r1, r2 = (store.get(unit(w, b)) for b in (R0, R1, R2))
        mkt = r2["spy_em"]["tbill"]
        crisis = ("Y2022", "COVID") if w == "IS" else ("CRISIS_2015", "Q4_2018")
        rules = [
            _signal_edge(store, w, "R2", R2),
            _signal_edge(store, w, "R1", R1),
            _rule("regime layer: R2 Calmar >= R1 and R2 max DD < R1 in both crisis folds",
                  (_cal(r2) >= _cal(r1)) and all(r2["folds"][f]["max_drawdown"] < r1["folds"][f]["max_drawdown"] for f in crisis),
                  rid="regime_layer",
                  calmar=[_cal(r2), _cal(r1)], dd={f: [r2["folds"][f]["max_drawdown"], r1["folds"][f]["max_drawdown"]] for f in crisis}),
            _rule("against the market: R2 alpha > 0 with t >= 2 (T-bill) and Calmar > SPY-EM (T-bill)",
                  (r2["summary"]["vs_spy_tbill"]["alpha_annual"] or -1) > 0 and (r2["summary"]["vs_spy_tbill"]["t_alpha"] or 0) >= 2
                  and _gt(_cal(r2), mkt["calmar"]), rid="vs_market",
                  kind="family" if w == "IS" else "robustness",
                  p=_norm_sf(r2["summary"]["vs_spy_tbill"]["t_alpha"]) if r2["summary"]["vs_spy_tbill"]["t_alpha"] is not None else None,
                  alpha=r2["summary"]["vs_spy_tbill"]["alpha_annual"], t=r2["summary"]["vs_spy_tbill"]["t_alpha"],
                  calmar=_cal(r2), spy_em=mkt["calmar"]),
        ]
        if w == "IS":
            rules.append(_rule("cooloff effect R1 - R0 (reported with its sign, no rule)", None, diff=_cal(r1) - _cal(r0)))
        else:
            ahead, of = years_ahead(r1, r0)
            rules.append(_rule("cooloffs: R1 Calmar > R0 and ahead in >= 3 of 4 years", _gt(_cal(r1), _cal(r0)) and ahead >= 3,
                               rid="cooloffs",
                               diff=_cal(r1) - _cal(r0), years=f"{ahead}/{of}"))
        beside = {"R2_over_R1_starts": sum(_gt(_cal(store.get(unit(w, R2, s))), _cal(store.get(unit(w, R1, s)))) for s in starts()),
                  "R1_over_R0_starts": sum(_gt(_cal(store.get(unit(w, R1, s))), _cal(store.get(unit(w, R0, s)))) for s in starts()),
                  "of": N_STARTS}
        out[w] = {"rules": rules, "across_starts (beside, no rule)": beside}
    out["read"] = "2019-2026 decides; 2015-2018 is the sign check (window weighting ruled 10-17)."
    return out


def read_noise_floor(store: Store) -> dict:
    out = {}
    for w in WINDOWS:
        row = {}
        for name, b in (("R1", R1), ("R2", R2)):
            c = np.array([_cal(store.get(unit(w, b, s))) for s in starts()])
            tr = np.array([store.get(unit(w, b, s))["summary"]["total_return"] for s in starts()])
            row[name] = {"calmar_mean": float(c.mean()), "calmar_sd": float(c.std(ddof=1)),
                         "calmar_range": [float(c.min()), float(c.max())],
                         "total_return_mean": float(tr.mean()), "total_return_sd": float(tr.std(ddof=1))}
        row["R1_over_R2_starts"] = sum(_gt(_cal(store.get(unit(w, R1, s))), _cal(store.get(unit(w, R2, s)))) for s in starts())
        # Block length for the bootstrap (method source note 2026-10-19): PW on the returns
        # sizes a mean's variance; the Calmar a drawdown reads also depends on volatility
        # clustering, which |r| carries.
        ra, rb = _returns(store.get(unit(w, R2))), _returns(store.get(unit(w, R1)))
        df = pd.concat({"a": ra, "b": rb}, axis=1, join="inner").dropna()
        # Unit records keep no T-bill series: r = 0 here; the hurdle lowers f* by r/s^2.
        row["portfolio_kelly_start0"] = {"R2": portfolio_kelly(ra), "R1": portfolio_kelly(rb)}
        row["pw_block_length_start0"] = {"R2_r": pw_block_length(df["a"].values),
                                         "R2_minus_R1_r": pw_block_length((df["a"] - df["b"]).values),
                                         "R2_abs_r": pw_block_length(np.abs(df["a"].values))}
        row["readable_single_run_diff_R2"] = 2 * math.sqrt(2) * row["R2"]["calmar_sd"]
        row["readable_single_run_diff_R1"] = 2 * math.sqrt(2) * row["R1"]["calmar_sd"]
        out[w] = row
    out["read"] = "No rule: the floor is the yardstick for every single-run portfolio comparison."
    # R211 a's first read (2026-12-20): the regime layer, R2 against R1, the battery's own question since 10-19.
    out["r211_regime_layer"] = r211_evidence(store, R2, R1, r211_floors(store))
    return out


def read_sector_cap(store: Store) -> dict:
    out: dict = {}
    for name, b in (("R2", R2), ("R1", R1)):
        recs = {c: store.get(unit("IS", b, l2_risk_sector_cap_max=c)) for c in CAP_GRID}
        base = recs[0.30]
        others = [c for c in CAP_GRID if c != 0.30]
        rows = {}
        for i, c in enumerate(others):
            folds = sum(_gt(recs[c]["folds"][f]["calmar"], base["folds"][f]["calmar"]) for f in CAP_FOLDS)
            nbrs = [others[j] for j in (i - 1, i + 1) if 0 <= j < len(others)]
            rows[str(c)] = {"calmar": _cal(recs[c]), "beats_030": _gt(_cal(recs[c]), _cal(base)), "folds": f"{folds}/5",
                            "neighbours_beat_030": all(_gt(_cal(recs[n]), _cal(base)) for n in nbrs),
                            "passes": _gt(_cal(recs[c]), _cal(base)) and folds >= 4
                            and all(_gt(_cal(recs[n]), _cal(base)) for n in nbrs)}
        out[f"IS_{name}"] = {"calmar_030": _cal(base), "grid": rows, "decides": name == "R2"}
    a, b = store.get(unit("OOS", R2, l2_risk_sector_cap_max=0.25)), store.get(unit("OOS", R2, l2_risk_sector_cap_max=0.30))
    ahead, of = years_ahead(a, b)
    out["OOS"] = {"rules": [_rule("0.25 beats 0.30 on R2: window Calmar and >= 3 of 4 years",
                                  _gt(_cal(a), _cal(b)) and ahead >= 3, rid="h", calmar=[_cal(a), _cal(b)], years=f"{ahead}/{of}")]}
    out["read"] = ("IS rule (10-17): beats 0.30 over the window, in >= 4 of 5 folds, and both grid neighbours "
                   "other than 0.30 beat 0.30 too; on R2. A pass is a bundle proposal, not a config change.")
    return out


def read_3b(store: Store) -> dict:
    out = {}
    for w in WINDOWS:
        a, b = store.get(unit(w, R2, row2_neutral=False)), store.get(unit(w, R2, row2_neutral=True))
        ahead, of = years_ahead(a, b)
        if w == "IS":
            r = _rule("H: R2 Calmar > R2-neutral over the window and in >= 6 of 8 years",
                      _gt(_cal(a), _cal(b)) and ahead >= 6, rid="h", calmar=[_cal(a), _cal(b)], years=f"{ahead}/{of}")
        else:
            verdict = ("row 2 kept, switch-off withdrawn" if _gt(_cal(a), _cal(b)) and ahead >= 3 else
                       "switch-off stands, weak" if _gt(_cal(a), _cal(b)) else "switch-off stands")
            r = _rule("2015-2018: R2 vs R2-neutral (three outcomes)", None, rid="h", verdict=verdict,
                      calmar=[_cal(a), _cal(b)], years=f"{ahead}/{of}")
        out[w] = {"rules": [r]}
    return out


def engine_losses(rec: dict) -> dict:
    """The engine's realised loss distribution and how many SL exits lost more than the stop
    distance, i.e. gapped through the initial stop (the trade log keeps no stop level)."""
    stop = rec["kwargs"].get("stop_loss_pct") or 0.05
    closed = [t for t in rec["trade_log"] if t.get("pnl_pct") is not None]
    losses = np.array([-t["pnl_pct"] for t in closed if t["pnl_pct"] <= 0])
    sl = [t for t in closed if t.get("exit_reason") == "SL"]
    return {"n": len(closed), "losses": int(len(losses)), "loss_mean": float(losses.mean()) if len(losses) else None,
            "loss_p95": float(np.percentile(losses, 95)) if len(losses) else None,
            "loss_max": float(losses.max()) if len(losses) else None, "stop": stop,
            "sl_n": len(sl),
            # Buckets beyond the stop: within 0.5 pp is the modelled slip (R7 gap median 0.50 %);
            # beyond it is a gap through the stop. (A single "> stop" count also caught the slip.)
            "sl_within_stop": sum(1 for t in sl if -t["pnl_pct"] <= stop),
            "sl_slip_0_to_0_5pp": sum(1 for t in sl if stop < -t["pnl_pct"] <= stop + 0.005),
            "sl_gap_over_0_5pp": sum(1 for t in sl if -t["pnl_pct"] > stop + 0.005),
            "sl_gap_over_2pp": sum(1 for t in sl if -t["pnl_pct"] > stop + 0.02)}


def _growth(rec: dict) -> dict:
    r = _returns(rec)
    g, v = float(np.log1p(r).mean() * 252), float(np.log1p(r).var() * 252)
    from backend.backtest import profit_metrics as pm
    return {"log_growth": g, "max_drawdown": pm.max_drawdown(r),
            "p_ever_halve_model": float(0.5 ** (2 * g / v)) if v > 0 and g > 0 else 1.0}   # Thorp (7.8)


def read_size(store: Store) -> dict:
    """Size cell (ruled 2026-10-19). Its threshold waits on the family ruling; until then a read."""
    arms = {"F15 (live proxy)": lambda w, s: unit(w, R2, s, size_fixed=SIZE_FIXED["F15"]),
            "F10": lambda w, s: unit(w, R2, s, size_fixed=SIZE_FIXED["F10"]),
            "ev_kelly half": lambda w, s: unit(w, R2, s)}
    for c in SIZE_BOOK_C:
        for win in SIZE_BOOK_WINDOWS:
            arms[f"book c{c} w{win or 'all'}"] = (lambda w, s, c=c, win=win: book_unit(w, s, c, win))
    out: dict = {}
    per = {w: {name: [_growth(store.get(mk(w, s))) for s in starts()] for name, mk in arms.items()} for w in WINDOWS}
    for w in WINDOWS:
        row = {name: {k: float(np.median([g[k] for g in gs])) for k in gs[0]} for name, gs in per[w].items()}
        row["rule1_general_formula_start0"] = kelly_general(store.get(unit(w, R2))["trade_log"])
        row["engine_losses_start0"] = {n: engine_losses(store.get(mk(w, 0))) for n, mk in arms.items()
                                       if n in ("F15 (live proxy)", "ev_kelly half")}
        out[w] = row
    base = "F15 (live proxy)"
    rules = []
    for name in arms:
        if name == base:
            continue
        d_is = [a["log_growth"] - b["log_growth"] for a, b in zip(per["IS"][name], per["IS"][base])]
        d_oos = [a["log_growth"] - b["log_growth"] for a, b in zip(per["OOS"][name], per["OOS"][base])]
        ahead = sum(x > 0 for x in d_is)
        rules.append(_rule(f"G-{name}: log growth above F15 at >= 16/20 IS starts and OOS median diff > 0",
                           ahead >= SIZE_GATE_STARTS and float(np.median(d_oos)) > 0, rid=f"g_{name}",
                           is_starts_ahead=f"{ahead}/{N_STARTS}", oos_median_diff=float(np.median(d_oos))))
    out["rules"] = rules
    out["read"] = ("Robustness gate (pre-registered 2026-10-19, vault 9c9ebe84): a pass lifts a rule to the family "
                   "test, it never changes live; no pass: F15 stands. Idle cash earns 0 in the engine, which favours "
                   "F15 over the cash-holding rules. Medians over 20 starts. F15 stands for live (Lock 5 sits on the cap and cannot be backtested). "
                   "Book rules at two windows show whether a zero multiplier comes from the window or the edge.")
    return out


def read_macro_gate(store: Store) -> dict:
    """Robustness gate, not a significance test (pre-registered 2026-10-19): the 20 starts share
    >= 99 % of their days. A pass promotes the question to a family test; it never changes live."""
    out: dict = {}
    for name, b in (("R2", R2), ("R1", R1)):
        row = {}
        for w in WINDOWS:
            on = [store.get(unit(w, b, s)) for s in starts()]
            off = [store.get(unit(w, b, s, **MACRO_OFF)) for s in starts()]
            d = np.array([_cal(f) - _cal(o) for f, o in zip(off, on)])
            row[w] = {"off_over_on_starts": int((d > 0).sum()), "on_over_off_starts": int((d < 0).sum()),
                      "mean_diff_off_minus_on": float(d.mean()),
                      "trades_on_off_start0": [on[0]["engine"]["total_trades"], off[0]["engine"]["total_trades"]],
                      "years_start0": {y: [on[0]["years"][y]["calmar"], off[0]["years"].get(y, {}).get("calmar")]
                                       for y in on[0]["years"]}}
        out[name] = row
    r2 = out["R2"]
    g_off = r2["IS"]["off_over_on_starts"] >= MACRO_GATE_STARTS and r2["OOS"]["mean_diff_off_minus_on"] > 0
    g_on = r2["IS"]["on_over_off_starts"] >= MACRO_GATE_STARTS and r2["OOS"]["mean_diff_off_minus_on"] < 0
    out["rules"] = [_rule("G-off: off beats on at >= 16/20 IS starts (R2) and OOS mean diff > 0", g_off, rid="g_off"),
                    _rule("G-on: on beats off at >= 16/20 IS starts (R2) and OOS mean diff favours on", g_on, rid="g_on")]
    out["read"] = ("Robustness gate. A pass lifts the question to a block-bootstrap test in the family; neither: "
                   "no robust difference, the blackout stays. R1 beside, not deciding.")
    return out


def _first_allocation_after(rec: dict, day: str) -> str | None:
    for d in sorted(rec.get("regime_days", {})):
        if d > day and rec["regime_days"][d]["allocated"] > 0:
            return d
    return None


def read_recovery(store: Store) -> dict:
    r1_2022_dd = store.get(unit("IS", R1))["folds"]["Y2022"]["max_drawdown"]
    base = lambda s: unit("IS", R2, s, regime=RECOVERY["BASE"])
    oos_base = store.get(unit("OOS", R2, regime=RECOVERY["BASE"]))
    out = {"R1_2022_max_dd (criterion 2's bar)": r1_2022_dd}
    for name, v in RECOVERY.items():
        if name == "BASE":
            continue
        pr = paired(store, lambda s: unit("IS", R2, s, regime=v), base)
        dd22 = float(np.mean([store.get(unit("IS", R2, s, regime=v))["folds"]["Y2022"]["max_drawdown"] for s in starts()]))
        oos = _cal(store.get(unit("OOS", R2, regime=v))) - _cal(oos_base)
        out[name] = {"rules": [
            _rule("1: mean paired Calmar diff > 2 SE over 20 starts", pr["mean"] > 2 * pr["se"], rid="c1", **pr),
            _rule("2: 2022 max DD (mean over starts) below R1's 2022 DD", dd22 < r1_2022_dd, rid="c2", dd=dd22),
            _rule("3: 2015-2018 Calmar diff not of the opposite sign", not (pr["mean"] > 0 > oos), rid="c3", oos_diff=oos)],
            "beside": {"first_allocation_after_2020-03-23": _first_allocation_after(store.get(unit("IS", R2, regime=v)), "2020-03-23")}}
    out["read"] = "A variant passes on all three. None passes: recovery speed is not the binding problem (HMM deprioritised)."
    return out


def read_hv1(store: Store) -> dict:
    base = lambda s: unit("IS", R2, s)
    out = {}
    for name, arm in HV1_ARMS.items():
        a = lambda s, arm=arm: unit("IS", R2, s, vix9d_kelly=True, **arm)
        pr = paired(store, a, base)
        a0, b0 = store.get(a(0)), store.get(base(0))
        bs = bootstrap_two_lengths(_returns(a0), _returns(b0))
        oos = _cal(store.get(unit("OOS", R2, vix9d_kelly=True, **arm))) - _cal(store.get(unit("OOS", R2)))
        dd_ok = all(a0["folds"][f]["max_drawdown"] <= b0["folds"][f]["max_drawdown"] for f in ("COVID", "Y2022"))
        out[name] = {"rules": [
            _rule("a: mean paired Calmar diff > 2 SE over 20 starts (robustness)", pr["mean"] > 2 * pr["se"], rid="a", **pr),
            _rule("b: circular block bootstrap (PW on |r|; 21 beside) Calmar diff > 0, p in the Holm family",
                  None if bs["undecided"] else bs["p"] <= FAMILY_ALPHA, rid="b", kind="family", p=bs["p"],
                  verdict="undecided: block-length dependent" if bs["undecided"] else None, **{k: bs[k] for k in ("pw_abs_r", "fixed")}),
            _rule("c: COVID and 2022 max DD not above baseline", dd_ok, rid="c",
                  dd={f: [a0["folds"][f]["max_drawdown"], b0["folds"][f]["max_drawdown"]] for f in ("COVID", "Y2022")}),
            _rule("d: 2015-2018 Calmar diff not of the opposite sign", not (pr["mean"] > 0 > oos), rid="d", oos_diff=oos)],
            "vix9d_missing_days": a0.get("vix9d_missing_days")}
    out["read"] = ("Each arm needs all four; b additionally survives Holm across the family (_family). "
                   "a, c, d are robustness gates.")
    return out


def _reentry_classes(trades: list[dict], days: list[str]) -> dict[str, list[dict]]:
    """Each entry classed by the last exit in the same ticker (10-17 design): win (TP, or TSL with
    pnl > 0), loss (SL, or TSL with pnl <= 0), TIME; bins in sessions 0 / 1-3 / 4-7 / 8-14 / 15-30;
    no exit in the last 30 sessions = fresh."""
    pos = {d: i for i, d in enumerate(days)}
    bins = ((0, 0, "0"), (1, 3, "1-3"), (4, 7, "4-7"), (8, 14, "8-14"), (15, 30, "15-30"))
    exits: dict[str, list[tuple[int, str, int]]] = {}
    for n, t in enumerate(trades):
        if not t.get("exit_date") or t.get("pnl") is None:
            continue
        r = t["exit_reason"]
        cls = ("win" if r == "TP" or (r == "TSL" and t["pnl"] > 0) else
               "loss" if r in ("SL", "TSL") else "TIME" if r == "TIME" else None)
        if cls and t["exit_date"] in pos:
            exits.setdefault(t["ticker"], []).append((pos[t["exit_date"]], cls, n))
    out: dict[str, list[dict]] = {"fresh": []}
    for n, t in enumerate(trades):
        if t.get("pnl_pct") is None or t["entry_date"] not in pos:
            continue
        i = pos[t["entry_date"]]
        # Exits run before entries in the engine's day, so an exit on the entry day is prior
        # (the 0 bin) unless it is this trade's own same-day exit.
        prior = [(j, c) for j, c, m in exits.get(t["ticker"], []) if j <= i and m != n]
        last = max(prior, default=None)
        gap = i - last[0] if last else None
        if last is None or gap > 30:
            out["fresh"].append(t)
            continue
        label = next(name for lo, hi, name in bins if lo <= gap <= hi)
        out.setdefault(f"{last[1]}_{label}", []).append(t)
    return out


def read_cooloff(store: Store) -> dict:
    from backend.backtest import profit_metrics as pm
    out: dict = {}
    pct = lambda ts: [t["pnl_pct"] for t in ts]
    for w in WINDOWS:
        for name, b in (("R1", R1), ("R2", R2)):
            rec = store.get(unit(w, b, **COOLOFF_00))
            cls = _reentry_classes(rec["trade_log"], rec["trading_days"])
            fresh = pct(cls["fresh"])
            row = {"n_fresh": len(fresh), "fresh_mean": float(np.mean(fresh)) if fresh else None}
            for k in sorted(cls):
                if k != "fresh":
                    row[k] = {**welch(pct(cls[k]), fresh),
                              "stop_share": float(np.mean([t["exit_reason"] in ("SL", "TSL") for t in cls[k]]))}
            row["win_1-7"] = welch(pct(cls.get("win_1-3", []) + cls.get("win_4-7", [])), fresh)
            out[f"{w}_{name}"] = row
    is_, oos = out["IS_R1"], out["OOS_R1"]
    ci = lambda x: x.get("ci95") or [float("nan")] * 2
    rules = [
        _rule("H-TP: win re-entries 1-7 below fresh, CI below 0 on 2019-2026, same sign 2015-2018",
              ci(is_["win_1-7"])[1] < 0 and (oos["win_1-7"]["diff"] or 0) < 0, rid="h_tp", kind="family",
              p=is_["win_1-7"].get("p_below_0"), IS=is_["win_1-7"], OOS=oos["win_1-7"]),
        _rule("H-SL: loss re-entries 1-3: CI includes 0 or above on 2019-2026; not significantly negative 2015-2018",
              ci(is_.get("loss_1-3", {}))[1] >= 0 and not ci(oos.get("loss_1-3", {}))[1] < 0, rid="h_sl",
              IS=is_.get("loss_1-3"), OOS=oos.get("loss_1-3")),
    ]
    ha = {}
    for w in WINDOWS:
        seeds = [store.get(u) for u in rnd_units(unit(w, R1))]
        ha[w] = {"median_alpha_tbill": float(np.median([s["alpha_tbill"] for s in seeds])),
                 "share_calmar_over_spy_em": float(np.mean([_gt(s["calmar"], s["spy_em_calmar"]) for s in seeds]))}
    rules.append(_rule("H-A: median RND-on-R1 alpha > 0 (T-bill) and >= 80 % of seeds above SPY-EM Calmar; same sign 2015-2018",
                       ha["IS"]["median_alpha_tbill"] > 0 and ha["IS"]["share_calmar_over_spy_em"] >= 0.8
                       and ha["OOS"]["median_alpha_tbill"] > 0, rid="h_a", **ha))
    out["rules"] = rules
    out["read"] = ("R1 decides, R2 beside. The 0-session bin is reported separately (declared deviation 10-17); "
                   "the rules read the bins as written. A candidate length goes to a portfolio confirmation run, "
                   "never straight to config.")
    return out


ETF_MAJORITY = N_STARTS // 2 + 1      # 6C: the median start meets the criterion (11 of 20)


def read_etf(store: Store) -> dict:
    """6C (ruled 2026-10-19): an arm passes if `_meets_criterion` holds against the null arm at
    start 0 AND on the same start's pair at >= 11 of 20 starts (the median start meets it). A
    25-arm grid read at one start is where noise picks the winner (the cap sweep: Calmar 1.65 ->
    1.12 between neighbours). The criterion was written 2026-07-17 for engine.py; here it is
    read on engine_fast, so the 0.15 decision's evidence is not of its 07-17 form."""
    from backend.backtest.etf_penalty_sweep import _meets_criterion
    # One drawdown definition for every cell (PRODUCTION_GAP row 38, 2026-12-07): profit_metrics' from the unit's
    # equity curve, as the other cells read, not the engine's rounded figure. Both are fractions.
    m = lambda rec: {**rec["engine"], "max_drawdown": rec["summary"]["max_drawdown"]}
    null = lambda s: m(store.get(unit("IS", R2, s, l2_risk_etf_penalty=None)))
    nulls = [null(s) for s in starts()]
    grid = {}
    for r in ETF_RATES:
        row = {}
        for f in ETF_FLOORS:
            arm = [m(store.get(unit("IS", R2, s, l2_risk_etf_penalty=r, l2_risk_etf_floor=f))) for s in starts()]
            met = [_meets_criterion(a, n) for a, n in zip(arm, nulls)]
            e = arm[0]
            row[str(f)] = {"profit_factor": e["profit_factor"], "cagr": e["cagr"], "max_drawdown": e["max_drawdown"],
                           "meets_start0": met[0], "meets_starts": f"{sum(met)}/{N_STARTS}",
                           "passes": met[0] and sum(met) >= ETF_MAJORITY}
        grid[str(r)] = {"floors": row, "floors_passing": sum(v["passes"] for v in row.values())}
    live = grid["0.15"]["floors"]["-1.0"]
    return {"null": nulls[0], "grid": grid,
            "rules": [_rule("live 0.15 / -1.0 meets the 07-17 criterion at start 0 and at >= 11 of 20 paired starts",
                            live["passes"], rid="live_015", **live)],
            "read": ("07-17 criterion (written for engine.py, read here on engine_fast) vs no penalty: PF +2 %, "
                     "or CAGR +0.5 pp with max DD no worse than +1 pp; at start 0 and on >= 11 of 20 paired starts. "
                     "Prefer a rate that passes across floors over the single best cell (the sweep's own docstring). "
                     "Live 0.15 / -1.0 stays until this is read.")}


# ── Flips against the archive (7C, ruled 2026-10-19) ─────────────────────────
#
# The archived 2026-10-17 numbers are before-numbers, not a gate. A rule whose outcome
# reverses against its archived outcome is a finding: its new outcome is not used until
# the flip is attributed to one named fix by reverting each fix since the archive commit,
# one at a time, and diffing the trade logs. A flip no single revert restores, or that
# several restore, stays unexplained: an interaction or a bug, and neither verdict is used.

FIXES = {   # every engine fix since the 10-17 archive commits, as the run() kwargs that revert it
    "vix_ge (7cfbb8b)":            ("7cfbb8b", {"vix_block_inclusive": False}),
    "r7_stop_slip (58916ea)":      ("58916ea", {"stop_slip": (0.0, 0.0)}),
    "macro_rows_7_10 (60ea0f3)":   ("60ea0f3", {"macro_blackout": False}),
    "r8_intraday_tp_24b (8177535)": ("8177535", {"intraday_tp": False}),
    "cooloff_window_row23 (6f3921d)": ("6f3921d", {"cooloff_per_exit": False}),
    "etf_penalty_row11 (6e22f5a)": ("6e22f5a", {"l2_risk_etf_penalty": None}),
    "overflow_row14 (3d921a7)":    ("3d921a7", {"l2_risk_overflow_step": math.inf}),
    "sessions_row36 (75c5653)":    ("75c5653", {"session_calendar": False}),
    "exposure_row37 (75c5653)":    ("75c5653", {"exposure_on_start": False}),
    "gap_floor_row39 (8cd74f7)":   ("8cd74f7", {"fill_floor_low": False}),
}

_PR = VAULT_NOTES + "2026-10-16-apex-profit-read-preregistration.md"
_OOS = VAULT_NOTES + "2026-10-17-apex-oos-profit-read-2015-2018-preregistration.md"


def rule_index(v, prefix: str = "") -> dict:
    """Every rule in a verdict with an id, keyed by its path: `passed`, or `verdict` for a
    three-outcome rule."""
    out = {}
    if isinstance(v, dict):
        if v.get("id") and "rule" in v:
            out[(prefix + "." if prefix else "") + v["id"]] = v["passed"] if v["passed"] is not None else v.get("verdict")
        for k, x in v.items():
            if k != "rules":
                out.update(rule_index(x, f"{prefix}.{k}" if prefix else k))
        for r in v.get("rules", []):
            out.update(rule_index(r, prefix))
    return out


def _cap_any(v) -> bool:
    return any(x["passes"] for x in v["IS_R2"]["grid"].values())


def _all(*keys):
    return lambda idx, v: all(idx[k] for k in keys)


# (cell, what, getter(index, verdict), archived outcome, archive commit, source)
ARCHIVED = [
    ("profit_read", "IS signal edge R2", "IS.edge_R2", False, "824150a", _PR + " result 1"),
    ("profit_read", "IS signal edge R1 (exp. b, rank 198/200)", "IS.edge_R1", True, "824150a", _PR + " experiment b"),
    ("profit_read", "IS regime layer", "IS.regime_layer", False, "824150a", _PR + " result 2"),
    ("profit_read", "IS against the market", "IS.vs_market", False, "824150a", _PR + " result 3"),
    ("profit_read", "OOS signal edge R2", "OOS.edge_R2", False, "824150a", _OOS + " result 1a"),
    ("profit_read", "OOS signal edge R1", "OOS.edge_R1", False, "824150a", _OOS + " result 1b"),
    ("profit_read", "OOS regime layer", "OOS.regime_layer", False, "824150a", _OOS + " result 2"),
    ("profit_read", "OOS against the market", "OOS.vs_market", False, "824150a", _OOS + " result 3"),
    ("profit_read", "OOS cooloffs", "OOS.cooloffs", True, "824150a", _OOS + " result 4"),
    ("sector_cap", "IS: some value beats 0.30 on R2", lambda idx, v: _cap_any(v), False, "824150a",
     VAULT_NOTES + "2026-10-17-apex-sector-cap-sweep-preregistration.md result + extension"),
    ("sector_cap", "OOS 0.25 beats 0.30", "OOS.h", False, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-sector-cap-sweep-preregistration.md OOS result"),
    ("regime_weights_3b", "IS H", "IS.h", False, "824150a", VAULT_NOTES + "2026-10-17-apex-regime-weights-hypothesis-3b.md"),
    ("regime_weights_3b", "OOS three outcomes", "OOS.h", "switch-off stands", "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-regime-weights-hypothesis-3b.md 2015-2018"),
    ("regime_recovery", "F10 passes all three", _all("F10.c1", "F10.c2", "F10.c3"), True, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-regime-slow-reopening-mechanism-test.md"),
    ("regime_recovery", "F15 passes all three", _all("F15.c1", "F15.c2", "F15.c3"), True, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-regime-slow-reopening-mechanism-test.md"),
    ("regime_recovery", "D80 passes all three", _all("D80.c1", "D80.c2", "D80.c3"), False, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-regime-slow-reopening-mechanism-test.md"),
    ("cooloff_mechanism", "H-TP", "h_tp", False, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-cooloff-mechanism-and-exits-baseline-hypotheses.md result 1"),
    ("cooloff_mechanism", "H-SL", "h_sl", True, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-cooloff-mechanism-and-exits-baseline-hypotheses.md result 2"),
    ("cooloff_mechanism", "H-A", "h_a", False, "3fe8aad",
     VAULT_NOTES + "2026-10-17-apex-cooloff-mechanism-and-exits-baseline-hypotheses.md result 3"),
    ("etf_penalty", "live 0.15 / -1.0 meets the criterion (07-17, engine.py)", "live_015", True, None,
     VAULT_NOTES + "2026-10-17-apex-scope-for-sunday-2026-10-18.md (07-17 sweep)"),
]


def _archived_value(get, verdict: dict):
    idx = rule_index(verdict)
    return get(idx, verdict) if callable(get) else idx[get]


def flips(verdicts: dict, explained: dict | None = None) -> list[dict]:
    """Archived rules whose outcome reversed. `use` is True only when the flip is explained
    by exactly one named fix (`explain`); otherwise neither the old nor the new verdict is used."""
    out = []
    for cell, what, get, then, commit, src in ARCHIVED:
        v = verdicts.get(cell, {})
        if "blocked" in v or "incomplete" in v or not v:
            continue
        now = _archived_value(get, v)
        if now == then:
            continue
        e = (explained or {}).get(f"{cell}:{what}")
        out.append({"cell": cell, "rule": what, "archived": then, "now": now, "archive_commit": commit, "source": src,
                    "explained_by": e["fix"] if e and e["status"] == "explained" else None,
                    "status": e["status"] if e else "unexplained: run --explain " + cell,
                    "attribution_source": e.get("source") if e else None,
                    "use": bool(e and e["status"] == "explained")})
    return out


def _ablate(u: Unit, revert: dict) -> Unit:
    ref = _ablate(u.rnd_ref, revert) if u.rnd_ref is not None else None
    book = _ablate(u.book_ref, revert) if u.book_ref is not None else None
    return Unit(u.window, u.start, _frozen({**u.kwargs, **revert}), u.regime, ref, u.seed, u.vix9d_kelly,
                book, u.book_c, u.book_window)


class AblatedStore:
    """The cell's readers, unchanged, see every unit with one fix reverted."""
    def __init__(self, store: Store, revert: dict):
        self.store, self.revert = store, revert

    def get(self, u: Unit) -> dict:
        return self.store.get(_ablate(u, self.revert))

    def has(self, u: Unit) -> bool:
        return self.store.has(_ablate(u, self.revert))


def applicable_fixes(cell: Cell, commit: str | None, is_ancestor: Callable[[str, str], bool]) -> dict[str, dict]:
    """Fixes the archive run did not have and the cell does not set itself (reverting the ETF
    penalty in the ETF cell is the cell's own null arm, not an attribution)."""
    own = {k for u in cell.units for k in u.kwargs if k not in dict(unit("IS", R2).kw)}
    return {n: kw for n, (c, kw) in FIXES.items()
            if not (commit and is_ancestor(c, commit)) and not (set(kw) & own)}


def trade_log_diff(new: list[dict], old: list[dict]) -> dict:
    """Trades keyed by (ticker, entry_date): only in the fixed run, only with the fix reverted,
    and shared trades whose exit differs. The signature a fix leaves is in these rows."""
    key = lambda t: (t["ticker"], t["entry_date"])
    a, b = {key(t): t for t in new}, {key(t): t for t in old}
    changed = [{"ticker": k[0], "entry_date": k[1], "fixed": [a[k].get("exit_reason"), a[k].get("exit_date")],
                "reverted": [b[k].get("exit_reason"), b[k].get("exit_date")]}
               for k in sorted(set(a) & set(b))
               if (a[k].get("exit_reason"), a[k].get("exit_date")) != (b[k].get("exit_reason"), b[k].get("exit_date"))]
    return {"only_fixed": len(set(a) - set(b)), "only_reverted": len(set(b) - set(a)), "exit_changed": len(changed),
            "examples": {"only_fixed": [list(k) for k in sorted(set(a) - set(b))[:5]],
                         "only_reverted": [list(k) for k in sorted(set(b) - set(a))[:5]],
                         "exit_changed": changed[:5]}}


def explain(cell: Cell, store: Store, verdict: dict, is_ancestor: Callable[[str, str], bool],
            run_unit: Callable[[Unit], None] | None = None) -> dict:
    """For each of the cell's flips: re-read the cell with each applicable fix reverted (running
    missing units through `run_unit` when given) and classify. explained = exactly one revert
    restores the archived outcome and its start-0 trade logs differ from the fixed run."""
    out = {}
    for f in flips({cell.name: verdict}):
        archived_row = next(r for r in ARCHIVED if r[0] == cell.name and r[1] == f["rule"])
        restores, tried = [], {}
        for name, revert in applicable_fixes(cell, f["archive_commit"], is_ancestor).items():
            if run_unit is not None:
                for u in ordered([_ablate(u, revert) for u in cell.units]):
                    if not store.has(u):
                        run_unit(u)
            try:
                back = _archived_value(archived_row[2], cell.read(AblatedStore(store, revert)))
            except MissingUnit as e:
                tried[name] = {"incomplete": e.args[0].key()}
                continue
            diffs = {u.key(): trade_log_diff(store.get(u)["trade_log"], store.get(_ablate(u, revert))["trade_log"])
                     for u in cell.units if u.start == 0 and u.rnd_ref is None}
            moved = any(d["only_fixed"] or d["only_reverted"] or d["exit_changed"] for d in diffs.values())
            tried[name] = {"outcome_reverted": back, "restores_archived": back == f["archived"],
                           "trade_logs_differ": moved, "diff": diffs}
            if back == f["archived"] and moved:
                restores.append(name)
        status = ("explained" if len(restores) == 1 else
                  "unexplained: no single fix restores it (interaction or bug)" if not restores else
                  "unexplained: several fixes restore it (" + ", ".join(restores) + ")")
        out[f"{cell.name}:{f['rule']}"] = {"status": status, "fix": restores[0] if len(restores) == 1 else None,
                                           "tried": tried}
    return out


# ── Running ───────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def regime_constants(patch: dict):
    from backend.regime import regime_bayes as rb
    old = {k: getattr(rb, k) for k in patch}
    try:
        for k, v in patch.items():
            setattr(rb, k, v)
        yield
    finally:
        for k, v in old.items():
            setattr(rb, k, v)


def vix9d_kelly_factor(close: pd.Series, days: list[str]) -> tuple[dict[str, float], int]:
    """k(t) = 0.75 - 0.50 * pct(t), pct = rank of the day's ^VIX9D close among the last 63
    sessions (0 lowest, 1 highest; ties at their mid-rank). A day without a close keeps the
    engine's 0.50 and is counted."""
    c = close.dropna()

    def _pct(w: np.ndarray) -> float:
        x = w[-1]
        return ((w < x).sum() + 0.5 * ((w == x).sum() - 1)) / (len(w) - 1)
    pct = c.rolling(VIX9D_WINDOW).apply(_pct, raw=True).dropna()
    by_day = {d.date().isoformat(): float(0.75 - 0.50 * p) for d, p in pct.items()}
    k = {d: by_day[d] for d in days if d in by_day}
    return k, len(days) - len(k)


class Runner:
    def __init__(self, store: Store, commit: str):
        self.store, self.commit = store, commit
        self.pre: dict[str, dict] = {}
        self.market: dict[str, dict] = {}
        self.timelines: dict[tuple, dict] = {}
        self.inc: dict | None = None

    def _window(self, w: str) -> dict:
        if w not in self.pre:
            if getattr(self, "frozen", False):
                # A worker never builds a precompute: concurrent cache writes are the 09-16 trap.
                raise RuntimeError(f"window {w} was not precomputed before the workers started")
            import yfinance as yf
            from backend.backtest.engine_fast import precompute
            a, b = WINDOWS[w]
            t0 = time.time()
            self.pre[w] = precompute(a, b)
            print(f"[{w}] precompute {time.time() - t0:.0f}s, {len(self.pre[w]['trading_days'])} sessions", flush=True)
            end = (pd.Timestamp(b) + pd.Timedelta(days=1)).date().isoformat()
            irx = yf.download("^IRX", start=a, end=end, progress=False, auto_adjust=False)
            v9 = yf.download("^VIX9D", start=(pd.Timestamp(a) - pd.Timedelta(days=130)).date().isoformat(),
                             end=end, progress=False, auto_adjust=False)
            from backend.backtest import profit_metrics as pm
            irx_c = irx["Close"].squeeze() if not irx.empty else pd.Series(dtype=float)
            self.market[w] = {"spy": self.pre[w]["raw_data"]["SPY"]["Close"].dropna(),
                              "rf": (irx_c / 100 / pm.TRADING_DAYS).rename("rf"),
                              "vix9d": v9["Close"].squeeze() if not v9.empty else pd.Series(dtype=float)}
        return self.pre[w]

    def _timeline(self, w: str, regime: tuple, universe: str | None = None) -> dict:
        """One regime timeline per window, regime patch and universe (M5 (A), R156 a: a point-in-time universe masks
        the regime's inputs, so its timeline is its own; today's list keeps the (w, regime) key)."""
        from backend.backtest.engine_fast import build_regime_timeline
        from backend.backtest.universe import load as load_universe
        key = (w, regime) if universe in (None, "", "today") else (w, regime, universe)
        if key not in self.timelines:
            pre = {k: v for k, v in self._window(w).items() if k != "regime_timeline"}
            with regime_constants(dict(regime)):
                u = load_universe(universe)
                self.timelines[key] = build_regime_timeline(pre) if u is None else build_regime_timeline(pre, u)
        return self.timelines[key]

    def incumbent(self) -> dict:
        if self.inc is None:
            from backend.backtest.profit_read_2026_10 import incumbent_from_live
            self.inc = incumbent_from_live()
        return self.inc

    def engine(self, u: Unit, over: dict | None = None, extra: dict | None = None) -> tuple[dict, dict]:
        """The one engine call for a unit, returning (result, kwargs). The result carries `gap_bounds`
        (gap_bounds.describe) and `gaps` (open_rows) for the run's effective regime flag.

        Added 2026-11-24 (Niclas 2026-11-23: "battery.Runner är rätt plats, eftersom alla L3-armar passerar
        den"). `run` already stored `gaps` on its units, but the L3 arms (ladder T5/T6, and through
        `ladder._engine` the cards exits_l3_m4, exits_atr, exits_capped_stop, S14 R1) copied this call and
        used the Runner only for the window, the timeline and the incumbent, so their results carried no bound
        line. Condition (same ruling): the bounds are metadata read at run time, never part of `Unit.key()`
        or a cache key, so a PRODUCTION_GAP.md change invalidates no stored unit. Vault
        raw/notes/2026-11/2026-11-23-apex-q-par-read-three-gap-rows-outside-gap-bounds.md."""
        from backend.backtest.engine_fast import run
        from backend.backtest.gap_bounds import describe, open_rows
        pre = self._window(u.window)
        days = pre["trading_days"][u.start:]
        pre_u = dict(pre)                      # own dict: the timeline below is per regime patch
        if u.regime_layer:
            pre_u["regime_timeline"] = self._timeline(u.window, u.regime, u.kwargs.get("universe"))
        kw = {**self.incumbent(), **u.kwargs, **(over or {})}
        with regime_constants(dict(u.regime)):
            res = run(days[0].isoformat(), days[-1].isoformat(), initial_balance=10_000.0,
                      precomputed=pre_u, **kw, **(extra or {}))
        layer = bool(kw.get("regime_layer", False))
        res["gap_bounds"] = describe(layer, universe=kw.get("universe"), first_day=days[0].isoformat())
        res["gaps"] = open_rows(regime_layer=layer, first_day=days[0].isoformat())   # window-bounded defects (row 35)
        from backend.backtest.coverage import gap_summary
        res["coverage_gaps"] = gap_summary(pre, days[0].isoformat())   # the census's gap days in this unit (CHECK 106)
        return res, kw

    def run(self, u: Unit) -> dict:
        from backend.backtest import profit_metrics as pm
        pre = self._window(u.window)
        mk = self.market[u.window]
        days = pre["trading_days"][u.start:]
        extra, missing = {}, None
        if u.vix9d_kelly:
            extra["kelly_factor"], missing = vix9d_kelly_factor(mk["vix9d"], [d.isoformat() for d in days])
        if u.book_ref is not None:
            base = self.store.get(u.book_ref)
            extra["exposure_factor"] = book_exposure_factor(_returns(base), mk["rf"], u.book_c, u.book_window)
        if u.rnd_ref is not None:
            ref = self.store.get(u.rnd_ref)
            extra["random_entries"] = {"seed": u.seed, "per_day": ref["entries_per_day"],
                                       "open_cap": ref["open_after_entries"]}
        res, kw = self.engine(u, extra=extra)
        r = pm.daily_returns(res["equity_curve"])
        closed = [t for t in res["trade_log"] if t.get("pnl") is not None]
        if u.rnd_ref is not None:
            dep = pm.deployed_fraction(res["trade_log"], res["equity_curve"])
            em = pm.spy_em_returns(mk["spy"], r.index, float(dep.mean()) if len(dep) else 0.0, mk["rf"])
            m = mk["spy"].pct_change().reindex(r.index)
            return {"unit": u.key(), "seed": u.seed, "commit": self.commit, "trades": len(closed),
                    "expectancy": pm.expectancy(closed), "total_return": float((1 + r).prod() - 1),
                    "max_drawdown": pm.max_drawdown(r), "calmar": pm.calmar(r),
                    "alpha_tbill": pm.alpha_beta(r, m, mk["rf"])["alpha_annual"], "spy_em_calmar": pm.calmar(em),
                    "gap_bounds": res["gap_bounds"], "coverage_gaps": res.get("coverage_gaps")}
        summ = pm.summary(res, mk["spy"], 0.0)
        summ["vs_spy_tbill"] = pm.summary(res, mk["spy"], mk["rf"])["vs_spy"]
        rec = {"unit": u.key(), "window": u.window, "start": u.start, "first_day": days[0].isoformat(),
               "kwargs": kw, "regime_patch": dict(u.regime), "vix9d_kelly": u.vix9d_kelly,
               "vix9d_missing_days": missing, "commit": self.commit,
               "gaps": res["gaps"], "gap_bounds": res["gap_bounds"], "coverage_gaps": res.get("coverage_gaps"),
               "summary": summ, "years": years_of(r), "folds": folds_of(r, u.window),
               "engine": {k: res[k] for k in ("profit_factor", "cagr", "max_drawdown", "total_trades", "win_rate")},
               "entries_per_day": _entries_per_day(res["trade_log"]),
               "open_after_entries": open_after_entries(res["trade_log"], [d.isoformat() for d in days]),
               "trading_days": [d.isoformat() for d in days],
               "equity_curve": res["equity_curve"], "trade_log": res["trade_log"]}
        if "m4" in res:      # an arm that models L0's M4 halt (engine_fast, 2026-12-20): its halts, sessions, resets
            rec["m4"] = res["m4"]
        if u.regime_layer:
            tl = self._timeline(u.window, u.regime, u.kwargs.get("universe"))["days"]
            rec["regime_days"] = {d: {"bucket": v["bucket"], "allocated": sum(1 for a in v["allocation"].values() if a > 0)}
                                  for d, v in tl.items()}
        if u.start == 0 and u.rnd_ref is None:
            frac = summ["mean_deployed"]
            rec["spy_em"] = {}
            for leg, cash in (("cash0", 0.0), ("tbill", mk["rf"])):
                er = pm.spy_em_returns(mk["spy"], r.index, frac, cash)
                rec["spy_em"][leg] = {"fraction": frac, "total_return": float((1 + er).prod() - 1),
                                      "max_drawdown": pm.max_drawdown(er), "calmar": pm.calmar(er)}
        return rec


_WORKER_RUNNER: "Runner | None" = None


def _work(u: Unit) -> tuple[str, dict]:
    return u.key(), _WORKER_RUNNER.run(u)


def run_units(runner: "Runner", todo: list[Unit], workers: int = 1, log=print) -> None:
    """Run and store `todo`. workers > 1 (ruled 2026-10-19): every window, regime timeline and the
    incumbent are built in this process first; workers are forked after and only run engines (a
    worker that would build a precompute raises). Units that copy a reference (RND, book) run in
    a second phase, after every reference is stored. Each record is the same as a serial run's
    (test: test_parallel_runner_writes_what_serial_writes)."""
    global _WORKER_RUNNER
    t0 = time.time()
    if workers <= 1:
        for i, u in enumerate(todo, 1):
            runner.store.put(u, runner.run(u))
            if i % 10 == 0 or i == len(todo):
                log(f"{i}/{len(todo)} units, {time.time() - t0:.0f}s")
        return
    import multiprocessing as mp
    for u in todo:
        runner._window(u.window)
        if u.regime_layer:
            runner._timeline(u.window, u.regime, u.kwargs.get("universe"))
    runner.incumbent()
    runner.frozen = True
    _WORKER_RUNNER = runner
    phases = [[u for u in todo if u.rnd_ref is None and u.book_ref is None],
              [u for u in todo if u.rnd_ref is not None or u.book_ref is not None]]
    by_key = {u.key(): u for u in todo}
    done = 0
    with mp.get_context("fork").Pool(workers) as pool:
        for phase in phases:
            for key, rec in pool.imap_unordered(_work, phase, chunksize=1):
                runner.store.put(by_key[key], rec)
                done += 1
                if done % 10 == 0 or done == len(todo):
                    log(f"{done}/{len(todo)} units, {time.time() - t0:.0f}s ({workers} workers)")


def _entries_per_day(trade_log: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for t in trade_log:
        out[t["entry_date"]] = out.get(t["entry_date"], 0) + 1
    return out


def open_after_entries(trade_log: list[dict], days: list[str]) -> dict[str, int]:
    """Open positions at the end of each session's entries: exits run before entries in the
    engine's day, so a trade that exits on d is closed by then and one entered on d is open."""
    delta: dict[str, int] = {}
    for t in trade_log:
        delta[t["entry_date"]] = delta.get(t["entry_date"], 0) + 1
        if t.get("exit_date"):
            delta[t["exit_date"]] = delta.get(t["exit_date"], 0) - 1
    out, n, before = {}, 0, sorted(k for k in delta if k < days[0]) if days else []
    n = sum(delta[k] for k in before)
    for d in days:
        n += delta.get(d, 0)
        out[d] = n
    return out


def ordered(units: list[Unit]) -> list[Unit]:
    """Unique units, references before the RND units that copy their entry counts, window by window."""
    seen: dict[str, Unit] = {}
    for u in units:
        for ref in (u.rnd_ref, u.book_ref):
            if ref is not None:
                seen.setdefault(ref.key(), ref)
        seen.setdefault(u.key(), u)
    return sorted(seen.values(), key=lambda u: (u.window, u.rnd_ref is not None or u.book_ref is not None, u.key()))


def git_state() -> tuple[str, bool]:
    head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"],
                                capture_output=True, text=True).stdout.strip())
    return head, dirty


def plan(cells: dict[str, Cell], store: Store) -> dict:
    out = {}
    for c in cells.values():
        u = ordered(c.units)
        out[c.name] = {"units": len(u), "done": sum(store.has(x) for x in u), "blocked": c.blocked, "note": c.note}
    allu = ordered([u for c in cells.values() for u in c.units])
    out["_total"] = {"unique_units": len(allu), "done": sum(store.has(x) for x in allu),
                     "rnd_units": sum(x.rnd_ref is not None for x in allu)}
    return out


SCRIPT = "backend/backtest/battery_2026_10.py"


def producer(commit: str, argv: list[str], why: str) -> dict:
    """The block the vault's data_provenance_check reads on an archived result (2026-10-19): this
    script at a pushed commit, how it was run, and the note that says why."""
    return {"repo": "apex", "commit": commit, "script": SCRIPT,
            "run": "python -u -m backend.backtest.battery_2026_10 " + " ".join(argv), "why": why}


# ── Identical arms (ruling 2026-10-20) ────────────────────────────────────────
# A cell whose reference units differ in settings but return identical records is refused,
# naming the parameters, unless the pair is explained here with its evidence: "no effect in
# this window" and "never reached the engine" look the same in the output.
EXPLAINED_IDENTICAL = {
    frozenset({unit("OOS", R2, vix9d_kelly=True).key(), unit("OOS", R2, vix9d_kelly=True, l1_eligibility_vix_max=None).key()}):
        "H-V1 V1a/V1b, OOS start 0: the VIX block off (l1_eligibility_vix_max None) is wired, since the same arm moves IS "
        "start 0 from 1,670 to 1,752 trades, and in OOS it had nothing to stop: the 9 days with VIX >= 30 "
        "(2015-08-24..2018-12-26) carry no entry even with the block off (checked 2026-10-20).",
}


def identical_refs(cell: "Cell", store: "Store") -> list[dict]:
    """The cell's stored reference units, grouped by window and start; IdenticalArms names any
    unexplained identical pair."""
    from backend.backtest.archive_guard import refuse_identical
    refs = [u for u in ordered(cell.units) if u.rnd_ref is None and u.book_ref is None and store.has(u)]
    out = []
    for key in sorted({(u.window, u.start) for u in refs}):
        group = [u for u in refs if (u.window, u.start) == key]
        arms = {u.key(): ({**dict(u.kwargs), "_regime": u.regime, "_vix9d_kelly": u.vix9d_kelly},
                          [store.get(u).get("trade_log"), store.get(u).get("summary")]) for u in group}
        out += refuse_identical(arms, EXPLAINED_IDENTICAL)
    return out


def risk_and_capital(cell: Cell, store: Store) -> dict:
    """Beside every cell's own rules, never a rule (Niclas 2026-12-20): per arm (window and overrides, starts pooled),
    Calmar, max drawdown, CAGR, profit per capital-day, turnover, and where L0's M4 drawdown halt (shared constant,
    backend/config.py) would have stopped the path: the engine counts, it does not halt. RND units are left out (their
    paths copy another unit's entry counts). A unit that has not run is counted, not skipped."""
    from backend.backtest import profit_metrics as pm
    from backend.config import LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX as m4
    arms: dict = {}
    for u in cell.units:
        if u.rnd_ref is not None:
            continue
        label = json.dumps([u.window, dict(u.kw), dict(u.regime), u.vix9d_kelly, u.book_c, u.book_window],
                           default=str, sort_keys=True)
        a = arms.setdefault(label, {"units": 0, "missing": 0, "rows": []})
        a["units"] += 1
        if not store.has(u):
            a["missing"] += 1
            continue
        rec = store.get(u)
        r = _returns(rec)
        a["rows"].append({"start": u.start, "calmar": rec["summary"].get("calmar"),
                          "max_drawdown": rec["summary"].get("max_drawdown"), "cagr": rec["summary"].get("cagr"),
                          "m4": pm.m4_halt(r, m4), "m4_modelled": rec.get("m4"),
                          **pm.capital_days(rec["trade_log"], rec["equity_curve"])})
    out = {}
    for label, a in arms.items():
        rows = a.pop("rows")
        med = lambda k: float(np.median([x[k] for x in rows if x[k] is not None])) if any(x[k] is not None for x in rows) else None
        out[label] = {**a, "m4_threshold": m4, "starts_read": len(rows),
                      "median": {k: med(k) for k in ("calmar", "max_drawdown", "cagr", "profit_per_capital_day_252",
                                                     "turnover_per_year", "mean_hold_days")},
                      "starts_halted": sum(x["m4"]["first_halt"] is not None for x in rows),
                      "median_share_after_halt": float(np.median([x["m4"]["share_after"] for x in rows])) if rows else None,
                      "by_start": rows}
    return out


def read_all(cells: dict[str, Cell], store: Store, outdir: Path, commit: str = "", argv: list[str] = ()) -> dict:
    verdicts: dict = {}
    for c in cells.values():
        if c.blocked:
            v = {"blocked": c.blocked}
        else:
            try:
                same = identical_refs(c, store)
                v = c.read(store)
                if same:
                    v["identical_arms_explained"] = same
            except MissingUnit as e:
                v = {"incomplete": f"unit {e.args[0].key()} ({e.args[0].window}) has not run"}
            except IdenticalArms as e:
                v = {"refused": f"identical arms: {e}"}
            v["risk_and_capital"] = risk_and_capital(c, store)
        v["note"] = c.note
        v["producer"] = producer(commit, list(argv), c.note.split(" ")[0])
        verdicts[c.name] = v
        (outdir / "verdicts").mkdir(exist_ok=True)
        (outdir / "verdicts" / f"{c.name}.json").write_text(json.dumps(v, indent=1, default=str))
    explained = {}
    for f in sorted((outdir / "explanations").glob("*.json")) if (outdir / "explanations").exists() else []:
        explained.update(json.loads(f.read_text()))
    verdicts["_flips"] = flips(verdicts, explained)
    verdicts["_family"] = family_read(verdicts)
    (outdir / "verdicts" / "_family.json").write_text(json.dumps(verdicts["_family"], indent=1, default=str))
    (outdir / "verdicts" / "_flips.json").write_text(json.dumps(verdicts["_flips"], indent=1, default=str))
    return verdicts


def _rule_lists(v, path=""):
    """(path, rules) for every `rules` list in a verdict: the rules one hypothesis arm is read by."""
    if isinstance(v, dict):
        if isinstance(v.get("rules"), list):
            yield path, v["rules"]
        for k, x in v.items():
            if k != "rules":
                yield from _rule_lists(x, f"{path}.{k}" if path else k)


def family_read(verdicts: dict) -> dict:
    """Holm over every rule of kind "family" that has a p (an undecided rule has none and is listed
    apart). `family_test_passes` is the family rule alone: its own condition holds and Holm rejects
    its null. It is not the hypothesis verdict, which also needs the arm's other rules; those that
    failed are listed beside it (`other_rules_failed`). Renamed 2026-10-24 from `counts` /
    `own_conditions` (Niclas: a name that promises what the code does not do)."""
    members, undecided = {}, []
    for cell, v in verdicts.items():
        if cell.startswith("_") or not isinstance(v, dict) or "blocked" in v or "incomplete" in v:
            continue
        for path, rules in _rule_lists(v):
            for r in rules:
                if r["kind"] != "family":
                    continue
                key = f"{cell}:{path}.{r['id']}".replace(":.", ":")
                failed = [o["id"] for o in rules if o is not r and o["kind"] != "reading" and o["passed"] is False]
                (members.__setitem__(key, (r, failed)) if r.get("p") is not None else undecided.append(key))
    rej = holm({k: r["p"] for k, (r, _) in members.items()}) if members else {}
    return {"alpha": FAMILY_ALPHA, "m": len(members),
            "members": {k: {"p": r["p"], "holm_rejects": rej[k], "family_rule_passed": r["passed"],
                            "family_test_passes": bool(rej[k] and r["passed"]),
                            "other_rules_failed": failed} for k, (r, failed) in members.items()},
            "undecided_or_no_p": undecided,
            "read": ("Holm (FWER <= alpha under any dependence). Edge is primary and outside; robustness gates "
                     "outside. family_test_passes is not the hypothesis verdict: an arm with other_rules_failed "
                     "is not supported.")}


def git_is_ancestor(a: str, b: str) -> bool:
    return subprocess.run(["git", "merge-base", "--is-ancestor", a, b]).returncode == 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--cells", default="")
    ap.add_argument("--run", action="store_true")
    ap.add_argument("--ruling", default="")
    ap.add_argument("--read", action="store_true")
    ap.add_argument("--workers", type=int, default=1, help="parallel engine runs (caches built first, in this process)")
    ap.add_argument("--explain", default="", help="cell: attribute its flips by reverting each fix (runs units; needs --ruling)")
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    a = ap.parse_args(argv)
    cells = build_cells()
    if a.cells:
        cells = {k: cells[k] for k in a.cells.split(",")}
    store = Store(a.outdir)
    print(json.dumps(plan(cells, store), indent=1), flush=True)
    if a.run:
        if not a.ruling.strip():
            print("refused: --run needs --ruling with the words that ruled the run (the battery is frozen until ruled)")
            return 2
        head, dirty = git_state()
        if dirty:
            print("refused: tracked files are modified; a result must name the code it ran on")
            return 2
        from backend.backtest.gap_bounds import describe
        print(describe(regime_layer=True), flush=True)
        runner = Runner(store, head)
        (a.outdir / "manifest.json").write_text(json.dumps(
            {"producer": producer(head, raw_argv, cells[next(iter(cells))].note.split(" ")[0]),
             "commit": head, "ruling": a.ruling, "started": pd.Timestamp.now(tz="Europe/Stockholm").isoformat(),
             "incumbent": runner.incumbent(), "windows": WINDOWS, "cells": list(cells)}, indent=1))
        todo = [u for u in ordered([u for c in cells.values() for u in c.units]) if not store.has(u)]
        run_units(runner, todo, a.workers, log=lambda m: print(m, flush=True))
    if a.explain:
        if not a.ruling.strip():
            print("refused: --explain runs units and needs --ruling")
            return 2
        head, dirty = git_state()
        if dirty:
            print("refused: tracked files are modified; a result must name the code it ran on")
            return 2
        cell = build_cells()[a.explain]
        verdict = read_all({cell.name: cell}, store, a.outdir, head, raw_argv)[cell.name]
        runner = Runner(store, head)
        res = explain(cell, store, verdict, git_is_ancestor, lambda u: store.put(u, runner.run(u)))
        (a.outdir / "explanations").mkdir(exist_ok=True)
        (a.outdir / "explanations" / f"{cell.name}.json").write_text(json.dumps(res, indent=1, default=str))
        print(json.dumps({k: v["status"] for k, v in res.items()}, indent=1), flush=True)
    if a.run or a.read:
        # A --run reads with the code it loaded: the head captured at its start, not the head at its end.
        read_head = head if a.run else git_state()[0]
        print(json.dumps(read_all(cells, store, a.outdir, read_head, raw_argv), indent=1, default=str), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
