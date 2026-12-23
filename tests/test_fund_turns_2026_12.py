"""S42: the sector's fund falls: stay away, or wait until it turns? (backend/backtest/fund_turns_2026_12.py; vault 2026-12-24-apex-s42-…)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import fund_turns_2026_12 as ft

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-04", periods=600)]


def test_only_the_first_fall_is_a_signal_and_each_wait_has_its_own_day():
    m = pd.DataFrame({"XLE": [0.0, 0.001, -0.02, -0.015, 0.004, -0.001, 0.03, 0, 0, 0, -0.011, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]}, index=DAYS[:23])
    first = ft.first_falls(m)["XLE"]
    assert [d for d in m.index if first[d]] == [DAYS[2], DAYS[10]]                                   # the second fall lies within five sessions of the first
    a = ft.answers(m)
    assert a["the first up day"] == {(DAYS[2], "XLE"): DAYS[4], (DAYS[10], "XLE"): None}
    assert a["back at the close before the fall"] == {(DAYS[2], "XLE"): None, (DAYS[10], "XLE"): None}
    back = m.assign(XLE=[*m["XLE"][:6], 0.04, *m["XLE"][7:]])
    assert ft.answers(back)["back at the close before the fall"][DAYS[2], "XLE"] == DAYS[6] and ft.answers(m.iloc[:12])["the first up day"] == {}          # a fall whose ten sessions are cut is left out


def test_a_wait_is_counted_a_signal_and_one_never_answered_earns_nothing():
    e = pd.DataFrame([(DAYS[k], f"N{n}", "XLE", 0.01 * k) for k in range(8) for n in range(12)], columns=["date", "ticker", "fund", "pnl"])
    e = e[~((e["ticker"] == "N0") & (e["date"] == DAYS[4]))]                                          # N0 cannot be bought on the day the wait ends
    r = ft.waited(e, {(DAYS[1], "XLE"): DAYS[4], (DAYS[5], "XLE"): None})
    assert r["signals"] == 23 and r["never answered"] == pytest.approx(12 / 23) and r["mean"] == pytest.approx((0.03 - 0.05) / 2)
    assert r["bought after the wait, those answered"] == pytest.approx(0.04) and r["of those answered, after less at once"]["mean"] == pytest.approx(0.03) and r["at once, those never answered"] == pytest.approx(0.05)


def _world(effect):
    rng = np.random.default_rng(7)
    moves = pd.DataFrame({"XLE": rng.normal(0, 0.01, 600), "XLK": rng.normal(0, 0.01, 600)}, index=DAYS)
    of = {"Energy": "XLE", "Technology": "XLK"}
    rows = [(d, f"{s[0]}{n:02d}", s, rng.normal(0.005 + (effect if moves.loc[d, of[s]] <= ft.FELL else 0), 0.02)) for d in DAYS for s in of for n in range(12)]
    return pd.DataFrame(rows, columns=["date", "ticker", "sector", "pnl"]), moves, pd.Series(0.0, index=DAYS), of


def test_a_sector_that_falls_alone_and_a_planted_loss_is_found():
    d, moves, spy, of = _world(-0.01)
    r = ft.of_list(d, moves, spy, of)
    assert r["1, the sector's own fall"]["mean"] == pytest.approx(-0.01, abs=0.002) and r["1, the sector's own fall"]["odds of 100"] == 0
    assert r["2, waiting for the first up day"]["of those answered, after less at once"]["odds of 100"] >= 99 and r["a trade bought on a day the fund fell"] < r["a trade"]
    assert ft.answer({ft.OURS: r, ft.INDEX: r})["1, the sector's own fall"] == "a book of its own"
    market = ft.with_fund(d, moves, moves["XLE"], of)
    assert (market.loc[market["fund"] == "XLE", "own"] == 0).all()                                      # it fell with everything: no fall of its own
    empty = ft.of_list(*_world(0.0))
    assert set(ft.answer({ft.OURS: empty, ft.INDEX: empty}).values()) == {"discarded"}


def test_both_lists_are_read_and_written(tmp_path, monkeypatch):
    d, moves, spy, of = _world(0.0)
    (tmp_path / "runs_IS.json").write_text(json.dumps({"sector_etf": {**of, "None": None}}))
    for w in ft.wh.RUNS:
        moves.to_parquet(tmp_path / f"moves_{w}.parquet")
    monkeypatch.setattr(ft.ht, "spy_closes", lambda outdir: (1 + spy).cumprod())
    monkeypatch.setattr(ft.dr, "table", lambda *a: (d, {}))
    monkeypatch.setattr(ft.ia, "table", lambda *a: (d.assign(reason="TP"), {}))
    monkeypatch.setattr(ft.ia, "sectors", lambda f: {t: "Energy" if t[0] == "E" else "Technology" for t in d["ticker"]})
    got = {}
    monkeypatch.setattr(ft.archive, "write", lambda path, r, why: got.update({path.name: (r, why)}))
    assert ft.main([str(tmp_path), "--high", str(tmp_path), "--s30", str(tmp_path), "--index", str(tmp_path)]) == 0
    r, why = got["fund_turns.json"]
    assert why == ft.WHY and set(r) == {"the answers", ft.OURS, ft.INDEX} and r[ft.OURS]["names and days"] == r[ft.INDEX]["names and days"] > 14_000
