"""M5 (A), the point-in-time universe (2026-11-29, R156): producer, loader, the two masks, and the battery's keys.

Positive controls from the code probe (vault raw/notes/2026-11/2026-11-29-apex-m5-a-code-probe-two-masks-and-the-universe-
in-every-key.md): a name is no candidate the day before its entry and can be on the day; the regime timeline reads the
sector composites and the ticker-balance signal without it; a run with no restricted name is identical to today's list;
a stored unit without a universe keeps its key. The producer's controls are the two symbol cases found on its first
run: "TT" belonged to another company in 2002-2008 (a first-appearance cutover reads Trane as entering in 2020), and
Praxair-to-Linde left one row listing neither symbol.
"""
import csv
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from backend.backtest import engine_fast as ef
from backend.backtest import universe as un
from tests.test_engine_flag_off_parity import END, RUN_KW, START, synthetic_precomputed

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import m5_universe_a as prod


def _rows(spec: dict[str, list[str]]) -> list[tuple[str, frozenset]]:
    return sorted((d, frozenset(m)) for d, m in spec.items())


ROWS = _rows({
    "2002-05-13": ["IR", "TT", "PX", "AAPL"],          # TT is another company here
    "2008-06-06": ["IR", "PX", "AAPL"],
    "2014-12-24": ["IR", "PX", "AAPL", "XLEFT"],
    "2017-03-20": ["IR", "PX", "AAPL", "XLEFT", "AMD"],
    "2018-10-31": ["IR", "AAPL", "XLEFT", "AMD"],       # Praxair removed, Linde not yet listed
    "2018-11-06": ["IR", "LIN", "AAPL", "XLEFT", "AMD"],
    "2019-06-03": ["IR", "LIN", "AAPL", "AMD"],         # XLEFT leaves
    "2020-03-03": ["IR", "TT", "LIN", "AAPL", "AMD"],   # Trane takes TT, IR goes to another company
})


def test_cutover_keys_by_company_not_symbol():
    assert prod.cutover(ROWS, "TT") == "2020-03-03"                  # the final run, not 2002
    out = prod.build(["TT", "AAPL"], ROWS, "2015-01-02", {"TT": "IR"})
    assert out["spans"] == {} and out["never_members"] == []        # Trane a member throughout, through IR


def test_a_rename_gap_is_bridged():
    flags = prod.member_flags(ROWS, "LIN", {"LIN": "PX"})
    assert prod.spans_from(flags, "2015-01-02") == [["2015-01-02", "2018-10-31"], ["2018-11-06", None]]
    assert prod.build(["LIN"], ROWS, "2015-01-02", {"LIN": "PX"})["spans"] == {}
    assert prod.bridge([["2015-01-02", "2018-10-31"], ["2018-12-01", None]]) == [["2015-01-02", "2018-10-31"], ["2018-12-01", None]]


def test_entries_exits_and_never_members():
    out = prod.build(["AMD", "XLEFT", "AAPL", "ASML"], ROWS, "2015-01-02", {})
    assert out["spans"] == {"AMD": [["2017-03-20", None]], "XLEFT": [["2015-01-02", "2019-06-03"]]}
    assert out["never_members"] == ["ASML"]
    assert out["digest"] == un.digest_of(out)


def test_producer_main_writes_its_block(tmp_path, monkeypatch):
    src = tmp_path / "m.csv"
    with open(src, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "tickers"])
        for d, m in ROWS:
            w.writerow([d, ",".join(sorted(m))])
    import backend.ticker_config as tc
    monkeypatch.setattr(tc, "get_sectors", lambda: {"Tech": {"tickers": ["AMD", "AAPL", "ASML"], "etf": "XLK"}})
    out = tmp_path / "u.json"
    assert prod.main([str(src), str(out), "--source-sha", "abc123"]) == 0
    d = json.loads(out.read_text())
    assert d["spans"] == {"AMD": [["2017-03-20", None]]} and d["never_members"] == ["ASML"]
    assert d["producer"]["source"]["commit"] == "abc123" and d["producer"]["source"]["rows"] == len(ROWS)
    assert d["producer"]["script"] == "scripts/m5_universe_a.py" and len(d["producer"]["commit"]) >= 7
    with pytest.raises(ValueError, match="no rows"):
        (tmp_path / "e.csv").write_text("date,tickers\n")
        prod.load_rows(tmp_path / "e.csv")


