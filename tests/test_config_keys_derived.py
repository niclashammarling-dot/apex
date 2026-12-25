"""Phase 3 part a: every gate config key derives from its rule (Niclas 2026-10-31: "alla namn är konsekvent efter
kodschemat ... konsekvent och lätt att härleda"), and every stored form under the old names stays readable: config
files and posted settings (upgrade_keys), the engines' keywords (accepts_legacy_keys), and the hashes that named a
battery unit or a live shape before the rename (legacy_keys)."""
import hashlib
import json

import pytest

from backend.gate import lock_codes
from backend.gate.lock_codes import KEY_KINDS, LEGACY_KEYS, RULES, config_key, legacy_keys, upgrade_keys


def test_every_rule_key_derives_from_its_rule_with_one_kind():
    for r in RULES:
        for k in r.config_keys:
            stem = lock_codes.rule_key(r.owner, r.name).lower() + "_"
            assert k.startswith(stem) and k[len(stem):] in KEY_KINDS, k
            assert config_key(r.owner, r.name, k[len(stem):]) == k


# Keys that never had another name: born derived (R225 a and R226 a, 2026-12-23).
BORN_DERIVED = {"l1_eligibility_regime_on", "l1_eligibility_market_trend_size", "l1_eligibility_position_open_count", "l3_score_threshold_on",
                "l5_positioning_leading_price"}


def test_the_legacy_map_covers_exactly_the_rule_keys():
    assert set(LEGACY_KEYS.values()) == {k for r in RULES for k in r.config_keys} - BORN_DERIVED
    assert not set(LEGACY_KEYS) & set(LEGACY_KEYS.values())


def test_a_kind_outside_the_closed_list_is_refused():
    with pytest.raises(ValueError):
        config_key(1, "vix", "threshold")


def test_upgrade_and_legacy_are_inverse_and_recursive():
    old = {"vix_threshold": 30, "runs": [{"lock1_threshold": 0.65, "take_profit_pct": 0.06}]}
    new = upgrade_keys(old)
    assert new == {"l1_eligibility_vix_max": 30,
                   "runs": [{"l3_score_threshold_min": 0.65, "take_profit_pct": 0.06}]}
    assert legacy_keys(new) == old


def test_the_derived_name_wins_when_both_are_stored():
    assert upgrade_keys({"vix_threshold": 25, "l1_eligibility_vix_max": 30}) == {"l1_eligibility_vix_max": 30}


@pytest.mark.parametrize("book", ["live", "demo"])
def test_a_config_file_under_the_old_names_is_read_and_rewritten_under_the_new(book, tmp_path, monkeypatch):
    import importlib
    mod = importlib.import_module(f"backend.{book}_config")
    path = tmp_path / f"{book}_config.json"
    # The book's tracked file with three keys under their old names: a live file must give every runtime key (R150 b,
    # 2026-11-28), so the rest stands as the file holds it.
    from pathlib import Path
    full = json.loads((Path(__file__).resolve().parents[1] / "data" / f"{book}_config.json").read_text())
    for derived in ("l3_score_threshold_min", "l1_eligibility_exit_cooloff_win_hours", "l2_risk_max_positions_count"):
        full.pop(derived)
    path.write_text(json.dumps({**full, "lock1_threshold": 0.71, "tp_cooloff_hours": 100, "max_positions": 3}))
    monkeypatch.setattr(mod, "_CONFIG_PATH", path)
    get = getattr(mod, f"get_{book}_config")
    cfg = get()
    assert (cfg["l3_score_threshold_min"], cfg["l1_eligibility_exit_cooloff_win_hours"],
            cfg["l2_risk_max_positions_count"]) == (0.71, 100, 3)
    assert not lock_codes.has_legacy_keys(cfg)
    getattr(mod, f"set_{book}_config")({"vix_threshold": 28})      # an old client posting the old name
    stored = json.loads(path.read_text())
    assert stored["l1_eligibility_vix_max"] == 28 and stored["l3_score_threshold_min"] == 0.71
    assert not lock_codes.has_legacy_keys(stored)


def test_the_engines_take_the_old_keyword():
    from backend.backtest import engine, engine_fast, engine_sharpe
    for mod in (engine, engine_fast, engine_sharpe):
        assert mod.run.__wrapped__                                  # accepts_legacy_keys

    @lock_codes.accepts_legacy_keys
    def run(*, l3_score_threshold_min=None, l1_eligibility_vix_max=None):
        return l3_score_threshold_min, l1_eligibility_vix_max

    assert run(lock1_threshold=0.7, vix_threshold=30) == (0.7, 30)
    with pytest.raises(TypeError):
        run(lock1_threshold=0.7, l3_score_threshold_min=0.6)


def test_a_battery_unit_keeps_the_key_it_had_before_the_rename():
    from backend.backtest.battery_2026_10 import Unit, _frozen, unit
    old = {"lock1_threshold": 0.65, "max_positions": 9, "take_profit_pct": 0.06}
    before = Unit("IS", 0, _frozen(old))          # the parent hashed self.kw, which held the old names
    after = unit("IS", upgrade_keys(old))
    assert after.kwargs == upgrade_keys(old)
    assert after.key() == before.key()
    assert unit("IS", old).key() == before.key()  # an old-named base is upgraded on the way in


