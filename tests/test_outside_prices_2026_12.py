"""S32, how much and which sector from what is not price (vault 2026-12-23-apex-s32-…-preregistration.md): each step on a case with a
known answer, and nothing seen before it was published."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import outside_prices_2026_12 as op

WEEKDAYS = list(pd.bdate_range("1995-01-02", "2026-10-30").strftime("%Y-%m-%d"))


def _raw(seed: int = 1, **bumps) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    n = len(WEEKDAYS)
    t = pd.DataFrame({c: base + np.cumsum(rng.normal(0, step, n)) for c, base, step in
                      (("DGS10", 50, 0.05), ("T10Y2Y", 10, 0.04), ("BAA10Y", 20, 0.03), ("DTWEXM", 500, 0.4), ("DTWEXBGS", 500, 0.4), ("DCOILWTICO", 500, 1.0))}, index=WEEKDAYS)
    for c, (day, by) in bumps.items():
        t.loc[day:, c] += by
    return t


def test_a_figure_is_seen_only_after_it_is_published():
    day = "2015-06-01"
    at = WEEKDAYS.index(day)
    for name, series, late in ((op.RATE, "DGS10", 2), (op.OIL, "DCOILWTICO", 7), (op.SPREAD, "BAA10Y", 2)):
        a, _ = op.known(_raw(), WEEKDAYS)
        b, _ = op.known(_raw(**{series: (day, 400.0)}), WEEKDAYS)
        differs = np.flatnonzero((a[name] - b[name]).abs().to_numpy() > 1e-9)
        assert differs[0] == at + late, name                                      # the jump on `day` is first used `late` weekdays on


def test_the_changes_need_their_history_and_the_dollar_is_joined_by_its_moves():
    raw = _raw()
    raw["DTWEXBGS"] += 1000.0                                                      # another level: only its moves count
    z, wide = op.known(raw, WEEKDAYS)
    assert z[op.RATE].first_valid_index() == WEEKDAYS[op.OVER + op.OWN_SPREAD + 1]  # 63 for the change, 756 of them, two late
    joined = op.levels(raw)[op.DOLLAR].diff()
    assert joined["2006-01-02":].abs().max() < 0.02 and wide.dtype == bool


def test_the_signs_are_the_registered_ones_and_cover_the_roster():
    roster = json.loads((op.Path(__file__).resolve().parents[1] / "data/tickers.json").read_text())
    assert set(op.SIGNS) == set(roster.get("sectors", roster))
    z = pd.DataFrame([[1.0, 0, 0, 0, 2.0]], index=["2010-01-04"], columns=list(op.SERIES))   # rates up, oil up twice as much
    s = op.by_book(z).iloc[0]
    assert s["Energy"] == 3 and s["Utilities"] == -1 and s["ConsumerStaples"] == -3 and s["Defense"] == 0


def _trades(z: pd.DataFrame, effect: float, seed: int = 2) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    t = pd.DataFrame(rng.normal(0.005, 0.03, (len(z), len(op.SIGNS))), index=z.index, columns=list(op.SIGNS))
    return t + effect * op.by_book(z).fillna(0.0)


def test_a_planted_link_is_found_by_both_and_the_weights_come_from_earlier_years():
    z, _ = op.known(_raw(), WEEKDAYS)
    z = z["2001-02-01":]
    t = _trades(z, 0.01)
    fitted = op.by_years(z, t)
    assert fitted[:"2007-12-31"].isna().all().all() and fitted["2008-01-01":].notna().all().all()
    for s in (op.by_book(z), fitted):
        assert op.thirds(s, t).mean() > 0.01
    late = t.copy()
    late.loc["2012-01-01":] = -late.loc["2012-01-01":]                             # what comes later cannot change the weights before it
    assert op.by_years(z, late)["2008-01-01":"2011-12-31"].equals(fitted["2008-01-01":"2011-12-31"])
    assert abs(op.thirds(op.by_book(z), _trades(z, 0.0)).mean()) < 0.003


def test_the_six_sizes():
    vix, closed, wide = {"d": 32.0, "calm": 12.0}, {"d"}, {"d": True}
    got = {w: op.share(w, "d", closed, vix, wide) for w in op.WAYS}
    assert got == {"as Monday": 0.5, "full": 1.0, "VIX": 0.5, "VIX and the average": 0.25, "the spread": 0.5, "all three": 0.125}
    assert all(op.share(w, "calm", closed, vix, wide) == 1.0 for w in op.WAYS)


def test_a_book_gets_the_sizes_and_loses_the_lowest_sectors(monkeypatch):
    ef = pytest.importorskip("backend.backtest.engine_fast")
    names = [{"ticker": "A", "sector": "Energy"}, {"ticker": "B", "sector": "Utilities"}]
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **kw: list(names))
    plain, sizes = ef._get_candidates_from_cache, op.rb.by_day
    with op.lets_in({"d1": 0.5, "d2": 1.0}, {"d1": {"Utilities"}}):
        assert [c["ticker"] for c in ef._get_candidates_from_cache({}, {}, {}, {}, "d1")] == ["A"]
        assert len(ef._get_candidates_from_cache({}, {}, {}, {}, "d2")) == 2
        assert op.rb.by_day("half", ["d1", "d2"], set(), {"d1": 20.0}) == ({"d1": 20.0}, {"d1": 0.5, "d2": 1.0})
    assert ef._get_candidates_from_cache is plain and op.rb.by_day is sizes


def test_the_lowest_third_is_five_of_fifteen_and_none_without_scores():
    s = pd.DataFrame([range(15), [np.nan] * 15], index=["d1", "d2"], columns=list(op.SIGNS), dtype=float)
    out = op.lowest(s)
    assert out["d1"] == set(list(op.SIGNS)[:5]) and out["d2"] == set()


def test_the_fetch_drops_missing_days_and_refuses_an_empty_file(tmp_path, monkeypatch):
    monkeypatch.setattr(op.archive, "producer", lambda why: {"commit": "x"})
    t = op.fetch(tmp_path, lambda name: b"observation_date,X\n2000-01-03,6.58\n2000-01-04,.\n2000-01-05,6.62\n")
    assert list(t.index) == ["2000-01-03", "2000-01-05"] and set(t.columns) == {n for names in op.SERIES.values() for n in names}
    with pytest.raises(ValueError, match="DGS10: no figures"):
        op.fetch(tmp_path, lambda name: b"observation_date,X\n2000-01-04,.\n")
