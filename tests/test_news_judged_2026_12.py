"""S55, links 1 and 2 (backend/backtest/news_judged_2026_12.py; vault 2026-12-25-apex-s55-… preregistration): sources, and the direction of news."""
import json
import sys
import types

import numpy as np
import pandas as pd
import pytest

from backend.backtest import news_judged_2026_12 as nj

DAYS = [d.date().isoformat() for d in pd.bdate_range("2026-05-01", "2026-12-24")]


class _Pace:
    def wait(self):
        pass


def _q(t, name):
    return {"ticker": t, "question": f"Today is 2026-12-25.\nSentiment evaluation for {name} ({t}).\n"}


def test_a_source_counts_when_it_gives_nine_names_of_ten_something_about_themselves():
    asked = [_q("AAPL", "Apple Inc."), _q("LOW", "Lowe's Companies, Inc.")]
    good = {"AAPL": [("2026-12-20", "Apple opens a plant"), ("2026-12-01", "Musk tops a list")], "LOW": [("2026-12-23", "Lowe’s cuts prices")]}
    poor = {"AAPL": [("2026-12-23", "Musk tops a list")], "LOW": None}
    r = nj.sources(asked, {"good": good.get, "poor": poor.get}, "2026-12-24")
    assert r["into the question"] == ["good", "together"] and r["good"] == {
        "names asked": 2, "answered": 2, "with something about themselves": 2, "titles, the middle name": 1.5, "about the company, the middle name": 1, "about the company, of 100 titles": 67, "days since the newest, the middle name": 2.5}
    assert r["poor"]["answered"] == 1 and r["poor"]["with something about themselves"] == 0 and r["poor"]["days since the newest, the middle name"] is None
    assert nj.told("What GE did", "General Electric Company", "GE") and not nj.told("A general rise", "General Electric Company", "GE") and nj.a_source({"X": None}, {"X": "X"}, "2026-12-24")["about the company, of 100 titles"] is None


def _world():
    """Twenty names; good news lifts a share two points on the session that answers, bad news takes them."""
    rng = np.random.default_rng(1)
    names = [f"N{n:02d}" for n in range(20)]
    move = pd.DataFrame(rng.normal(0, 0.005, (len(DAYS), 21)), index=DAYS, columns=[*names, "SPY"])
    news = []
    for k in range(5, 150):
        for t in names[k % 4::4]:
            good = bool(rng.random() < 0.5)
            move.loc[DAYS[k], t] += 0.02 if good else -0.02
            late = k % 2                                                              # told after the close the evening before
            news.append({"id": len(news), "at": f"{DAYS[k - 1]}T21:30:00Z" if late else f"{DAYS[k]}T15:00:00Z", "symbols": t, "source": "fiscal.ai", "title": f"{t} {'wins an order' if good else 'cuts its outlook'}", "said": ".", "url": ""})
    bars = (100 * (1 + move).cumprod()).stack().rename("close").reset_index().set_axis(["date", "ticker", "close"], axis=1)
    return names, pd.DataFrame([*news, {**news[0], "id": 9999, "symbols": "N00,N01"}]), bars


def test_a_judge_is_held_against_the_session_that_answered(tmp_path):
    names, news, bars = _world()
    d = nj.draw(news, bars, names, 500)
    assert len(d) == 500 and not d.duplicated(["ticker", "session"]).any() and 9999 not in set(d["id"]) and d["session"].max() <= nj.LAST_DRAWN
    d.to_parquet(tmp_path / "drawn.parquet", index=False)
    company = {t: t for t in names}
    nj.judge(tmp_path / "judged_words.jsonl", d, company, None, print)
    asked = []

    def guess(q):
        asked.append(q)
        n = q.count("\n") - 3
        return json.dumps({str(k): 0 if k == 1 else 9 if k == 2 else 1 for k in range(1, n + 1)}), {"model": "m", "in": 10, "out": 5, "usd": 0.001}
    nj.judge(tmp_path / "judged_grok.jsonl", d, company, guess, lambda m: None)
    nj.judge(tmp_path / "judged_grok.jsonl", d, company, guess, lambda m: None)
    assert len(asked) == 20 and asked[0].startswith(nj.TASK) and "2026" not in asked[0].removeprefix(nj.TASK)          # asked once, and told no day
    r = nj.read(tmp_path)
    w, g = r["judges"]["words"], r["judges"]["grok"]
    assert w["moved its way, of 100"] > 97 and w["reads direction"] and w["ci95"][0] > 95 and 40 < w["by chance"] < 60 and w["by verdict"]["1"]["the day's move beyond SPY, points"] == pytest.approx(2, abs=0.3)
    assert not g["reads direction"] and g["judged"] == 480 and r["asked for"]["grok"] == {"in": 200.0, "out": 100.0, "usd": pytest.approx(0.02)} and set(r["same sign, of 100"]) == {"grok and words"}


