"""The old rules on demo's new form (vault 2026-12-23-apex-the-old-rules-on-demos-new-form-macro-days-vix-the-sectors-fund-and-the-rest-
preregistration.md; backend/backtest/old_rules_2026_12.py): each read on a case with a known answer."""
import json
import sqlite3
from datetime import UTC, datetime

import numpy as np
import pandas as pd
import pytest

from backend.backtest import old_rules_2026_12 as o

DAYS = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=500)]
NAMES = [f"N{k:02d}" for k in range(12)]


def _trades(extra=lambda day, name: 0.0, seed=1):
    rng = np.random.default_rng(seed)
    return pd.DataFrame([(d, n, "Technology" if int(n[1:]) < 6 else "Energy", rng.normal(0.004, 0.03) + extra(d, n), "TP", 2) for d in DAYS for n in NAMES],
                        columns=["date", "ticker", "sector", "pnl", "reason", "hold"])


# ── the trades ────────────────────────────────────────────────────────────────

def test_a_blocked_day_that_pays_less_is_seen_and_the_days_outside_the_calendar_are_left_out():
    bad = set(DAYS[::5])
    r = o.days_apart(_trades(lambda d, n: -0.02 if d in bad else 0.0), bad)
    assert (r["blocked days"], r["other days"]) == (100, 400) and r["bought then"] - r["bought otherwise"] == pytest.approx(-0.02, abs=0.004) and r["odds of 100"] == 0
    assert abs(o.days_apart(_trades(), bad)["gain a trade"]) < 0.004                                       # nothing planted, nothing much found
    assert o.days_apart(_trades(), bad, set(DAYS[:100]))["other days"] == 80 and o.days_apart(_trades(), {DAYS[0]}) == {"blocked days": 1}


def test_the_macro_days_are_the_gates_own():
    got = o.macro_days(["2019-01-29", "2019-01-30", "2019-01-31", "2019-02-01", "2019-02-04", "2019-02-13"])
    assert {"2019-01-29", "2019-01-30", "2019-02-01", "2019-02-13"} == got                    # the Fed on the 30th, the jobs report on the 1st, CPI on the 13th


def test_the_names_of_a_falling_fund_are_read_against_the_same_day():
    moves = pd.DataFrame({"XLK": [-0.015 if k % 4 == 0 else 0.002 for k in range(500)], "XLE": 0.001}, index=DAYS)
    moves.index.name = "date"
    down = set(moves.index[moves["XLK"] < -0.01])
    r = o.fund_falls(_trades(lambda d, n: -0.03 if d in down and int(n[1:]) < 6 else 0.0), moves, {"Technology": "XLK", "Energy": "XLE"})
    assert r["-1% or more"]["days"] == 125 and r["-1% or more"]["gain a trade"] == pytest.approx(-0.03, abs=0.006) and r["-2% or more"] == {"days": 0}


def test_sessions_since_a_stop_follow_the_names_own_trades_one_at_a_time():
    rows = [("A", 0, "SL", 2), ("A", 1, "TP", 1), ("A", 2, "TP", 1), ("A", 3, "TP", 3), ("A", 4, "SL", 1), ("A", 6, "TP", 1), ("A", 7, "TP", 9), ("B", 5, "SL", 1)]
    d = pd.DataFrame([(DAYS[k], t, 0.0, why, n) for t, k, why, n in rows], columns=["date", "ticker", "pnl", "reason", "hold"])
    got = o.since_a_stop(d, DAYS)
    # A's first trade closes by a stop on session 2; the next begins on 3 and closes at its target on 6, so 7 stands after a win
    assert [None if np.isnan(x) else int(x) for x in got] == [None, None, None, 1, 2, 4, None, None]


def test_the_days_after_a_stop_are_read_against_the_others():
    d = _trades()
    d["reason"] = np.where((d["ticker"].isin(NAMES[:4])) & d["date"].isin(DAYS[::20]), "SL", d["reason"])
    d.loc[o.since_a_stop(d, DAYS) == 1, "pnl"] -= 0.05
    r = o.after_a_stop(d, DAYS)
    assert r["one session after a stop"]["gain a trade"] < -0.03 and r["one session after a stop"]["odds of 100"] == 0
    assert r["six to ten"] == {"days": 0}                                                    # every name has closed another trade by then


