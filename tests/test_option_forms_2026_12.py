"""S43: other windows and measures of puts and calls (backend/backtest/option_forms_2026_12.py; vault 2026-12-24-apex-s43-…): each measure points the
way written beforehand, the pick is made on the first year alone, and what is luck there is gone on the second."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import option_forms_2026_12 as of

DAYS = [d.date().isoformat() for d in pd.bdate_range("2024-12-24", "2026-10-16")]
NAMES = [f"N{k:02d}" for k in range(50)]


def _flat(v):
    return pd.DataFrame(float(v), index=DAYS, columns=NAMES)


def _at(m, day, name="N00"):
    return m[(m["date"] == day) & (m["name"] == name)].iloc[0]


def test_each_measure_points_its_own_way_the_day_after():
    calls, puts, traded = _flat(500), _flat(300), _flat(1e6)
    k = 300
    c, p = calls.copy(), puts.copy()
    p.loc[DAYS[k], "N00"], c.loc[DAYS[k], "N01"] = 900.0, 1500.0                                           # one name's puts jump, another's calls
    m = of.measures(c, p, traded)
    before, after, calls_up, still = _at(m, DAYS[k]), _at(m, DAYS[k + 1]), _at(m, DAYS[k + 1], "N01"), _at(m, DAYS[k + 1], "N02")
    assert before[list(of.MEASURES)].tolist() == still[list(of.MEASURES)].tolist() and before[of.MEASURES[0]] == -1.0 and before[of.MEASURES[2]] == pytest.approx(-0.6)      # the day itself knows nothing
    assert all(after[x] < still[x] for x in (*of.MEASURES[:5], of.MEASURES[6])) and after[of.MEASURES[5]] == still[of.MEASURES[5]] == 1.0
    assert calls_up[of.MEASURES[5]] == pytest.approx(3500 / 2500) and calls_up[of.MEASURES[0]] > -1.0 and calls_up[of.MEASURES[4]] < still[of.MEASURES[4]]
    few = of.measures(_flat(40), _flat(30), traded)
    assert few.empty or few[list(of.MEASURES)].isna().all().all()                                          # 350 contracts in five sessions are too few


def _trades(m, by, effect, year):
    rng = np.random.default_rng(1)
    d = m[["date", "name", by]].dropna().rename(columns={"name": "ticker"})
    place = d.groupby("date")[by].rank(pct=True)
    return d.assign(pnl=rng.normal(0.005, 0.03, len(d)) + effect * (place > 0.8) * d["date"].between(*year), reason="TP", sector="Energy")[["date", "ticker", "pnl", "reason", "sector"]]


def _wild(seed):
    rng = np.random.default_rng(seed)
    return pd.DataFrame(rng.integers(300, 900, (len(DAYS), len(NAMES))).astype(float), index=DAYS, columns=NAMES)


def test_a_measure_that_worked_one_year_is_picked_there_and_does_not_last(monkeypatch):
    m = of.measures(_wild(1), _wild(2), _wild(3) * 1000)
    monkeypatch.setattr(of.mf, "put_call", lambda folder, kind: pd.Series(np.random.default_rng(4).uniform(0.4, 0.9, len(DAYS)), index=DAYS))
    luck = _trades(m, of.MEASURES[5], 0.02, of.CHOSEN_ON)
    r = of.read(luck, luck, m, None)
    assert r["A, picked"][0] == of.MEASURES[5] and r["A, chosen on"]["the index"][of.MEASURES[5]]["odds of 100"] >= 99 and r["the answers"]["by name"] == "nothing that lasts"
    lasts = _trades(m, of.MEASURES[5], 0.02, ("2025-01-01", "2026-12-31"))
    r = of.read(lasts, lasts, m, None)
    assert of.MEASURES[5] in r["the answers"]["by name"] and r["A, asked on"]["the index"][of.MEASURES[5]]["of the looks taken together"] >= 95 and set(r["A, beside: every measure on the second year"]["the index"]) == set(of.MEASURES)
    assert of.chosen({"a": {"odds of 100": 90, "mean": 1, "se": 1}, "b": {"odds of 100": 90, "mean": 2, "se": 1}, "c": {"odds of 100": 95, "mean": 0.1, "se": 1}}) == ["c", "b"]


def test_the_markets_ratio_is_placed_in_its_own_last_year_and_a_planted_fright_is_seen():
    ratio = pd.Series(np.random.default_rng(5).uniform(0.4, 0.9, len(DAYS)), index=DAYS)
    x = of.market_places(ratio, 1)
    assert x.iloc[:168].isna().all() and x.iloc[300] == pytest.approx((ratio.iloc[48:300] <= ratio.iloc[299]).mean())                 # the day before, among the year that ends with it
    rng = np.random.default_rng(6)
    d = pd.DataFrame([(day, f"N{n}", rng.normal(0.005 + 0.02 * bool(x[day] > 0.8), 0.02)) for day in DAYS for n in range(8)], columns=["date", "ticker", "pnl"])
    r = of.by_market(d, ratio, 3)
    assert r["1 sessions"]["of the looks taken together"] >= 97 and r["1 sessions"]["gain a trade"] == pytest.approx(0.02, abs=0.006) and list(r) == ["1 sessions", "5 sessions", "21 sessions"]


def test_the_files_are_read_a_session_each_and_a_missing_one_stops_it(tmp_path):
    for d in DAYS[:3]:
        pd.DataFrame({"name": ["A", "NA"], "calls": [1, 2], "puts": [3, 4]}).to_csv(tmp_path / f"{d}.csv", index=False)
    c, p = of.wide(tmp_path, DAYS[:3], ("calls", "puts"))
    assert c.loc[DAYS[0]].to_dict() == {"A": 1.0, "NA": 2.0} and p.loc[DAYS[2], "NA"] == 4.0
    with pytest.raises(FileNotFoundError):
        of.wide(tmp_path, DAYS[:4], ("calls",))
    t = of.beside(pd.DataFrame({"date": [DAYS[0]] * 2, "ticker": ["BRK-B", "A"], "reason": ["TP", "END"]}), pd.DataFrame({"date": [DAYS[0]] * 2, "name": ["BRKB", "A"], "x": [1, 2]}))
    assert t["x"].tolist() == [1]
