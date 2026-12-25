"""scripts/grok_forms_2026_12.py: the three forms of one question to Grok, and how their answers are counted (2026-12-25)."""
import json
import types
from datetime import date

import pytest

from backend.backtest import archive
from scripts import grok_forms_2026_12 as g

PROMPT = ("Sentiment evaluation for Disney (DIS).\n\nAlso search X/Twitter and live web for any breaking news, unusual social activity, or material catalysts about "
          "this ticker not captured above.\n\nSynthesize all signals — analyst positioning, market structure, pre-fetched RSS content (above), and your live X/Twitter "
          "search — into a sentiment assessment. conviction = cross-source alignment: assess whether analyst data, RSS (pre-fetched above), and X/Twitter are pointing in "
          "the same direction. low = conflicting signals, source-limited data, or X/Twitter contradicts analyst consensus.")


def test_the_honest_form_loses_the_search_and_gains_the_day():
    h = g.honest(PROMPT, date(2026, 12, 25))
    assert h.startswith("Today is 2026-12-25.\nSentiment evaluation for Disney") and "X/Twitter" not in h and "and pre-fetched RSS content (above) — into" in h
    assert "headlines and RSS (pre-fetched above) are pointing" in h and "or the news contradicts" in h
    assert g.searched(h).startswith(h) and "Search X" in g.searched(h)
    with pytest.raises(ValueError, match="not the one"):
        g.honest("another prompt", date(2026, 12, 25))


def test_both_apis_answers_are_read(monkeypatch):
    said = '{"score": 0.4, "conviction": "medium", "summary": "s"}'
    chat = {"model": "grok-4.3", "choices": [{"message": {"content": said}}], "usage": {"num_sources_used": 0, "cost_in_usd_ticks": 50_000_000}}
    resp = {"model": "grok-4.3", "output": [{"type": "reasoning"}, {"type": "message", "content": [{"text": f"Here: {said}"}]}], "usage": {"num_server_side_tools_used": 3}}
    assert g.answer_of(chat) == {"score": 0.4, "conviction": "medium", "summary": "s", "model": "grok-4.3", "sources": 0, "tools": None, "usd": 0.005}
    assert g.answer_of(resp)["tools"] == 3
    asked = []
    client = types.SimpleNamespace(post=lambda url, **k: asked.append((url, k["json"])) or types.SimpleNamespace(raise_for_status=lambda: None, json=lambda: resp if "responses" in url else chat))
    assert g.ask(client, "k", "today", "p")["score"] == 0.4 and "tools" not in asked[0][1]
    assert g.ask(client, "k", "searched", "p")["seconds"] >= 0 and [t["type"] for t in asked[1][1]["tools"]] == ["web_search", "x_search"]


def test_a_form_is_held_against_the_first_answer_of_today(tmp_path, capsys, monkeypatch):
    def row(form, n, score, conviction="high", t="DIS"):
        return {"ticker": t, "form": form, "n": n, "score": score, "conviction": conviction, "seconds": 7, "usd": 0.005}
    rows = [row("today", 0, 0.35), row("today", 1, 0.35), row("honest", 0, 0.25), {"ticker": "DIS", "form": "honest", "n": 1, "error": "503"}, row("searched", 0, 0.5, "low")]
    r = g.read(rows)
    assert r["today"]["against_today"] == {"pairs": 1, "mean_move": 0.0, "turned_live": 0, "turned_demo": 0}
    assert (r["honest"]["failed"], r["honest"]["pass_live"], r["honest"]["pass_demo"], r["honest"]["against_today"]["turned_demo"]) == (1, 1, 0, 1)
    assert r["searched"]["pass_live"] == 0 and r["searched"]["against_today"]["turned_live"] == 1
    (tmp_path / "o.jsonl").write_text("\n".join(json.dumps(x) for x in rows))
    kept = []
    monkeypatch.setattr(archive, "write", lambda path, result, why: kept.append((path.name, len(result["answers"]), why)))
    assert g.main([str(tmp_path / "o.jsonl"), "--read"]) == 0 and '"honest"' in capsys.readouterr().out
    assert kept == [("o.json", 5, g.WHY)]