def test_a_live_shape_keeps_the_hash_it_had_before_the_rename():
    from backend.backtest.live_shape import LIVE_SHAPE_KEYS, live_shape_hash
    new = {k: 1 for k in LIVE_SHAPE_KEYS}
    old = legacy_keys(new)
    assert "max_positions" in old
    assert live_shape_hash(new) == hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()[:8]


def test_a_value_a_books_file_holds_stands_nowhere_else():
    """M12, one value per live fact (Niclas 2026-11-13: "Det kan bara finnas ett rätt svar i live koden"). Neither book has defaults (live
    since 2026-11-21, R090 a; demo since 2026-11-30, R162 a), so each file is its book's only source and gives every rule key. Until
    2026-12-25 config.py still held 24 of the keys a second time, live's take-profit at 0.12 beside the file's 0.06 among them, and three
    stood in for the book's own where a caller gave none."""
    from audit.checks_config import second_values
    from backend import config
    from backend.demo_config import _KEYS as demo_keys
    from backend.live_config import _KEYS as live_keys
    for r in RULES:
        for k in r.config_keys:
            assert k in live_keys and k in demo_keys, k
    assert second_values(vars(config), {*live_keys, *demo_keys}) == []
    planted = ["LIVE_STOP_LOSS_PCT", "DEMO_L3_SCORE_THRESHOLD_MIN", "L1_ELIGIBILITY_VIX_MAX", "LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX", "GATE_INTERVAL"]
    assert second_values(planted, live_keys) == ["DEMO_L3_SCORE_THRESHOLD_MIN", "L1_ELIGIBILITY_VIX_MAX", "LIVE_STOP_LOSS_PCT"]      # control


def test_the_gate_takes_the_books_value_and_has_none_of_its_own():
    """The five places where a constant stood in for the book's own value when a caller gave none (until 2026-12-25)."""
    import inspect

    from backend import db
    from backend.gate import l3_score, l4_sentiment, l6_review
    for fn, name in ((db.get_l3_score_candidates, "threshold"), (l3_score.evaluate, "fallback"), (l3_score.bar, "fallback"),
                     (l3_score._sector_threshold, "fallback"), (l4_sentiment.evaluate, "sentiment_min"), (l6_review.evaluate, "confidence_min")):
        assert inspect.signature(fn).parameters[name].default is inspect.Parameter.empty, f"{fn.__module__}.{fn.__name__}({name})"


def test_the_l0_rules_without_a_config_key_name_their_constants_by_rule_and_book():
    # Since 2026-11-21 both books run M4 (R067 a): the cap's share and the count transfer, so one shared constant each;
    # the expectancy's floor is each book's own (R127 a, R239 b), and so is the drawdown's limit (R225 a, 2026-12-23); the sessions
    # a halt stands before it lifts itself are the same in both (2026-12-24).
    from backend import config
    from backend.gate import l0_portfolio
    from backend.gate.lock_codes import constant_name
    names = {constant_name(0, "loss_cap", "max"): 0.05,
             constant_name(0, "halt_m4_expectancy", "count"): 40, constant_name(0, "halt_m4_drawdown", "days"): 5}
    assert names == {"L0_PORTFOLIO_LOSS_CAP_MAX": 0.05, "L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT": 40, "L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS": 5}
    for n, v in names.items():
        assert getattr(config, n) == v and getattr(l0_portfolio, n) == v
        assert not hasattr(config, "LIVE_" + n) and not hasattr(config, "DEMO_" + n), n    # shared, never both
    for book, b in (("live", l0_portfolio.LIVE), ("demo", l0_portfolio.DEMO)):
        floor = constant_name(0, "halt_m4_expectancy", "floor", book)
        assert b.expectancy_floor is getattr(config, floor) and not hasattr(config, constant_name(0, "halt_m4_expectancy", "ref", book))
    assert not hasattr(config, constant_name(0, "halt_m4_expectancy", "floor"))
    for book, b in (("live", l0_portfolio.LIVE), ("demo", l0_portfolio.DEMO)):
        assert b.drawdown_max == getattr(config, constant_name(0, "halt_m4_drawdown", "max", book))
    assert (config.LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX, config.DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX) == (0.16, 0.16)
    assert not hasattr(config, constant_name(0, "halt_m4_drawdown", "max"))


def test_no_constant_keeps_a_pre_phase_3_name():
    from backend import config
    old = [n.upper() for n in LEGACY_KEYS] + ["LOCK3_MAX_DRAWDOWN_PCT", "MACRO_VIX_THRESHOLD",
                                              "MACRO_EVENT_BLACKOUT_DAYS", "MACRO_EARNINGS_BLACKOUT_DAYS",
                                              "M4_DRAWDOWN_PCT", "M4_DAILY_LOSS_CAP_PCT", "M4_EXPECTANCY_N",
                                              "M4_EXPECTANCY_REF"]
    for n in old:
        assert not hasattr(config, n) and not hasattr(config, "LIVE_" + n), n
    for n in dir(config):                       # a book's own value never sits beside a bare one
        if n.startswith("LIVE_"):
            assert not hasattr(config, n[len("LIVE_"):]), n
    from backend import db
    from backend.backtest import live_shape
    assert hasattr(db, "get_l3_score_candidates") and not hasattr(db, "get_lock1_candidates")
    assert not hasattr(live_shape, "DAILY_LOSS_CAP_PCT")
