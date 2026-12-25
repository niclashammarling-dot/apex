"""S18 (backend/backtest/new_listings_2026_12.py; vault 2026-12-25-apex-s18-… preregistration): new listings in a sector, and what it does after."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import new_listings_2026_12 as nl

SECTORS = [f"S{k}" for k in range(9)]
DAYS = [d.date().isoformat() for d in pd.bdate_range("2003-06-02", "2026-10-15")]


def _events(wave):
    """Each sector has listings of its own size every month, and in turn a year with many more."""
    rng, out = np.random.default_rng(1), []
    for m in pd.period_range("2001-01", "2026-09", freq="M"):
        for k, s in enumerate(SECTORS):
            n = rng.poisson(1 + 6 * (k == 0) + (12 if wave and (m.year * 12 + m.month) // 12 % 9 == k else 0))
            out += [{"file_date": f"{m}-{rng.integers(1, 28):02d}", "sector": s, "kind": "ipo"} for _ in range(n)]
    return [*out, {"file_date": "2005-01-03", "sector": "S1", "kind": "spac"}, {"file_date": "2005-01-03", "sector": None, "kind": "ipo"}]


def test_the_listings_are_counted_by_day_and_only_what_was_filed_before_a_day_is_known():
    x = nl.listed([{"file_date": "2004-03-31", "sector": "S1", "kind": "ipo"}, {"file_date": "2004-03-30", "sector": "S2", "kind": "ipo"}, {"file_date": "2004-03-30", "sector": "S1", "kind": "follow_on"}], ["S1", "S2"])
    assert x.sum().tolist() == [1, 1] and x.index[0] == "2001-01-01"
    live = nl.looks_at(x, ["2004-03-31", "2004-04-01", "2004-06-30"])[nl.AS_LIVE]
    assert live.loc["2004-03-31"].tolist() == [-1, 1] and live.loc["2004-04-01"].tolist() == [1, 1] and live.loc["2004-06-30"].isna().all()          # no listing at all: no sign
    assert nl.month_ends(["2003-12-31", "2004-01-29", "2004-01-30", "2004-02-02"]) == ["2004-01-30", "2004-02-02"]


def test_a_sector_that_always_has_many_is_not_ahead_of_itself():
    x = nl.listed(_events(False), SECTORS)
    when = nl.month_ends(DAYS)
    looks = nl.looks_at(x, when)
    share = x.sum() / x.sum().sum()
    assert share["S0"] > 0.35 and abs(looks[nl.SHARE]["S0"].mean()) < 0.03 and (looks[nl.AS_LIVE]["S0"] == 1).mean() > 0.95


def _funds(looks, gain):
    """Funds that move by chance, and `gain` a session for a month after a month's end where look 2 is high."""
    rng = np.random.default_rng(5)
    r = pd.DataFrame(rng.normal(0, 0.006, (len(DAYS), len(SECTORS))), index=DAYS, columns=SECTORS)
    p = looks[nl.SHARE].rank(axis=1, pct=True)
    at = {d: k for k, d in enumerate(DAYS)}
    for d in p.index:
        k = at[d]
        r.iloc[k + 1:k + 22] += gain * (p.loc[d] > 1 - nl.THIRD).to_numpy()
    return (1 + r).cumprod()


def test_a_planted_answer_is_found_by_both_lots_and_nothing_is_not():
    looks = nl.looks_at(nl.listed(_events(True), SECTORS), nl.month_ends(DAYS))
    when = list(looks[nl.SHARE].index)
    up, none = (nl.cell(looks[nl.SHARE], nl.ahead(_funds(looks, g), when, 21), False, lots=200) for g in (0.001, 0.0))
    assert up["lead"] == pytest.approx(0.021, abs=0.006) and up["odds of 100"] == 100 and up["after the looks"] == 100 and all(v > 0 for v in up["in each half"].values())
    down = nl.cell(looks[nl.SHARE], nl.ahead(_funds(looks, -0.001), when, 21), False, lots=200)
    assert down["odds of 100"] == 0 and down["after the looks"] == 0 and 3 < none["odds of 100"] < 97
    assert nl.cell(looks[nl.SHARE].iloc[:10], nl.ahead(_funds(looks, 0.0), when[:10], 21), False)["months"] == 10
    even = {nl.INDEX: {"odds of 100": 70}, nl.OURS: {}}
    assert nl.answer({"l": {"1 month": up}}, even).startswith("asked in whole books") and nl.answer({"l": {"1 month": none, "3 months": {"months": 3}}}, even).startswith("discarded")
    assert nl.answer({"l": {"1 month": down}}, even) == "asked once of the unread quarter's months: ['l, 1 month, more is worse']"                    # the trades say otherwise


def test_a_month_without_both_sides_says_nothing():
    v = np.array([[0.1, 0.0], [0.1, np.nan]])
    assert nl.spread(np.array([[1.0, -1.0], [1.0, -1.0]]), v, True).tolist()[0] == pytest.approx(0.1) and np.isnan(nl.spread(np.array([[1.0, -1.0], [1.0, -1.0]]), v, True)[1])


def test_the_whole_question_is_read_and_written(tmp_path, monkeypatch):
    s30 = tmp_path / "s30"
    s30.mkdir()
    (tmp_path / "index").mkdir()
    looks = nl.looks_at(nl.listed(_events(True), SECTORS), nl.month_ends(DAYS))
    moves = _funds(looks, 0.0).pct_change().add_prefix("F")
    parts = np.array_split(np.arange(len(DAYS)), len(nl.wh.RUNS))
    for w, k in zip(nl.wh.RUNS, parts):
        moves.iloc[k].to_parquet(s30 / f"moves_{w}.parquet")
    (s30 / "runs_IS.json").write_text(json.dumps({"sector_etf": {s: f"F{s}" for s in SECTORS} | {"Gone": None}}))
    (tmp_path / "inventory.json").write_text(json.dumps({"events": _events(True)}))
    rng = np.random.default_rng(2)
    d = pd.DataFrame([(t, day, SECTORS[n % 9]) for day in DAYS[-400:] for n, t in enumerate(f"N{k}" for k in range(45))], columns=["ticker", "date", "sector"]).assign(reason="TP")
    d["pnl"] = rng.normal(0, 0.05, len(d))
    monkeypatch.setattr(nl.dr, "one_series", lambda parts: pd.concat(parts))
    monkeypatch.setattr(nl.ia, "sectors", lambda p: dict(zip(d["ticker"], d["sector"])))
    monkeypatch.setattr(nl.ia, "table", lambda *a: (d.drop(columns="sector"), {}))
    monkeypatch.setattr(nl.dr, "table", lambda *a: (d, {}))
    monkeypatch.setattr(nl.ht, "spy_closes", lambda o: pd.Series(np.linspace(100, 300, len(DAYS)), index=DAYS))
    monkeypatch.setattr(nl, "LOTS", 20)
    monkeypatch.setattr(nl.cell, "__defaults__", (20,))
    got = {}
    monkeypatch.setattr(nl.archive, "write", lambda path, r, why: got.update({path.name: (r, why)}))
    assert nl.main([str(tmp_path), "--inventory", str(tmp_path / "inventory.json"), "--high", str(tmp_path)]) == 0
    r, why = got["new_listings.json"]
    assert why == nl.WHY and set(r["the sectors' funds, points"]) == set(nl.LOOKS) and r["demo's trades, look 2"][nl.INDEX]["days"] > 300 and "Gone" not in r["sectors"]
    assert r["beside: the whole market"]["12 months"]["after the busiest third"] > 0 and r["each sector's share"]["S0"] > 0.2
