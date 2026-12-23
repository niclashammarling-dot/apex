"""S44: what the short sellers' find can be used for (backend/backtest/short_uses_2026_12.py; vault 2026-12-24-apex-s44-…)."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import short_uses_2026_12 as su

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=520)]
NAMES = [f"N{k:02d}" for k in range(60)]


def _wide(f):
    return pd.DataFrame([[f(k, n) for n in range(60)] for k in range(520)], index=DAYS, columns=NAMES, dtype=float)


def test_the_share_is_of_the_sessions_before_and_the_folders_follow_each_other(tmp_path):
    for f, k in (("a", 0), ("a", 1), ("b", 2), ("b", 3)):
        (tmp_path / f).mkdir(exist_ok=True)
        pd.DataFrame({"name": ["NA", "X"], "short": [k + 1, 5], "traded": [10, 10]}).to_csv(tmp_path / f / f"{DAYS[k]}.csv", index=False)
    short, traded = su.daily([(tmp_path / "a", DAYS[:2]), (tmp_path / "b", DAYS[2:5])])
    assert list(short.index) == DAYS[:5] and short.loc[DAYS[2], "NA"] == 3.0 and short.loc[DAYS[4]].isna().all()                    # a session without a file is a hole, not a fault: the readers before this one told of it
    s = su.share(short, traded, 3)
    assert s.loc[DAYS[3], "NA"] == pytest.approx(6 / 30) and s.loc[DAYS[2], "X"] == 0.5 and np.isnan(s.loc[DAYS[1], "X"])
    assert su.long(s, "share").columns.tolist() == ["date", "name", "share"]


def _trades(effect, sectors=6):
    """Every other quarter-long season a name keeps its side; the less it is sold short the more it earns."""
    rng = np.random.default_rng(1)
    return pd.DataFrame([(d, n, f"S{k % sectors}", rng.normal(0.005 + effect * (k < 20), 0.02), "TP") for d in DAYS[80:] for k, n in enumerate(NAMES)], columns=["date", "ticker", "sector", "pnl", "reason"])


def test_a_list_chosen_by_the_season_before_is_read_on_the_quarter_after():
    season = _wide(lambda k, n: 0.2 + n / 200)
    r = su.in_the_list(_trades(0.01), season)
    assert r["over all names"]["mean"] == pytest.approx(0.01, abs=0.002) and r["over all names"]["of the looks taken together"] >= 99 and r["of the third least, still there the quarter after"] == 1.0
    assert r["within the sector"]["mean"] > 0.005 and r["within the sector"]["names"] < 60                                    # ten names a sector: three least, three most
    p = su.parted(_trades(0.0).assign(name=lambda x: x["ticker"]), season, False)
    assert set(p.loc[p["least"].astype(bool), "ticker"]) == set(NAMES[:20]) and set(p.loc[~p["least"].astype(bool), "ticker"]) == set(NAMES[40:])
    empty = su.in_the_list(_trades(0.0), season)
    assert abs(empty["over all names"]["mean"]) < 0.002 and su.quarter(pd.Series(["2017-03-31", "2017-04-03"])).tolist() == ["2017 q1", "2017 q2"]


def test_the_top_of_the_order_is_read_by_itself():
    d = _trades(0.0)
    s = su.long(_wide(lambda k, n: 0.2 + ((n * 7 + k) % 60) / 200), "share")
    place = d[["date", "ticker", "sector"]].assign(place=[1 - NAMES.index(t) / 60 for t in d["ticker"]])
    low = s.merge(d.rename(columns={"ticker": "name"})[["date", "name"]], on=["date", "name"])
    least = low.set_index(["date", "name"])["share"]
    first = set(NAMES[:su.FIRST])
    middle = {day: x[x.index.get_level_values(1).isin(first)].median() for day, x in least.groupby(level=0)}
    d = d.assign(pnl=[p + 0.01 * (least[day, t] < middle[day]) if t in first else p for day, t, p in zip(d["date"], d["ticker"], d["pnl"])])
    r = su.at_the_top(place, d, s)
    assert r["mean"] == pytest.approx(0.01, abs=0.003) and r["names and days"] == su.FIRST * 440 and r["from"] == DAYS[80]


def test_how_long_it_holds_and_the_tables_answers():
    rng = np.random.default_rng(2)
    share = _wide(lambda k, n: 0.2 + n / 200)
    moves = pd.DataFrame(rng.normal(0, 0.01, (520, 60)), index=DAYS, columns=NAMES) + np.where(np.arange(60) < 12, 0.001, 0.0)
    r = su.how_long([moves.iloc[:260], moves.iloc[260:]], su.long(share, "share"))
    assert list(r) == ["5 sessions", "10 sessions", "25 sessions", "63 sessions"] and r["25 sessions"]["mean"] == pytest.approx(0.025, abs=0.015) and r["63 sessions"]["mean"] > r["5 sessions"]["mean"] > 0

    def c(odds, looks):
        return {"odds of 100": odds, "of the looks taken together": looks}
    top, lists = {su.INDEX: c(99, 98), su.OURS: c(55, 10)}, {k: {"over all names": c(97, 94)} for k in (su.INDEX, su.OURS)}
    assert su.answer(top, lists) == {"1, at the top": "no use at the top", "2, in the list": "put to him for the next groups"}
