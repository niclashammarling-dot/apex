"""CHECK 65 — posterior saturation monitor: pin duration, and divergence independence."""
import json
import sqlite3

import pytest

from audit import _audit_core as core
import audit.checks_sector as cs
from audit.checks_sector import (
    CHECK65_PIN_STREAK_CRIT, _ceiling_pin_streak, _lr_decomposition,
)

CEIL_CUT = cs.CHECK65_FLOOR_CUTOFF


def _row(d, sector, pre, agg, binding=None, **lrs):
    r = {
        "date": d, "sector": sector, "pre_clamp_posterior": pre,
        "aggregate_score": agg, "decayed_prior": 0.8641,
        "clamp_binding": pre > 0.95 if binding is None else binding,
        "lr_ticker": 1.0, "lr_etf": 1.0, "lr_rs": 1.0, "lr_ipo": 1.0, "lr_rank": 1.0,
    }
    r.update(lrs)
    return r


@pytest.fixture
def run_check(tmp_path, monkeypatch):
    """Drive check65 against a synthetic trace; return its findings as (sev, detail)."""
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(cs, "REPO", tmp_path)

    def _run(rows):
        (tmp_path / "data" / "regime_signal_trace.jsonl").write_text(
            "\n".join(json.dumps(r) for r in rows))
        core.findings.clear()
        cs.check65()
        return [(sev, detail) for _, _, sev, _, detail in core.findings]

    yield _run
    core.findings.clear()


# ── pure cores ────────────────────────────────────────────────────────────────

def test_dominant_term_is_the_largest_lift_not_a_fixed_field():
    # The pre-2026-09-25 detail line named lr_ipo_raw unconditionally; on 2026-09-23
    # lr_ipo was 1.0 and lr_ticker 4.0 carried the pin.
    product, name, val = _lr_decomposition(
        _row("d", "S", 0.97, 0.6, lr_ticker=4.0, lr_etf=0.909, lr_rank=1.5))
    assert (name, val) == ("lr_ticker", 4.0)
    assert product == pytest.approx(4.0 * 0.909 * 1.5)


def test_dominant_term_is_none_when_nothing_lifts():
    product, name, val = _lr_decomposition(_row("d", "S", 0.2, 0.3, lr_ticker=0.5))
    assert name is None and val is None and product == pytest.approx(0.5)


def test_pin_streak_counts_consecutive_sessions_and_breaks_on_a_clean_day():
    rows = [_row("2026-08-18", "H", 0.967, 0.62), _row("2026-08-19", "H", 0.977, 0.65),
            _row("2026-08-20", "H", 0.910, 0.65), _row("2026-08-21", "H", 0.960, 0.65)]
    assert _ceiling_pin_streak(rows, "H", "2026-08-19", CEIL_CUT)["streak"] == 2
    assert _ceiling_pin_streak(rows, "H", "2026-08-21", CEIL_CUT)["streak"] == 1


def test_it_is_judged_while_a_book_buys_by_the_layer_and_rests_when_none_does(run_check, tmp_path, monkeypatch):
    """Niclas 2026-12-27: "Frågan är om vi ska pausa den då eftersom regimlagret är pausat i demo". Live buys by it still."""
    rows = [_row("2026-12-24", "Communication", 0.9548, 0.6622)]
    books = lambda **on: [(tmp_path / f"data/{b}_config.json").write_text(json.dumps({"l1_eligibility_regime_on": v})) for b, v in on.items()]
    monkeypatch.setattr(core, "idle", [])
    books(live=True, demo=False)
    out = run_check(rows)
    assert [s for s, _ in out] == ["WARNING"] and "(the layer decides in live)" in out[0][1]
    books(live=False, demo=False)
    assert run_check(rows) == [] and [i[0] for i in core.idle] == [65]
    (tmp_path / "data/live_config.json").write_text("{")                         # a file that cannot be read is no reason to rest
    assert [s for s, _ in run_check(rows)] == ["WARNING"]


