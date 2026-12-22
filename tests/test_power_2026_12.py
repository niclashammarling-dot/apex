"""What a test can see (vault 2026-12-22-apex-test-power-and-wider-history-preregistration.md, part 1): known answers."""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import power_2026_12 as pw


def _path(seed, n=1500, mean=0.0004, sd=0.008):
    r = np.random.default_rng(seed)
    return pd.Series(mean + sd * r.standard_normal(n), index=pd.date_range("2019-01-02", periods=n, freq="B").strftime("%Y-%m-%d"))


def test_a_path_against_itself_differs_by_nothing():
    a = _path(1)
    r = pw.book_level(a, a)
    assert r["calmar_diff"] == r["yearly_diff"] == r["calmar_mde"] == r["yearly_mde"] == 0


def test_the_yearly_error_is_the_textbook_one_for_independent_days():
    a, b = _path(1), _path(2)
    r = pw.book_level(a, b)
    assert r["yearly_se"] == pytest.approx((a - b).std() * np.sqrt(pw.YEAR ** 2 / len(a)), rel=0.12)
    assert r["yearly_mde"] == pytest.approx(pw.MDE_Z * r["yearly_se"])


def test_calmar_is_growth_over_the_deepest_fall():
    R = np.array([[0.10, -0.50, 0.20]])
    eq = np.cumprod(1 + R[0])
    assert pw._calmar(R)[0] == pytest.approx((eq[-1] ** (pw.YEAR / 3) - 1) / 0.5)


def test_paired_trades_see_finer_than_one_arm_alone():
    rng = np.random.default_rng(3)
    months = pd.Series(np.repeat([f"{y}-{m:02d}-01" for y in range(2015, 2025) for m in range(1, 13)], 20))
    base = 0.05 * rng.standard_normal(len(months))
    arm = base + 0.005 * rng.standard_normal(len(months))
    one, both = pw.trade_level(months, base, 10), pw.trade_level(months, arm - base, 10)
    assert both["mde"] < one["mde"] / 5
    assert both["se"] == pytest.approx(0.005 / np.sqrt(len(months)), rel=0.2)
    assert one["years_to_see_0.10pct"] == pytest.approx(10 * (one["mde"] / 0.001) ** 2)
