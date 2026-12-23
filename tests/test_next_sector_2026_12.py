"""S37 (vault 2026-12-23-apex-s37-which-sector-next-and-twenty-names-on-the-index-preregistration.md): each read on a case with a known
answer."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import next_sector_2026_12 as ns

SECTORS = [f"S{k:02d}" for k in range(12)]


def _days(edge: dict[str, float], fades: bool = False, seed: int = 1) -> pd.DataFrame:
    rng, rows = np.random.default_rng(seed), []
    for y in range(2017, 2027):
        yours = dict(zip(SECTORS, rng.permutation(list(edge.values())))) if fades else edge
        for day in range(20):
            for s in SECTORS:
                for n in range(5):
                    rows.append((f"{y}-03-{day + 1:02d}", s, f"{s}{n}", yours[s] + rng.normal(0, 0.02)))
    return pd.DataFrame(rows, columns=["date", "sector", "ticker", "pnl"])


def test_a_lead_is_the_sector_less_the_day_s_others():
    d = pd.DataFrame({"date": ["2020-01-02"] * 9, "sector": ["A"] * 3 + ["B"] * 4 + ["C"] * 2, "pnl": [0.03] * 3 + [0.01] * 4 + [0.0] * 2})
    t = ns.leads(d, d["date"].str[:4])
    assert t.loc["2020", "A"] == pytest.approx(0.03 - 0.04 / 6) and t.loc["2020", "B"] == pytest.approx(0.01 - 0.09 / 5) and "C" not in t      # two names are too few


def test_a_lasting_edge_is_found_and_one_that_is_dealt_anew_each_year_is_not():
    edge = {s: 0.004 * k for k, s in enumerate(SECTORS)}
    lasts, fades = (ns.past_tells(ns.leads(d, d["date"].str[:4]), "2019") for d in (_days(edge), _days(edge, fades=True)))
    assert lasts["correlation"] > 0.8 and lasts["odds of 100 the past tells"] == 100 and lasts["pairs"] == 8 * 12
    assert abs(fades["correlation"]) < 0.35 and fades["odds of 100 the past tells"] < 97 and 0 < fades["by chance, nineteen of twenty under"] < 0.4


def test_the_drawn_sets_are_eight_and_never_the_chosen_one():
    sectors = ["Utilities", "Defense", "Industrials", "Technology", "Energy", "Healthcare"]
    got = ns.drawn_sets(sectors)
    assert len(got) == len(set(got)) == 8 and got == ns.drawn_sets(sectors[::-1]) and all(len(set(s)) == 3 and set(s) != set(ns.wd.FIRST) for s in got)


def test_each_wider_list_holds_the_one_before_it_and_is_drawn_anew_each_quarter(monkeypatch):
    monkeypatch.setattr(ns, "WIDTHS", [3, 6, 9])
    d = pd.DataFrame([(x, f"N{k:02d}") for x in ("2020-01-02", "2020-02-03", "2020-04-01") for k in range(20)], columns=["date", "ticker"])
    one, two = ns.nested(d, 1), ns.nested(d, 2)
    assert sorted(one[3]) == ["2020-01-02", "2020-04-01"] and one == ns.nested(d, 1) and one != two
    for q in one[3]:
        assert one[3][q] < one[6][q] < one[9][q] and [len(one[n][q]) for n in (3, 6, 9)] == [3, 6, 9]
    assert one[3]["2020-01-02"] != one[3]["2020-04-01"]


def test_the_widths_are_read_step_by_step_and_against_the_narrowest(tmp_path):
    days = [str(np.datetime64("2018-01-01") + k) for k in range(600)]

    def book(arm, draw, lead):
        y = np.random.default_rng(draw).normal(0.0004, 0.008, 600)
        return {"arm": arm, "draw": draw, "days": days, "returns": (y + lead / 252).tolist(), "trade": [[0.01, 5]]}
    for w in ns.wd.WINDOWS:
        (tmp_path / f"width_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": [book(f"{n} names", k, 0.0001 * n) for n in ns.WIDTHS for k in (1, 2)]}))
        (tmp_path / f"step_{w}.json").write_text(json.dumps({"producer": {"commit": "b"}, "books": [book(ns.wd.WHOLE, k, 0.04) for k in (1, 2)]}))
    r = ns.read_width(tmp_path, tmp_path)
    assert list(r["against"]) == ["200 names over 100 names", "300 names over 200 names", f"{ns.wd.WHOLE} over 300 names", "300 names over 100 names", f"{ns.wd.WHOLE} over 100 names"]
    assert r["against"]["200 names over 100 names"]["gain a year"] == pytest.approx(0.01, abs=0.001) and r["against"][f"{ns.wd.WHOLE} over 100 names"]["gain a year"] == pytest.approx(0.03, abs=0.002)
    assert r["arms"]["100 names"]["a trade"] == 0.01 and set(r["arms"]["100 names"]["fall"]) == set(ns.wd.WINDOWS)


def test_a_set_that_was_chosen_well_stands_over_the_drawn_ones(tmp_path):
    days = [str(np.datetime64("2018-01-01") + k) for k in range(600)]

    def book(arm, draw, lead):
        y = np.random.default_rng(draw).normal(0.0004, 0.008, 600)
        return {"arm": arm, "draw": draw, "days": days, "returns": (y + lead / 252).tolist()}
    sets = [f"set {k}" for k in range(8)]
    for w in ns.wd.WINDOWS:
        (tmp_path / f"sets_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": [book(s, n, 0.002 * k) for k, s in enumerate(sets) for n in (1, 2)]}))
        (tmp_path / f"step_{w}.json").write_text(json.dumps({"producer": {"commit": "b"}, "books": [book(a, n, x) for a, x in ((ns.wd.CHANCE_100, 0.0), (ns.wd.THREE_MORE, 0.011), (ns.wd.WHOLE, 0.5)) for n in (1, 2)]}))
    r = ns.beside(tmp_path, tmp_path)
    assert r["drawn sets under the chosen"] == 6 and r["the drawn sets' mean gain a year"] == pytest.approx(0.007, abs=0.001) and (r["run at commit"], r["the first step at"]) == ("a", "b")
    assert set(r["over the hundred"]) == {*sets, ns.wd.THREE_MORE} and ns.TWENTY in ns.sp.SPREADS
