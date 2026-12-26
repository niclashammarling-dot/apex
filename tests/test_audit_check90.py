"""CHECK 90 — L6 REVIEW output after the 2026-10-19 prompt change (2026-10-17)."""
import sqlite3
from datetime import date


def _run90(tmp_path, monkeypatch, gate_rows, trade_rows, today, demo_gate=(), demo_trades=(), book="live"):
    from audit import _audit_core as core
    from audit import checks_gate as cg
    repo = tmp_path / "repo"
    (repo / "data").mkdir(parents=True, exist_ok=True)
    (repo / "data/apex.db").unlink(missing_ok=True)
    conn = sqlite3.connect(repo / "data/apex.db")
    conn.execute("CREATE TABLE live_gate_history (timestamp TEXT, l6_review_pass INTEGER, stop_code TEXT, ticker TEXT, cycle_started_at TEXT)")
    conn.execute("CREATE TABLE demo_gate_history (timestamp TEXT, l6_review_pass INTEGER, stop_code TEXT, ticker TEXT, cycle_started_at TEXT)")
    conn.execute("CREATE TABLE live_trades (timestamp TEXT, notional REAL)")
    conn.execute("CREATE TABLE trades (timestamp TEXT, amount REAL)")
    for table, rows in (("live_gate_history", gate_rows), ("demo_gate_history", demo_gate)):
        conn.executemany(f"INSERT INTO {table} (timestamp, l6_review_pass, stop_code, ticker) VALUES (?, ?, ?, ?)",
                         [r if len(r) == 4 else (*r, f"T{i}") for i, r in enumerate(rows)])   # one ticker per row unless named
    conn.executemany("INSERT INTO live_trades VALUES (?, ?)", trade_rows)
    conn.executemany("INSERT INTO trades VALUES (?, ?)", demo_trades)
    conn.commit(); conn.close()
    monkeypatch.setattr(cg, "REPO", repo)
    monkeypatch.setattr(core, "REPO", repo)
    monkeypatch.setattr(core, "findings", [])
    monkeypatch.setattr(core, "skipped", [])
    monkeypatch.setattr(core, "triggered", set())
    monkeypatch.setattr(cg, "flag", core.flag)
    cg.check90(today=today)
    return [(f[2], f[4]) for f in core.findings if f[0] == 90 and f[4].startswith(f"{book}: ")]


# Rows as stored from lock labels phase 2 (the history migrated the same way): Claude's approval is l6_review_pass 1,
# Claude's rejection stop_code L6 claude; a fail-closed row (L6 unavailable) and a row that never reached L6 are
# not Claude's judgement.
APPROVED = (1, "TRADE_EXECUTED")
HOLD = (0, "FILTERED_L6_REVIEW_CLAUDE")
GATE = [("2026-10-01T15:00:00", *APPROVED), ("2026-10-02T15:00:00", *HOLD),
        ("2026-10-05T15:00:00", 0, "FILTERED_L6_REVIEW_UNAVAILABLE"),                         # excluded
        ("2026-09-01T15:00:00", *APPROVED),                                                    # before window
        ("2026-10-20T15:00:00", *APPROVED), ("2026-10-21T15:00:00", *APPROVED),
        ("2026-10-21T16:00:00", None, "FILTERED_L5_POSITIONING_LEADING")]                      # never reached L6
TRADES = [("2026-10-01T15:00:00", 1200.0), ("2026-10-20T15:00:00", 900.0), ("2026-10-21T15:00:00", 1100.0)]


def test_compares_before_and_after_and_excludes_fail_closed(tmp_path, monkeypatch):
    out = _run90(tmp_path, monkeypatch, GATE, TRADES, date(2026, 10, 23))
    assert len(out) == 1 and out[0][0] == "WARNING"
    assert "1/2 (50%) ticker-days in the 4 weeks before 2026-10-19 vs 2/2 (100%) since" in out[0][1]
    assert "$1,200 (n=1) vs $1,000 (n=2)" in out[0][1]


def test_silent_before_the_change_and_info_after_the_review(tmp_path, monkeypatch):
    assert _run90(tmp_path, monkeypatch, GATE, TRADES, date(2026, 10, 18)) == []
    out = _run90(tmp_path, monkeypatch, GATE, TRADES, date(2026, 10, 26))
    assert [s for s, _ in out] == ["INFO"]


