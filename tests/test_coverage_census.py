"""Coverage census and CHECK 106 (2026-12-07; ruled 2026-12-04, strong form). Synthetic frame from the flag-off golden
harness with one sector ETF launched inside the window, row 35's shape: the census finds its gap days, the ETF
multiplier writes 0.85 there (the defect, measured, not assumed), and CHECK 106 is silent only when a treatment states
every consumer's measured value."""
import json
from datetime import date

import numpy as np
import pytest

import backend.backtest.engine_fast as ef
from backend.backtest import coverage as cv
from backend.backtest.exit_rules import build_ohlc_cache
from tests.test_engine_flag_off_parity import END, START, UNIVERSE, synthetic_raw

LAUNCH = date(2025, 4, 1)          # XEN's first close, inside START..END


def _pre(launch: date | None = LAUNCH) -> dict:
    raw = synthetic_raw()
    if launch is not None:
        raw.loc[raw.index < str(launch), "XEN"] = np.nan
    ticker_sector = {t: s for s, (ts, _, _) in UNIVERSE.items() for t in ts}
    sector_etf = {s: e for s, (_, e, _) in UNIVERSE.items()}
    all_tickers = ["SPY", "^VIX"] + list(sector_etf.values()) + list(ticker_sector)
    days = ef._trading_days(START, END, raw)
    spy, etf = ef._build_spy_cache(raw, days), ef._build_etf_cache(raw, list(sector_etf.values()), days)
    return {"window": (START.isoformat(), END.isoformat()), "raw_data": raw, "ticker_sector": ticker_sector,
            "sector_etf": sector_etf, "trading_days": days, "price_cache": ef._build_price_cache(raw, all_tickers, days),
            "ohlc_cache": build_ohlc_cache(raw, all_tickers), "spy_cache": spy, "etf_cache": etf,
            "vix_cache": ef._build_vix_cache(raw, days), "rs_cache": ef._build_rs_cache(raw, ticker_sector, sector_etf, days),
            "signal_cache": ef._build_signal_cache(raw, ticker_sector, sector_etf, spy, etf, days),
            "handled_exceptions": {k: 0 for k in ("price_cache", "spy_cache", "etf_cache", "vix_cache", "rs_cache",
                                                  "signal_cache")}}


@pytest.fixture(scope="module")
def gap_pre():
    pre = _pre()
    cv.attach(pre, write=False)
    return pre


def test_full_history_has_no_gap():
    assert cv.census(_pre(None)) == {}


def test_an_etf_launched_inside_the_window_has_its_gap_days(gap_pre):
    g = gap_pre["coverage"]["gaps"]
    assert set(g) == {"XEN"} and g["XEN"]["kind"] == "sector_etf" and g["XEN"]["first_close"] == "2025-04-01"
    # before the launch, plus the MA20's 19 warm-up sessions
    first_full = [d for d in gap_pre["trading_days"] if d >= LAUNCH][19]
    assert g["XEN"]["gap_days"][0] == START.isoformat() and g["XEN"]["gap_days"][-1] < first_full.isoformat()
    assert len(g["XEN"]["gap_days"]) == len([d for d in gap_pre["trading_days"] if d < first_full])


def test_the_multiplier_on_the_gap_days_is_measured_as_written(gap_pre):
    # Row 35, read off the producer: neutral 1.0 below 20 closes, as live (R179 b, 2026-12-07). Fails on the parent,
    # which wrote the 0.85 penalty through NaN >= NaN.
    m = gap_pre["coverage"]["measured"]["XEN"]
    assert m["etf_cache"] == ["1.0"]
    assert set(m) == {"etf_cache", "rs_cache", "etf_return_live"}


def test_a_result_carries_its_gap_days_from_its_own_first_session(gap_pre):
    whole = cv.gap_summary(gap_pre)
    late = cv.gap_summary(gap_pre, gap_pre["coverage"]["gaps"]["XEN"]["gap_days"][-1])
    assert whole["XEN"]["from"] == START.isoformat() and late["XEN"]["gap_days"] == 1
    assert cv.gap_summary(gap_pre, END.isoformat()) == {} and cv.gap_summary({}) is None


