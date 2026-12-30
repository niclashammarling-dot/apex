"""The order demo buys by against a lot (backend/backtest/order_alone_2026_12.py): what a lot is, the arms, one book of two lists, the
table's answers, and the whole read on small made-up lists."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import order_alone_2026_12 as oa


def _placed(names=6, days=("2020-01-02", "2020-01-03", "2020-04-01", "2020-04-02")):
    return pd.DataFrame([(d, f"N{n}", "Alpha" if n % 2 else "Beta", n / 10, (n + 1) / names) for d in days for n in range(names)], columns=["date", "ticker", "sector", "score", "place"])


def test_a_lot_hands_each_name_anothers_places_the_whole_quarter():
    e = _placed()
    lot = oa.handed_on(e, 1)
    p = lot.pivot(index="date", columns="ticker", values="place")
    assert len(lot) == len(e) and (p.loc["2020-01-02"] == p.loc["2020-01-03"]).all() and (p.loc["2020-04-01"] == p.loc["2020-04-02"]).all()
    assert all(sorted(row) == sorted(e["place"].unique()) for row in p.to_numpy())                              # the same places, other names
    assert not p.equals(e.pivot(index="date", columns="ticker", values="place")) and not (p.loc["2020-01-02"] == p.loc["2020-04-01"]).all()
    assert dict(zip(lot["ticker"], lot["sector"])) == dict(zip(e["ticker"], e["sector"]))
    assert oa.handed_on(e, 1).equals(lot) and not oa.handed_on(e, 2).equals(lot)


def test_a_name_whose_other_has_no_place_that_day_is_not_asked():
    e = _placed(days=("2020-01-02", "2020-01-03"))
    e = e[~((e["ticker"] == "N0") & (e["date"] == "2020-01-03"))]
    lot = oa.handed_on(e, 3)
    second = lot[lot["date"] == "2020-01-03"]
    assert len(second) in (4, 5) and "N0" not in set(second["ticker"]) and lot["place"].notna().all()


def test_the_arms_and_the_two_forms_a_book_reads_an_order_in():
    e = _placed(days=("2020-01-02",))
    first = {a: oa.as_the_book_reads(oa.asked_in(e, a, 1), True)["2020-01-02"][0]["ticker"] for a in (oa.ORDER, oa.SCORE, oa.TURNED)}
    assert first == {oa.ORDER: "N5", oa.SCORE: "N5", oa.TURNED: "N0"}
    assert oa.as_the_book_reads(e, False)["N5", "2020-01-02"] == 1.0
    asked = oa.as_the_book_reads(pd.concat([e.assign(ticker=e["ticker"] + f"_{k}") for k in range(40)]), True)["2020-01-02"]
    assert len(asked) == oa.wd.DEPTH and [x["signal_score"] for x in asked] == sorted((x["signal_score"] for x in asked), reverse=True)


def _runs(lead, arm=oa.ORDER, base=oa.LOT, window="w", first="2017-01-02", n=600, seed=1):
    rng, days = np.random.default_rng(seed), pd.bdate_range(first, periods=n).strftime("%Y-%m-%d").tolist()
    rows = []
    for k in (1, 2):
        plain = rng.normal(0.0003, 0.01, n)
        rows += [{"arm": base, "draw": k, "days": days, "returns": plain.tolist(), "trades": 5, "a trade": 0.001, "worst twentieth": -0.1, "invested": 0.8},
                 {"arm": arm, "draw": k, "days": days, "returns": (plain + lead + rng.normal(0, 0.002, n)).tolist(), "trades": 5, "a trade": 0.002, "worst twentieth": -0.1, "invested": 0.8}]
    return {window: rows}


def test_two_lists_books_are_one_with_half_in_each_on_the_days_both_have():
    a, b = _runs(0.001), _runs(0.003, window="v", first="2017-01-05", seed=2)
    joint = oa.half_in_each(a, b)["w"]
    assert len(joint) == 4 and joint[0]["days"][0] == "2017-01-05" and len(joint[0]["days"]) == 597
    mine = {(r["arm"], r["draw"]): r for r in joint}[oa.ORDER, 2]
    x, y = ({(r["arm"], r["draw"]): r for r in next(iter(z.values()))}[oa.ORDER, 2] for z in (a, b))
    assert mine["returns"][0] == pytest.approx((x["returns"][3] + y["returns"][0]) / 2)
    got = oa.with_interval(oa.half_in_each(a, b), oa.ORDER, oa.LOT)
    assert got["ci95 a year"][0] < got["gain a year"] < got["ci95 a year"][1] and got["odds of 100 a year is better"] == 100


@pytest.mark.parametrize(("figures", "said"), [
    ((96, 97, 90, 85, 0.001), "certain"), ((92, 80, 98, 85, 0.001), "certain"), ((92, 80, 97, 85, 0.001), "probable"), ((96, 97, 98, 85, -0.001), "probable"),
    ((96, 97, 98, 70, 0.01), "probable"), ((96, 97, 98, 60, 0.01), "not shown"), ((70, 97, 98, 85, 0.01), "not shown"), ((9, 50, 50, 50, 0.01), "worse"), ((85, 90, 90, 10, 0.01), "worse")])
def test_the_table_gives_one_answer(figures, said):
    assert said in oa.answer(*figures)


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """Two lists where the order's first names earn more, one of them the index as it was read before."""
    monkeypatch.setattr(oa.wh, "DRAWS", 200)
    monkeypatch.setattr(oa.bl.nd, "LOTS", 20)
    rng, days = np.random.default_rng(5), pd.bdate_range("2019-01-01", periods=300).strftime("%Y-%m-%d").tolist()

    def trades(prefix, worth):
        rows = []
        for d in days:
            known = rng.random((40, len(oa.dr.KNOWN)))
            for n in range(40):
                rows.append((d, f"{prefix}{n}", *known[n], known[n, 0], worth * known[n, 0] + rng.normal(0, 0.03), "TP" if n else "END", 5))
        return pd.DataFrame(rows, columns=["date", "ticker", *oa.dr.KNOWN, "score", "pnl", "reason", "hold"])
    tables = {tmp_path / "high" / "index": trades("I", 0.0), tmp_path / "index": trades("I", 0.02), tmp_path / "new": trades("U", 0.02)}
    monkeypatch.setattr(oa.ia, "table", lambda folder, s30: (tables[folder].copy(), days))
    weights = {w: {k: float(k == oa.dr.KNOWN[0]) for k in oa.dr.KNOWN} for w in ("2015-2018", "2019-2022", "2023-2026")}
    new = tmp_path / "new"
    new.mkdir()
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": weights}}))
    lists = "\n".join(["date,tickers", f'2018-12-31,"{",".join(f"U{n}" for n in range(41))}"'])                 # U40 was left out of the prices
    (new / "members.csv").write_text(lists + "\n")
    (new / "unread.json").write_text(json.dumps({"names": 40}))
    pd.DataFrame([(f"U{n}", "2019-01-10" if n == 3 else "2019-06-01") for n in range(40)], columns=["ticker", "date"]).to_parquet(new / "bars.parquet")
    d = tables[tmp_path / "high" / "index"]
    (tmp_path / "lots.json").write_text(json.dumps({oa.bl.INDEX: {oa.bl.ORDER: oa.bl.looked(oa.of_trades(d, weights)[0], oa.bl.ORDER)}}))
    for windows in oa.WINDOWS.values():
        for i, w in enumerate(windows):
            rows = [r for lead, arm in ((0.0004, oa.ORDER), (0.0, oa.SCORE), (-0.0004, oa.TURNED)) for r in _runs(lead, arm, seed=i)["w"] if arm == oa.ORDER or r["arm"] != oa.LOT]
            (tmp_path / f"books_{w}.json").write_text(json.dumps({"producer": {"commit": "c"}, "books": rows}))
    return tmp_path, new