def _write_universe(path: Path, spans: dict, never=("ASML",)) -> str:
    payload = {"as_of": "2015-01-02", "never_members": list(never), "spans": spans}
    payload["digest"] = un.digest_of(payload)
    path.write_text(json.dumps(payload))
    return f"pit-A@{payload['digest']}"


@pytest.fixture
def pit(tmp_path, monkeypatch):
    """A universe file in tmp_path behind the pit-A name; returns a writer (spans -> spec)."""
    f = tmp_path / "m5_universe_a.json"
    monkeypatch.setattr(un, "SOURCES", {"pit-A": f})
    return lambda spans: _write_universe(f, spans)


def test_load_refuses_a_wrong_or_corrupt_digest_and_reads_today_as_none(pit, tmp_path):
    spec = pit({"AMD": [["2017-03-20", None]]})
    u = un.load(spec)
    assert u.spec == spec and not u.eligible("AMD", "2017-03-17") and u.eligible("AMD", date(2017, 3, 20))
    assert u.eligible("AAPL", "2016-01-04") and "never-members kept: ASML" in u.describe()
    assert un.load(None) is None and un.load("today") is None and un.describe(None) == un.TODAY_LIST
    with pytest.raises(ValueError, match="re-key the units"):
        un.load("pit-A@000000000000")
    with pytest.raises(ValueError, match="unknown universe"):
        un.load("pit-Z")
    d = json.loads((tmp_path / "m5_universe_a.json").read_text())
    d["spans"]["AMD"] = [["2016-01-04", None]]
    (tmp_path / "m5_universe_a.json").write_text(json.dumps(d))
    with pytest.raises(ValueError, match="is not its content's"):
        un.load("pit-A")


