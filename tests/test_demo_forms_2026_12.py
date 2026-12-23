"""Demo's forms from 2026-12-28 against live (vault 2026-12-23-apex-demo-from-monday-the-three-changes-together-preregistration.md, Read 6)."""
import json
from contextlib import nullcontext

import numpy as np
import pandas as pd
import pytest

from backend.backtest import demo_forms_2026_12 as df


def test_the_forms_are_the_ruled_five_and_what_r230_can_add():
    assert df.FORMS == ("demo with the five changes", "the new entries", "the new entries, L5's price checks kept")
    assert df.ARMS[df.FIVE] == ("from Monday", ("add",), False, 0.239) and df.ARMS[df.NEW] == ("from Monday", ("no bar", "order", "add"), False, 0.258)
    assert df.ARMS[df.KEPT] == ("from Monday", ("no bar", "order", "add"), True, 0.258) and df.ARMS[df.ds.LIVE][0] == "live from Saturday"


def test_each_form_gets_its_own_book(monkeypatch):
    seen = {}

    def one_run(pre, closed, cfg, arm, chance, draw, **kw):
        seen[now] = (cfg["l3_score_threshold_min"], arm, chance, kw["add"], kw.get("begin"), inside["order"], inside["group"])
        return {}
    inside = {"order": False, "group": False}

    class Inside(nullcontext):
        def __init__(self, what):
            self.what = what

        def __enter__(self):
            inside[self.what] = True

        def __exit__(self, *a):
            inside[self.what] = False
    monkeypatch.setattr(df.rb, "one_run", one_run)
    monkeypatch.setattr(df.pk, "ordered_by", lambda place, cfg: Inside("order"))
    monkeypatch.setattr(df.pg, "stands", lambda let: Inside("group"))
    files = {w: {"l3_score_threshold_min": 0.6, "max_position_size": 0.15} for w in ("demo", "live")}
    df._SHARED = {"pre": {}, "closed": set(), "window": "IS", "place": {("A", "d"): 1.0}, "let": set(), "files": files}
    for now in df.ARMS:
        df.book(now, 1)
    own = df.ds.DEMO_DOLLARS
    assert seen[df.ds.LIVE] == (0.6, (True, True, "stop"), 0.239, None, None, False, False)
    assert seen[df.ds.TODAY] == (0.6, (True, True, "stop"), 0.239, None, own, False, False)
    assert seen[df.FIVE] == (0.6, (False, True, "half"), 0.239, "down", own, False, False)
    assert seen[df.NEW] == (0.0, (False, True, "half"), 0.258, "down", own, True, False)
    assert seen[df.KEPT] == (0.0, (False, True, "half"), 0.258, "down", own, True, True)
    df._SHARED["place"] = None                                                                        # the years before the order has weights
    now = df.NEW
    df.book(now, 1)
    assert seen[df.NEW][5] is False


def test_the_mark_is_what_nine_right_builds_of_ten_reach_in_months_somebody_could_buy():
    rng, rows = np.random.default_rng(2), []
    for k in range(200):
        live, shut = int(rng.integers(5, 12)), k % 10 == 0
        for arm, extra in ((df.ds.LIVE, 0), (df.ds.TODAY, int(rng.integers(0, 4))), (df.NEW, int(rng.integers(15, 30)))):
            rows.append({"window": "IS", "start": f"s{k}", "draw": 1, "arm": arm, "under": k % 2 == 0, "month": {"bought": 0 if shut else live + extra}})
    r = df.purchases(pd.DataFrame(rows), df.NEW)
    assert r["SPY under its average"]["starts"] == 80 and r["SPY over its average"]["starts"] == 100      # the shut months, all under, are left out
    for x in r.values():
        assert 15 <= x["mark"] <= 18 and x["right builds that reach it"] >= 0.9 and x["builds that did not take and reach it"] == 0.0


def test_months_tell_a_sure_lead_from_none_and_a_thin_one_hardly():
    rng, rows = np.random.default_rng(4), []
    for w in ("OOS", "IS"):
        for draw in (1, 2):
            y = rng.normal(0.0002, 0.006, 1500)
            rows += [{"window": w, "draw": draw, "arm": df.ds.LIVE, "returns": y.tolist()}, {"window": w, "draw": draw, "arm": "sure", "returns": (y + 0.002).tolist()},
                     {"window": w, "draw": draw, "arm": "thin", "returns": (y + 0.0002 + rng.normal(0, 0.006, 1500)).tolist()}]
    d = pd.DataFrame(rows)
    sure, thin = df.what_months_can_say(d, "sure", df.ds.LIVE)["6 months"], df.what_months_can_say(d, "thin", df.ds.LIVE)["6 months"]
    assert sure["ahead if right"] == 1.0 and 0.3 < sure["ahead if no better"] < 0.7 and sure["one in twenty behind by"] > 0
    assert 0.55 < thin["ahead if right"] < 0.85 and 0.4 < thin["ahead if no better"] < 0.6 and thin["expected"] == pytest.approx(0.026, abs=0.02)
    assert thin["one in twenty behind by"] < 0 < thin["no better, and not behind by that"] <= 1.0


def test_beside_its_own_model_the_market_is_gone():
    rng, rows = np.random.default_rng(6), []
    market = rng.normal(0.0003, 0.02, 1200)                                       # a wild market both meet, and a little of its own
    for draw in range(1, 6):
        rows.append({"window": "IS", "draw": draw, "arm": df.NEW, "returns": (market + rng.normal(0, 0.002, 1200)).tolist()})
    band = df.beside_its_model(pd.DataFrame(rows), df.NEW)["3 months"]["band"]
    assert -0.05 < band[0] < -0.01 and 0.01 < band[1] < 0.05                      # the market alone swings 32 % in three months


def test_a_thin_lead_takes_years_to_see(tmp_path):
    from backend.backtest import wide_2026_12 as wd
    days = [str(d.date()) for d in pd.bdate_range("2017-01-02", periods=2100)]
    for w, part in zip(wd.WINDOWS, (days[:500], days[500:])):
        rng = np.random.default_rng(len(part))
        y = rng.normal(0.0003, 0.005, len(part))
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"books": [{"arm": wd.MONDAY, "days": part, "returns": y.tolist()}, {"arm": wd.WHOLE, "days": part, "returns": (y + rng.normal(0.0002, 0.003, len(part))).tolist()}]}))
    r = df.months_to_see(tmp_path)
    assert r["months read"] in (97, 98) and r["months to see it"] == int(np.ceil((2.487 * r["swing of a month"] / r["lead a month"]) ** 2)) and 4 < r["months to see it"] < 2000


def test_two_commits_are_not_read_as_one(tmp_path):
    for k, w in enumerate(df.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": f"c{k > 2}"}, "long": [], "short": [], "under": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        df.read(tmp_path)
