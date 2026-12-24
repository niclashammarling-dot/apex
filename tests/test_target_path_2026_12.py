"""M2 part 3 (backend/backtest/target_path_2026_12.py; vault 2026-12-24-apex-m2-part-2-… § Part 3): a trade followed on five-minute prices is sold
where live would sell it, and a lead that is only the model's is told from one that is not."""
import json

import numpy as np
import pandas as pd
import pytest

from backend.backtest import target_path_2026_12 as tp

DAYS = tp.sessions()
D0 = DAYS[10]


def _session(day, prices):
    """78 bars that walk through `prices`, each bar's high and low its own two ends."""
    walk = np.interp(np.linspace(0, len(prices) - 1, 79), range(len(prices)), prices)
    t = [f"{9 + (30 + 5 * k) // 60:02d}:{(30 + 5 * k) % 60:02d}" for k in range(78)]
    return [(f"{day} {t[k]}", walk[k], max(walk[k], walk[k + 1]), min(walk[k], walk[k + 1]), walk[k + 1]) for k in range(78)]


def _bars(*sessions):
    return [b for k, p in enumerate(sessions) for b in _session(DAYS[10 + k], p)]


def test_a_trade_that_dips_on_the_way_is_sold_there_and_one_that_does_not_reaches_further():
    rest = [[100.0, 100.0]] * 30
    straight = tp.followed(_bars([99, 100], [100, 111], *rest), D0, DAYS)
    assert straight[tp.SATURDAY] == (pytest.approx(0.06), "TP", 1) and straight[tp.PICK] == (pytest.approx(0.10), "TP", 1) and straight["12 %, 20 sessions"][1] == "TSL"
    dips = tp.followed(_bars([99, 100], [100, 107, 104, 112], *rest), D0, DAYS)
    assert dips[tp.SATURDAY][:2] == (pytest.approx(0.06), "TP") and dips[tp.PICK][1] == "TSL" and 0.05 < dips[tp.PICK][0] < 0.061           # the daily bar shows a high of 112 and a low of 100
    assert tp.followed(_bars([99, 100], [100, 91]), D0, DAYS)[tp.PICK] == (pytest.approx(-0.08, abs=0.001), "SL", 1)


def test_the_time_is_out_at_the_last_sessions_close():
    slow = tp.followed(_bars([99, 100], *[[100, 100 + 0.1 * k] for k in range(1, 26)]), D0, DAYS)
    assert slow[tp.SATURDAY] == (pytest.approx(0.025), "TIME", 25) and slow[tp.PICK] == (pytest.approx(0.02), "TIME", 20) and slow["10 %, 15 sessions"][2] == 15
    assert tp.followed(_bars([99, 100]), D0, DAYS) is None and tp.followed(_bars([99, 100], [100, 101])[40:], D0, DAYS) is None               # nothing after it; its own day not whole
    half = [b for b in _bars([99, 100], [100, 101]) if b[0][:10] != D0 or b[0][11:] <= "12:55"]
    assert tp.followed(half, D0, DAYS) is not None