def test_pin_streak_bridges_a_weekend():
    # 2026-08-21 Fri → 2026-08-24 Mon: no session between them, so the streak continues.
    rows = [_row("2026-08-21", "H", 0.96, 0.62), _row("2026-08-24", "H", 0.97, 0.62)]
    assert _ceiling_pin_streak(rows, "H", "2026-08-24", CEIL_CUT)["streak"] == 2


def test_pin_streak_stops_at_a_row_less_session_and_sizes_the_gap():
    # The live case: Healthcare 08-18 → 08-25 is six sessions but five trace rows; 08-20
    # and 08-21 have none. A trace-date walk reported 5; sessions say 2, plus a 2-session
    # hole. Under-reporting duration where the regime pipeline itself was down is the
    # failure mode this refuses.
    rows = [_row("2026-08-18", "H", 0.967, 0.62), _row("2026-08-19", "H", 0.977, 0.65),
            _row("2026-08-24", "H", 0.963, 0.60), _row("2026-08-25", "H", 0.968, 0.546)]
    st = _ceiling_pin_streak(rows, "H", "2026-08-25", CEIL_CUT)
    assert (st["streak"], st["unknown_before"]) == (2, 2)


def test_off_session_row_anchors_but_never_links():
    # 2026-08-23 is a Sunday catch-up run. It may be the day reported on, but it must not
    # bridge the two missing weekday sessions before it.
    rows = [_row("2026-08-19", "H", 0.977, 0.65), _row("2026-08-23", "H", 0.960, 0.67),
            _row("2026-08-24", "H", 0.963, 0.60)]
    anchored = _ceiling_pin_streak(rows, "H", "2026-08-23", CEIL_CUT)
    assert anchored["streak"] == 1 and anchored["unknown_before"] == 2
    bridged = _ceiling_pin_streak(rows, "H", "2026-08-24", CEIL_CUT)
    assert bridged["streak"] == 1 and bridged["off_session_rows"] == 1


def test_off_session_count_is_scoped_to_the_streak_span():
    # An August Sunday row must not decorate a September finding.
    rows = [_row("2026-08-23", "H", 0.96, 0.67), _row("2026-09-21", "H", 0.90, 0.60),
            _row("2026-09-22", "H", 0.98, 0.63), _row("2026-09-23", "H", 0.97, 0.61)]
    st = _ceiling_pin_streak(rows, "H", "2026-09-23", CEIL_CUT)
    assert (st["streak"], st["off_session_rows"]) == (2, 0)


def test_pin_streak_skips_a_market_holiday():
    # 2026-09-07 is Labor Day — not a session, so it is not a hole.
    rows = [_row("2026-09-04", "H", 0.96, 0.62), _row("2026-09-08", "H", 0.97, 0.62)]
    st = _ceiling_pin_streak(rows, "H", "2026-09-08", CEIL_CUT)
    assert (st["streak"], st["unknown_before"]) == (2, 0)
    assert st["basis"].startswith("NYSE")


def test_pin_streak_ignores_floor_clamps():
    # clamp_binding at the floor (0.05 on a depressed sector) is the gate working.
    rows = [_row("2026-08-18", "H", 0.04, 0.10, binding=True),
            _row("2026-08-19", "H", 0.972, 0.62)]
    assert _ceiling_pin_streak(rows, "H", "2026-08-19", CEIL_CUT)["streak"] == 1


# ── severity is duration ──────────────────────────────────────────────────────

def test_single_session_pin_is_a_warning(run_check):
    out = run_check([_row("2026-09-22", "Semiconductors", 0.9814, 0.6349, lr_ticker=4.0)])
    assert [sev for sev, _ in out] == ["WARNING"]
    assert "ceiling pin, session 1" in out[0][1]


def test_sustained_pin_escalates_to_critical(run_check):
    rows = [_row(f"2026-09-2{d}", "Semiconductors", 0.97, 0.6349, lr_ticker=4.0)
            for d in range(2, 2 + CHECK65_PIN_STREAK_CRIT)]
    sev, detail = run_check(rows)[0]
    assert sev == "CRITICAL"
    assert f"ceiling pin, session {CHECK65_PIN_STREAK_CRIT}" in detail
    assert "re-saturates" in detail


