"""scripts/eligibility_bar_calibration.py (R201 a, step 1; pre-registration vault
raw/notes/2026-12/2026-12-17-apex-eligibility-bar-calibration-preregistration.md).

Controls: a planted step is found at its cut; a planted ramp is chosen as a ramp and crosses zero where it was planted;
a ramp planted in both windows confirms, noise does not; a planted direction effect is proposed; unit rows on the
synthetic engine frame carry the return arithmetic and the engine's candidate rule. Nothing touches the network or data/.
"""
import json

import numpy as np
import pytest

from scripts import eligibility_bar_calibration as ebc


def _rows(window, n_sess=300, shape="ramp", noise=0.002, seed=1, falling_cost=0.0):
    rng = np.random.default_rng(seed)
    rows = []
    for k in range(n_sess):
        d = f"{2019 + k % 6}-{1 + (k // 6) % 12:02d}-{1 + k % 28:02d}"
        for s in range(8):
            x = float(rng.uniform(0.1, 0.8))
            dx = float(rng.normal(0, 0.02))
            if shape == "ramp":
                mu = -0.004 + 0.012 * float(np.clip((x - 0.30) / (0.50 - 0.30), 0, 1))   # crosses 0 at x = 0.3667
            elif shape == "step":
                mu = -0.004 if x < 0.45 else 0.006
            else:
                mu = 0.0
            mu += falling_cost if dx < 0 else 0.0
            y = mu + float(rng.normal(0, noise))
            rows.append({"date": f"{d}#{k}", "sector": f"S{s}", "x": x, "dx": dx, "breadth": 1 + k % 8,
                         "window": window, **{f"y{h}_{g}": y for h in ebc.HORIZONS for g in ("cand", "all")}})
    return rows


def test_a_planted_step_is_found_at_its_cut():
    r = _rows("IS", shape="step", noise=0.0005)
    _, x, y, _, _ = ebc._arrays(r, "y5_cand")
    m = ebc.fit_step(x, y)
    assert m["c"] == pytest.approx(0.45, abs=0.011)
    cr = ebc.crossing(m)
    assert cr["bar"] == m["c"] and cr["rising"]


def test_a_planted_ramp_is_chosen_and_crosses_where_planted():
    out = ebc.read({"IS": _rows("IS", seed=2), "OOS": _rows("OOS", seed=3)})
    assert out["IS_fit"]["chosen"] == "ramp"
    assert out["IS_fit"]["crossing"]["bar"] == pytest.approx(0.3667, abs=0.02)
    assert out["OOS_confirmation"]["confirmed"] is True
    cur = out["windows"]["IS"]["current_rule"]
    assert cur["below_0.33"]["mean"] < cur["at_or_above_0.37"]["mean"]


def test_noise_does_not_confirm():
    out = ebc.read({"IS": _rows("IS", shape="none", seed=4), "OOS": _rows("OOS", shape="none", seed=5)})
    assert out["OOS_confirmation"]["confirmed"] is False


def test_a_planted_direction_effect_is_proposed_and_its_absence_is_not():
    on = ebc.read({"IS": _rows("IS", seed=6, falling_cost=-0.004), "OOS": _rows("OOS", seed=7, falling_cost=-0.004)})
    assert on["direction"]["proposed"] is True
    off = ebc.read({"IS": _rows("IS", seed=8), "OOS": _rows("OOS", seed=9)})
    assert off["direction"]["proposed"] is False


def test_bootstrap_weights_resample_whole_sessions_and_are_seeded():
    sess = np.array([0, 0, 1, 2, 2, 2])
    W = ebc.boot_weights(sess, n=50)
    assert W.shape == (50, 6)
    assert (W[:, 0] == W[:, 1]).all() and (W[:, 3] == W[:, 5]).all()     # rows of one session move together
    assert (ebc.boot_weights(sess, n=50) == W).all()


@pytest.fixture(scope="module")
def synth():
    import backend.backtest.engine_fast as ef
    from tests.test_engine_flag_off_parity import synthetic_precomputed
    pre = synthetic_precomputed()
    return pre, ebc.timeline_with_scores(pre)