# ── the second answer ─────────────────────────────────────────────────────────

def _said(ticker, day, hour, yes):
    return {"ticker": ticker, "at": datetime(2026, 12, day, hour, 0, tzinfo=UTC), "yes": yes}


def test_a_no_is_followed_to_the_next_time_the_name_was_asked():
    sessions = [f"2026-12-{d:02d}" for d in (14, 15, 16, 17, 18, 21, 22, 23)]
    rows = [_said("A", 14, 15, False), {**_said("A", 14, 15, True), "at": datetime(2026, 12, 14, 15, 30, tzinfo=UTC)}, _said("A", 14, 19, False), _said("A", 15, 15, True),
            _said("B", 14, 15, True), _said("B", 14, 19, False), _said("B", 17, 15, False), _said("C", 14, 15, False)]
    r = o.answers(rows, sessions)
    assert r["the same session"] == {"asked again": 1, "another answer": 0, "share": 0.0}                     # half an hour later is the same answer read again
    assert r["the next session"] == {"asked again": 1, "another answer": 1, "share": 1.0} and r["two to 5 sessions later"]["asked again"] == 1


def test_both_books_rows_are_read_by_saturdays_line(tmp_path):
    c = sqlite3.connect(tmp_path / "a.db")
    for t in ("demo_gate_history", "live_gate_history"):
        c.execute(f"CREATE TABLE {t} (ticker TEXT, timestamp TEXT, l4_sentiment_score REAL, l6_review_pass INTEGER, stop_code TEXT)")
    c.executemany("INSERT INTO demo_gate_history VALUES (?,?,?,?,?)", [("A", "2026-12-14T15:00:00+00:00", 0.25, 0, None), ("A", "2026-12-14T19:30:00+00:00", 0.35, 1, "TRADE_EXECUTED"),
                                                                       ("B", "2026-12-14T15:00:00+00:00", 0.5, 0, "FILTERED_L6_REVIEW_CLAUDE"), ("B", "2026-06-01T15:00:00+00:00", 0.5, 0, "FILTERED_L6_REVIEW_CLAUDE")])
    c.commit()
    c.close()
    r = o.asked_again(tmp_path / "a.db")
    assert r["the sentiment, both books, a yes from 0.30"]["the same session"] == {"asked again": 1, "another answer": 1, "share": 1.0}
    assert r["answers of the sentiment"] == {"asked": 3, "yes": 2} and r["answers of Claude"]["demo"] == {"asked": 2, "yes": 1} and r["answers of Claude"]["live"] == {"asked": 0, "yes": 0}


# ── the books ─────────────────────────────────────────────────────────────────

def test_each_arm_changes_its_own_rule_and_nothing_else(monkeypatch):
    seen = []
    monkeypatch.setattr(o.rb, "one_run", lambda pre, closed, cfg, arm, chance, draw, **k: seen.append((cfg, k["engine"], k["begin"], k["start"])) or {})
    demo = {"l3_score_threshold_min": 0.6, "l1_eligibility_vix_max": 30, "l1_eligibility_exit_cooloff_hours": 24, "l1_eligibility_macro_event_days": 1, "l1_eligibility_macro_pre_event_penalty": 0.05}
    for shared in ({"place": {}, "window": "IS"}, {"asked": {}, "start": "2017-01-04"}):
        monkeypatch.setattr(o, "_SHARED", {"pre": {}, "closed": set(), "demo": demo, **shared})
        seen.clear()
        for a in o.ARMS:
            o.book(a, 1)
        base = seen[0][0]
        assert base["l3_score_threshold_min"] == 0.0 and all(x[2] == 10_000.0 and x[3] == shared.get("start") for x in seen)
        assert [{k: v for k, v in x[0].items() if base[k] != v} for x in seen] == [{}, {}, {"l1_eligibility_vix_max": None}, {"l1_eligibility_exit_cooloff_hours": 168}, {"l1_eligibility_exit_cooloff_hours": 336}]
        assert ["macro_blackout" in x[1] for x in seen] == [False, True, False, False, False]


def test_the_macro_days_are_run_only_where_there_is_a_calendar():
    assert o.NO_MACRO in o.arms_of("IS") and o.NO_MACRO in o.arms_of("index_OOS") and o.NO_MACRO not in o.arms_of("OLD1") and len(o.arms_of("OLD1")) == 4