def test_floor_clamp_is_not_reported(run_check):
    assert run_check([_row("2026-09-11", "Defense", 0.04, 0.12, binding=True)]) == []


# ── the elif regression ───────────────────────────────────────────────────────

def test_divergence_fires_while_the_clamp_is_binding(run_check):
    # Healthcare 2026-09-01: pre_clamp 0.9501, aggregate 0.4779. Under the old `elif`
    # the divergence arm was unreachable whenever the pin arm matched — which is when
    # it matters — and this was reported as a pin with LR-calibration advice.
    out = run_check([_row("2026-09-01", "Healthcare", 0.9501, 0.4779, lr_ipo=2.4)])
    kinds = {("pin" if "ceiling pin" in d else "divergence"): sev for sev, d in out}
    assert kinds == {"pin": "WARNING", "divergence": "CRITICAL"}


def test_divergence_alone_is_a_warning(run_check):
    out = run_check([_row("2026-08-28", "Healthcare", 0.93, 0.52, binding=False)])
    assert [sev for sev, _ in out] == ["WARNING"]
    assert "divergence" in out[0][1]


def test_divergence_detail_routes_to_exposure_not_allocation(run_check):
    # Sector allocation cancels out of per-position sizing; the level is not exposure.
    _, detail = run_check([_row("2026-08-28", "Healthcare", 0.93, 0.52, binding=False)])[0]
    assert "cancels out of per-position sizing" in detail


def test_pin_detail_does_not_blame_a_formula_when_no_lr_is_near_the_cap(run_check):
    _, detail = run_check([_row("2026-09-23", "Semiconductors", 0.972, 0.6145,
                                lr_ticker=4.0, lr_rank=1.5)])[0]
    assert "the lift is the product, not one formula" in detail
    assert "escaped calibration" not in detail


def test_pin_detail_names_an_escaped_formula_when_one_is_past_the_guard(run_check):
    # The founding 2026-07-16 incident: ipo_share 1.0 → lr_ipo_raw 205.6.
    _, detail = run_check([_row("2026-07-16", "Technology", 0.999, 0.6, lr_ipo=205.6)])[0]
    assert "lr_ipo" in detail and "escaped calibration" in detail


def test_same_day_rerun_reports_once(run_check):
    rows = [_row("2026-09-23", "Semiconductors", 0.972, 0.6145, lr_ticker=4.0),
            _row("2026-09-23", "Semiconductors", 0.972, 0.6145, lr_ticker=4.0)]
    assert len(run_check(rows)) == 1


def test_gap_is_reported_in_the_finding_not_bridged(run_check):
    out = run_check([_row("2026-08-18", "Healthcare", 0.967, 0.62),
                     _row("2026-08-19", "Healthcare", 0.977, 0.65),
                     _row("2026-08-24", "Healthcare", 0.963, 0.60),
                     _row("2026-08-25", "Healthcare", 0.968, 0.546)])
    pin = next(d for _, d in out if "ceiling pin" in d)
    assert "ceiling pin, session 2" in pin
    assert "Streak is a floor, not the duration" in pin and "CHECK 77" in pin


def test_no_gap_note_when_every_session_has_a_row(run_check):
    _, detail = run_check([_row("2026-09-22", "Semiconductors", 0.98, 0.63, lr_ticker=4.0),
                           _row("2026-09-23", "Semiconductors", 0.97, 0.61, lr_ticker=4.0)])[0]
    assert "Streak is a floor" not in detail and "Session basis" not in detail


def test_lr_ticker_at_the_cap_is_named_when_it_pins_a_sector(run_check):
    """Positive control 2026-12-16 (vault 12-16 order § Inkommet 6; Niclas: "65: positiv kontroll"). Pending 107
    (lr_ticker_balance amplification, ex-64) waited for Healthcare at 9 tickers; the 2^i arm is in every sector and
    six recovering tickers already reach the cap. The value comes from the model's own formula and cap, so this
    control moves with them: CHECK 65 must name lr_ticker at the ceiling when it pins a sector."""
    from backend.regime.regime_bayes import _clamp_lr, _lr_ticker_balance, LR_WARN_CEIL
    raw = _lr_ticker_balance(6, 0, 6)
    assert raw > LR_WARN_CEIL                       # the amplification is real at 6, not only at 9
    out = run_check([_row("2026-12-15", "Healthcare", 0.97, 0.62, lr_ticker=_clamp_lr(raw))])
    assert [sev for sev, _ in out] == ["WARNING"]
    assert f"dominant lr_ticker={_clamp_lr(raw):g}" in out[0][1] and "escaped calibration" in out[0][1]


