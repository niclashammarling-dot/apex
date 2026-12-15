"""
Ratchet round 6 (R021 rounds, re-scoped 2026-12-08 to the pyramid's bottom: five engine functions; Tuesday 12-15
order item 2). engine_fast is the verdict engine (47 backend/backtest modules import it), and these are the functions
on its precompute path that no test reached: the download and its parquet cache, the signal cache's load and save, and
precompute itself, which keys the signal cache on the signal code so an edit is never masked by an old pickle
(2026-09-16). Plus exit_rules.ParityStats.summary and reset. No test touches data/: both caches point at tmp_path.
"""
from datetime import date, timedelta
from unittest.mock import patch

import pandas as pd
import pytest

import backend.backtest.engine_fast as ef
from backend.backtest import coverage as cv
from backend.backtest.exit_rules import ParityStats
from tests.test_engine_flag_off_parity import END, START, UNIVERSE, synthetic_raw


@pytest.fixture
def cache_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ef, "_SIGNAL_CACHE_DIR", tmp_path / "backtest_cache")
    monkeypatch.setattr(cv, "CENSUS_DIR", tmp_path / "coverage")
    return tmp_path / "backtest_cache"


# ── _download_all ─────────────────────────────────────────────────────────────

def _frame():
    return synthetic_raw().iloc[:30]


def test_download_asks_yfinance_through_the_end_day_and_caches_the_frame(cache_dir):
    with patch.object(ef.yf, "download", return_value=_frame()) as dl:
        df = ef._download_all(["SPY", "AAA"], date(2024, 9, 2), date(2024, 10, 11))
    assert not df.empty
    # yfinance's end is exclusive: the engine asks for end + 1 day so the end day's bar is in the frame
    assert dl.call_args.kwargs["end"] == (date(2024, 10, 11) + timedelta(days=1)).isoformat()
    assert dl.call_args.kwargs["auto_adjust"] is True
    assert len(list(cache_dir.glob("*.parquet"))) == 1
    with patch.object(ef.yf, "download", side_effect=AssertionError("second call must read the cache")):
        again = ef._download_all(["AAA", "SPY"], date(2024, 9, 2), date(2024, 10, 11))   # key is order-free
    pd.testing.assert_frame_equal(again, df, check_freq=False)


def test_a_failed_download_returns_empty_and_caches_nothing(cache_dir):
    with patch.object(ef.yf, "download", side_effect=RuntimeError("network")):
        assert ef._download_all(["SPY"], date(2024, 9, 2), date(2024, 10, 11)).empty
    with patch.object(ef.yf, "download", return_value=pd.DataFrame()):
        assert ef._download_all(["SPY"], date(2024, 9, 2), date(2024, 10, 11)).empty
    assert list(cache_dir.glob("*.parquet")) == []


def test_an_unreadable_cache_file_is_removed_and_downloaded_again(cache_dir):
    with patch.object(ef.yf, "download", return_value=_frame()):
        ef._download_all(["SPY"], date(2024, 9, 2), date(2024, 10, 11))
    (path,) = cache_dir.glob("*.parquet")
    path.write_bytes(b"not parquet")
    with patch.object(ef.yf, "download", return_value=_frame()) as dl:
        assert not ef._download_all(["SPY"], date(2024, 9, 2), date(2024, 10, 11)).empty
    assert dl.call_count == 1


# ── _load_signal_cache / _save_signal_cache ───────────────────────────────────

def test_signal_cache_round_trips_and_a_missing_key_is_none(cache_dir):
    cache = {("AAA", "2025-03-03"): {"signal_score": 0.61}}
    assert ef._load_signal_cache("k1") is None
    ef._save_signal_cache(cache, "k1")
    assert (cache_dir / "sig_k1.pkl").exists()
    assert ef._load_signal_cache("k1") == cache
    assert ef._load_signal_cache("k2") is None


def test_a_corrupt_signal_cache_is_deleted_and_read_as_absent(cache_dir):
    ef._save_signal_cache({"x": 1}, "k1")
    (cache_dir / "sig_k1.pkl").write_bytes(b"\x80\x05 truncated")
    assert ef._load_signal_cache("k1") is None
    assert not (cache_dir / "sig_k1.pkl").exists()


