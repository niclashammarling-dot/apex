"""S50 (backend/backtest/all_known_2026_12.py; vault 2026-12-24-apex-s50-…): all that is known of a company together, over a quarter, on the days it
stood in the index and by what had been filed."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import all_known_2026_12 as ak

DAYS = [d.date().isoformat() for d in pd.bdate_range("2009-01-02", periods=1500)]


def test_a_share_of_before_a_split_is_so_many_of_todays():
    p = pd.DataFrame({"date": DAYS[:5], "company": "A", "split": 1.0, "whole": 1.0, "splits": [0, 2.0, 0, 5.0, 0]})
    assert ak.factors(p)["A"].tolist() == [10.0, 5.0, 5.0, 1.0, 1.0]


def test_a_name_is_asked_only_on_the_days_it_stood_in_the_index():
    rows = [(DAYS[0], frozenset({"A"})), (DAYS[2], frozenset({"A", "B"})), (DAYS[3], frozenset({"B", "C"}))]
    d = ak.then_members(rows, ["A", "B"], DAYS[:5])
    assert list(zip(d["date"], d["ticker"])) == [(DAYS[0], "A"), (DAYS[1], "A"), (DAYS[2], "A"), (DAYS[2], "B"), (DAYS[3], "B"), (DAYS[4], "B")]


def test_the_answer_to_a_report_is_kept_a_quarter(tmp_path):
    close = pd.DataFrame({"A": 100.0, "B": 100.0}, index=DAYS[:200])
    close.iloc[10:, 0] = 110.0
    got = ak.answers(close, pd.Series(1.0, index=DAYS[:200]), {"A": [DAYS[10]], "Z": [DAYS[10]]})
    assert np.isnan(got["A"].iloc[9]) and got["A"].iloc[10] == pytest.approx(0.1) and got["A"].iloc[10 + ak.FRESH] == pytest.approx(0.1) and np.isnan(got["A"].iloc[11 + ak.FRESH]) and got["B"].isna().all()
    (tmp_path / "A.json").write_text(json.dumps({"received": ["2008-05-01T12:00:00.000Z", f"{DAYS[3]}T22:00:00.000Z", f"{DAYS[4]}T12:00:00.000Z"]}))
    assert ak.events(tmp_path, DAYS) == {"A": [DAYS[4]]}                                                # after the close, so the next session's; the amendment the day after is the same report


def test_yahoo_is_asked_with_the_splits_and_too_few_answers_stop_it(monkeypatch):
    import yfinance as yf
    seen = []

    def download(names, **kw):
        seen.append((len(names), kw["auto_adjust"], kw["actions"], kw["end"]))
        i = pd.DatetimeIndex(DAYS[:3])
        return pd.concat({n: pd.DataFrame({"Close": [10.0, 5.0, 5.0], "Adj Close": [9.0, 4.5, 4.5], "Stock Splits": [0, 2.0, np.nan]}, index=i) for n in names if n != "N00"}, axis=1)
    monkeypatch.setattr(yf, "download", download)
    d = ak.fetch_prices([f"N{n:02d}" for n in range(45)] + ["BRK.B"], lambda m: None)
    assert seen == [(40, False, True, "2026-10-17"), (6, False, True, "2026-10-17")] and d["company"].nunique() == 45 and "BRK.B" in set(d["company"]) and d["splits"].max() == 2.0
    monkeypatch.setattr(yf, "download", lambda names, **kw: download(["N00", "N01"], **kw))
    with pytest.raises(RuntimeError, match="Yahoo answered for"):
        ak.fetch_prices([f"N{n:02d}" for n in range(45)], lambda m: None)


def _world(effect):
    """Sixty names whose last half year tells the next quarter by `effect`."""
    rng = np.random.default_rng(1)
    steady = rng.normal(0, effect, 60)
    moves = rng.normal(0, 0.01, (1500, 60)) + steady
    close = pd.DataFrame(100 * np.cumprod(1 + moves, axis=0), index=pd.Index(DAYS, name="date"), columns=[f"N{n:02d}" for n in range(60)])
    season = pd.DataFrame(rng.random((1500, 60)), index=pd.Index(DAYS, name="date"), columns=close.columns)
    names = pd.DataFrame([(d, t) for d in DAYS[260:1400] for t in close], columns=["date", "ticker"])
    return names, close, season


def _read(effect, monkeypatch):
    names, close, season = _world(effect)
    rng = np.random.default_rng(2)
    monkeypatch.setattr(ak.qu, "beside", lambda e, sound: e.assign(**{ak.qu.ALL: rng.random(len(e))}))
    monkeypatch.setattr(ak.cp, "beside", lambda e, companies, price: e.assign(**{k: rng.random(len(e)) for k in ak.cp.FOUR}))
    return ak.of_years(ak.looked(names, close, pd.Series(100.0, index=DAYS), {}, season, {}, {}, None))


def test_what_is_planted_in_the_half_year_behind_is_found_in_all_nine(monkeypatch):
    r = _read(0.001, monkeypatch)
    assert r[ak.ALL]["odds of 100"] == 100 and r["each beside it"][ak.qr.NEAR]["odds of 100"] == 100 and ak.answer(r) == "a second book that holds for a quarter by this order is scoped"
    assert ak.qr.ANSWER not in r["each beside it"] and r["known, of the names and days"][ak.qr.ANSWER] == 0                     # no report known: the look is left out, the other eight stand
    n = _read(0.0, monkeypatch)
    assert abs(n[ak.ALL]["gain a trade"]) < 0.02
    c = {ak.ALL: {"gain a trade": 0.004, "odds of 100": 95}}
    assert ak.answer(c).startswith("the unread quarter is asked too") and ak.answer({ak.ALL: {"gain a trade": 0.004, "odds of 100": 60}}).startswith("S46's answer stands")


def test_the_two_periods_are_read_and_written(tmp_path, monkeypatch):
    names, close, season = _world(0.0)
    (tmp_path / "s30").mkdir()
    (tmp_path / "s30" / "runs_IS.json").write_text(json.dumps({"ticker_sector": {"N00": "S"}}))
    for d in (tmp_path, tmp_path / "facts"):
        d.mkdir(exist_ok=True)
        for t in close:
            (d / f"{t}.json").write_text("{}")
    long = close.stack().rename("whole").reset_index().set_axis(["date", "company", "whole"], axis=1)
    long.assign(split=long["whole"], splits=0.0).to_parquet(tmp_path / "prices.parquet", index=False)
    long.rename(columns={"whole": "paid"}).assign(split=1.0).to_parquet(tmp_path / "closes.parquet", index=False)
    long.rename(columns={"company": "ticker", "whole": "Close"}).to_parquet(tmp_path / "bars.parquet", index=False)
    monkeypatch.setattr(ak.qu, "numbers", lambda i: dict.fromkeys(close, 1))
    monkeypatch.setattr(ak.qu, "of_company", lambda f: None)
    monkeypatch.setattr(ak.cp, "of_company", lambda *a: None)
    monkeypatch.setattr(ak.ht, "spy_closes", lambda o: pd.Series(1.0, index=DAYS))
    monkeypatch.setattr(ak.su, "daily", lambda x: (None, None))
    monkeypatch.setattr(ak.su, "share", lambda *a: season)
    monkeypatch.setattr(ak, "events", lambda f, d: {})
    monkeypatch.setattr(ak.ia, "members", lambda p: [(DAYS[0], frozenset(close))])
    monkeypatch.setattr(ak.ia, "table", lambda *a: (names.assign(date=[f"2018{d[4:]}" for d in names["date"]]), {}))
    monkeypatch.setattr(ak, "looked", lambda d, *a: d)
    monkeypatch.setattr(ak, "of_years", lambda e: {ak.ALL: {"gain a trade": 0.0, "odds of 100": 50}, "names": e["ticker"].nunique()})
    got = {}
    monkeypatch.setattr(ak.archive, "write", lambda path, r, why: got.update({path.name: r}))
    args = [str(tmp_path), *(x for k in ("index", "high", "early", "sales", "facts", "company", "filings") for x in (f"--{k}", str(tmp_path)))]
    assert ak.main(args) == 0 and got["all_known.json"]["2010 to 2016, unread"]["names"] == 59 and got["all_known.json"]["the answer"].startswith("S46's answer stands")          # our own list's name is not asked
    with pytest.raises(SystemExit):
        ak.main(args[:5])
