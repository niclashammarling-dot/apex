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


def test_two_commits_are_not_read_as_one(tmp_path):
    for k, w in enumerate(df.wh.RUNS):
        (tmp_path / f"runs_{w}.json").write_text(json.dumps({"producer": {"commit": f"c{k > 2}"}, "long": [], "short": [], "under": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        df.read(tmp_path)
