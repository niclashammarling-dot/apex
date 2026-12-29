"""S29's entries with L5's price group standing (vault 2026-12-23-apex-s29-the-entries-with-l5s-price-group-standing-preregistration.md):
the group is the lock's own two checks, and each step on a case with a known answer."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import price_group_2026_12 as pg
from backend.gate import l5_positioning as l5

OF = {"NVDA": "Semiconductors", "AMD": "Semiconductors", "XOM": "Energy", "CVX": "Energy"}


def _prices(sessions: int = 60, seed: int = 4) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    days = pd.bdate_range("2024-01-02", periods=sessions)
    etf = {s: l5.SECTOR_ETF[s] for s in set(OF.values())}
    cols = {}
    for t in [*OF, *etf.values()]:
        cols[t, "Close"] = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, sessions)))
        cols[t, "Volume"] = rng.integers(1_000, 9_000, sessions).astype(float)
    return pd.DataFrame(cols, index=days)


def test_the_group_is_what_the_lock_s_two_checks_answer(monkeypatch):
    raw = _prices()
    got = pg.through(raw, OF, {s: l5.SECTOR_ETF[s] for s in set(OF.values())})
    answers = []
    for i in range(20, 60):
        def asked(what, period, i=i, **kw):
            part = raw.iloc[: i + 1].tail(int(period.removesuffix("d")))
            if isinstance(what, str):
                return part[what]
            return pd.concat({"Close": part.xs("Close", axis=1, level=1)[what]}, axis=1)
        monkeypatch.setattr(l5.yahoo_bars, "download", asked)
        for t, s in OF.items():
            lock = l5._check_relative_strength(t, s)["pass"] or l5._check_volume_accumulation(t)["pass"]
            assert bool(got.iloc[i][t]) == lock, (t, i)
            answers.append(lock)
    assert 0.2 < np.mean(answers) < 0.95                                          # both answers are in the case


def test_a_name_is_read_against_its_sector_s_names_where_the_fund_is_not_born():
    raw = _prices()
    fund = l5.SECTOR_ETF["Energy"]
    young = raw.copy()
    young.loc[young.index[:30], (fund, "Close")] = np.nan
    got = pg.through(young, OF, {s: l5.SECTOR_ETF[s] for s in set(OF.values())})
    went = pd.DataFrame({t: raw[t]["Close"] for t in ("XOM", "CVX")}).pct_change(pg.CLOSES - 1)
    day = 25
    assert got.iloc[day][["XOM", "CVX"]].sum() >= 1 and went.iloc[day].idxmax() in got.columns[got.iloc[day]]      # one of two is ahead of their mean


def test_too_few_sessions_let_nobody_through_on_volume():
    raw = _prices(19)
    got = pg.through(raw, OF, {})
    behind = pd.DataFrame({t: raw[t]["Close"] for t in OF}).pct_change(pg.CLOSES - 1)
    for s in ("Semiconductors", "Energy"):
        pair = [t for t in OF if OF[t] == s]
        assert list(got.iloc[-1][pair]) == list(behind.iloc[-1][pair] > behind.iloc[-1][pair].mean())


def test_the_group_stands_only_inside_its_block(monkeypatch):
    ef = pytest.importorskip("backend.backtest.engine_fast")
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **kw: [{"ticker": t} for t in ("NVDA", "AMD")])
    plain = ef._get_candidates_from_cache
    with pg.stands({("NVDA", "2024-01-02"), ("AMD", "2024-01-03")}):
        assert [c["ticker"] for c in ef._get_candidates_from_cache({}, {}, {}, {}, "2024-01-02", 0.0)] == ["NVDA"]
        assert ef._get_candidates_from_cache({}, {}, {}, {}, "2024-01-04", 0.0) == []
    assert ef._get_candidates_from_cache is plain and len(plain({}, {}, {}, {}, "2024-01-04", 0.0)) == 2


def test_the_arms_are_the_registered_four():
    assert pg.ARMS == {"demo from Monday": ((), True), "the three entries": (("no bar", "order", "add"), True),
                       "the three entries, the group gone": (("no bar", "order", "add"), False), "demo from Monday, the group gone": ((), False)}
    assert pg.AGAINST == ((pg.ENTRIES, pg.DEMO), (pg.GONE, pg.DEMO), (pg.GONE, pg.ENTRIES), (pg.DEMO_GONE, pg.DEMO))


def test_the_shares_are_counted_a_kind_and_a_window():
    d = pd.DataFrame({"date": ["d1"] * 8 + ["d2"] * 8, "window": ["A"] * 8 + ["B"] * 8, "score": [0.7, 0.8, 0.5, 0.4, 0.3, 0.2, 0.1, 0.0] * 2,
                      "new": [1, 2, 3, 4, 5, 6, 7, 8] * 2, "through": [True, True, False, False, False, False, True, True, True, False, *[False] * 6]})
    r = pg.shares(d, 0.6)
    assert r["over the bar"] == {"all": 0.75, "names and days": 4, "A": 1.0, "B": 0.5}
    assert r["under the bar"]["A"] == pytest.approx(2 / 6) and r["the new order's first five"]["A"] == pytest.approx(2 / 5) and r["the new order's first five"]["B"] == 0.0
    assert r["the first five under the bar"]["names and days"] == 10


def test_books_run_apart_are_not_read_as_one(tmp_path):
    for k, w in enumerate(pg.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": "c"}, "chance": 0.3 + 0.01 * (k > 2), "books": []}))
    with pytest.raises(ValueError, match="not run as one"):
        pg.read(tmp_path, tmp_path)