# ── CRITICAL is held to what the layer can do (2026-12-29) ────────────────────

@pytest.fixture
def book(tmp_path, monkeypatch, run_check):
    """Live buys by the layer with a bar of 0.65; the scores of one day, the sectors' own thresholds, the watchlist, and the
    gate's rows of that day as (ticker, sector, pre_rotation)."""
    def _seed(day, scores, thresholds=None, watched=(), gate=(), **cfg):
        live = {"l1_eligibility_regime_on": True, "l3_score_threshold_on": True, "l3_score_threshold_min": 0.65, **cfg}
        (tmp_path / "data/live_config.json").write_text(json.dumps(live))
        (tmp_path / "data/demo_config.json").write_text(json.dumps({"l1_eligibility_regime_on": False}))
        conn = sqlite3.connect(tmp_path / "data/apex.db")
        conn.executescript("DROP TABLE IF EXISTS signals; DROP TABLE IF EXISTS ticker_thresholds; DROP TABLE IF EXISTS watchlist;"
                           "DROP TABLE IF EXISTS live_gate_history; CREATE TABLE live_gate_history (ticker, sector, pre_rotation, timestamp);"
                           "CREATE TABLE signals (ticker, sector, signal_score, timestamp);"
                           "CREATE TABLE ticker_thresholds (sector, threshold); CREATE TABLE watchlist (ticker)")
        conn.executemany("INSERT INTO signals VALUES (?,?,?,?)", [(t, s, v, f"{day}T{h}:00:00+00:00") for t, s, h, v in scores])
        conn.executemany("INSERT INTO ticker_thresholds VALUES (?,?)", list((thresholds or {}).items()))
        conn.executemany("INSERT INTO watchlist VALUES (?)", [(t,) for t in watched])
        conn.executemany("INSERT INTO live_gate_history VALUES (?,?,?,?)", [(*g, f"{day}T15:00:00+00:00") for g in gate])
        conn.commit()
        conn.close()
    return _seed


ENERGY = [dict(_row("2026-12-28", "Energy", 0.9535, 0.4331), allocation=0.078),
          dict(_row("2026-12-28", "Defense", 0.8209, 0.7058), allocation=0.2391)]


def test_a_level_that_moves_no_purchase_is_information_and_says_why(run_check, book):
    """Founding case, Energy 2026-12-28: five names, the nearest 0.4993 against a watchlist bar of 0.5165. A WARNING until
    2026-12-30: nothing could be done about it, and one that stands more than three days holds every layer above (R189)."""
    book("2026-12-28", [("CVX", "Energy", 15, 0.4993), ("COP", "Energy", 15, 0.4709)], {"Energy": 0.6076}, ("CVX", "COP"))
    out = run_check(ENERGY)
    assert [s for s, _ in out] == ["INFO", "INFO"]
    assert "INFO for that reason, else WARNING" in out[0][1] and "INFO for that reason, else CRITICAL" in out[1][1]
    divergence = next(d for _, d in out if "divergence" in d)
    assert "moves no purchase" in divergence and "nearest CVX, 0.4993 against 0.5165 in live" in divergence


