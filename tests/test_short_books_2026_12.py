"""S44 part 2 (backend/backtest/short_books_2026_12.py; vault 2026-12-24-apex-s44-… § Part 2): who is bought smaller, who is left out, what the
engine is told, and that full positions told by name are the reference."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import engine_fast as ef
from backend.backtest import short_books_2026_12 as sb

DAYS = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=130)]
NAMES = [f"N{k}" for k in range(9)]


def _names(sectors=1):
    return pd.DataFrame([(d, n, f"S{k % sectors}") for d in DAYS for k, n in enumerate(NAMES)], columns=["date", "ticker", "sector"])


def test_the_more_a_name_is_sold_short_the_smaller_it_is_bought_or_not_at_all():
    week = pd.DataFrame([(DAYS[0], n, 0.1 * k) for k, n in enumerate(NAMES[:8])], columns=["date", "name", "share"])
    got = sb.smaller(_names(), week)
    assert got == {(n, DAYS[0]): sb.SMALLER for n in NAMES[4:8]}                                          # the ninth has no share told and stays full
    season = pd.DataFrame([[0.1 * k for k in range(9)]] * 130, index=DAYS, columns=NAMES)
    out = sb.left_out(_names(), season, False)
    assert {t for t, _ in out} == set(NAMES[6:]) and len(out) == 3 * 130
    assert sb.left_out(_names(), season, True) == out and sb.left_out(_names(3), season, True) == set()      # three names a sector are too few to part


def test_the_engine_is_told_a_size_by_name_and_is_itself_again_after(monkeypatch):
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **k: [{"ticker": "A", "kelly_size": 0.4}, {"ticker": "B", "kelly_size": 0.0}])
    monkeypatch.setattr(sb.co, "book_kwargs", lambda cfg, regime, lock: {"size_fixed": 0.15, "x": 1})
    plain, kwargs = ef._get_candidates_from_cache, sb.co.book_kwargs
    with sb.sizes({("A", DAYS[0]): 0.09}):
        assert [c["kelly_size"] for c in ef._get_candidates_from_cache(1, 2, 3, 4, DAYS[0])] == [0.09, 0.15] and sb.co.book_kwargs({}, False, True) == {"size_fixed": None, "x": 1}
    assert ef._get_candidates_from_cache is plain and sb.co.book_kwargs is kwargs


@pytest.mark.parametrize("window", ["IS", "index_IS"])
def test_each_arm_hands_the_book_its_own_names_and_sizes(monkeypatch, window):
    seen = {}
    order = {DAYS[0]: [{"ticker": "A", "kelly_size": 0.0}, {"ticker": "B", "kelly_size": 0.0}]} if window.startswith("index") else {("A", DAYS[0]): 1.0}
    monkeypatch.setattr(ef, "_get_candidates_from_cache", lambda *a, **k: [{"ticker": "A", "kelly_size": 0.4}, {"ticker": "B", "kelly_size": 0.4}])
    monkeypatch.setattr(sb.sa, "_SHARED", {"window": window, "order": order})
    monkeypatch.setattr(sb, "_SHARED", {"smaller": {("B", DAYS[0]): 0.09}, "out": {sb.LIST: {("B", DAYS[0])}, sb.SECTOR: set()}})

    def book(draw):
        names = sb.sa._SHARED["order"][DAYS[0]] if window.startswith("index") else ef._get_candidates_from_cache(1, 2, 3, 4, DAYS[0])
        seen[len(seen)] = [(c["ticker"], c["kelly_size"]) for c in names]
        return {"days": [], "returns": [], "trades": 0, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]})}
    monkeypatch.setattr(sb.sa, "book", book)
    for a in (sb.sa.TODAY, sb.TOLD, *sb.ARMS):
        assert sb._job((a, 1))["arm"] == a
    own = 0.0 if window.startswith("index") else 0.4
    assert seen[0] == seen[4] == [("A", own), ("B", own)] and seen[1] == [("A", 0.15), ("B", 0.15)] and seen[2] == [("A", 0.15), ("B", 0.09)] and seen[3] == [("A", own)]
    assert sb.sa._SHARED["order"] is order


def _books(windows, lift):
    out = {}
    for k, w in enumerate(windows):
        rng = np.random.default_rng(k)
        r = rng.normal(0.0004, 0.008, 129)
        out[w] = [{"arm": a, "draw": n, "days": DAYS, "returns": (r + lift.get(a, 0.0) + rng.normal(0, 0.0003, 129)).tolist(), "trades": 9, "closed_fall": 0.01, "invested": 0.7} for a in (sb.sa.TODAY, *sb.ARMS) for n in (1, 2)]
    return out


def test_the_read_and_a_run_whose_control_breaks(tmp_path, monkeypatch):
    for ws in sb.WINDOWS.values():
        for w, b in _books(ws, {sb.LESS: 0.0008, sb.LIST: -0.0008}).items():
            (tmp_path / f"short_books_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": b}))
    r = sb.read(tmp_path)
    assert r["the answers"][sb.LESS] == "put to him" and r["the answers"][sb.LIST] == "no use in this book" and r[sb.sa.INDEX][sb.LESS]["windows"] == 2 and r[sb.sa.OURS][sb.LESS]["after the looks"] >= 90
    from backend.backtest import excluded_sectors_2026_12 as ex
    (tmp_path / "new").mkdir()
    empty = pd.DataFrame({"date": DAYS[:1], "ticker": ["A"], "sector": ["S"]})
    monkeypatch.setattr(sb.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(sb.su, "daily", lambda folders: (pd.DataFrame({"A": [1.0] * 130}, index=DAYS), pd.DataFrame({"A": [2.0] * 130}, index=DAYS)))
    monkeypatch.setattr(sb.dr, "table", lambda *a, **k: (empty, {}))
    monkeypatch.setattr(sb.wd, "everybody", lambda *a: (empty, {}))
    monkeypatch.setattr(sb, "left_out", lambda *a: set())
    monkeypatch.setattr(sb.sa, "each_window", lambda out, high, s30, index, stored: iter([w for w in ("OLD1", "IS") if not stored(w)]))
    monkeypatch.setattr(sb.sa, "as_m2s", lambda *a: 1)
    for told, fine in ((0.0, True), (0.1, False)):
        monkeypatch.setattr(ex, "_map", lambda job, jobs, workers, told=told: [{"arm": a, "draw": n, "returns": [told if a == sb.TOLD else 0.0]} for a, n in jobs])
        out = tmp_path / "new" / str(fine)
        out.mkdir()
        if fine:
            sb.run_all(out, *[tmp_path] * 6, 1, lambda m: None)
            assert len(json.loads((out / "short_books_IS.json").read_text())["books"]) == 4 * len(sb.sa.draws("IS")) and not (out / "short_books_OLD1.json").exists()
        else:
            with pytest.raises(RuntimeError, match="told name by name are not the reference"):
                sb.run_all(out, *[tmp_path] * 6, 1, lambda m: None)
