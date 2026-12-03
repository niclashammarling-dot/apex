"""
Ratchet round 4 (R021, the Saturday 12-05 order's core 3, built early on 2026-12-03 by riktning, Niclas: "Ja, kärnpunkt 3
i dag"): five money-path functions from the baseline get a test and leave tests/coverage/unexercised.txt. The seams
were read at Thursday's probe 3 (vault raw/notes/2026-12/2026-12-02-apex-saturday-12-05-order.md).

  alerts.alert_position_unreconciled     a DB-open live position gone from the broker with no trail (live_trades_tracker:667)
  alerts.alert_gate_blocked              the live gate could not run (scheduler poll, gate runners)
  alerts.alert_regime_exits              the regime-exit batch summary, both books (live_trades_tracker:976, wallet:366)
  alerts.alert_data_quality_divergence   ledger and broker disagree, live entries halted (gate_runner_live)
  scheduler._get_regime_bayes            the regime model's singleton; every other test patches it away

The alerts run through the real _dispatch: the channel config and the mail sender are replaced here, so the test reads
what would have been sent and the runtime CRITICAL record it writes (a temp file), and nothing leaves the host.
"""
import json

import pytest

from backend import alerts, scheduler


@pytest.fixture
def mail(tmp_path, monkeypatch):
    """The real _dispatch with one configured mail channel whose sender records instead of sending."""
    sent = []
    monkeypatch.setattr(alerts, "_cfg", lambda: {
        "slack_url": "", "email_to": "to@test", "email_from": "from@test", "smtp_host": "smtp.test",
        "smtp_port": 587, "smtp_user": "u", "smtp_pass": "p"})
    monkeypatch.setattr(alerts, "_send_email",
                        lambda cfg, title, body, html_body=None: sent.append((title, body)) or True)
    monkeypatch.setattr(alerts, "_send_slack", lambda *a, **k: pytest.fail("Slack is not configured here"))
    monkeypatch.setattr(alerts, "_is_paper", lambda: True)
    monkeypatch.setattr(alerts, "RUNTIME_CRITICALS", tmp_path / "runtime_criticals.jsonl")
    return sent


def _ledger(tmp_path):
    p = tmp_path / "runtime_criticals.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []


# ── alerts.alert_position_unreconciled ─────────────────────────────────────────────────────────────────────────

def test_unreconciled_names_the_position_books_no_exit_and_enters_the_ledger(mail, tmp_path):
    alerts.alert_position_unreconciled("RR4A", 101.5, 3.0, "no sell fill since entry; no order; no activity")
    assert len(mail) == 1
    title, body = mail[0]
    assert title == "[APEX PAPER] UNRECONCILED — RR4A vanished with no trail"
    assert "RR4A: entry $101.50 x 3 shares is no longer held" in body
    assert "no sell fill since entry; no order; no activity" in body
    assert "No exit price has been booked" in body and "frozen as UNRECONCILED" in body
    led = _ledger(tmp_path)
    assert [(r["alert"], r["subject"]) for r in led] == [
        ("backend/alerts.py:alert_position_unreconciled", "RR4A vanished with no trail")]


# ── alerts.alert_gate_blocked ──────────────────────────────────────────────────────────────────────────────────

def test_gate_blocked_carries_the_reason_and_enters_the_ledger(mail, tmp_path):
    alerts.alert_gate_blocked("Sector poll returned 0 signals — Yahoo rate-limit or API outage")
    assert mail == [("[APEX PAPER] Gate Blocked",
                     "Live gate could not run: Sector poll returned 0 signals — Yahoo rate-limit or API outage")]
    assert [r["alert"] for r in _ledger(tmp_path)] == ["backend/alerts.py:alert_gate_blocked"]


# ── alerts.alert_regime_exits ──────────────────────────────────────────────────────────────────────────────────

def test_regime_exits_empty_batch_sends_nothing(mail, tmp_path):
    alerts.alert_regime_exits([], mode="LIVE")
    assert mail == [] and _ledger(tmp_path) == []