def test_a_name_over_the_locks_own_bar_keeps_it_critical(run_check, book):
    """The bar is the lock's, not the book's flat 0.65: 0.52 is over a watchlist name's 0.5165, and one poll of the day is enough."""
    book("2026-12-28", [("CVX", "Energy", 15, 0.5200), ("CVX", "Energy", 20, 0.4000)], {"Energy": 0.6076}, ("CVX",))
    assert any(s == "CRITICAL" and "CVX is over live's bar" in d for s, d in run_check(ENERGY))
    book("2026-12-28", [("CVX", "Energy", 15, 0.5200)], {"Energy": 0.6076})                     # not watched: 0.6076 is asked
    assert {s for s, _ in run_check(ENERGY)} == {"INFO"}
    book("2026-12-28", [("CVX", "Energy", 15, 0.0100)], l3_score_threshold_on=False)             # a book without a bar buys any
    assert "CRITICAL" in {s for s, _ in run_check(ENERGY)}


def test_the_watchlists_bar_counts_on_a_day_the_gate_asked_it_of_the_sector(run_check, book):
    """Founding case, Energy 2026-12-29: CVX 0.5976 was held against 0.5165, which live asks of a watched name only while the
    forecast names its sector. The gate took no Energy name in that day, and the bar that stood was 0.6076."""
    day = ("2026-12-28", [("CVX", "Energy", 15, 0.5976)], {"Energy": 0.6076}, ("CVX",))
    book(*day, gate=[("AMT", "RealEstate", 1), ("GE", "Industrials", 0)])
    out = run_check(ENERGY)
    assert {s for s, _ in out} == {"INFO"} and any("nearest CVX, 0.5976 against 0.6076 in live" in d for _, d in out)
    book(*day, gate=[("AMT", "RealEstate", 1), ("COP", "Energy", 1)])
    assert any(s == "CRITICAL" and "0.5976 against 0.5165" in d for s, d in run_check(ENERGY)), "open for the sector that day"
    book(*day)
    assert any(s == "CRITICAL" and "0.5976 against 0.5165" in d for s, d in run_check(ENERGY)), "no rows that day: not known"


def test_the_sector_with_the_highest_allocation_keeps_it_critical(run_check, book):
    """Every other sector's cap is a ratio to the highest, so its level moves purchases with no name of its own over a bar."""
    book("2026-12-28", [("CVX", "Energy", 15, 0.4993)], {"Energy": 0.6076})
    rows = [dict(ENERGY[0], allocation=0.30), ENERGY[1]]
    assert any(s == "CRITICAL" and "holds the highest allocation" in d for s, d in run_check(rows))


def test_a_sustained_pin_is_held_the_same_way(run_check, book):
    rows = [dict(_row(d, "Energy", 0.96, 0.60), allocation=0.05) for d in ("2026-12-24", "2026-12-28")] + [ENERGY[1]]
    book("2026-12-28", [("CVX", "Energy", 15, 0.4993)], {"Energy": 0.6076})
    assert [(s, "session 2" in d) for s, d in run_check(rows)] == [("INFO", True)]
    book("2026-12-28", [("CVX", "Energy", 15, 0.7000)], {"Energy": 0.6076})
    assert [(s, "session 2" in d) for s, d in run_check(rows)] == [("CRITICAL", True)]


def test_a_formula_past_its_ceiling_stays_a_warning_where_no_name_is_near(run_check, book):
    """Founding incident 2026-07-16: one term had no bound. That is a fault in the code, whatever the names stand at."""
    book("2026-12-28", [("CVX", "Energy", 15, 0.4993)], {"Energy": 0.6076})
    rows = [dict(_row("2026-12-28", "Energy", 0.97, 0.62, lr_ticker=10.0), allocation=0.05), ENERGY[1]]
    out = run_check(rows)
    assert [s for s, _ in out] == ["WARNING"] and "escaped calibration" in out[0][1] and "moves no purchase" in out[0][1]


def test_what_cannot_be_read_never_lowers_it(run_check, book, tmp_path):
    book("2026-12-23", [("CVX", "Energy", 15, 0.4993)], {"Energy": 0.6076})                      # scores older than the trace
    assert any(s == "CRITICAL" and "could not be read" in d for s, d in run_check(ENERGY))
    (tmp_path / "data/apex.db").unlink()
    assert any(s == "CRITICAL" and "could not be read" in d for s, d in run_check(ENERGY))
    assert not (tmp_path / "data/apex.db").exists()                                               # the read makes no file
