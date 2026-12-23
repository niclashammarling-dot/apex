"""S41: the whole market's falls, the signs of them, starting again after a halt, and live's 6 per cent (backend/backtest/falls_2026_12.py; vault
2026-12-24-apex-s41-when-the-whole-market-falls-signs-and-starting-again-preregistration.md)."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import falls_2026_12 as f

DAYS = [d.date().isoformat() for d in pd.bdate_range("2019-01-02", periods=900)]


def _spy(values):
    return pd.Series(np.asarray(values, float), index=DAYS[:len(values)])


# ── SPY's falls ───────────────────────────────────────────────────────────────

def test_a_fall_runs_from_a_high_to_the_lowest_close_before_the_next_and_a_small_one_is_none():
    s = _spy([90, 100, 95, 80, 85, 79, 90, 101, 95, 102, 90, 86, 88])
    got = f.falls(s)
    assert [(x["high"], x["low"]) for x in got] == [(DAYS[1], DAYS[5]), (DAYS[9], DAYS[11])] and got[0]["depth"] == pytest.approx(0.21)      # the 6 per cent one between them is left out, the last has no next high yet
    assert f.between(got, DAYS, s) == {*DAYS[2:6], *DAYS[10:12]}
    assert f.between(got[:1], DAYS, s, 0.08) == {DAYS[4], DAYS[5]}                             # first 8 per cent under at the close of day 3: known the day after


# ── starting again ────────────────────────────────────────────────────────────

def _closed(seed, n=300):
    rng = np.random.default_rng(seed)
    return {d: [float(x)] for d, x in zip(DAYS[:n], rng.normal(-12, 160, n)) if rng.random() < 0.6}


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_m4s_two_ways_are_what_they_were(seed):
    days, closed = DAYS[:300], _closed(seed)
    under = {d for k, d in enumerate(days) if k // 20 % 2}
    ways = f.ways(days, np.full(300, 100.0), np.full(300, 20.0), under)
    for mine, his in ((f.WAIT, f.ht.WAIT), (f.OVER, f.ht.SPY)):
        assert f.decided(days, closed, 10_000.0, 0.10, ways[mine]) == f.ht.decided(days, closed, 10_000.0, 0.10, his, under)
    assert any(f.decided(days, closed, 10_000.0, 0.10, ways[f.WAIT])[1] for _ in [0])


def test_each_new_way_starts_on_its_own_day():
    spy = np.array([100, 98, 90, 88, 86, 87, 88.7, 92, 95, 96, 97, 98.0])
    vix = np.array([20, 25, 40, 45, 50, 44, 41, 39.9, 30, 25, 20, 18.0])
    days = DAYS[:12]
    ways = f.ways(days, spy, vix, set())
    closed = {days[3]: [-2000.0]}
    first = {w: next((h["again"] for h in f.decided(days, closed, 10_000.0, 0.16, ways[w])[1]), "no halt") for w in ways}
    assert first[f.LOW] == days[5] and first[f.FIVE] == days[8] and first[f.OVER] == days[4]          # the low is day 4
    assert first[f.SPY_TURNED] == days[7] and first[f.FEAR_TURNED] == days[8] and first[f.WAIT] is None         # 88.7 is 3 % over 86, seen the day after; 39.9 a fifth under 50
    late = f.decided(days, {days[7]: [-2000.0]}, 10_000.0, 0.16, ways[f.LOW])
    assert late == ([1.0] * 12, [])                                                                    # the low lies behind: no halt, and the count begins anew


def test_a_halt_runs_the_book_again_until_it_agrees_and_without_one_nothing_is_run():
    days, ran = DAYS[:60], []

    def got(share):
        pnl = [-900.0 if share[d] else 0.0 for d in days[:4]]
        return {"exits": [(d, days[k + 5], "SL") for k, d in enumerate(days[:4])], "pnl": pnl}

    def run(share):
        ran.append(share)
        return got(share)
    _, halts = f.settled(run, got(dict.fromkeys(days, 1.0)), days, 10_000.0, 0.16, lambda first, k: k - first >= 5)
    assert len(ran) == 1 and [h["from"] for h in halts] == [days[6]] and halts[0]["sessions"] == 5 and ran[0][days[6]] == 0.0 and ran[0][days[11]] == 1.0
    assert f.settled(run, {"exits": [], "pnl": []}, days, 10_000.0, 0.16, lambda first, k: False)[1] == [] and len(ran) == 1


# ── the signs ─────────────────────────────────────────────────────────────────

def _market(n=900, names=40, fall=(700, 760)):
    """Names that go their own way, and one stretch in which all fall as one."""
    rng = np.random.default_rng(5)
    r = rng.normal(0.0005, 0.01, (n, names))
    a, b = fall
    r[a:b] = rng.normal(-0.01, 0.02, (b - a, 1)) + rng.normal(0, 0.001, (b - a, names))
    return pd.DataFrame(r, index=DAYS[:n], columns=[f"N{k:02d}" for k in range(names)])


def test_the_signs_are_off_in_quiet_on_in_the_fall_and_known_the_day_after():
    m = _market()
    funds = m.iloc[:, :10]
    vix = pd.Series(np.where(np.arange(900) >= 705, 40.0, 15.0), index=m.index)
    three = pd.Series(20.0, index=m.index)
    puts = pd.Series(np.r_[np.random.default_rng(1).uniform(0.5, 0.7, 705), np.full(195, 1.2)], index=m.index)
    s = f.signs(m, funds, vix, three, puts, puts)
    quiet, storm = s.iloc[600:695].mean(), s.iloc[728:750].mean()
    assert (storm[[f.SIGNS[k] for k in (0, 2, 4)]] == 1.0).all() and storm[f.SIGNS[3]] > 0.8 and storm[f.ALL] == 1.0 and quiet[f.ALL] < 0.1 and s[f.SIGNS[1]].iloc[722:760].mean() > 0.8
    assert s[f.SIGNS[4]].iloc[705] == 0.0 and s[f.SIGNS[4]].iloc[706] == 1.0                           # the close of day 705 is used on 706
    assert s[f.SIGNS[0]].iloc[:f.AVERAGE].isna().all() and s[f.SIGNS[1]].iloc[:500].isna().all()         # not known, and so not counted
    few = f.signs(m.iloc[:, :20], funds.iloc[:, :5], vix, three, puts, puts)
    assert few[[f.SIGNS[k] for k in (0, 1, 2)]].isna().all().all() and few[f.ALL].iloc[-1] in (0.0, 1.0)


def test_names_that_move_as_one_have_a_correlation_of_one_and_strangers_none():
    rng = np.random.default_rng(2)
    one = pd.DataFrame(np.tile(rng.normal(0, 0.01, (40, 1)), 35) * np.linspace(1, 3, 35))
    assert f.as_one(one).iloc[-1] == pytest.approx(1.0) and abs(f.as_one(pd.DataFrame(rng.normal(0, 0.01, (400, 60)))).dropna().mean()) < 0.02 and f.as_one(one).iloc[:20].isna().all()
    assert f.places(pd.Series(range(10), dtype=float), 6).iloc[-1] == 1.0 and f.places(pd.Series(range(10), dtype=float), 6).iloc[:3].isna().all()
    assert f.on(pd.Series([True, True]), pd.Series([True, False])).tolist()[0] == 1.0 and np.isnan(f.on(pd.Series([True, True]), pd.Series([True, False]))[1])


def test_the_short_sellers_press_is_the_share_over_five_sessions_of_our_own_names(tmp_path):
    for k, d in enumerate(DAYS[:6]):
        folder = tmp_path / ("a" if k < 3 else "b")
        folder.mkdir(exist_ok=True)
        pd.DataFrame({"name": ["RTX", "NA", "ELSE"], "short": [10 + k, 10, 900], "traded": [50, 50, 1000]}).to_csv(folder / f"{d}.csv", index=False)
    s = f.pressed([tmp_path / "a", tmp_path / "b"], {"RTX", "NA"})
    assert s.iloc[:4].isna().all() and s[DAYS[4]] == pytest.approx((10 + 11 + 12 + 13 + 14 + 50) / 500) and s[DAYS[5]] == pytest.approx((11 + 12 + 13 + 14 + 15 + 50) / 500)


def test_the_signs_are_stored_with_when_they_begin(tmp_path, monkeypatch):
    from backend.backtest import market_fear_2026_12 as mf
    m = _market()
    (tmp_path / "runs_IS.json").write_text(json.dumps({"ticker_sector": {c: "Energy" for c in m.columns[:35]}, "sector_etf": {"Energy": "N38", "Other": "N39", "None": None}}))
    for w in f.wh.RUNS:
        m.to_parquet(tmp_path / f"moves_{w}.parquet")
    monkeypatch.setattr(f.rb, "_prepare", lambda w, outdir: {"vix_cache": {d: 15.0 for d in DAYS}})
    monkeypatch.setattr(mf, "three_months", lambda folder: pd.Series(20.0, index=DAYS))
    monkeypatch.setattr(mf, "put_call", lambda folder, kind: pd.Series(np.linspace(0.5, 0.9, 900), index=DAYS))
    monkeypatch.setattr(f.archive, "producer", lambda *a, **k: {"commit": "a"})
    (tmp_path / "sales").mkdir()
    pd.DataFrame({"name": ["N01"], "short": [1], "traded": [2]}).to_csv(tmp_path / "sales" / f"{DAYS[0]}.csv", index=False)
    f.run_signs(tmp_path, tmp_path, tmp_path, [tmp_path / "sales"], lambda t: None)
    got = json.loads((tmp_path / "signs.json").read_text())
    assert list(pd.read_parquet(tmp_path / "signs.parquet").columns) == [*f.SIGNS, f.ALL] and got["known from"][f.SIGNS[4]] == DAYS[1] and got["known from"][f.SIGNS[2]] is None


# ── the books ─────────────────────────────────────────────────────────────────

def test_every_arm_is_run_with_its_own_days(tmp_path, monkeypatch):
    from backend.backtest import excluded_sectors_2026_12 as ex
    days = DAYS[:40]
    pd.DataFrame({f.ALL: [0.0] * 20 + [1.0] * 5 + [0.0] * 15}, index=days).to_parquet(tmp_path / "signs.parquet")
    spy = _spy([100] * 5 + [100 - 2 * k for k in range(1, 11)] + [80 + 3 * k for k in range(1, 26)])
    seen = {}

    def book(draw, keys=None, scale=None, sold=None):
        seen[len(seen)] = (scale, sold)
        return {"days": days, "returns": [0.0] * 39, "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]}), "exits": [], "pnl": []}
    monkeypatch.setattr(f.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(f.ht, "spy_closes", lambda outdir: spy)
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [job(j) for j in reversed(jobs)] if job is f._never_job else [job(j) for j in jobs])
    monkeypatch.setattr(f.sa, "_SHARED", {"days": days, "pre": {"vix_cache": {d: 20.0 for d in days}}, "closed": set()})
    monkeypatch.setattr(f.sa, "each_window", lambda *a: iter(["IS"]))
    monkeypatch.setattr(f.sa, "draws", lambda w: [1])
    monkeypatch.setattr(f.sa, "book", book)
    monkeypatch.setattr(f.sa, "as_m2s", lambda rows, plateau, w: 1)
    f.run_books(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, 1, lambda t: None)
    got = json.loads((tmp_path / "falls_IS.json").read_text())
    assert len(got["books"]) == 1 + len(f.ARMS) == 18 and got["blocked"][f.HIGH_TO_LOW] == 10 and got["blocked"][f.NOT_BOUGHT] == 5 and got["blocked"][f.SOLD_LATE] == 6
    assert len(seen) == 6                                                                              # no halt was met: the twelve halting arms are the book itself
    never, bought, high, late, off, out = seen.values()
    assert never == (None, None) and bought[1] is None and bought[0][days[5]] == 0.0 and bought[0][days[4]] == 1.0 and high[1] == {*days[5:15]} and late[1] == {*days[9:15]}
    assert off[1] is None and out[1] == {*days[20:25]} and out[0] == off[0]


def test_live_is_its_own_form_with_the_stop_it_has_from_monday(tmp_path, monkeypatch):
    from backend.backtest import excluded_sectors_2026_12 as ex
    days, seen = [pd.Timestamp(d).date() for d in DAYS[:80]], []

    def one_run(pre, closed, cfg, arm, chance, draw, **k):
        seen.append((cfg, arm, k["scale"]))
        lost = -350.0 if k["scale"] is None else -100.0
        return {"days": DAYS[:80], "returns": [0.0] * 79, "trades": 3, "closed_fall": 0.07, "book": pd.DataFrame({"invested": [0.5]}), "exits": [("", DAYS[5], "SL"), ("", DAYS[6], "SL")], "pnl": [lost, lost]}
    monkeypatch.setattr(f.archive, "producer", lambda *a, **k: {"commit": "a"})
    monkeypatch.setattr(f.rb, "files", lambda: ({}, {"stop_loss_pct": 0.06}))
    monkeypatch.setattr(f.rb, "_prepare", lambda w, outdir: {"trading_days": days})
    monkeypatch.setattr(f.co, "closed_market_days", lambda pre: set())
    monkeypatch.setattr(f.rb, "one_run", one_run)
    monkeypatch.setattr(ex, "_map", lambda job, jobs, workers: [job(j) for j in list(jobs)[:1]])
    f.run_live(tmp_path, 1, lambda t: None)
    rows = json.loads((tmp_path / "live_IS.json").read_text())["books"]
    assert [r["arm"] for r in rows] == list(f.LIVE) and seen[0][0]["stop_loss_pct"] == f.LIVES_STOP and seen[0][1] == (True, True, "stop") and seen[0][2] is None
    assert rows[0]["closed"][-1] == 9300.0 and rows[0]["halts"] == [] and len(json.loads((tmp_path / "live_OLD1.json").read_text())["books"]) == 4
    m = f.met([{"arm": "never halted", "closed": [10_000.0] * 30 + [9_300.0] * 250}], "never halted")
    assert m["3 months"]["6%"] > 0 and m["3 months"]["8%"] == 0.0 and list(m["12 months"]) == ["6%", "8%", "10%", "12%", "16%"]


# ── the reads ─────────────────────────────────────────────────────────────────

def test_a_sign_of_worse_trades_is_seen_and_its_warning_told():
    rng = np.random.default_rng(3)
    s = pd.DataFrame({"good": [1.0 if 300 <= k < 380 else 0.0 for k in range(900)], "empty": rng.integers(0, 2, 900).astype(float)}, index=DAYS)
    d = pd.DataFrame([(x, f"N{n}", rng.normal(0.005 - 0.02 * (300 <= k < 380), 0.03)) for k, x in enumerate(DAYS) for n in range(12)], columns=["date", "ticker", "pnl"])
    r = f.on_trades(d, s, set(DAYS[290:400]))
    assert r["good"]["every day"]["odds of 100"] >= 99 and r["good"]["every day"]["gain a trade"] == pytest.approx(0.02, abs=0.005) and r["good"]["every day"]["days on"] == 80
    assert r["empty"]["every day"]["odds of 100"] < 99 and r["good"]["days SPY stands under its average"]["days off"] == 30 and "odds of 100" not in f.on_trades(d, s, set())["good"]["days SPY stands under its average"]
    spy = _spy([100.0] * 295 + [100 - 0.25 * k for k in range(1, 86)] + [101.0] * 520)
    w = f.warned(s, f.falls(spy), spy)
    assert w["good"]["falls"][0]["sessions after"] == 6 and w["good"]["falls"][0]["lost by then"] == pytest.approx(0.0125) and w["good"]["on, of all other sessions"] == 0.0 and w["good"]["times it came on then"] == 0
    assert w["good"]["falls"][0]["left to lose"] == pytest.approx(1 - 78.75 / 98.75) and w["empty"]["on, of all other sessions"] == pytest.approx(0.5, abs=0.05)
    assert f.warned(s.assign(never=0.0), f.falls(spy), spy)["never"]["falls"][0]["sessions after"] is None


def _books(arms, lift, halts=()):
    rng = np.random.default_rng(4)
    r = rng.normal(0.0005, 0.01, 503)
    return {"IS": [{"arm": a, "draw": n, "days": DAYS[:504], "returns": (r + lift.get(a, 0.0) + rng.normal(0, 0.0002, 503)).tolist(), "trades": 1, "closed_fall": 0.1, "halts": list(halts) if a.startswith("16") else []}
                   for a in (f.sa.TODAY, *arms) for n in (1, 2)]}


def test_what_a_halt_waited_through_and_what_the_books_answer():
    arm = f.halting(f.OVER, 0.16)
    runs = _books((arm, *f.TWO), {arm: -0.0002, f.SOLD_OUT: 0.0008}, [{"from": DAYS[100], "sessions": 10, "again": DAYS[110]}, {"from": DAYS[300], "sessions": 3, "again": None}])
    spy = _spy(100 * np.cumprod(np.full(504, 1.001)))
    w = f.waited(runs, spy)
    assert list(w) == [arm] and w[arm]["lifted"] == 2 and w[arm]["sessions, the middle"] == 10 and w[arm]["SPY had risen"] == pytest.approx(1.001 ** 10 - 1)      # one lifted halt in each of two draws
    t = f.against(runs, (arm, *f.TWO), f.sa.TODAY, 2)
    assert t[arm]["odds of 100 a year is better"] <= 5 and t[arm]["halts"] == 4 and t[f.SOLD_OUT]["after the looks"] >= 95 and t[arm]["sessions halted"] == 13
    assert f.answer_d(t, t) == {f.NOT_BOUGHT: "the brake stays as it is", f.SOLD_OUT: "put to him"}
    ways = {f.halting(x, 0.16): t[arm] for x in (f.FIVE, f.SPY_TURNED, f.FEAR_TURNED)}
    assert set(f.answer_b(ways).values()) == {"the halt stays a stop for looking"}
    assert f.answer_b({**ways, f.halting(f.FIVE, 0.16): {**t[arm], "after the looks": 0, "gain a year": -0.001, "off the worst window's fall": 0.04}})[f.FIVE] == "put to him"


def test_the_whole_is_read_and_what_was_run_on_two_commits_is_not(tmp_path, monkeypatch):
    for w in [x for y in f.sa.WINDOWS.values() for x in y]:
        (tmp_path / f"falls_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": _books(f.ARMS, {})["IS"]}))
    for w in f.wh.RUNS:
        b = _books(tuple(f.LIVE), {})["IS"]
        (tmp_path / f"live_{w}.json").write_text(json.dumps({"producer": {"commit": "a"}, "books": [{**r, "closed": [10_000.0] * 504} for r in b]}))
    pd.DataFrame({f.ALL: [0.0] * 300 + [1.0] * 80 + [0.0] * 520}, index=DAYS).to_parquet(tmp_path / "signs.parquet")
    d = pd.DataFrame([(x, f"N{n}", 0.01, "TP") for x in DAYS for n in range(12)], columns=["date", "ticker", "pnl", "reason"])
    monkeypatch.setattr(f.ht, "spy_closes", lambda outdir: _spy([100.0] * 295 + [100 - 0.25 * k for k in range(1, 86)] + [101.0] * 520))
    monkeypatch.setattr(f.rb, "_prepare", lambda w, outdir: {})
    monkeypatch.setattr(f.co, "closed_market_days", lambda pre: set(DAYS[290:400]))
    monkeypatch.setattr(f.dr, "table", lambda *a: (d, {}))
    monkeypatch.setattr(f.ia, "table", lambda *a: (d, {}))
    r = f.read(tmp_path, tmp_path, tmp_path)
    assert len(r["SPY's falls"]) == 1 and set(r["the books"][f.sa.OURS]) == set(f.ARMS) and r["the books"][f.sa.INDEX][f.halting(f.FIVE, 0.16)]["windows"] == 2 and set(r["E, live"]["halted"]) == set(f.LIVE) - {"never halted"}
    (tmp_path / "live_IS.json").write_text((tmp_path / "live_IS.json").read_text().replace('"commit": "a"', '"commit": "b"'))
    with pytest.raises(ValueError):
        f.read(tmp_path, tmp_path, tmp_path)
    with pytest.raises(SystemExit):
        f.main([str(tmp_path), "--high", "x", "--s30", "x", "--index", "x", "--signs"])