def test_the_candidate_pool_skips_a_name_before_its_entry(pit):
    pre = synthetic_precomputed()
    days = sorted({d for (_, d) in pre["signal_cache"]})
    entry = days[len(days) // 2]
    before = days[len(days) // 2 - 1]
    u = un.load(pit({"AAA": [[entry, None]]}))

    def pool(day, universe):
        return {c["ticker"] for c in ef._get_candidates_from_cache(
            pre["signal_cache"], pre["ticker_sector"], pre["sector_etf"], pre["etf_cache"], day, None, 0.0, None,
            universe=universe)}

    assert "AAA" in pool(before, None)                                  # today's list: a candidate
    assert "AAA" not in pool(before, u) and "AAA" in pool(entry, u)     # point-in-time: from its entry on


def test_the_regime_timeline_masks_composites_and_ticker_balance(pit):
    pre = synthetic_precomputed()
    base = ef.build_regime_timeline(pre)
    later = (END.replace(year=END.year + 1)).isoformat()
    u = un.load(pit({t: [[later, None]] for t in ("AAA", "AAB", "AAC", "AAD")}))   # Technology empty all window
    masked = ef.build_regime_timeline(pre, u)
    assert base["universe"] is None and masked["universe"] == u.spec
    assert masked["days"] != base["days"]
    assert all(v["allocation"].get("Technology", 0.0) == 0.0 for v in masked["days"].values() if v["allocation"])
    none_restricted = ef.build_regime_timeline(pre, un.load(pit({})))
    assert none_restricted["days"] == base["days"]


def test_run_names_its_universe_refuses_a_foreign_timeline_and_is_identical_with_no_restriction(pit):
    pre = synthetic_precomputed()
    s, e = START.isoformat(), END.isoformat()
    base = ef.run(s, e, precomputed=dict(pre), **RUN_KW)
    assert base["universe"] == un.TODAY_LIST
    same = ef.run(s, e, precomputed=dict(pre), universe=pit({}), **RUN_KW)
    assert {k: same[k] for k in ("final_balance", "total_trades")} == {k: base[k] for k in ("final_balance", "total_trades")}
    spec = pit({"AAA": [["2099-01-01", None]]})
    masked = ef.run(s, e, precomputed=dict(pre), universe=spec, **RUN_KW)
    assert masked["universe"].startswith(spec) and not [t for t in masked["trade_log"] if t["ticker"] == "AAA"]
    p2 = dict(pre)
    p2["regime_timeline"] = ef.build_regime_timeline(pre)
    with pytest.raises(ValueError, match="regime timeline built for universe None"):
        ef.run(s, e, precomputed=p2, universe=spec, regime_layer=True, **RUN_KW)
    with_layer = ef.run(s, e, precomputed=dict(pre), universe=spec, regime_layer=True, **RUN_KW)
    assert with_layer["universe"].startswith(spec)


def test_gap_bounds_names_a_set_universe_only(pit):
    from backend.backtest.gap_bounds import describe
    plain = describe(True)
    spec = pit({"AMD": [["2017-03-20", None]]})
    assert "universe" not in plain and describe(True, universe=spec) == plain + "; universe " + un.load(spec).describe()


def test_battery_keys_timelines_cell_and_pre_entry_share(pit, tmp_path, monkeypatch):
    from backend.backtest import battery_2026_10 as b
    spec = pit({"AMD": [["2017-03-20", None]]})
    plain = b.unit("IS", b.R2, 0)
    assert plain.key() == b.Unit("IS", 0, plain.kw, plain.regime).key()                 # unchanged form
    assert b.unit("IS", {**b.R2, "universe": spec}, 0).key() != plain.key()
    assert b.pit_a_spec() == spec
    monkeypatch.setattr(b, "REPO", tmp_path / "none")
    assert b.build_cells()["profit_read_pit_a"].blocked.startswith("data/m5_universe_a.json missing")
    units = b._profit_read_pit_a_units()
    assert len(units) == 2 * 2 * 2 * len(b.RND_STARTS) * (1 + len(b.RND_SEEDS))
    assert sum(1 for u in units if u.kwargs.get("universe") == spec) == len(units) // 2
    rec = {"trade_log": [{"ticker": "AMD", "entry_date": "2017-03-17", "pnl": 5.0},
                         {"ticker": "AMD", "entry_date": "2017-03-20", "pnl": -2.0},
                         {"ticker": "AAPL", "entry_date": "2016-02-01", "pnl": 1.0},
                         {"ticker": "AAPL", "entry_date": "2016-02-02", "pnl": None}]}
    assert b._pre_entry_share(rec, un.load(spec)) == {"trades": 3, "pre_entry_trades": 1, "pre_entry_pnl": 5.0,
                                                       "pnl": 4.0, "names": ["AMD"]}
    r = b.Runner(store=None, commit="x")
    pre = synthetic_precomputed()
    r.pre["IS"] = pre
    t_plain = r._timeline("IS", ())
    t_pit = r._timeline("IS", (), spec)
    assert set(r.timelines) == {("IS", ()), ("IS", (), spec)} and t_pit["universe"] == spec and t_plain["universe"] is None


def test_read_profit_read_pit_a_reads_both_arms(pit, monkeypatch):
    from backend.backtest import battery_2026_10 as b
    spec = pit({"AMD": [["2017-03-20", None]]})
    seen = []

    def fake_edge(store, w, name, base):
        seen.append((w, name, base.get("universe")))
        return {"by_start": {"0": {"expectancy": 0.01 if base.get("universe") else 0.02}}}

    class S:
        def get(self, u):
            return {"trade_log": [{"ticker": "AMD", "entry_date": "2016-05-02", "pnl": 3.0}]}

    monkeypatch.setattr(b, "_signal_edge", fake_edge)
    out = b.read_profit_read_pit_a(S())
    assert out["IS"]["R2"]["expectancy_start0"] == [0.02, 0.01]
    assert out["OOS"]["R1"]["pre_entry_in_today"]["pre_entry_trades"] == 1
    assert ("IS", "R2_pitA", spec) in seen and ("OOS", "R1", None) in seen
    assert out["r211_regime_layer_pit_a"]["blocked"].startswith("R211 a not readable: KeyError")   # records with no summary