def test_each_book_is_read_and_one_without_a_judgement_on_the_new_prompt_does_not_warn(tmp_path, monkeypatch):
    """2026-12-23: live had not reached L6 since the trend stop closed it on 12-18, so the change's rows come from demo."""
    before = [r for r in GATE if r[0] < "2026-10-19"]
    kw = {"demo_gate": GATE, "demo_trades": [("2026-10-01T15:00:00", 150.0), ("2026-10-20T15:00:00", 90.0)]}
    live, = _run90(tmp_path, monkeypatch, before, TRADES[:1], date(2026, 10, 23), **kw)
    demo, = _run90(tmp_path, monkeypatch, before, TRADES[:1], date(2026, 10, 23), book="demo", **kw)
    assert live[0] == "INFO" and "1/2 (50%) ticker-days in the 4 weeks before 2026-10-19 vs 0/0 since" in live[1]
    assert demo[0] == "WARNING" and "vs 2/2 (100%) since" in demo[1] and "$150 (n=1) vs $90 (n=1)" in demo[1]


# The lock labels prompt (Niclas 10-26, review in two weeks): the check moves to the latest change, and
# its "before" window stops at the previous change instead of mixing two prompts.
GATE2 = GATE + [("2026-11-02T15:00:00", *HOLD), ("2026-11-03T15:00:00", *APPROVED),
                ("2026-11-03T16:00:00", 0, "FILTERED_L6_REVIEW_UNAVAILABLE")]
TRADES2 = TRADES + [("2026-11-03T15:00:00", 700.0)]


def test_the_lock_labels_prompt_is_read_against_the_window_since_the_previous_change(tmp_path, monkeypatch):
    out = _run90(tmp_path, monkeypatch, GATE2, TRADES2, date(2026, 11, 5))
    assert len(out) == 1 and out[0][0] == "WARNING"
    # 10-01/10-02 sit before the 10-19 change and stay out; 10-20 and 10-21 are the before-window
    assert "2/2 (100%) ticker-days in the 14 days before 2026-11-02 vs 1/2 (50%) since" in out[0][1]
    assert "$1,000 (n=2) vs $700 (n=1)" in out[0][1]
    assert "Review 2026-12-07" in out[0][1] and "lock labels" in out[0][1]
    assert [s for s, _ in _run90(tmp_path, monkeypatch, GATE2, TRADES2, date(2026, 12, 8))] == ["INFO"]   # after the 12-07 review


# 2026-12-10 (T7 of the 12-12 order): an approval execution refused leaves the ticker unheld and uncooled, so L6 REVIEW
# approves it again every cycle (VTR 11-04, SPG 11-17: six rows each); the share counts the ticker-day's first decision.
REPEAT = [("2026-11-04T14:53:00", 1, "FILTERED_L2_RISK_SECTOR_CAP", "VTR")] + \
         [(f"2026-11-04T{h}:13:00", 1, "FILTERED_L2_RISK_SECTOR_CAP", "VTR") for h in (15, 16, 17, 18, 19)] + \
         [("2026-11-05T15:00:00", 0, "FILTERED_L6_REVIEW_CLAUDE", "AAA"), ("2026-11-06T15:00:00", 1, "TRADE_EXECUTED", "BBB")]


def test_the_share_counts_ticker_days_and_names_the_repeated_approvals(tmp_path, monkeypatch):
    out = _run90(tmp_path, monkeypatch, GATE2 + REPEAT, TRADES2, date(2026, 11, 7))
    text = out[0][1]
    assert "vs 3/5 (60%) since (first decision of each ticker-day; rows 2/2 (100%) vs 8/10 (80%))" in text
    assert "5 L6 call(s) on 1 ticker-day(s) whose approval execution refused" in text


# R124 a, addition 3 (2026-11-21): pre-rotation candidates ran L3-L6 past a failed L1 rule until phase 4a M5, so an
# approval can sit on a row L1 had already stopped (SPG 2026-11-17, exit cooloff on a win). It is not Claude's
# approval of a candidate that could enter, and is not counted; an approval execution refused still is.
EARLIER = [(f"2026-11-17T1{m}:08:00", 1, "FILTERED_L1_ELIGIBILITY_EXIT_COOLOFF_WIN", "SPG") for m in range(6)] + \
          [("2026-11-18T15:00:00", 1, "FILTERED_L1_ELIGIBILITY_NOTIONAL_TOO_SMALL", "NVR")]


def test_an_approval_on_a_row_an_earlier_rule_stopped_is_not_counted(tmp_path, monkeypatch):
    out = _run90(tmp_path, monkeypatch, GATE2 + EARLIER, TRADES2, date(2026, 11, 19))
    text = out[0][1]
    assert "vs 2/3 (67%) since" in text                                # 11-02 hold, 11-03 approval, NVR's approval
    assert "approvals on rows an earlier rule stopped, not counted (R124 a): 6" in text