# ── the days of a high VIX ────────────────────────────────────────────────────

def test_the_vix_is_turned_about_and_put_back(monkeypatch):
    days = pd.bdate_range("2020-03-02", periods=3).date.tolist()
    vix = {d.isoformat(): v for d, v in zip(days, (29.9, 30.0, 55.0))}
    plain = lambda w, outdir: {"vix_cache": dict(vix), "trading_days": days}
    monkeypatch.setattr(o.rb, "_prepare", plain)
    with o.high_days_alone():
        inside = o.rb._prepare("IS", None)["vix_cache"]
    assert [d for d in inside if inside[d] < o.VIX] == [days[1].isoformat(), days[2].isoformat()] and o.rb._prepare is plain and o.rb._prepare("IS", None)["vix_cache"] == vix
    assert o.turned({}, ["2020-03-02"])["2020-03-02"] > o.VIX                                                 # a day without a VIX is let in by the engine, so it is no high day


def test_the_added_days_are_laid_beside_the_rest_and_never_twice(tmp_path):
    (tmp_path / "s30").mkdir()
    old = pd.DataFrame({"date": ["2020-03-02", "2020-03-02"], "ticker": ["A", "B"], "pnl": [0.1, 0.2]})
    old.to_parquet(tmp_path / "s30" / "names_IS.parquet", index=False)
    old.to_parquet(tmp_path / "s30" / "names_OLD4.parquet", index=False)
    (tmp_path / "s30" / "direction.json").write_text("{}")
    more = pd.DataFrame({"ticker": ["A"], "date": ["2020-03-09"], "pnl": [0.3], "hold": [2]})
    o.laid_beside(tmp_path / "s30", tmp_path / "out", {"names_IS.parquet": more, "names_OLD4.parquet": more.iloc[:0]})
    got = pd.read_parquet(tmp_path / "out" / "names_IS.parquet")
    assert got.values.tolist() == [["2020-03-02", "A", 0.1], ["2020-03-02", "B", 0.2], ["2020-03-09", "A", 0.3]] and len(pd.read_parquet(tmp_path / "out" / "names_OLD4.parquet")) == 2
    assert (tmp_path / "out" / "direction.json").is_symlink() and not (tmp_path / "out" / "names_IS.parquet").is_symlink()
    with pytest.raises(ValueError, match="stand in it already"):
        o.laid_beside(tmp_path / "s30", tmp_path / "again", {"names_IS.parquet": more.assign(date="2020-03-02")})


def test_another_order_on_any_other_day_stops_the_run():
    old = {("A", "2020-03-02"): 0.5, ("B", "2020-03-02"): 1.0}
    o.as_before({**old, ("A", "2020-03-09"): 0.7}, old, {"2020-03-09"}, lambda k: k[1])
    for new in ({("A", "2020-03-02"): 0.5}, {**old, ("A", "2020-03-02"): 0.6}, {**old, ("A", "2020-03-03"): 0.1}):
        with pytest.raises(RuntimeError, match="orders of other days changed"):
            o.as_before(new, old, {"2020-03-09"}, lambda k: k[1])


def test_the_weights_are_fitted_without_the_added_days(monkeypatch):
    d = pd.DataFrame({"date": ["2020-03-02", "2020-03-02", "2020-03-09", "2020-03-09"], "ticker": ["A", "B", "A", "B"], "reason": ["TP", "END", "SL", "TP"]})
    fitted = []
    monkeypatch.setattr(o.dr, "table", lambda s30, unfinished=False: (d if unfinished else d[d["reason"] != "END"], {}))
    monkeypatch.setattr(o.dr, "chosen_scores", lambda done, all_: (fitted.append(done) or pd.Series([1.0, 2.0, 4.0, 3.0]), {}))
    assert o.places(None, {"2020-03-09"}) == {("A", "2020-03-02"): 0.5, ("B", "2020-03-02"): 1.0, ("A", "2020-03-09"): 1.0, ("B", "2020-03-09"): 0.5}
    assert fitted[0][["date", "ticker"]].values.tolist() == [["2020-03-02", "A"]]