def test_the_whole_read_says_the_answer_with_its_figures(stored):
    folder, new = stored
    got = oa.read(folder, new, folder / "high", folder, folder / "index", folder / "lots.json")
    a = got["A. the new names"]
    assert a["odds of 100"] >= 95 and a["by lot"]["odds of 100"] >= 95 and a["ci95"][0] < a["gain a trade"] < a["ci95"][1] and a["names"] == 39
    assert got["B. the two together"]["odds of 100"] >= 95 and "certain" in got["the answer"]
    before, after = got["the index, as read on 12-24"]["by months drawn"], got["the index with false nights out"]["by months drawn"]
    assert before["odds of 100"] < 95 <= after["odds of 100"]                   # the mended index is the one that is laid with the new names
    assert set(got["C. whole books"]) == {*oa.WINDOWS, "the index and the new names together"}
    side = got["D. beside"]
    assert side["on the list without prices"] == ["U40"] and side["names that have left the market"] == 1 and side["by its place"]["places 1 to 1"]["gain a trade"] > 0 and side["today's score"]["odds of 100"] >= 95
    assert json.dumps(got)


def test_a_trade_that_runs_longer_is_not_a_better_session(monkeypatch):
    """The highest fifth earns twice as much a trade on list A only because it is held twice as long; on list B a session gives twice as much too."""
    monkeypatch.setattr(oa.wh, "DRAWS", 300)
    rng, days = np.random.default_rng(3), pd.bdate_range("2019-01-01", periods=250).strftime("%Y-%m-%d").tolist()

    def trades(a_session):
        rows = [(d, f"N{n}", n / 40, 10 if n >= 32 else 5) for d in days for n in range(40)]
        d = pd.DataFrame(rows, columns=["date", "ticker", oa.bl.ORDER, "hold"])
        high = d[oa.bl.ORDER] >= 0.8
        return d.assign(pnl=d["hold"] * np.where(high, a_session, 0.001) + rng.normal(0, 0.01, len(d)))
    got = oa.a_day_held({"A": trades(0.001), "B": trades(0.002)})
    a, b, both = got["A"], got["B"], got["together"]
    assert a["highest"]["a trade"] > 1.7 * a["between"]["a trade"] and a["highest"]["sessions held"] == 10 and a["lowest"]["sessions held"] == 5
    assert abs(a["highest less between"]["a session"]) < 0.0002 and b["highest less between"]["a session"] == pytest.approx(0.001, abs=0.0002)
    assert b["highest less lowest"]["odds of 100"] == 100 and b["highest less lowest"]["ci95"][0] > 0
    assert both["highest less between"]["a session"] == pytest.approx((a["highest less between"]["a session"] + b["highest less between"]["a session"]) / 2)
    assert json.dumps(got)


