"""Cell E's parts on made-up industries with a known answer (vault 2026-12-22-apex-test-power-and-wider-history-preregistration.md)."""
import zipfile

import numpy as np
import pandas as pd
import pytest

from backend.backtest import industries_2026_12 as ind


def _returns(drift, years=("1990-01-01", "2012-12-31"), seed=0, sd=0.004):
    days = pd.date_range(*years, freq="B")
    rng = np.random.default_rng(seed)
    r = drift + sd * rng.standard_normal((len(days), len(drift)))
    return pd.DataFrame(r, index=days, columns=[f"I{i}" for i in range(len(drift))])


def test_the_file_is_read_as_fractions_with_missing_values_out(tmp_path):
    body = ("made by hand\n\n  Average Value Weighted Returns -- Daily\n,Agric,Food \n19630628, 1.00, 1.00\n19630701,  0.50,-99.99\n"
            "19630702, -1.00,  2.00\n\n  Average Equal Weighted Returns -- Daily\n,Agric,Food \n19630701, 9.00, 9.00\n")
    p = tmp_path / "x.zip"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("x.csv", body)
    df = ind.load(p)
    assert list(df.columns) == ["Agric", "Food"] and len(df) == 2                    # from 1963-07, the first table only
    assert df.iloc[0, 0] == pytest.approx(0.005) and np.isnan(df.iloc[0, 1]) and df.iloc[1, 1] == pytest.approx(0.02)


def test_steady_leaders_are_found_and_noise_is_not():
    steady = ind.leaders(_returns(np.linspace(-0.0004, 0.0004, 30)))
    for era in steady.values():
        assert era["126"]["p_better_holm"] < 0.01 and era["126"]["mean"] > 0
    noise = ind.leaders(_returns(np.zeros(30), seed=5))
    assert min(c["p_better_holm"] for era in noise.values() for c in era.values()) > 0.05


def test_the_past_return_ends_before_the_next_one_begins():
    """A jump on day k is in the next return of a formation before it and in the past of one after it, never in both."""
    r = _returns(np.zeros(5), sd=0.0)
    k = 1000
    r.iloc[k, 0] = 0.5
    for d, past, nxt in ind.formations(r, 21):
        i = r.index.get_loc(d)
        assert (past[0] > 0.4) == (i - 21 < k <= i) and (nxt[0] > 0.4) == (i < k <= i + ind.HOLD)


def test_blocks_are_whole_years_from_the_first_full_one():
    b = ind.blocks(_returns(np.zeros(4), years=("1963-07-01", "1976-12-31")))
    assert list(b.columns) == ["1964-1967", "1968-1971", "1972-1975"]


def test_a_wider_universe_wins_when_there_are_leaders():
    out = ind.breadth(_returns(np.linspace(-0.0004, 0.0004, 49), years=("1998-01-01", "2010-12-31")))
    assert out["top 3 of 49"]["return"] > out["top 3 of 11, median of 300"]["return"] > out["all 49"]["return"]