def test_the_trades_of_the_high_days_come_from_the_same_code(monkeypatch, tmp_path):
    from backend.backtest import excluded_sectors_2026_12 as ex
    from backend.backtest import ladder_2026_10 as ld
    days = pd.bdate_range("2020-03-02", periods=4).date.tolist()
    at = [d.isoformat() for d in days]
    sig = {"signal_score": 0.5, "components": (0.1, 0.2, 0.3, 0.4)}
    monkeypatch.setattr(o.rb, "_prepare", lambda w, outdir: {"vix_cache": dict(zip(at, (20.0, 40.0, 41.0, 20.0))), "trading_days": days, "signal_cache": {(t, d): sig for t in ("A", "B") for d in at}})
    monkeypatch.setattr(ld, "panels", lambda pre: {"tickers": ["A", "B"], "days": at, "close": pd.DataFrame([[1.0, 2.0]] * 4), "sector": {"A": "Technology", "B": "Energy"}})
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [job(j) for j in jobs])
    monkeypatch.setattr(o.ah, "_trade_job", lambda cells: [(i, j, 0.01 * i, "TP", i + j) for i, j in cells])
    d = o.our_trades("IS", tmp_path, {}, 1)
    assert d[["date", "ticker", "pnl", "hold"]].values.tolist() == [[at[1], "A", 0.01, 1], [at[2], "A", 0.02, 2], [at[1], "B", 0.01, 2], [at[2], "B", 0.02, 3]] and "i" not in d
    monkeypatch.setattr(o.rb, "_prepare", lambda w, outdir: {"vix_cache": dict.fromkeys(at, 15.0), "trading_days": days, "signal_cache": {}})
    assert len(o.our_trades("OLD4", tmp_path, {}, 1)) == 0


