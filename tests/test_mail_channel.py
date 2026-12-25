"""What the app says and where it sends it: the mails' texts, Slack, and the proof that the mail account takes its password (CHECK 116).

The proof was written into the audit state twice a day and read by nobody from 2026-11-07, when CHECK 73 was retired, to 2026-12-25."""
import json

import pytest

from backend import alerts

CFG = {"slack_url": "", "email_to": "to@x", "email_from": "from@x", "smtp_host": "h", "smtp_port": 587, "smtp_user": "u", "smtp_pass": "p"}


class Smtp:
    """smtplib.SMTP that writes down what is asked of it."""
    said: list = []
    refuse = False

    def __init__(self, host, port, timeout=None):
        type(self).said = [(host, port)]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self):
        self.said.append("ehlo")

    def starttls(self):
        self.said.append("tls")

    def login(self, user, password):
        if self.refuse:
            raise RuntimeError("535 Username and Password not accepted")
        self.said.append(("login", user, password))

    def sendmail(self, frm, to, text):
        self.said.append(("mail", frm, to, text))


@pytest.fixture
def smtp(monkeypatch):
    monkeypatch.setattr(alerts, "_cfg", lambda: dict(CFG))
    monkeypatch.setattr(alerts.smtplib, "SMTP", Smtp)
    monkeypatch.setattr(Smtp, "refuse", False)
    return Smtp


def test_the_account_is_logged_in_to_and_nothing_is_sent(smtp, monkeypatch):
    assert alerts.verify_email_channel() == (True, "SMTP login ok via h")                       # the account is not named: a public branch holds the text
    assert smtp.said == [("h", 587), "ehlo", "tls", ("login", "u", "p")]
    monkeypatch.setattr(smtp, "refuse", True)
    ok, why = alerts.verify_email_channel()
    assert ok is False and "535" in why
    monkeypatch.setattr(alerts, "_cfg", lambda: {**CFG, "smtp_pass": ""})
    assert alerts.verify_email_channel()[0] is False


def test_a_mail_account_that_refuses_is_a_critical_in_the_state(smtp, tmp_path, monkeypatch, capsys):
    import audit.publish_state as ps
    monkeypatch.setattr(ps, "STATE_FILE", tmp_path / "latest.json")

    def stamped():
        ps.STATE_FILE.write_text(json.dumps({"findings": [[65, "x", "WARNING", "w", "t"]], "evaluated": [65]}))
        ps.stamp_alert_channel()
        return json.loads(ps.STATE_FILE.read_text())
    p = stamped()
    assert p["alert_channel"]["ok"] is True and p["evaluated"] == [65, 116] and [f[0] for f in p["findings"]] == [65]
    monkeypatch.setattr(smtp, "refuse", True)
    p = stamped()
    n, name, level, where, text = p["findings"][-1]
    assert (n, name, level) == (116, "The mail can be sent", "CRITICAL") and "535" in text and "ALERT_SMTP_PASS" in text and p["evaluated"] == [65, 116]
    assert "DEAD" in capsys.readouterr().err
    monkeypatch.setattr(alerts, "verify_email_channel", lambda: (_ for _ in ()).throw(RuntimeError("broken")))
    assert stamped()["findings"][-1][0] == 116                                        # what cannot be asked is not taken for well


@pytest.fixture
def sent(monkeypatch):
    out = []
    monkeypatch.setattr(alerts, "_dispatch", lambda title, body: out.append((title, body)) or True)
    monkeypatch.setattr(alerts, "_mode_label", lambda: "PAPER")
    return out


def test_what_the_mails_say(sent):
    alerts.alert_trade_executed("RTX", "Defense", 1412.5, 178.0, 188.68, 163.76, "abc")
    alerts.alert_ticker_data_gap("HOLX", "Healthcare", 4, 12)
    alerts.alert_startup_catchup_failed("eod_regime", "KeyError('x')")
    assert [t for t, _ in sent] == ["[APEX PAPER] Trade Executed — RTX", "[APEX] Ticker Data Gap — HOLX", "[APEX PAPER] Startup catch-up failed — eod_regime"]
    trade, gap, catchup = (b for _, b in sent)
    assert "$178.00" in trade and "(+6.0%)" in trade and "(-8.0%)" in trade and "abc" in trade
    assert "4 consecutive" in gap and "12 rows" in gap and "KeyError('x')" in catchup and "restart retries" in catchup


def test_slack_says_whether_it_took_the_message(monkeypatch):
    import importlib.util

    import httpx
    spec = importlib.util.spec_from_file_location("alerts_real", alerts.__file__)      # conftest puts a stand-in for the sender in every test's place
    real = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real)
    asked = []

    def post(url, json, timeout):
        asked.append(json["text"])
        return httpx.Response(200 if url == "good" else 404, request=httpx.Request("POST", "http://x"))
    monkeypatch.setattr(real.httpx, "post", post)
    assert real._send_slack("good", "T", "B") is True and real._send_slack("bad", "T", "B") is False and asked == ["*T*\nB"] * 2