def _stated(gap_pre, **over):
    cons = {k: {"values": [json.loads(v) for v in vals]} for k, vals in gap_pre["coverage"]["measured"]["XEN"].items()}
    return [{"kind": "sector_etf", "row": "35", "consumers": {**cons, **over}}]


def test_compare_is_silent_only_when_every_consumer_is_stated(gap_pre):
    cov = gap_pre["coverage"]
    assert cv.compare(cov, _stated(gap_pre)) == []
    assert "no stated treatment" in cv.compare(cov, [])[0]
    wrong = cv.compare(cov, _stated(gap_pre, etf_cache={"values": [0.85]}))
    assert len(wrong) == 1 and "etf_cache" in wrong[0] and "states [0.85]" in wrong[0]
    partial = _stated(gap_pre)
    del partial[0]["consumers"]["rs_cache"]
    assert "rs_cache" in cv.compare(cov, partial)[0] and "not stated" in cv.compare(cov, partial)[0]
    named = [{"input": "XEN", "row": "35", "consumers": {"etf_cache": {"values": [0.85]}}}] + _stated(gap_pre)
    assert len(cv.compare(cov, named)) == 3                 # the input's own entry wins: 0.85 differs, two consumers unstated


def test_attach_writes_the_census_file(gap_pre, tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "CENSUS_DIR", tmp_path)
    pre = dict(gap_pre)
    cv.attach(pre)
    on_disk = json.loads((tmp_path / f"{START.isoformat()}_{END.isoformat()}.json").read_text())
    assert on_disk["gaps"] == pre["coverage"]["gaps"] and on_disk["engine_digest"] == cv.engine_digest()


# ── CHECK 106 ─────────────────────────────────────────────────────────────────

def _run106(monkeypatch, tmp_path, cov: dict | None, stated: list | None):
    from audit import _audit_core as core
    from audit import checks_code as cc
    from backend.backtest import battery_2026_10 as bt
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cc, "flag", core.flag)
    monkeypatch.setattr(bt, "WINDOWS", {"OOS": (START.isoformat(), END.isoformat())})
    if cov is not None:
        (tmp_path / f"{START.isoformat()}_{END.isoformat()}.json").write_text(json.dumps(cov))
    tr = tmp_path / "treatments.json"
    tr.write_text(json.dumps({"treatments": stated or []}))
    cc.check106(census_dir=tmp_path, treatments=tr)
    return [(f[2], f[4]) for f in core.findings if f[0] == 106]


def test_check106_fires_on_a_gap_without_a_stated_treatment(gap_pre, monkeypatch, tmp_path):
    out = _run106(monkeypatch, tmp_path, gap_pre["coverage"], [])
    assert [s for s, _ in out] == ["WARNING"] and "XEN" in out[0][1] and "no stated treatment" in out[0][1]


def test_check106_fires_when_the_measured_value_differs_from_the_statement(gap_pre, monkeypatch, tmp_path):
    out = _run106(monkeypatch, tmp_path, gap_pre["coverage"], _stated(gap_pre, etf_cache={"values": [0.85]}))
    assert [s for s, _ in out] == ["WARNING"] and "measured 1.0" in out[0][1]


def test_check106_is_info_when_every_consumer_is_as_stated(gap_pre, monkeypatch, tmp_path):
    out = _run106(monkeypatch, tmp_path, gap_pre["coverage"], _stated(gap_pre))
    assert [s for s, _ in out] == ["INFO"]


def test_check106_fires_on_a_missing_census_a_stale_one_and_an_unknown_row(gap_pre, monkeypatch, tmp_path):
    out = _run106(monkeypatch, tmp_path, None, _stated(gap_pre))
    assert [s for s, _ in out] == ["WARNING"] and "no census" in out[0][1]
    stale = {**gap_pre["coverage"], "engine_digest": "0" * 16}
    out = _run106(monkeypatch, tmp_path, stale, _stated(gap_pre))
    assert ("WARNING" in [s for s, _ in out]) and any("engine digest" in m for _, m in out)
    bad = _stated(gap_pre)
    bad[0]["row"] = "999"
    out = _run106(monkeypatch, tmp_path, gap_pre["coverage"], bad)
    assert any(s == "WARNING" and "row 999" in m for s, m in out)


