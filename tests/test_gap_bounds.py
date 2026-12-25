"""gap_bounds: every result lists the PRODUCTION_GAP rows it does not model (2026-10-17)."""
from backend.backtest.gap_bounds import gap_rows, open_rows


def test_reads_the_real_table_with_known_rows():
    rows = {r["row"]: r for r in gap_rows()}
    assert {"1", "7", "15", "18", "27"} <= set(rows)                 # known-present controls
    open_on = {r["row"] for r in open_rows(regime_layer=True)}
    assert {"15", "17", "18"} <= open_on                              # not reconstructible: always open
    assert "1" not in open_on and "2" not in open_on                  # modelled (2 under the flag)


def test_flag_off_adds_the_regime_rows():
    on = {r["row"] for r in open_rows(regime_layer=True)}
    off = {r["row"] for r in open_rows(regime_layer=False)}
    assert {"2", "5", "20", "21"} <= off - on


def test_synthetic_table(tmp_path):
    p = tmp_path / "g.md"
    p.write_text("| # | C | W | S | N |\n|---|---|---|---|---|\n| 1 | a | x | **yes** | |\n"
                 "| 2 | b | x | **no** in fast | |\n| 3 | c | x | **partial** — z | |\n")
    assert [r["row"] for r in open_rows(True, p)] == ["2", "3"]


def test_off_both_rows_stay_in_the_description(tmp_path):
    """A row the engines match only because live's rule is dead is still not modelled (2026-10-18)."""
    p = tmp_path / "g.md"
    p.write_text("| # | C | W | S | N |\n|---|---|---|---|---|\n| 1 | a | x | **yes** | |\n"
                 "| 2 | b | x | **no** | |\n| 8 | e | x | **off-both** (live defect) | |\n")
    assert [(r["row"], r["kind"]) for r in open_rows(True, p)] == [("2", "open"), ("8", "off-both")]


def test_a_row_closed_by_a_switch_is_open_when_the_switch_is_turned():
    """Rows 8, 9 and 28 closed 2026-12-25: engine and books agree because the earnings rules only record and the listing term
    stands at one. The day either switch is turned the engine models something else than the books run, and the row has to say so."""
    from backend import config
    from backend.regime import regime_bayes
    open_now = {r["row"] for r in open_rows(True)}
    assert open_now & {"8", "9"} == (set() if config.L2_RISK_EARNINGS_SHADOW else {"8", "9"})
    assert ("28" in open_now) is not regime_bayes.IPO_LR_NEUTRAL


def test_open_set_equals_the_question_maps_unanswered_gap_rows():
    """Two readers of one register (2026-11-23): GAP-16, 22b and 25 were open in the pyramid and missing here."""
    from audit import question_map as q
    from backend.backtest.gap_bounds import ANSWERED, GAP_FILE
    assert ANSWERED == q.GAP_ANSWERED
    states = q.gap_states(GAP_FILE.read_text(encoding="utf-8"))
    unanswered = {k.removeprefix("GAP-") for k, v in states.items() if not q.answered(k, v)}
    kept = {k.removeprefix("GAP-") for k, v in states.items() if v == "kept"}
    # A kept row (R183, 2026-12-09) is answered in the pyramid, since a ruling accepted its measured bound, but the
    # engine still does not model it, so every result keeps naming it.
    assert {r["row"] for r in open_rows(regime_layer=True)} == unanswered | kept
    assert "29" in kept
    assert {"16", "22b", "25"} <= unanswered                         # the founding rows, positive control


def test_setting_rows_are_listed_under_their_own_word(tmp_path):
    p = tmp_path / "g.md"
    p.write_text("| # | C | W | S | N |\n|---|---|---|---|---|\n| 1 | a | x | **yes** | |\n"
                 "| 16 | b | x | **optional** `flag` | |\n| 22b | c | x | **different default** — y | |\n"
                 "| 25 | d | x | **engine-only** option | |\n| 26 | e | x | n/a | |\n")
    assert [(r["row"], r["kind"]) for r in open_rows(True, p)] == [("16", "optional"), ("22b", "different"),
                                                                  ("25", "engine-only")]


def test_real_description_names_the_setting_rows():
    from backend.backtest.gap_bounds import describe
    d = describe(True)
    assert "engine and live can differ by setting: " in d
    for row in ("16 (optional)", "22b (different)", "25 (engine-only)"):
        assert row in d, d


def test_a_defect_row_is_bounded_by_the_results_window(tmp_path):
    """2026-12-04: the ETF-without-history fill (row 35) sits in OOS 2015-2018 only. A result starting before the
    bound carries it as a known engine defect; one starting on or after it does not; unset, it is listed (the
    question map's reading). The real table's rows 35-39 are closed since 2026-12-07, so neither battery window carries one."""
    from backend.backtest.gap_bounds import describe
    p = tmp_path / "g.md"
    p.write_text("| # | C | W | S | N |\n|---|---|---|---|---|\n| 1 | a | x | **yes** | |\n"
                 "| 35 | e | x | **defect** before 2018-07-17 — z | |\n")
    assert [(r["row"], r["kind"]) for r in open_rows(True, p, first_day="2015-01-02")] == [("35", "defect")]
    assert open_rows(True, p, first_day="2019-01-02") == []
    assert [r["row"] for r in open_rows(True, p)] == ["35"]
    assert "known engine defect in this window: 35" in describe(True, p, first_day="2015-01-02")
    assert "known engine defect" not in describe(True, p, first_day="2018-07-17")
    oos = describe(True, first_day="2015-01-02")            # the battery's OOS window
    is_ = describe(True, first_day="2019-01-02")            # its IS window
    # Rows 35-39 were fixed 2026-12-07 (35 by R179 b); neither battery window carries a known engine defect now.
    assert "known engine defect" not in oos and "known engine defect" not in is_


def test_the_battery_passes_its_window_start_to_the_bounds():
    import inspect
    from backend.backtest import battery_2026_10 as b
    src = inspect.getsource(b.Runner.engine)
    assert 'first_day=days[0].isoformat()' in src and src.count("first_day=") == 2