def test_figures_other_than_the_index_gave_before_stop_the_read(stored):
    folder, new = stored
    lots = json.loads((folder / "lots.json").read_text())
    lots[oa.bl.INDEX][oa.bl.ORDER]["by months drawn"]["gain a trade"] += 0.001
    (folder / "lots.json").write_text(json.dumps(lots))
    with pytest.raises(RuntimeError, match="figures of 12-24"):
        oa.read(folder, new, folder / "high", folder, folder / "index", folder / "lots.json")


def test_each_job_asks_in_its_own_order(monkeypatch):
    asked = []

    def book(draw):
        asked.append(oa.sa._SHARED["order"])
        return {"days": [], "returns": [], "trades": 2, "closed_fall": 0.0, "book": {"invested": pd.Series([0.5])}, "log": [("d", "s", 0.02, 3), ("d", "s", -0.04, 2)]}
    monkeypatch.setattr(oa.sa, "book", book)
    monkeypatch.setattr(oa, "_SHARED", {"placed": _placed()})
    monkeypatch.setattr(oa.sa, "_SHARED", {"window": "index_IS"})
    got = oa._job((oa.TURNED, 1))
    assert got["a trade"] == pytest.approx(-0.01) and got["worst twentieth"] == -0.04 and asked[0]["2020-01-02"][0]["ticker"] == "N0"
    monkeypatch.setattr(oa.sa, "_SHARED", {"window": "IS"})
    oa._job((oa.ORDER, 1))
    assert asked[1]["N5", "2020-01-02"] == 1.0


def test_the_stored_books_of_a_window_are_held_to_m2s(tmp_path, monkeypatch):
    monkeypatch.setattr(oa, "DRAWS", {oa.ORDER: 1, oa.LOT: 1})
    monkeypatch.setattr(oa.sa, "_SHARED", {"window": "IS", "days": ["2020-01-02", "2020-01-03"]})
    monkeypatch.setattr(oa, "_job", lambda job: {"arm": job[0], "draw": job[1], "returns": [0.1, 0.2] if job[0] == oa.ORDER else [0.0, 0.0]})
    (tmp_path / "plateau_IS.json").write_text(json.dumps({"books": [{"arm": oa.sa.TODAY, "draw": 1, "returns": [0.1, 0.2]}]}))
    said = []
    oa._run(tmp_path, "IS", _placed(), {"commit": "c"}, 1, said.append, tmp_path)
    assert len(json.loads((tmp_path / "books_IS.json").read_text())["books"]) == 2 and "M2's in 1 draws" in said[0]
    assert set(oa._SHARED["placed"]["date"]) == {"2020-01-02", "2020-01-03"}
    (tmp_path / "plateau_IS.json").write_text(json.dumps({"books": [{"arm": oa.sa.TODAY, "draw": 1, "returns": [0.1, 0.3]}]}))
    with pytest.raises(RuntimeError, match="not M2's book"):
        oa._run(tmp_path, "IS", _placed(), {"commit": "c"}, 1, said.append, tmp_path)