def test_the_bars_are_asked_for_page_by_page_and_stored_a_part_at_a_time(tmp_path, monkeypatch):
    asked = []

    def page(symbol, start, end, token, headers, pace):
        asked.append((symbol, start[:10], end[:10], token))
        return {"bars": [{"t": f"{D0}T15:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2}, {"t": f"{D0}T02:00:00Z", "o": 1, "h": 2, "l": 1, "c": 2}], "next_page_token": None if token else "next"}
    got = tp.bars_of({"ticker": "BRK-B", "date": D0}, DAYS, {}, None, page)
    assert len(got) == 2 and asked == [("BRK.B", D0, DAYS[35], None), ("BRK.B", D0, DAYS[35], "next")]
    pd.DataFrame({"ticker": ["A"] * 3, "date": [D0] * 3, "sector": "S", "list": tp.OURS}).to_parquet(tmp_path / "picks.parquet", index=False)
    monkeypatch.setattr(tp, "PART", 2)
    monkeypatch.setattr(tp.lp, "_keys", dict)
    monkeypatch.setattr(tp, "bars_of", lambda r, *a: asked.append(1) or [(f"{D0} 09:30", 1.0, 1.0, 1.0, 1.0)])
    tp.run_fetch(tmp_path, 1, lambda m: None)
    n = len(asked)
    tp.run_fetch(tmp_path, 1, lambda m: None)
    assert len(asked) == n and pd.read_parquet(tmp_path / "bars_001.parquet")["trade"].tolist() == [2]


def test_the_draw_is_from_the_days_first_names_and_the_same_every_time(monkeypatch, tmp_path):
    (tmp_path / "direction.json").write_text(json.dumps({"B, the score chosen beforehand": {"weights": {}}}))
    d = pd.DataFrame([(x, f"N{n:02d}", "Energy", n < 0) for x in DAYS[:300] for n in range(40)], columns=["date", "ticker", "sector", "ours"])
    monkeypatch.setattr(tp.dr, "table", lambda *a, **k: (d.drop(columns="ours"), {}))
    monkeypatch.setattr(tp.wd, "everybody", lambda *a: (d, {}))
    monkeypatch.setattr(tp.ia, "order_place", lambda t, w: t["ticker"].str[1:].astype(float))
    p = tp.draw(tmp_path, tmp_path)
    assert len(p) == 2 * tp.TRADES and p["ticker"].min() == "N25" and p.equals(tp.draw(tmp_path, tmp_path)) and not p.duplicated(["list", "ticker", "date"]).any()


def _found(lead, noise=0.02, seed=1):
    rng = np.random.default_rng(seed)
    base = rng.normal(0.005, 0.05, 2000)
    return pd.DataFrame([(n, k, base[n] + (0 if k == tp.SATURDAY else lead + rng.normal(0, noise)), "TP" if n % 2 else "SL", 9) for n in range(2000) for k in tp.FORMS], columns=["trade", "form", "pnl", "reason", "hold"])


def test_a_lead_that_is_the_models_alone_is_not_put_to_anybody(tmp_path, monkeypatch):
    pd.DataFrame({"ticker": "A", "date": [DAYS[k] for k in range(2000)], "sector": "S", "list": [tp.OURS, tp.INDEX] * 1000}).to_parquet(tmp_path / "picks.parquet", index=False)
    _found(0.004).to_parquet(tmp_path / "model.parquet", index=False)
    for lead, said in ((0.003, "put to him"), (0.0015, "ahead by less than half of the model's lead: the model is mended and the books run again"), (-0.003, "the find was the model's: discarded")):
        monkeypatch.setattr(tp, "real", lambda outdir, lead=lead: _found(lead, 0.005, 2))
        r = tp.read(tmp_path)
        assert r["the answer"] == said and r["followed"] == 2000 and r["both lists"]["by the daily model"][tp.PICK]["gain a trade"] == pytest.approx(0.004, abs=0.002)
    t = r["what the model let through"][tp.PICK]
    assert t["reached the target by the model"] == 1000 and t["on real prices"] == 1.0 and set(r[tp.INDEX]["on real prices"]) == set(tp.FORMS) - {tp.SATURDAY}


def test_the_real_trades_are_read_from_the_stored_bars(tmp_path):
    pd.DataFrame({"ticker": ["A", "B"], "date": [D0, D0], "sector": "S", "list": tp.OURS}).to_parquet(tmp_path / "picks.parquet", index=False)
    b = _bars([99, 100], [100, 111], *[[100, 100]] * 26)
    pd.DataFrame([(0, *x) for x in b] + [(1, *x) for x in b[:5]], columns=["trade", "at", "open", "high", "low", "close"]).to_parquet(tmp_path / "bars_000.parquet", index=False)
    got = tp.real(tmp_path)
    assert set(got["trade"]) == {0} and len(got) == len(tp.FORMS) and got.set_index("form").loc[tp.PICK, "reason"] == "TP"
    with pytest.raises(SystemExit):
        tp.main([str(tmp_path), "--model"])
