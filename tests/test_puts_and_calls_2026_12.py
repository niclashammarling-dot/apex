"""S38: puts and calls two years back (vault 2026-12-23-apex-s38-puts-and-calls-two-years-back-on-the-whole-index-preregistration.md;
backend/backtest/puts_and_calls_2026_12.py): the file, the ratio and each read against an answer that is known."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import puts_and_calls_2026_12 as p

HEAD = "quantity,underlying,symbol,actype,porc,exchange,actdate\n"


def _file(day, rows):
    d = pd.Timestamp(day).strftime("%m/%d/%Y")
    return HEAD + "".join(f"{n},{name},{name},C,{side},CBOE,{d}\n" for name, side, n in rows)


# ── the contracts ─────────────────────────────────────────────────────────────

def test_a_session_is_the_sum_of_its_rows_and_another_days_rows_are_refused():
    d = p.sums(_file("2025-04-09", [("RTX", "C", 100), ("RTX", "C", 20), ("RTX", "P", 30), ("NA", "P", 7)]), "2025-04-09")
    assert d.loc["RTX"].tolist() == [120, 30] and d.loc["NA"].tolist() == [0, 7] and list(d) == ["calls", "puts"]
    with pytest.raises(ValueError, match="rows of another day"):
        p.sums(_file("2025-04-08", [("RTX", "C", 1)]), "2025-04-09")
    with pytest.raises(ValueError, match="no rows, the answer began 'Report date"):
        p.sums("Report date cannot be prior to  2 years\n", "2020-03-16")


def test_the_fetch_goes_on_where_it_stopped_and_a_failed_session_leaves_nothing(tmp_path):
    asked = []

    def get(day):
        asked.append(day)
        return _file(day, [("RTX", "C", 10), ("RTX", "P", 5)]) if day != "2025-01-06" or len(asked) > 3 else "busy"
    days = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]
    with pytest.raises(ValueError, match="2025-01-06"):
        p.fetch(tmp_path, days, get, 0, print)
    assert sorted(f.name for f in (tmp_path / "days").iterdir()) == ["2025-01-02.csv", "2025-01-03.csv"]
    assert p.fetch(tmp_path, days, get, 0, print) == 2 and asked == ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-06", "2025-01-07"]


def test_the_house_is_asked_for_the_customers_side_with_a_limit(monkeypatch):
    import requests
    asked = []

    class Page:
        text = "x"

        def raise_for_status(self):
            pass
    monkeypatch.setattr(requests, "get", lambda url, timeout: asked.append((url, timeout)) or Page())
    assert p.the_file("2025-04-09") == "x" and "reportDate=20250409&" in asked[0][0] and "accountType=C&" in asked[0][0] and asked[0][1] == (5, 60)


def test_the_sessions_are_the_exchanges_own():
    s = p.sessions()
    assert (s[0], s[-1]) == (p.FIRST, p.LAST) and "2024-12-25" not in s and "2025-07-04" not in s and 445 < len(s) < 460


# ── the ratio ─────────────────────────────────────────────────────────────────

def _stored(folder, days, puts, calls=400):
    (folder / "days").mkdir(parents=True, exist_ok=True)
    for k, d in enumerate(days):
        pd.DataFrame({"name": ["RTX", "THIN"], "calls": [calls, 3], "puts": [puts(k), 1]}).to_csv(folder / "days" / f"{d}.csv", index=False)


def test_a_days_ratio_ends_the_session_before_and_its_level_is_older_still(tmp_path):
    days = p.sessions()[:40]
    _stored(tmp_path, days, lambda k: 200 if k != 30 else 2200)
    r = p.ratios(tmp_path, days)
    x = r[r["name"] == "RTX"].set_index("date")
    assert x.loc[days[30], "five"] == pytest.approx(0.5) and x.loc[days[31], "five"] == pytest.approx((4 * 200 + 2200) / 2000)             # the day's own puts are first in the next day's
    assert x.loc[days[31], "one"] == pytest.approx(5.5) and x.loc[days[31], "usual"] == pytest.approx(0.5) and x.loc[days[32], "one"] == pytest.approx(0.5)
    assert days[24] not in x.dropna(subset=["usual"]).index and days[25] in x.dropna(subset=["usual"]).index                                    # five sessions and one, then twenty ratios behind it
    assert r.loc[r["name"] == "THIN", "five"].isna().all()
    (tmp_path / "days" / f"{days[3]}.csv").unlink()
    with pytest.raises(FileNotFoundError):
        p.ratios(tmp_path, days)


def test_the_trades_meet_the_houses_names(tmp_path):
    trades = pd.DataFrame({"ticker": ["BRK.B", "BF-B", "RTX", "RTX"], "date": ["2025-03-03"] * 3 + ["2025-03-04"], "pnl": 0.01, "reason": ["TP", "TP", "TP", "END"]})
    r = pd.DataFrame({"date": ["2025-03-03"] * 3 + ["2025-03-04"], "name": ["BRKB", "BFB", "RTX", "RTX"], "five": 0.5, "usual": [0.6, 0.6, np.nan, 0.6], "one": 0.5, "usual one": 0.6})
    assert p.beside(trades, r)["ticker"].tolist() == ["BRK.B", "BF-B"]


# ── the reads ─────────────────────────────────────────────────────────────────

def _table(gain, seed=1, names=30):
    rng = np.random.default_rng(seed)
    days = [d for d in p.sessions() if d >= "2025-02-03"][::2]
    d = pd.DataFrame([(day, f"N{k:02d}") for day in days for k in range(names)], columns=["date", "ticker"])
    d["five"], d["usual"] = rng.uniform(0.2, 1.2, len(d)), 0.7
    d["one"], d["usual one"] = d["five"], 0.7
    d["pnl"] = rng.normal(0.004, 0.03, len(d)) + np.where(d["five"] < d["usual"], [gain(x) for x in d["date"]], 0.0)
    for k in (*p.dr.LOOKS, "volatility"):
        d[k] = rng.normal(0, 1, len(d))
    return d


def test_the_three_reads_are_each_their_own_months_and_names():
    ours, index = _table(lambda d: 0.0, 2), _table(lambda d: 0.01 if d < p.FOUND else -0.01, 3)
    r = p.read(ours, index)
    one = r["1, the index in months where it was not found"]
    assert one["gain a trade"] == pytest.approx(0.01, abs=0.002) and one["odds of 100"] >= 99 and one["names"] == 30 and 0.45 < one["under"] < 0.55
    assert r["3, the index in the months it was found in"]["odds of 100"] <= 1 and abs(r["2, our own list in the same months"]["gain a trade"]) < 0.002
    assert r["beside: price's looks taken out"]["gain a trade"] == pytest.approx(0.01, abs=0.002) and r["beside: the fifth furthest under less the fifth furthest over"]["gain a trade"] > 0.005
    quarters = r["quarter by quarter, read 1's difference"]
    assert (min(quarters), max(quarters), r["from"]) == ("2025 q1", "2026 q2", "2025-02-03")


def test_the_fetch_and_the_read_are_two_commands(tmp_path, monkeypatch, capsys):
    ours, index = _table(lambda d: 0.0), _table(lambda d: 0.0, 4)
    monkeypatch.setattr(p, "the_file", lambda day: _file(day, [("RTX", "C", 10)]))
    monkeypatch.setattr(p, "sessions", lambda: ["2025-01-02", "2025-01-03"])
    monkeypatch.setattr(p, "PAUSE", 0)
    assert p.main([str(tmp_path), "--fetch"]) == 0 and "2 sessions fetched, 2 of 2 stored" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        p.main([str(tmp_path)])
    monkeypatch.setattr(p, "ratios", lambda *a: None)
    monkeypatch.setattr(p, "beside", lambda t, r: t)
    monkeypatch.setattr(p.dr, "table", lambda folder: (ours, {}))
    monkeypatch.setattr(p.ia, "table", lambda a, b: (index, []))
    monkeypatch.setattr(p.archive, "producer", lambda *a, **k: {"commit": "x"})
    assert p.main([str(tmp_path), "--ours", "a", "--index", "b"]) == 0 and json.loads((tmp_path / "puts_and_calls.json").read_text())["to"] == "2026-10-16"