def test_the_index_is_read_on_its_mended_prices_and_held_to_no_earlier_books(tmp_path, monkeypatch):
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2006-2008": {}, "2023-2026": {}}}}))
    for w in oa.wd.WINDOWS:
        (tmp_path / f"books_new_{w}.json").write_text("{}")
    monkeypatch.setattr(oa.archive, "producer", lambda why: {"commit": "c"})
    monkeypatch.setattr(oa.dr, "table", lambda folder, unfinished: ("our own list's", []))
    monkeypatch.setattr(oa.wd, "everybody", lambda s30, index: (f"everybody by {index.name}", {}))
    monkeypatch.setattr(oa, "placed", lambda d, weights: (d, sorted(weights)))
    monkeypatch.setattr(oa.sa, "each_window", lambda outdir, high, s30, index, stored: iter(["IS", "index_IS"]))
    ran = []
    monkeypatch.setattr(oa, "_run", lambda outdir, name, e, started, workers, log, plateau=None: ran.append((name, e, plateau)))
    oa.run_books(tmp_path, tmp_path / "new", tmp_path / "high", tmp_path, tmp_path / "mended", tmp_path / "m2", 1, print)
    assert ran == [("IS", ("our own list's", ["2006-2008", "2023-2026"]), tmp_path / "m2"), ("index_IS", ("everybody by mended", ["2023-2026"]), None)]


def test_the_new_names_come_first_and_only_the_windows_asked_for_are_made(tmp_path, monkeypatch):
    days = [pd.Timestamp(d).date() for d in ("2017-01-03", "2017-01-04", "2017-01-05")]
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {"2006-2008": {}, "2023-2026": {}}}}))
    pd.DataFrame({"ticker": ["A", "Z"], "date": "2017-01-03", "Close": 1.0}).to_parquet(tmp_path / "bars.parquet")
    e = pd.DataFrame({"date": ["2017-01-04", "2017-01-05"], "ticker": "A", "sector": ["S", "shut"], "score": 0.5, "place": 1.0})
    monkeypatch.setattr(oa.ia, "table", lambda folder, s30: (e, []))
    monkeypatch.setattr(oa.ia, "sectors", lambda path: {"A": "S"})
    monkeypatch.setattr(oa, "placed", lambda d, weights: d.assign(sector=e["sector"]) if isinstance(d, pd.DataFrame) else (d, sorted(weights)))
    monkeypatch.setattr(oa, "_closed", lambda: {"shut"})
    monkeypatch.setattr(oa.rb, "_prepare", lambda w, outdir: {"trading_days": days})
    monkeypatch.setattr(oa.rb, "files", lambda: ({"demo": 1}, {}))
    monkeypatch.setattr(oa.co, "closed_market_days", lambda pre: [])
    others = []
    monkeypatch.setattr(oa.wd, "with_the_others", lambda pre, bars, of: others.append(sorted(bars["ticker"])) or pre)
    monkeypatch.setattr(oa.dr, "table", lambda folder, unfinished: ("ours", []))
    monkeypatch.setattr(oa.wd, "everybody", lambda s30, index: ("everybody", {}))
    monkeypatch.setattr(oa.sa, "each_window", lambda outdir, high, s30, index, stored: (w for w in ("OLD1", "IS", "index_IS") if not stored(w)))
    made = []
    for w, x in oa.each_list(tmp_path, tmp_path, tmp_path, tmp_path, tmp_path, lambda w: w == "new_OOS"):
        made.append(w)
        if w == "new_IS":
            assert x["date"].tolist() == ["2017-01-04"] and (oa.sa._SHARED["window"], oa.sa._SHARED["start"], oa.sa._SHARED["days"]) == ("index_IS", "2017-01-04", ["2017-01-04", "2017-01-05"])
    assert made == ["new_IS", "IS", "index_IS"] and others == [["A"]]                      # OLD1 has no order, a closed sector's names are not laid in
