"""S45 part 3 (backend/backtest/before_reports_2026_12.py; vault 2026-12-24-apex-s45-… § Part 3): a name bought right before a report and held past it."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest

from backend.backtest import before_reports_2026_12 as br
from backend.backtest import engine_fast as ef

DAYS = [d.date().isoformat() for d in pd.bdate_range("2017-01-04", periods=400)]


def _world(eve):
    """Forty names with a report every sixty sessions; what is bought at the last close before one makes `eve` more by its exit."""
    rng = np.random.default_rng(3)
    close = 100 * (1 + pd.DataFrame(rng.normal(0, 0.004, (400, 40)), index=DAYS, columns=[f"N{n:02d}" for n in range(40)])).cumprod()
    rows = []
    for n in range(40):
        ends = list(range(20 + 5 * (n % 12), 400, 60))
        for k in range(5, 330):
            nxt = next((float(e) for e in ends if e > k), np.nan)
            rows.append({"ticker": f"N{n:02d}", "date": DAYS[k], "k": k, "hold": 5, "next": nxt, "pnl": rng.normal(0, 0.01) + (eve if nxt == k + 1 else 0.0), "reason": "TP", "early": 0.0 if nxt <= k + 5 else np.nan})
    return pd.DataFrame(rows), close


def test_a_planted_loss_on_the_eve_is_found_there_and_nowhere_else():
    d, close = _world(-0.03)
    r = br.of_list(br.held(d, close, DAYS))
    now = r[br.NOW]
    assert now["1 session before"]["against the others"]["mean"] == pytest.approx(-0.03, abs=0.004) and now["1 session before"]["against the others"]["odds of 100"] == 0
    assert abs(now["2 sessions before"]["against the others"]["mean"]) < 0.004 and now["the others"]["trades"] == int((~d["next"].sub(d["k"]).between(1, 14)).sum())
    then = r[br.KEPT]
    assert then["1 session before"]["held longer, of all"] == 1.0 and then["1 session before"]["sessions held"] == 21.0 and then["11 to 14"]["held longer, of all"] == 0.0
    out = then["1 session before"]["the sessions' own part taken out"]["mean"] - then["1 session before"]["against the others"]["mean"]
    rate = sum(then[g]["a trade"] * then[g]["trades"] for g in ("the others", *br.GROUPS)) / sum(then[g]["sessions held"] * then[g]["trades"] for g in ("the others", *br.GROUPS))
    assert out == pytest.approx(-rate * (21 - then["the others"]["sessions held"]), abs=2e-3)               # sixteen sessions more are not a better trade


def test_the_last_closes_before_an_answer_are_shut_and_no_others():
    events = {"A": [DAYS[5], DAYS[1]], "B": ["2030-01-01"]}
    assert br.barred(events, DAYS, 1) == {("A", DAYS[4]), ("A", DAYS[0])} and br.barred(events, DAYS, 2) == {("A", DAYS[4]), ("A", DAYS[3]), ("A", DAYS[0])}


@pytest.mark.parametrize("window,order", [("index_IS", {DAYS[0]: [{"ticker": "A"}, {"ticker": "B"}]}), ("IS", {("A", DAYS[0]): 0.9}), ("OOS", None)])
def test_a_shut_name_is_no_candidate_that_day_however_the_window_tells_its_order(monkeypatch, window, order):
    def plain(*a, **k):
        return [{"ticker": "A"}, {"ticker": "B"}]
    monkeypatch.setattr(ef, "_get_candidates_from_cache", plain)
    monkeypatch.setattr(br.sa, "_SHARED", {"window": window, "order": order})

    def names(day):
        if window == "index_IS":
            return [c["ticker"] for c in br.sa._SHARED["order"].get(day, [])]
        return [c["ticker"] for c in ef._get_candidates_from_cache({}, {}, {}, {}, day)]
    with br.not_bought({("A", DAYS[0])}):
        assert names(DAYS[0]) == ["B"]
        if window != "index_IS":
            assert names(DAYS[1]) == ["A", "B"]
    assert names(DAYS[0]) == ["A", "B"] and ef._get_candidates_from_cache is plain


def _books(gains):
    rng, days = np.random.default_rng(1), [d.date().isoformat() for d in pd.bdate_range("2017-01-03", periods=1200)]
    base = rng.normal(0.0004, 0.01, 1199)
    return [{"arm": a, "draw": n, "days": days, "returns": (base + g).tolist(), "trades": 9, "invested": 0.7, "sessions held": 12.0} for a, g in gains.items() for n in (1, 2)]


def test_a_rule_is_put_to_him_only_when_both_lists_say_so(tmp_path):
    one, two, five = br.LAST
    now_and_then = 0.0002 + np.where(np.arange(1199) // 21 % 2, 1e-3, -1e-3)                               # ahead one month and behind the next
    for windows in br.fh.WITH_REPORTS.values():
        for w in windows:
            (tmp_path / f"books_{w}.json").write_text(json.dumps({"producer": {"commit": "c"}, "books": _books({br.sa.TODAY: 0.0, br.TO_THE_LAST: 0.0002, one: 0.0005, two: now_and_then, five: -0.0002})}))
    r = br.read_books(tmp_path)
    assert r["the answers"] == {one: "put to him for demo", two: "bought to the last day, as today", five: "the purchases right before a report pay: bought to the last day"}
    assert r[br.sa.INDEX]["the new hold against today's exits"]["odds of 100 a year is better"] == 100
    (tmp_path / f"books_{br.fh.WITH_REPORTS[br.sa.OURS][0]}.json").write_text(json.dumps({"producer": {"commit": "d"}, "books": []}))
    with pytest.raises(ValueError, match="more than one commit"):
        br.read_books(tmp_path)


def test_each_window_with_reports_is_run_with_every_arm(tmp_path, monkeypatch):
    monkeypatch.setattr(br.ar, "ours_of", lambda *a: {"A": [DAYS[2]]})
    monkeypatch.setattr(br.ar, "events_of", lambda *a: {"BRK.B": [DAYS[2]]})
    monkeypatch.setattr(br.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(br.sa, "as_m2s", lambda rows, plateau, w: 1)

    def windows(outdir, high, s30, index, stored):
        for w in ("OLD1", "IS", "index_IS"):
            if not stored(w):
                monkeypatch.setattr(br.sa, "_SHARED", {"window": w, "order": None if w == "IS" else {}, "pre": {"trading_days": [date.fromisoformat(d) for d in DAYS[:30]], "ticker_sector": {}}})
                yield w
    monkeypatch.setattr(br.sa, "each_window", windows)
    monkeypatch.setattr(br.sa, "book", lambda draw: {"days": DAYS[:3], "returns": [0.0, 0.0], "trades": 1, "closed_fall": 0.0, "book": pd.DataFrame({"invested": [0.5]}), "log": [(1, 2, 3, 9)]})
    br.run_books(*[tmp_path] * 7, 1, lambda m: None)
    assert not (tmp_path / "books_OLD1.json").exists() and br._SHARED["events"].keys() == {"BRK.B", "BRK-B"}
    assert {r["arm"] for r in json.loads((tmp_path / "books_IS.json").read_text())["books"]} == {br.sa.TODAY, br.TO_THE_LAST, *br.LAST}


def test_the_command_reads_both_lists_and_refuses_half_a_question(tmp_path, monkeypatch):
    d, close = _world(0.0)
    (tmp_path / "index").mkdir()
    (tmp_path / "s30").mkdir()
    close.stack().rename("Close").reset_index().set_axis(["date", "ticker", "Close"], axis=1).to_parquet(tmp_path / "index" / "bars.parquet", index=False)
    for w in br.wh.RUNS:
        close.pct_change().to_parquet(tmp_path / "s30" / f"moves_{w}.parquet")
    monkeypatch.setattr(br.ar, "sessions", lambda: DAYS)
    monkeypatch.setattr(br.ht, "spy_closes", lambda o: pd.Series(1.0, index=DAYS))
    for name in ("events_of", "ours_of"):
        monkeypatch.setattr(br.ar, name, lambda f, x: {})
    monkeypatch.setattr(br.ar, "around", lambda t, ev, x: t)
    monkeypatch.setattr(br.ar, "with_reactions", lambda t, c, s, x: t)
    monkeypatch.setattr(br.ia, "table", lambda *a: (d, {}))
    monkeypatch.setattr(br.dr, "table", lambda *a: (d, {}))
    got = {}
    monkeypatch.setattr(br.archive, "write", lambda path, r, why: got.update({path.name: r}))
    a = [str(tmp_path), *(x for k in ("high", "index", "reports", "filings") for x in (f"--{k}", str(tmp_path)))]
    assert br.main(a) == 0 and set(got["before_reports.json"]) == {br.INDEX, br.OURS}
    ran = []
    monkeypatch.setattr(br, "run_books", lambda *x: ran.append(x[7]))
    monkeypatch.setattr(br, "read_books", lambda o: {"read": True})
    assert br.main([*a, "--s30", str(tmp_path), "--plateau", str(tmp_path), "--books"]) == 0 and ran == [3]
    assert br.main([str(tmp_path), "--books", "--read"]) == 0 and got["before_reports_books.json"] == {"read": True}
    for bad in ([str(tmp_path)], [str(tmp_path), "--read"], [*a, "--books"]):
        with pytest.raises(SystemExit):
            br.main(bad)