def test_a_failed_save_does_not_raise(cache_dir):
    ef._save_signal_cache({"x": lambda: 0}, "k1")          # a lambda cannot be pickled
    # the half-written file is what the next load meets: it must read as absent, never as a cache
    assert ef._load_signal_cache("k1") is None


# ── precompute ────────────────────────────────────────────────────────────────

def _sectors():
    return {s: {"etf": e, "tickers": ts} for s, (ts, e, _) in UNIVERSE.items()}


def _precompute():
    with patch("backend.ticker_config.get_sectors", return_value=_sectors()), \
         patch.object(ef, "_download_all", return_value=synthetic_raw()) as dl:
        pre = ef.precompute(START.isoformat(), END.isoformat())
    return pre, dl


def test_precompute_builds_every_cache_over_the_window_and_saves_the_signal_cache(cache_dir):
    pre, dl = _precompute()
    tickers, lookback_start, end = dl.call_args.args
    assert lookback_start == START - timedelta(days=130) and end == END
    assert {"SPY", "^VIX", "XTK", "XEN", "XHC", "AAA", "CCD"} <= set(tickers)
    assert pre["window"] == (START.isoformat(), END.isoformat())
    assert pre["trading_days"][0] >= START and pre["trading_days"][-1] <= END
    assert pre["ticker_sector"]["BBA"] == "Energy" and pre["sector_etf"]["Healthcare"] == "XHC"
    for k in ("price_cache", "ohlc_cache", "spy_cache", "etf_cache", "vix_cache", "rs_cache", "signal_cache"):
        assert pre[k], k
    assert "coverage" in pre                                # the census (CHECK 106's input) rides on every precompute
    assert len(list(cache_dir.glob("sig_*.pkl"))) == 1


def test_precompute_reads_the_saved_signal_cache_and_a_code_change_rebuilds_it(cache_dir):
    first, _ = _precompute()
    with patch.object(ef, "_build_signal_cache", side_effect=AssertionError("must load from disk")):
        second, _ = _precompute()
    assert second["signal_cache"] == first["signal_cache"]
    assert first["handled_exceptions"] == {k: 0 for k in first["handled_exceptions"]}
    assert first["coverage"]["handled_exceptions"] == first["handled_exceptions"]
    assert second["handled_exceptions"]["signal_cache"] is None          # loaded from disk: not counted, never 0
    # an edit to the signal code is a new key: the old pickle is not read (2026-09-16)
    with patch.object(ef, "_signal_code_hash", return_value="edited0"), \
         patch.object(ef, "_build_signal_cache", return_value={"rebuilt": True}) as build:
        third, _ = _precompute()
    assert build.call_count == 1 and third["signal_cache"] == {"rebuilt": True}
    assert len(list(cache_dir.glob("sig_*.pkl"))) == 2


def test_precompute_refuses_an_empty_download(cache_dir):
    with patch("backend.ticker_config.get_sectors", return_value=_sectors()), \
         patch.object(ef, "_download_all", return_value=pd.DataFrame()):
        with pytest.raises(RuntimeError, match="Failed to download"):
            ef.precompute(START.isoformat(), END.isoformat())


# ── exit_rules.ParityStats ────────────────────────────────────────────────────

def test_parity_stats_summary_reports_every_counter_and_reset_zeroes_them():
    s = ParityStats(intraday_sl=2, gap_sl=1, intraday_tsl=3, gap_tsl=4, both_touched=5,
                    both_touched_tp_on_close=2, both_touched_ambiguous=1, intraday_tp=6, gap_tp=7,
                    tp_missed_by_close=8, missed_by_close=[("AAA", "2025-03-03", 1.0, 0.9, 0.9)])
    assert s.summary() == ("stop exits 10 (SL 2 intraday + 1 gap, TSL 3 intraday + 4 gap); "
                           "invisible to close-only SL 1; both-touched 5, of which TP-on-close 2, ambiguous 1; "
                           "TP 6 intraday + 7 gap, invisible to close-only TP 8")
    s.reset()
    assert s == ParityStats()