def test_check106_on_the_committed_register_and_rows():
    # Every committed treatment cites a PRODUCTION_GAP row that exists.
    from backend.backtest.gap_bounds import gap_rows
    rows = {r["row"] for r in gap_rows()}
    stated = json.loads(cv.TREATMENTS.read_text())["treatments"]
    assert stated and all(str(t["row"]) in rows for t in stated)



def test_check106_warns_on_a_handled_builder_exception_and_on_a_census_without_the_count(gap_pre, monkeypatch, tmp_path):
    # Engine defaults row (2026-12-15): a builder's except branch fills or skips; CHECK 106 says so, never silent.
    taken = {**gap_pre["coverage"], "handled_exceptions": {**gap_pre["coverage"]["handled_exceptions"], "vix_cache": 3}}
    out = _run106(monkeypatch, tmp_path, taken, _stated(gap_pre))
    assert [s for s, _ in out] == ["WARNING"] and "'vix_cache': 3" in out[0][1]
    old = {k: v for k, v in gap_pre["coverage"].items() if k != "handled_exceptions"}
    out = _run106(monkeypatch, tmp_path, old, _stated(gap_pre))
    assert [s for s, _ in out] == ["WARNING"] and "not counted" in out[0][1]
    loaded = {**gap_pre["coverage"], "handled_exceptions": {**gap_pre["coverage"]["handled_exceptions"],
                                                            "signal_cache": None}}
    assert [s for s, _ in _run106(monkeypatch, tmp_path, loaded, _stated(gap_pre))] == ["INFO"]


def test_a_builder_exception_is_counted_and_its_fill_unchanged(monkeypatch):
    import pandas as pd
    ef._HANDLED.clear()
    raw = synthetic_raw()
    days = ef._trading_days(START, END, raw)
    monkeypatch.setattr(pd.Series, "asof", lambda self, ts: (_ for _ in ()).throw(KeyError("boom")))
    vix = ef._build_vix_cache(raw, days[:3])
    assert set(vix.values()) == {0.0} and ef._HANDLED["vix_cache"] == 3          # the fill as before, now counted


ENGINE_TEXT = ('"""doc"""\nFLOOR = 20\nTRAIL = 0.01\n\ndef _cache(x):\n    """What it is."""\n    return x >= FLOOR\n\n'
               'def precompute(a):\n    # the caches\n    return _cache(a)\n\ndef run(pre, add=False):\n    return pre, TRAIL\n')


@pytest.mark.parametrize("old, new, moves", [
    ("def run(pre, add=False):", "def run(pre, add=True):", False), ("TRAIL = 0.01", "TRAIL = 0.02", False),
    ("# the caches", "# every cache", False), ('"""What it is."""', '"""What it was."""', False),
    ("x >= FLOOR", "x > FLOOR", True), ("FLOOR = 20", "FLOOR = 50", True), ("return _cache(a)", "return _cache(a + 1)", True)])
def test_a_census_grows_stale_by_the_code_that_builds_it_and_no_other(monkeypatch, tmp_path, old, new, moves):
    """12-24: both windows' censuses stood as WARNINGs for a change to run(), which no census reads."""
    for f in cv.ENGINE_FILES:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(ENGINE_TEXT if f == cv.ENGINE else "X = 1\n")
    monkeypatch.setattr(cv, "ROOT", tmp_path)
    before = cv.engine_digest()
    assert old in ENGINE_TEXT
    (tmp_path / cv.ENGINE).write_text(ENGINE_TEXT.replace(old, new))
    assert (cv.engine_digest() != before) is moves


def test_the_other_two_files_count_whole_and_the_real_engine_reaches_its_builders(monkeypatch, tmp_path):
    reached = set(cv.builders((cv.ROOT / cv.ENGINE).read_text(encoding="utf-8")))
    assert {"precompute", "_download_all", "_trading_days", "_build_price_cache", "_build_spy_cache", "_build_etf_cache", "_build_vix_cache",
            "_build_rs_cache", "_build_signal_cache", "_signal_cache_key"} <= reached and not reached & {"run", "_check_exits_fast"}
    for f in cv.ENGINE_FILES:
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(ENGINE_TEXT)
    monkeypatch.setattr(cv, "ROOT", tmp_path)
    before = cv.engine_digest()
    (tmp_path / cv.ENGINE_FILES[1]).write_text(ENGINE_TEXT + "# more\n")
    assert cv.engine_digest() != before
