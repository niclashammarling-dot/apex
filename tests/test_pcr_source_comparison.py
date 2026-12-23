"""R126's comparison of the two sources of open interest (scripts/pcr_source_comparison.py; vault 2026-11-22-apex-r126-pcr-source-comparison-
preregistration.md): each figure on rows whose answer is known, and the sealed rule on both of its sides."""
import json
import sqlite3

import numpy as np
import pandas as pd
import pytest

from scripts import pcr_source_comparison as p

DAYS = ["2026-11-19", "2026-11-20", "2026-11-23", "2026-11-24", "2026-11-25", "2026-11-27", "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-07", "2026-12-08",
        "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]
NAMES = [f"N{k:02d}" for k in range(12)]


def _rows(late=1, apart=0.0, seed=1):
    """The open interest of each session, told by yfinance the session after and by Alpaca `late` sessions after, `apart` from each other."""
    rng = np.random.default_rng(seed)
    calls = {(t, d): 10_000 + int(rng.integers(0, 900)) + 40 * k for t in NAMES for k, d in enumerate(DAYS)}
    puts = {(t, d): int((0.45 + 0.07 * NAMES.index(t)) * calls[t, d]) + 7 * k for t in NAMES for k, d in enumerate(DAYS)}
    yf, al = [], []
    for k, d in enumerate(DAYS[2:], 2):
        for t in NAMES:
            c, q = calls[t, DAYS[k - 1]], puts[t, DAYS[k - 1]]
            yf.append((t, d, q / c, c, q, 0, "2027-01-15", "2027-02-19"))
            c, q = calls[t, DAYS[k - late]], puts[t, DAYS[k - late]]
            al.append((t, d, DAYS[k - late], q / c * (1 + apart), c, q, 0, "2027-01-15", "2027-02-19"))
    return (pd.DataFrame(yf, columns=["ticker", "date", "pcr", "call_oi", "put_oi", "is_dislocation", "expiry_1", "expiry_2"]),
            pd.DataFrame(al, columns=["ticker", "date", "oi_date", "pcr", "call_oi", "put_oi", "is_dislocation", "expiry_1", "expiry_2"]))


def _seen(yf, book="live", wrong=0):
    s = yf.assign(book=book, timestamp=yf["date"] + "T15:00:00+00:00", yf=yf["pcr"], alpaca=yf["pcr"])
    s.loc[s.index[:wrong], "call_oi"] += 5
    return s[["book", "ticker", "timestamp", "date", "call_oi", "put_oi", "yf", "alpaca"]]


def test_the_two_sources_alike_and_on_time_switch_on_the_same_run_alone():
    yf, al = _rows()
    r = p.compare(yf, al, pd.concat([_seen(yf), _seen(yf, "demo")], ignore_index=True), DAYS)
    assert r["the pairings that count"] == ["P1, the same run"] and r["switch"] is True and r["timing"]["Alpaca dated the session before"] == 1.0
    one = r["pairings"]["P1, the same run"]
    assert one["holds"] and one["size"]["the median ticker"] == 0.0 and one["books"]["live"] == {**one["books"]["live"], "ticker-days": 240, "decided alike": 1.0}
    assert r["timing"]["yfinance the same from the first look to 16:30"] == 1.0 and r["timing"]["yfinance new the next session"] == 1.0 and r["timing"]["nights"] == 19 * 12


def test_a_late_source_must_hold_on_both_pairings_and_its_age_is_told():
    yf, al = _rows(late=2)
    r = p.compare(yf, al, _seen(yf), DAYS)
    assert r["the pairings that count"] == ["P1, the same run", "P2, open interest two sessions before"] and r["timing"]["Alpaca's age in sessions"] == {"2": 240}
    a, b, _ = p.paired(yf, al, DAYS).values()
    # two sessions late, the open interest two sessions before the run is the figure read in that very run
    assert len(a) == len(b) == 240 and (a["alpaca"] == b["alpaca"]).all() and (b["read"] == b["date"]).all()
    assert list(r["timing"]["the same a weekday"]) == ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"] and r["timing"]["the same a weekday"]["Thursday"]["sessions"] == 3


def test_whose_session_a_figure_is_shows_where_the_numbers_are_the_same():
    yf, al = _rows(late=2)
    r = p.same_contracts(yf, al, DAYS)
    assert r["1 before"]["the very same numbers"] == 1.0 and r["1 before"]["ticker-days"] == 19 * 12          # the last day's own is not read yet
    assert r["2 before"]["the very same numbers"] == 0.0 and r["2 before"]["median difference of the ratio"] > 0 and r["3 before"]["ticker-days"] == 19 * 12
    days = r["session by session, the median difference and the tickers"]
    assert list(days) == DAYS[2:] and days["2026-12-01"]["1 before"] == [0.0, 12] and days["2026-12-01"]["2 before"][0] > 0 and "1 before" not in days["2026-12-21"]


def test_ratios_further_apart_than_the_sources_own_change_do_not_switch():
    yf, al = _rows(apart=0.06)
    r = p.compare(yf, al, _seen(yf), DAYS)
    s = r["pairings"]["P1, the same run"]["size"]
    assert s["the median ticker"] == pytest.approx(0.06) and s["further apart than their own change"]["N00"][0] == pytest.approx(0.06) and r["switch"] is False
    assert p.SIZE < 0.06 and p.size(p.paired(*_rows(apart=0.03), DAYS)["P1, the same run"], p.own_change(yf))["the median ticker"] == pytest.approx(0.03)


def test_a_book_that_decides_otherwise_on_one_day_in_ten_does_not_switch():
    q = pd.DataFrame({"yf": [0.80] * 10, "alpaca": [0.80] * 9 + [0.90]})
    r = p.agreement(q, pd.Series(0.85, index=q.index))
    assert r["decided alike"] == pytest.approx(0.9) and r["decided alike"] < p.AGREE and r["near the line"] == 1.0 and r["near ones decided alike"] == pytest.approx(0.9)
    assert p.agreement(q, pd.Series(0.5, index=q.index))["near ones decided alike"] is None


def test_no_puts_or_no_calls_count_in_the_verdict_and_not_in_the_difference():
    yf, al = _rows()
    yf.loc[yf["ticker"] == "N03", "pcr"] = 99.0
    q = p.paired(yf, al, DAYS)["P1, the same run"]
    assert p.agreement(q, pd.Series(0.85, index=q.index))["decided alike"] == pytest.approx(11 / 12) and p.size(q, p.own_change(yf))["tickers"] == 11


def test_a_figure_that_changes_during_the_day_and_rows_that_judge_otherwise_are_told():
    yf, al = _rows()
    seen = _seen(yf, wrong=24)
    r = p.compare(yf, al, seen, DAYS)
    assert r["timing"]["yfinance the same from the first look to 16:30"] == pytest.approx(0.9) and len(r["the pairings that count"]) == 2
    far = _seen(yf).assign(alpaca=lambda d: np.where(d["ticker"] < "N03", 2.0, d["alpaca"]))
    r = p.compare(yf, al, far, DAYS)
    assert r["L5's rows against the collector's"]["live"] == pytest.approx(0.25) and r["pairings"]["P1, the same run"]["holds"] and r["switch"] is False


def test_demos_line_is_the_baselines_own(monkeypatch):
    from backend import db
    from backend.gate import pcr_baseline as base
    yf, _ = _rows()
    monkeypatch.setattr(db, "get_pcr_history", lambda **k: yf.to_dict("records"))
    built = base._build()
    table, pooled = p.lines(yf)
    assert table == {t: v["threshold"] for t, v in built["by_ticker"].items()} and pooled == built["pooled"] and len(table) == 12


PAGE = """Series Search Results for RTX\r
\r
\t\tSeries/contract\t\tStrike\t\t\tOpen Interest\t\t\t\r
ProductSymbol\tyear\tMonth\tDay\tInteger\tDec\tC/P\tCall\tPut\tPosition Limit\t\r
RTX   \t\t2026\t12\t24\t110\t000\tC P \t100\t234\t25000000\t\r
RTX   \t\t2026\t12\t31\t112\t500\tC P \t300\t66\t25000000\t\r
RTX   \t\t2027\t01\t15\t115\t000\tC P \t9000\t1\t25000000\t\r
2RTX  \t\t2026\t12\t24\t110\t000\tC P \t7\t7\t25000000\t\r
"""


def test_the_clearing_houses_page_is_read_by_the_contracts_own_names():
    h = p.house_rows(PAGE, "RTX")
    assert h["contract"].tolist()[:4] == ["RTX261224C00110000", "RTX261224P00110000", "RTX261231C00112500", "RTX261231P00112500"] and h["oi"].tolist()[:4] == [100, 234, 300, 66] and len(h) == 6
    assert p.ratio(h[h["expiry"] < "2027"]) == pytest.approx(0.75) and p.ratio(h[h["side"] == "C"]) is None


def test_each_source_is_set_beside_the_house_and_a_name_that_fails_is_told(monkeypatch):
    house = p.house_rows(PAGE, "RTX")
    late = house.assign(oi=house["oi"] + [0, 6, 0, 0, 0, 0])
    monkeypatch.setattr(p, "from_yfinance", lambda t: house[house["expiry"] < "2027"] if t == "RTX" else (_ for _ in ()).throw(ValueError("no chain")))
    monkeypatch.setattr(p, "from_alpaca", lambda t: (late, "2026-12-21"))
    r = p.at_the_house(["RTX", "XYZ"], lambda t: PAGE, pause=0)
    n = r["names"]["RTX"]
    assert n["expiries"] == ["2026-12-24", "2026-12-31"] and n["yfinance"]["apart"] == 0.0 and n["yfinance"]["the very same number"] == 1.0
    assert n["Alpaca"]["apart"] == pytest.approx(0.02) and n["Alpaca"]["the very same number"] == 0.75 and r["right"] == ["yfinance"] and r["failed"] == {"XYZ": "ValueError: no chain"}
    assert r["decided otherwise than by the house"] == {"yfinance": [], "Alpaca": []}
    monkeypatch.setattr(p, "from_alpaca", lambda t: (house.assign(oi=[100, 334, 300, 66, 0, 0]), "2026-12-21"))
    assert p.at_the_house(["RTX"], lambda t: PAGE, pause=0)["decided otherwise than by the house"] == {"yfinance": [], "Alpaca": ["RTX"]}


def test_the_house_is_asked_with_a_limit_and_a_refusal_is_an_error(monkeypatch):
    import requests
    asked = []

    class Page:
        text = PAGE

        def raise_for_status(self):
            if len(asked) > 1:
                raise requests.HTTPError("403")
    monkeypatch.setattr(requests, "get", lambda url, timeout: asked.append((url, timeout)) or Page())
    assert p.the_page("RTX") == PAGE and asked == [(p.HOUSE + "RTX", (5, 20))]
    with pytest.raises(requests.HTTPError):
        p.the_page("RTX")


def test_both_sources_are_read_in_the_same_form(monkeypatch):
    from backend.data import options_alpaca as oa
    from backend.gate import l5_positioning as l5
    calls, puts = (pd.DataFrame({"contractSymbol": [f"RTX261224{s}00110000"], "openInterest": [n]}) for s, n in (("C", 100.0), ("P", None)))
    monkeypatch.setattr(l5, "_fetch_options_chains", lambda t: [(calls, puts, "2026-12-24")])
    monkeypatch.setattr(oa, "contracts", lambda t, d: [{"symbol": "RTX261224C00110000", "expiry": "2026-12-24", "type": "call", "oi": 90, "oi_date": "2026-12-21"}, {"symbol": "RTX261224P00110000", "expiry": "2026-12-24", "type": "put", "oi": None, "oi_date": None}])
    y, (a, dated) = p.from_yfinance("RTX"), p.from_alpaca("RTX")
    assert y.values.tolist() == [["RTX261224C00110000", "2026-12-24", "C", 100], ["RTX261224P00110000", "2026-12-24", "P", 0]] and a["oi"].tolist() == [90, 0] and dated == "2026-12-21" and list(a) == list(y)


def _db(path, yf, al):
    c = sqlite3.connect(path)
    yf.to_sql("lock4_pcr_history", c, index=False)
    al.to_sql("pcr_history_alpaca", c, index=False)
    for b in ("live", "demo"):
        c.execute(f"CREATE TABLE {b}_gate_history (ticker TEXT, timestamp TEXT, l5_positioning_checks TEXT)")
        row = yf[(yf["ticker"] == "N01") & (yf["date"] == "2026-12-01")].iloc[0]
        full = {"put_call_ratio": {"call_oi": int(row["call_oi"]), "put_oi": int(row["put_oi"]), "source": "yfinance", "alpaca_shadow": {"pc_ratio": 0.52}}}
        c.executemany(f"INSERT INTO {b}_gate_history VALUES (?,?,?)", [("N01", "2026-12-01T23:30:00+00:00", json.dumps(full)), ("N02", "2026-12-01T15:00:00+00:00", json.dumps({"put_call_ratio": {"reason": "no options data"}}))])
    c.commit()
    c.close()


def test_the_rows_are_read_from_the_books_and_the_answer_is_written(tmp_path, monkeypatch, capsys):
    from backend.backtest import archive
    yf, al = _rows()
    _db(tmp_path / "a.db", yf, al)
    seen = p.rows_of(tmp_path / "a.db")[2]
    assert list(seen["book"]) == ["live", "demo"] and set(seen["date"]) == {"2026-12-01"} and seen["alpaca"].tolist() == [0.52, 0.52]
    monkeypatch.setattr(archive, "producer", lambda *a, **k: {"commit": "x"})
    assert p.main([str(tmp_path / "out.json"), "--db", str(tmp_path / "a.db")]) == 0
    r = json.loads((tmp_path / "out.json").read_text())
    assert r["switch"] is True and r["producer"] == {"commit": "x"} and r["sessions"] == ["2026-11-23", "2026-12-21", 20]
    asked = []
    monkeypatch.setattr(p, "at_the_house", lambda tickers, get: asked.extend(tickers) or {"right": []})
    assert p.main([str(tmp_path / "house.json"), "--db", str(tmp_path / "a.db"), "--house"]) == 0 and asked == ["N00", "N08"]
    _db(tmp_path / "b.db", yf[yf["date"] != "2026-12-04"], al)
    assert p.main([str(tmp_path / "none.json"), "--db", str(tmp_path / "b.db")]) == 2 and not (tmp_path / "none.json").exists()