def test_the_high_days_are_made_once_and_both_lists_books_are_run_on_them(monkeypatch, tmp_path):
    for w in o.wh.RUNS:
        (tmp_path / f"rules_{w}.json").write_text(json.dumps({"vix": {"2020-03-09": 54.0, "2020-03-02": 20.0}}))
    index, s30 = tmp_path / "ix", tmp_path / "s30-source"
    index.mkdir()
    s30.mkdir()
    (s30 / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2004-2007": {}, "2015-2018": {"last 5": 1.0}}}}))
    for f in ("bars.parquet", "members.csv", "current.csv"):
        (index / f).write_text("x")
    laid, ran, seen = [], [], []
    day = pd.DataFrame({"date": ["2020-03-09"]})
    monkeypatch.setattr(o.archive, "producer", lambda *a, **k: {"commit": "c"})
    monkeypatch.setattr(o, "our_trades", lambda w, *a: day)
    monkeypatch.setattr(o, "laid_beside", lambda source, target, added: laid.append((source.name, target.name, sorted(added))))
    monkeypatch.setattr(o.ia, "run_all", lambda out, *a: seen.append(sorted(f.name for f in out.iterdir())))
    monkeypatch.setattr(o.ia, "sectors", lambda p: {})
    monkeypatch.setattr(o.pd, "read_parquet", lambda p: day)
    monkeypatch.setattr(o, "places", lambda folder, high: seen.append(high) or {("A", "2020-03-02"): 0.5, ("A", "2020-03-09"): 0.7})
    monkeypatch.setattr(o.pk, "order_scores", lambda folder: {("A", "2020-03-02"): 0.5})
    monkeypatch.setattr(o.wd, "everybody", lambda a, b: (pd.DataFrame({"date": ["2017-01-04"]}), {}))
    monkeypatch.setattr(o.wd, "the_days_order", lambda d, weights: seen.append(weights) or {"2020-03-02": []})
    monkeypatch.setattr(o.wd, "with_the_others", lambda pre, bars, of: pre)
    monkeypatch.setattr(o.rb, "_prepare", lambda w, outdir: {"trading_days": [pd.Timestamp("2015-01-02").date()]})
    monkeypatch.setattr(o.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(o, "_run", lambda outdir, window, started, draws, workers, log, arms, name: ran.append((window, len(draws), arms, name)))
    o.run_high(tmp_path, s30, index, 1, lambda m: None)
    assert laid == [("s30-source", "s30", sorted(f"names_{w}.parquet" for w in o.wh.RUNS)), ("ix", "index", ["trades_IS.parquet", "trades_OOS.parquet"])]
    assert seen[0] == ["bars.parquet", "current.csv", "members.csv"] and seen[1] == {"2020-03-09"} and seen[2] == {"2015-2018": {"last 5": 1.0}}
    assert [r[0] for r in ran] == [*o.wh.RUNS, "index_OOS", "index_IS"] and all(r[2] == [o.TODAY, o.NO_VIX] and r[3] == "vix" for r in ran) and ran[-1][1] == o.ht.INDEX_DRAWS


def test_the_book_as_on_saturday_must_be_the_same_on_the_widened_tables():
    was = {"IS": {"books": [{"arm": o.TODAY, "draw": 1, "returns": [0.1, 0.2]}, {"arm": o.NO_VIX, "draw": 1, "returns": [0.0, 0.0]}]}}
    now = {"IS": {"books": [{"arm": o.TODAY, "draw": 1, "returns": [0.1, 0.2]}, {"arm": o.NO_VIX, "draw": 1, "returns": [0.3, 0.0]}]}}
    assert o.the_same_book(was, now) == 1
    now["IS"]["books"][0]["returns"] = [0.1, 0.21]
    with pytest.raises(RuntimeError, match="another on the widened tables"):
        o.the_same_book(was, now)


def _books(tmp_path, commit="a"):
    for k, w in enumerate([*o.wh.RUNS, *(f"{o.ht.INDEX}_{x}" for x in o.wd.WINDOWS)]):
        rows = []
        for n in (1, 2):
            base = np.random.default_rng([k, n]).normal(0.0004, 0.01, 500)
            rows += [{"arm": a, "draw": n, "days": DAYS, "returns": (base + (0.0003 if a == o.NO_VIX else -0.0003 if a == o.TEN else 0.0)).tolist(), "trades": 5, "invested": 0.7} for a in o.arms_of(w)]
        vix = {d: 31.0 if i % 10 == 0 else 15.0 for i, d in enumerate(DAYS)}
        (tmp_path / f"rules_{w}.json").write_text(json.dumps({"producer": {"commit": commit}, "books": rows, "vix": vix}))
        (tmp_path / f"vix_{w}.json").write_text(json.dumps({"producer": {"commit": "later"}, "books": [r for r in rows if r["arm"] in (o.TODAY, o.NO_VIX)], "vix": vix}))


def test_the_whole_is_read_for_both_lists_and_books_of_two_commits_are_refused(tmp_path, monkeypatch):
    _books(tmp_path)
    (tmp_path / "answers.json").write_text(json.dumps({"producer": {}, "result": {"the sentiment": 1}}))
    (tmp_path / "s30").mkdir()
    (tmp_path / "s30" / "runs_IS.json").write_text(json.dumps({"sector_etf": {"Technology": "XLK", "Energy": "XLE"}}))
    moves = pd.DataFrame({"XLK": -0.02, "XLE": 0.0}, index=pd.Index(DAYS, name="date"))
    monkeypatch.setattr(o.pd, "read_parquet", lambda *a, **k: moves)
    monkeypatch.setattr(o.dr, "one_series", lambda x: moves)
    monkeypatch.setattr(o.dr, "table", lambda *a: (_trades(), {}))
    monkeypatch.setattr(o.ia, "table", lambda *a: (_trades(seed=2), []))
    monkeypatch.setattr(o.ia, "sectors", lambda p: {n: "Technology" if int(n[1:]) < 6 else "Energy" for n in NAMES})
    r = o.read(tmp_path, tmp_path / "s30", tmp_path)
    ours = r["our own list"]
    assert r["books found the same on the widened tables"] == 16 and r["the days of a high VIX at commit"] == "later"
    assert ours["B. VIX at 30"]["blocked days"] == 50 and ours["C. the fund's fall"]["-1% or more"]["days"] == 500 and r["E. the second answer"] == {"the sentiment": 1}
    b = ours["books"]
    assert b[o.NO_VIX]["gain a year"] > 0.05 and b[o.TEN]["after the looks"] <= b[o.TEN]["odds of 100 a year is better"] and b[o.NO_MACRO]["read over"] == ["OOS", "IS"]
    assert len(b[o.NO_VIX]["read over"]) == 6 and len(r["the index as it was"]["books"][o.NO_VIX]["read over"]) == 2
    p = tmp_path / "rules_IS.json"
    p.write_text(p.read_text().replace('"commit": "a"', '"commit": "b"'))
    with pytest.raises(ValueError, match="more than one commit"):
        o.read(tmp_path, tmp_path / "s30", tmp_path)
