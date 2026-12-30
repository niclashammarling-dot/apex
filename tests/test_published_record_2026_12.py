"""published_record_2026_12: French's tables read by the month, the two largest classes, by the decade."""
import json
import zipfile

import pytest

from backend.backtest import published_record_2026_12 as pr


def _zip(path, other, months):
    """A table as the library writes it: words, the monthly part, an empty row, and a yearly part that must not be read."""
    corners = {(1, 1): f"SMALL Lo{other}", (1, 5): f"SMALL Hi{other}", (5, 1): f"BIG Lo{other}", (5, 5): f"BIG Hi{other}"}
    head = "," + ",".join(corners.get((s, k), f"ME{s} {other}{k}") for s in range(1, 6) for k in range(1, 6))
    rows = [f"{m},  " + ",  ".join(f"{v(s, k):.2f}" for s in range(1, 6) for k in range(1, 6)) for m, v in months.items()]
    text = "\r\n".join(["This file was created by hand", "", f"  {pr.MONTHLY}", head, *rows, "", "  Average Value Weighted Returns -- Annual", head, "1999, " + ", ".join(["77"] * 25), ""])
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("table.csv", text)
    return path


def test_a_months_side_is_the_two_largest_classes_ends(tmp_path):
    t = pr.monthly(_zip(tmp_path / "a.zip", "PRIOR", {"199912": lambda s, k: 10 * s + k, "200001": lambda s, k: -99.99 if s == 5 and k == 1 else s * k}))
    assert t.index.tolist() == ["1999-12", "2000-01"] and t.loc["1999-12", "ME5 PRIOR1"] == 51 and t.loc["1999-12", "ME1 PRIOR5"] == 15
    x = pr.side(t, "PRIOR5", "PRIOR1")
    assert x["1999-12"] == 4 and x["2000-01"] == pytest.approx((20 + 25) / 2 - 4)                 # a class without shares does not count as -99


def test_months_that_touch_the_unread_quarter_are_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(pr.unread, "until", lambda: "2026-12-27")
    t = pr.monthly(_zip(tmp_path / "a.zip", "VAR", {"202611": lambda s, k: 1.0, "202612": lambda s, k: 2.0, "202701": lambda s, k: 3.0}))
    assert t.index.tolist() == ["2026-11"] and "ME4 VAR1" in t


def test_the_whole_run_tells_each_side_by_the_decade(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pr.archive, "producer", lambda why, *a, **k: {"commit": "c", "why": why})
    months = [f"{y}{m:02d}" for y in (2008, 2009, 2017, 2018) for m in range(1, 13)]
    for f, over, _ in pr.SIDES.values():
        _zip(tmp_path / f, over[:-1], {m: lambda s, k, i=i, up=int(over[-1]): (0.5 + 0.1 * (i % 2)) * (k == up) for i, m in enumerate(months)})
    assert pr.main([str(tmp_path / "out"), "--files", str(tmp_path)]) == 0
    got = json.loads((tmp_path / "out" / "published.json").read_text())["per cent a month"]
    assert set(got) == set(pr.SIDES) and all(set(x) == {"2000s", "2010s", "all", "since 2017"} for x in got.values())
    assert all(x["2000s"]["a month"] == pytest.approx(0.55) and x["all"]["months"] == 48 and x["since 2017"]["months"] == 24 and x["all"]["t"] > 10 for x in got.values())
    assert "the calm less the restless" in capsys.readouterr().out
