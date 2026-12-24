"""S47 (backend/backtest/sign_dial_2026_12.py; vault 2026-12-24-apex-s47-…): a rule made of the signs is asked only where it was not chosen."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import sign_dial_2026_12 as sd

DAYS = [d.date().isoformat() for d in pd.bdate_range("2000-07-03", "2026-10-16")]


def test_the_money_goes_out_after_so_many_sessions_and_comes_back_after_so_many():
    on = np.array([0, 1, 0, 1, 1, 1, 0, 1, 0, 0, 0], bool)
    assert sd.share(on, 1, 1, 0.0).tolist() == [1, 0, 1, 0, 0, 0, 1, 0, 1, 1, 1]
    assert sd.share(on, 3, 1, 0.5).tolist() == [1, 1, 1, 1, 1, 0.5, 1, 1, 1, 1, 1]
    assert sd.share(on, 1, 3, 0.0).tolist() == [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1]


def _signs(on, days=None):
    """The first three signs as told, the fourth never on, the last three never known."""
    s = pd.DataFrame(np.nan, index=days or DAYS, columns=[*sd.fa.SIGNS, sd.fa.ALL])
    for c in sd.fa.SIGNS[:4]:
        s[c] = 0.0
    for c in sd.fa.SIGNS[:3]:
        s[c] = np.asarray(on, float)
    return s


def test_a_part_of_the_signs_is_a_part_of_those_known():
    s = _signs([0, 1, 1], DAYS[:3])
    s.iloc[1, 1:3] = 0.0                                                                               # one of four on the second day, three of four on the third
    s.iloc[0, :] = np.nan                                                                              # nothing known on the first
    st = sd.states(s, {DAYS[2]})
    assert st["33% of them"].tolist() == [False, False, True] and st["67% of them"].tolist() == [False, False, True] and st[sd.fa.SIGNS[0]].tolist() == [False, True, True]
    assert st[sd.UNDER].tolist() == [False, False, True] and sd.states(s, set())[sd.UNDER].sum() == 0 and len(sd.rules(s, set())) == 198


def test_a_rule_scales_the_days_and_pays_for_what_it_moves():
    r = {"days": DAYS[:5], "returns": [0.01, -0.02, 0.03, 0.01], "invested": 0.5}
    assert sd.steered(r, pd.Series([1.0, 1.0, 0.0, 0.5, 0.5], index=DAYS[:5])) == pytest.approx([0.01, -0.0005, 0.015 - 0.00025, 0.005])


def _books(moves, windows, draws=2):
    return {w: [{"arm": sd.sa.TODAY, "draw": n, "days": [d for d in DAYS if a <= d <= b], "returns": [moves[d] for d in DAYS if a <= d <= b][1:], "invested": 0.7} for n in range(1, draws + 1)] for w, (a, b) in windows.items()}


def _world(told):
    """Seven falls, one in each window of years; `told`: the signs are on through them, else through other days."""
    rng = np.random.default_rng(4)
    moves = pd.Series(rng.normal(0.0006, 0.008, len(DAYS)), index=DAYS)
    on = np.zeros(len(DAYS))
    found = []
    for y in ("2002", "2006", "2010", "2013", "2017", "2021", "2025"):
        a = next(k for k, d in enumerate(DAYS) if d.startswith(y))
        moves.iloc[a:a + 40] -= 0.008
        found.append({"high": DAYS[a - 1], "low": DAYS[a + 39], "depth": 0.3})
        on[(a if told else a + 100):(a if told else a + 100) + 40] = 1
    return moves, _signs(on), found


def test_signs_that_tell_of_every_fall_are_found_where_they_were_not_chosen_and_others_are_not():
    moves, signs, found = _world(True)
    ours, index = _books(moves, sd.wh.RUNS), _books(moves, {"index_OOS": ("2017-01-03", "2018-12-31"), "index_IS": ("2019-01-02", "2026-10-16")})
    r = sd.read(ours, index, signs, set(), found)
    c, g = (r["asked where it was not chosen"][k] for k in (sd.CAREFUL, sd.GREEDY))
    assert r["rules"] == 198 and r["the answer"].startswith("the careful choice") and c["off the worst window's fall"] > 0.05 and g["the same at an equal swing"] == 100
    assert len(r["chosen without each window"]) == 7 and all(f[sd.CAREFUL] > f[sd.sa.TODAY] + 0.1 for f in r["through each fall"])
    assert r["chosen on every window"][sd.GREEDY]["on the index"]["the same at an equal swing"] == 100
    moves, signs, found = _world(False)
    r = sd.read(_books(moves, sd.wh.RUNS), index, signs, set(), found)
    assert r["the answer"].startswith("the balance cannot be tuned")


def test_the_careful_choice_is_the_smallest_fall_among_the_cheap():
    base = {"a": {"days": np.array([0.01, -0.01]), "grown": 0.0, "n": 2, "fall": 0.30}}
    def c(grown, fall):
        return {"a": {"days": np.array([0.01, -0.01]), "grown": grown, "n": 2, "fall": fall}}
    table = {"dear": c(-0.01, 0.05), "cheap": c(-0.00002, 0.20), "free": c(0.0, 0.25)}
    got = sd.choose(table, base, ["a"])
    assert got[sd.CAREFUL][0] == "cheap" and got[sd.CAREFUL][1]["off the worst window's fall"] == pytest.approx(0.10)
    assert sd.choose({"dear": table["dear"]}, base, ["a"])[sd.CAREFUL][0] == "dear"                    # none is cheap: the smallest fall of all


def test_the_books_of_two_commits_are_refused_and_the_result_is_written(tmp_path, monkeypatch):
    moves, signs, _ = _world(True)
    signs.to_parquet(tmp_path / "signs.parquet")
    monkeypatch.setattr(sd.sa, "stored_books", lambda d, name, w: (_books(moves, sd.wh.RUNS if w == sd.sa.WINDOWS[sd.sa.OURS] else {"index_IS": ("2019-01-02", "2026-10-16")}), "c" if w == sd.sa.WINDOWS[sd.sa.OURS] else "d"))
    with pytest.raises(ValueError, match="run at c, the index at d"):
        sd.main([str(tmp_path), "--falls", str(tmp_path)])
    monkeypatch.setattr(sd.sa, "stored_books", lambda d, name, w: (_books(moves, sd.wh.RUNS if w == sd.sa.WINDOWS[sd.sa.OURS] else {"index_IS": ("2019-01-02", "2026-10-16")}), "c"))
    monkeypatch.setattr(sd.rb, "_prepare", lambda w, o: {})
    monkeypatch.setattr(sd.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(sd.ht, "spy_closes", lambda o: (1 + moves).cumprod())
    got = {}
    monkeypatch.setattr(sd.archive, "write", lambda path, r, why: got.update({path.name: r}))
    assert sd.main([str(tmp_path), "--falls", str(tmp_path)]) == 0 and got["sign_dial.json"]["the books were run at"] == "c"