def test_a_reply_without_a_verdict_leaves_none():
    assert nj.verdicts('so: {"1": 2, "2": "up", "3": -1}', 3) == [2, None, -1] and nj.verdicts("no", 2) == [None, None]
    assert nj.by_words("Nike cuts jobs", "A lawsuit.") == -1 and nj.by_words("Nike raises its dividend", "") == 1 and nj.by_words("Nike opens a door", "") == 0


def test_news_and_closes_are_fetched_a_page_at_a_time(tmp_path):
    asked = []

    def get(url, headers):
        asked.append(url)
        if "/news?" in url:
            n = 1 if "page_token=two" in url else 0
            return {"news": [{"id": n, "created_at": "2026-05-04T12:00:00Z", "symbols": ["A"], "source": "s", "headline": "h", "summary": "x", "url": "u"}], "next_page_token": None if n else "two"}
        return {"bars": {"A": [{"t": "2026-05-04T04:00:00Z", "c": 10.0}], "SPY": [{"t": "2026-05-04T04:00:00Z", "c": 500.0}]}, "next_page_token": None}
    nj.fetch(tmp_path, ["A", "B"], {}, get, lambda m: None)
    assert len(pd.read_parquet(tmp_path / "news.parquet")) == 2 and pd.read_parquet(tmp_path / "bars.parquet")["close"].tolist() == [10.0, 500.0] and "SPY" in asked[-1]


def test_the_two_models_are_asked_as_the_gate_asks_them(monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "a")
    sent = {}

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"model": "g", "choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 3, "completion_tokens": 2, "cost_in_usd_ticks": 10 ** 7}}
    import httpx
    monkeypatch.setattr(httpx, "post", lambda url, **k: sent.update(k["json"]) or Reply())
    assert nj.grok("q") == ("{}", {"model": "g", "in": 3, "out": 2, "usd": 0.001}) and sent["temperature"] == 0.1

    class Client:
        def __init__(self, api_key):
            self.messages = self

        def create(self, **k):
            sent.update(k)
            return types.SimpleNamespace(content=[types.SimpleNamespace(text="{}")], model="c", usage=types.SimpleNamespace(input_tokens=4, output_tokens=1))
    monkeypatch.setattr(sys.modules.get("anthropic") or __import__("anthropic"), "Anthropic", Client)
    assert nj.claude("q") == ("{}", {"model": "c", "in": 4, "out": 1}) and "sonnet" in sent["model"]


def test_the_command_goes_through_its_steps(tmp_path, monkeypatch):
    names, news, bars = _world()
    monkeypatch.setattr(nj.tk, "tables", lambda high: {"x": pd.DataFrame({"date": "2026-09-01", "symbol": names})})
    monkeypatch.setattr(nj, "fetch", lambda outdir, n, h, get, log: (news.to_parquet(outdir / "news.parquet", index=False), bars.to_parquet(outdir / "bars.parquet", index=False)))
    monkeypatch.setattr(nj.lp, "_keys", dict)
    monkeypatch.setattr(nj, "DRAWN", 100)
    monkeypatch.setattr(nj.draw, "__defaults__", (100,))
    got = {}
    monkeypatch.setattr(nj.archive, "write", lambda path, r, why: got.update({path.name: r}))
    (tmp_path / "pages.json").write_text(json.dumps({t: [t] for t in names}))
    for step in (["--fetch"], ["--draw"], ["--judge", "words"], ["--read"]):
        assert nj.main([str(tmp_path), "--high", str(tmp_path), *step]) == 0
    assert got["news_judged.json"]["drawn"] == 100 and got["news_judged.json"]["judges"]["words"]["reads direction"]
    (tmp_path / "q.jsonl").write_text(json.dumps(_q("NKE", "Nike, Inc.")) + "\n")
    monkeypatch.setattr("backend.data.fetcher_rss.dated_titles", lambda name, t: None if name == "yahoo" else ["2026-12-20 Nike sells shoes"])
    monkeypatch.setattr(nj, "_json", lambda url, headers: {"news": [{"created_at": "2026-12-23T10:00:00Z", "headline": "Nike hires"}]})
    assert nj.main([str(tmp_path), "--sources", str(tmp_path / "q.jsonl")]) == 0
    r = got["sources.json"]
    assert r["into the question"] == ["Alpaca (fiscal.ai)", "Seeking Alpha", "together"] and r["Yahoo Finance"]["answered"] == 0
    with pytest.raises(SystemExit):
        nj.main([str(tmp_path), "--fetch"])