def test_regime_exits_summarises_the_batch_and_tolerates_missing_fields(mail, tmp_path):
    full = {"ticker": "XOM", "sector": "Energy", "pnl": -9.0, "pnl_pct": -0.045, "outcome": "LOSS",
            "sector_avg_score": 0.3124, "held_days": 12, "notional": 1234.4, "entry_price": 100.0, "exit_price": 95.5}
    bare = {"ticker": "O", "sector": "RealEstate", "pnl": 4.25, "pnl_pct": 0.021, "outcome": "WIN",
            "sector_avg_score": None, "held_days": None, "notional": None, "entry_price": None, "exit_price": 60.0}
    alerts.alert_regime_exits([full, bare], mode="LIVE")
    assert len(mail) == 1
    title, body = mail[0]
    assert title == "[APEX LIVE] Regime Exit — 2 position(s) closed"
    assert "Trigger: sector dropped below leaderboard cutoff" in body
    assert "XOM    Energy           held 12d   notional $1,234" in body
    assert "entry $100.00 → exit $95.50" in body
    assert "P&L: $-9.00 (-4.5%)  LOSS  sector avg_score=0.312" in body
    assert "O      RealEstate       held ?     notional ?" in body
    assert "P&L: +$4.25 (+2.1%)  WIN\n" in body                   # no score, no price line text for a missing entry
    assert body.count("→") == 1
    assert body.endswith("Net P&L: $-4.75")
    assert _ledger(tmp_path) == []                                 # an event, not a ledger item


# ── alerts.alert_data_quality_divergence ───────────────────────────────────────────────────────────────────────

def test_divergence_with_both_numbers_lists_each_ticker_and_its_evidence(mail, tmp_path):
    alerts.alert_data_quality_divergence(-978.0, 0.0, ["HON"],
                                         {"HON": "no sell fill since entry", "DE": "sell fill 15:02 ET"})
    assert len(mail) == 1
    title, body = mail[0]
    assert title == "[APEX PAPER] Ledger/Broker Disagreement — Live Entries Halted"
    assert "Broker day P&L $-978.00, APEX ledger reconstruction $0.00 — difference $-978.00." in body
    assert "  HON: OPEN in ledger, absent from broker positions; no sell fill since entry" in body
    assert "  DE: absent from broker positions, explained — sell fill 15:02 ET" in body
    assert "New live entries are skipped while the two disagree" in body
    assert [r["alert"] for r in _ledger(tmp_path)] == ["backend/alerts.py:alert_data_quality_divergence"]


def test_divergence_without_a_reconstruction_says_it_could_not_be_checked(mail):
    alerts.alert_data_quality_divergence(12.5, None, ["LLY"])
    _, body = mail[0]
    assert "reconstruction could not be computed this cycle" in body
    assert "broker day P&L ($12.50) could not be checked against the ledger" in body
    assert "  LLY: OPEN in ledger, absent from broker positions; fill lookup not run" in body
    assert "difference" not in body


# ── scheduler._get_regime_bayes ────────────────────────────────────────────────────────────────────────────────

def test_regime_bayes_singleton_is_built_once_from_the_sectors_and_reads_persisted_posteriors(monkeypatch):
    import backend.db as db
    from backend.ticker_config import get_sectors
    monkeypatch.setattr(scheduler, "_regime_bayes", None)           # restored to the suite's value afterwards
    monkeypatch.setattr(db, "get_sector_posteriors", lambda: {"Energy": 0.42})
    sectors = get_sectors()
    rb = scheduler._get_regime_bayes()
    assert rb._persisted is True                                   # the persisted model, not a step-only one
    assert set(rb.sectors_cfg) == set(sectors)
    assert rb.sector_etf_map == {s: cfg["etf"] for s, cfg in sectors.items()}
    uniform = 1.0 / len(sectors)
    assert rb._posteriors["Energy"] == 0.42                        # the DB read reached the model
    assert all(v == uniform for s, v in rb._posteriors.items() if s != "Energy")
    assert scheduler._get_regime_bayes() is rb                     # the singleton: one instance per process
