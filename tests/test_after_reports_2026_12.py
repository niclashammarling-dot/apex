"""S45: after the report (backend/backtest/after_reports_2026_12.py; vault 2026-12-24-apex-s45-…)."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import after_reports_2026_12 as af

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=700)]


def _through(rows, close):
    return pd.DataFrame(rows, columns=["date", "ticker", "k", "hold", "pnl", "next", "early"]), pd.DataFrame(close, index=DAYS)


def test_a_trade_sold_so_long_after_the_answer_and_one_that_had_ended_by_then():
    path = np.full(700, 100.0)
    path[21:26] = [110.0, 112.0, 90.0, 95.0, 97.0]                                                    # the market answers on session 21
    rows = [(DAYS[15], "A", 15, 8, -0.02, 21.0, 0.0), (DAYS[15], "B", 15, 30, 0.05, np.nan, np.nan)]
    d, close = _through(rows, {"A": path, "B": np.full(700, 50.0)})
    r = af.held_through(d, close, DAYS)
    assert r["trades"] == 1 and r["of all trades"] == 0.5 and r["as they went"]["a trade"] == -0.02
    assert r["sold 0 sessions after"]["mean"] == pytest.approx(0.12) and r["sold 1 sessions after"]["a trade"] == pytest.approx(0.12) and r["sold 0 sessions after"]["still held then"] == 1.0
    assert r["sold 3 sessions after"]["mean"] == 0.0 and r["sold 3 sessions after"]["still held then"] == 0.0           # it had ended on session 23 by itself


def _world(drift):
    rng = np.random.default_rng(3)
    names = [f"N{k:02d}" for k in range(80)]
    r = rng.normal(0, 0.01, (700, 80))
    events = {}
    for k, n in enumerate(names):
        found = [60 + (k % 8) + 65 * q for q in range(9)]
        for i in found:
            up = 1 if (k // 8 + i) % 2 else -1
            r[i, k] = 0.06 * up
            r[i + 2:i + 60, k] += drift * up
        events[n] = [DAYS[i] for i in found]
    return names, events, pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=DAYS, columns=names), pd.Series(np.linspace(100, 101, 700), index=DAYS)


def test_the_drift_after_a_report_is_followed_from_the_day_after_and_only_for_the_members():
    names, events, close, spy = _world(0.001)
    member = {(n, d) for n in names[:72] for d in DAYS}
    r = af.goes_on(events, close, spy, DAYS, member)
    assert r["reports"] == 72 * 9 and r["21 sessions"]["mean"] == pytest.approx(0.04, abs=0.015) and r["63 sessions"]["of the looks taken together"] >= 95 and r["63 sessions"]["after a rise"] > 0 > r["63 sessions"]["after a fall"]
    _, events, close, spy = _world(0.0)
    still = af.goes_on(events, close, spy, DAYS, member)
    assert abs(still["63 sessions"]["mean"]) < 0.03 and still["63 sessions"]["of the looks taken together"] < 95


def test_the_whole_of_a_list_and_the_answers(monkeypatch):
    names, events, close, spy = _world(0.0)
    monkeypatch.setattr(af.ar, "FROM", DAYS[0])
    rng = np.random.default_rng(1)
    t = pd.DataFrame([(d, n, rng.normal(0.004, 0.03), "TIME", 12) for d in DAYS[100:600] for n in names], columns=["date", "ticker", "pnl", "reason", "hold"])
    d = af.ar.with_reactions(af.ar.around(t, events, DAYS), close, spy, DAYS)
    r = af.of_list(d, events, close, spy, DAYS)
    assert r["1, held through"]["trades"] > 4000 and set(r["1, held through"]) >= {f"sold {h} sessions after" for h in af.SOLD_AFTER} and r["names"] == 80 and r["3, a report inside the trade's life"]["names and days"] > 1000

    def c(odds, together, mean=0.01):
        return {"odds of 100": odds, "of the looks taken together": together, "mean": mean}
    base = {"1, held through": {f"sold {h} sessions after": c(2, 0) for h in af.SOLD_AFTER}, "2, the answer goes on": {"63 sessions": c(97, 94)}, "3, a report inside the trade's life": c(50, 50)}
    assert af.answer(base, base) == {"1": "held as now, until its own exits", "2": "goes with the longer hold", "3": "discarded"}
    good = {**base, "1, held through": {**base["1, held through"], "sold 5 sessions after": c(99, 95)}, "2, the answer goes on": {"63 sessions": c(97, 94, -0.01)}}
    assert af.answer(good, good)["1"] == "an exit in a book: [5] sessions after" and af.answer(base, good)["2"] == "discarded"