def test_unit_rows_on_the_engine_frame_carry_the_arithmetic_and_the_candidate_rule(synth, monkeypatch):
    pre, tl = synth
    monkeypatch.setattr(ebc, "spy_above", lambda closes, d: True)
    rows, counts = ebc.unit_rows(pre, tl, 0.0, {}, excluded=set())
    assert rows and counts["sessions"] == len(pre["trading_days"])
    days = [d.isoformat() for d in pre["trading_days"]]
    r = next(q for q in rows if days.index(q["date"]) < len(days) - 5)
    i = days.index(r["date"])
    raw = pre["raw_data"]
    names = sorted(t for t, s in pre["ticker_sector"].items() if s == r["sector"])
    pool = sorted(pre["ticker_sector"])
    import pandas as pd
    def ret(t):
        return raw[t]["Close"][pd.Timestamp(days[i + 4])] / raw[t]["Open"][pd.Timestamp(days[i])] - 1
    want = np.mean([ret(t) for t in names]) - np.mean([ret(t) for t in pool])
    assert r["y5_all"] == pytest.approx(want, abs=1e-9)
    assert r["x"] == pytest.approx(tl["days"][r["date"]]["scores"][r["sector"]][2])
    # a bar above every score leaves no candidate
    none, c2 = ebc.unit_rows(pre, tl, 9.0, {}, excluded=set())
    assert none == [] and c2["no_candidates"] > 0
    # an excluded sector gives no row
    ex = {rows[0]["sector"]}
    assert all(q["sector"] not in ex for q in ebc.unit_rows(pre, tl, 0.0, {}, excluded=ex)[0])


def test_the_market_filter_drops_sessions_below_spy_50(synth, monkeypatch):
    pre, tl = synth
    monkeypatch.setattr(ebc, "spy_above", lambda closes, d: False)
    rows, counts = ebc.unit_rows(pre, tl, 0.0, {}, excluded=set())
    assert rows == [] and counts["spy_below"] > 0


def test_spy_above_reads_the_l1_rule():
    import pandas as pd
    from datetime import date
    idx = pd.date_range("2025-01-01", periods=60, freq="D")
    up = pd.Series(np.arange(60, dtype=float), index=idx)
    assert ebc.spy_above(up, date(2025, 3, 2)) is True
    assert ebc.spy_above(up[::-1].set_axis(idx), date(2025, 3, 2)) is False
    assert ebc.spy_above(up[:10], date(2025, 3, 2)) is None


def test_main_builds_rows_reads_and_rereads(tmp_path, synth, monkeypatch):
    pre, tl = synth
    import backend.backtest.engine_fast as ef
    monkeypatch.setattr(ef, "precompute", lambda a, b: pre)
    monkeypatch.setattr(ebc, "timeline_with_scores", lambda p: tl)
    monkeypatch.setattr(ebc, "spy_above", lambda closes, d: True)
    cfg = tmp_path / "live_config.json"
    cfg.write_text(json.dumps({"l3_score_threshold_min": 0.0}))
    real = ebc.build_rows
    monkeypatch.setattr(ebc, "build_rows", lambda w: real(w, config_path=cfg))
    assert ebc.main([str(tmp_path / "out")]) == 0
    res = json.loads((tmp_path / "out" / "eligibility_bar_calibration.json").read_text())
    assert res["primary"] == "y5_cand" and res["windows"]["IS"]["units"] > 0
    assert ebc.main([str(tmp_path / "again"), "--rows", str(tmp_path / "out" / "eligibility_bar_rows.jsonl")]) == 0
    again = json.loads((tmp_path / "again" / "eligibility_bar_calibration.json").read_text())
    assert again["IS_fit"] == res["IS_fit"]


def test_timeline_scores_are_the_ones_the_allocation_was_decided_on(synth):
    """Each day carries (aggregate, posterior, adjusted) per sector from its regime_from session's result; adjusted is
    aggregate × posterior (stored to 4 dp), every allocated sector cleared at least the exit threshold, and the step
    is restored after the build."""
    import backend.regime.regime_bayes as rbm
    pre, tl = synth
    days = tl["days"]
    assert days and all(d["scores"] for d in days.values())
    for day in days.values():
        assert set(day["allocation"]) <= set(day["scores"])
        for s, (agg, post, adj) in day["scores"].items():
            assert adj == pytest.approx(agg * post, abs=1e-4)
            if day["allocation"].get(s, 0) > 0:
                assert adj >= rbm.ALLOCATION_EXIT_THRESHOLD - 1e-9
    assert rbm.RegimeBayes.step.__name__ == "step" and rbm.RegimeBayes.step.__qualname__ == "RegimeBayes.step"


def test_the_engine_source_is_untouched_so_the_noise_floor_holds():
    from backend.backtest.optimizer import noise_floor_valid
    assert noise_floor_valid()
