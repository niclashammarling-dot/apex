"""M2 part 2 (backend/backtest/target_and_hold_2026_12.py; vault 2026-12-24-apex-m2-part-2-…): the pick is made where it is not asked, a form
that is better everywhere is found, and one that is better by chance on one list is not put to anybody."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import target_and_hold_2026_12 as th

DAYS = {w: [d.date().isoformat() for d in pd.bdate_range(f"{y}-01-02", periods=500)] for w, y in zip([*th.sa.WINDOWS[th.sa.OURS], *th.sa.WINDOWS[th.sa.INDEX]], (2001, 2004, 2008, 2012, 2015, 2019, 2017, 2020))}


def _books(windows, lift, seed=1):
    """Every form with the same days and a small noise of its own; `lift(form, window)` a day on top."""
    out = {}
    for k, w in enumerate(windows):
        rng = np.random.default_rng([seed, k])
        market = rng.normal(0.0004, 0.008, 499)
        out[w] = [{"arm": name, "draw": n, "days": DAYS[w], "returns": (market + rng.normal(0, 0.0008, 499) + lift(f, w)).tolist(), "trades": 100, "closed_fall": 0.05}
                  for f, name in th.FORMS.items() for n in (1, 2)]
    return out


def test_sixteen_forms_and_each_hands_the_book_its_two_values(monkeypatch):
    assert len(th.FORMS) == 16 and th.FORMS[0.06, 25] == th.sa.TODAY and list(th.FORMS.values()).count(th.sa.TODAY) == 1 and th.FORMS[0.07, 20] == "target 7%, 20 sessions"
    monkeypatch.setattr(th.sa, "book", lambda draw, keys: keys)
    monkeypatch.setattr(th.sa, "kept", lambda got: {"was": got})
    assert th._job(((0.08, 15), 4)) == {"arm": "target 8%, 15 sessions", "draw": 4, "was": {"take_profit_pct": 0.08, "max_hold_days": 15}}
    assert th.beside((0.06, 20)) == [(0.07, 20), (0.06, 15)] and set(th.beside((0.08, 20))) == {(0.07, 20), (0.10, 20), (0.08, 15), (0.08, 25)}      # Saturday's own is no neighbour


def test_a_form_that_is_better_everywhere_is_found_where_it_was_not_chosen(tmp_path):
    good = {(0.07, 20): 0.0006, (0.07, 15): 0.0003, (0.08, 20): 0.0003, (0.06, 20): 0.0003, (0.07, 25): 0.0003}
    for windows in th.sa.WINDOWS.values():
        for w, b in _books(windows, lambda f, w: good.get(f, 0.0)).items():
            (tmp_path / f"grid_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": b}))
    r = th.read(tmp_path)
    assert r["the answer"] == "put to him" and all(x["form"] == "target 7%, 20 sessions" and x["odds of 100 a year is better"] >= 95 for x in r["1, other names"].values())
    assert list(r["2, later years"]["picks"]) == ["OLD3", "OLD4", "OOS", "IS"] and r["2, later years"]["together"]["windows"] == 4 and r["2, later years"]["together"]["gain a year"] == pytest.approx(0.0006 * 252, abs=0.03)
    assert set(r["3, the neighbours of the pick, odds at an equal swing"][th.sa.INDEX]) == {"target 6%, 20 sessions", "target 8%, 20 sessions", "target 7%, 15 sessions", "target 7%, 25 sessions"} and len(r["every form"][th.sa.OURS]) == 15


def test_a_form_that_is_better_on_our_list_alone_stays_there(tmp_path):
    ours = _books(th.sa.WINDOWS[th.sa.OURS], lambda f, w: 0.0006 if f == (0.10, 30) and w in ("OLD1", "OLD2") else 0.0)
    index = _books(th.sa.WINDOWS[th.sa.INDEX], lambda f, w: -0.0004 if f == (0.10, 30) else 0.0, 2)
    for w, b in {**ours, **index}.items():
        (tmp_path / f"grid_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": b}))
    r = th.read(tmp_path)
    assert r["1, other names"]["chosen on our own list, asked on the index"]["odds of 100 a year is better"] <= 10 and r["the answer"] != "put to him"
    assert th.asked(ours, th.NOW)["odds of 100 a year is better"] == 0                             # Saturday's form chosen: nothing to ask
    (tmp_path / "grid_index_IS.json").write_text(json.dumps({"producer": {"commit": "b"}, "books": index["index_IS"]}))
    with pytest.raises(ValueError, match="more than one commit"):
        th.read(tmp_path)


def test_a_run_stores_each_window_once_its_reference_is_m2s(tmp_path, monkeypatch):
    from backend.backtest import excluded_sectors_2026_12 as ex
    monkeypatch.setattr(th.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(th.sa, "each_window", lambda out, high, s30, index, stored: iter([w for w in ("IS", "index_IS") if not stored(w)]))
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [{"arm": th.FORMS[f], "draw": n} for f, n in jobs])
    monkeypatch.setattr(th.sa, "as_m2s", lambda rows, plateau, w: 5)
    (tmp_path / "grid_IS.json").write_text("{}")
    th.run_all(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda m: None)
    assert len(json.loads((tmp_path / "grid_index_IS.json").read_text())["books"]) == 160 and (tmp_path / "grid_IS.json").read_text() == "{}"
    with pytest.raises(SystemExit):
        th.main([str(tmp_path)])
