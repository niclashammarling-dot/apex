"""backend/data/yahoo_bars.py: Yahoo's bars with a clock, in yf.download's frame and without its lock (2026-12-29, item 2 of that day's
order; the sites it lists were found on 2026-12-27, and that yf.download's lock outlives a caller's own clock on the day it was built)."""
import ast
import threading
import time
from pathlib import Path

import pandas as pd
import pytest
import yfinance as yf

from backend.data import yahoo_bars
from tests.conftest import YahooReachedInTest

REPO = Path(__file__).resolve().parent.parent


class Stand:
    """A Yahoo of made-up bars: HANG* answers when `let_go` is set, FAIL* raises, NONE* has no bars."""
    let_go = threading.Event()

    def __init__(self, name, *a, **k):
        self.name = name

    def history(self, interval="1d", **asked):
        if self.name.startswith("HANG"):
            Stand.let_go.wait(20)
        if self.name.startswith("FAIL"):
            raise RuntimeError("refused")
        if self.name.startswith("NONE"):
            return yf.utils.empty_df()
        level = float(sum(map(ord, self.name)))
        index = (pd.date_range("2026-12-28 09:30", periods=3, freq="5min", tz="America/New_York", name="Datetime") if interval == "5m"
                 else pd.DatetimeIndex(["2026-12-23", "2026-12-24", "2026-12-28"], tz="America/New_York", name="Date"))
        return pd.DataFrame({"Open": level, "High": level + 1, "Low": level - 1, "Close": [level, level + 0.5, level + 0.7], "Volume": 100}, index=index)


@pytest.fixture(autouse=True)
def stand(monkeypatch):
    import yfinance.multi
    Stand.let_go = threading.Event()
    monkeypatch.setattr(yf, "Ticker", Stand)
    monkeypatch.setattr(yfinance.multi, "Ticker", Stand)
    yield Stand
    Stand.let_go.set()


@pytest.fixture
def told():
    from loguru import logger
    seen: list[str] = []
    sink = logger.add(lambda m: seen.append(m.record["message"]), level="WARNING")
    yield seen
    logger.remove(sink)


def test_a_hang_ends_at_the_clock_and_the_next_question_is_answered():
    """The founding case, induced: with yf.download the second question waits for the first one's lock."""
    t = time.monotonic()
    with pytest.raises(TimeoutError, match="HANG within 0.3 s"):
        yahoo_bars.download("HANG", period="1d", bound_s=0.3)
    assert yahoo_bars.download("OK", period="1d", bound_s=5)["Close"]["OK"].notna().all()
    assert time.monotonic() - t < 4


def test_yf_download_still_holds_its_lock_through_a_callers_own_clock():
    """Why the module is there. When this fails yfinance has let go of its lock, and the module can be weighed again."""
    import yfinance.shared as shared
    t = threading.Thread(target=lambda: yf.download("HANG", period="1d", progress=False), daemon=True)
    t.start()
    t.join(0.3)
    assert t.is_alive() and shared._LOCK.locked()
    Stand.let_go.set()
    t.join(5)
    assert not t.is_alive() and not shared._LOCK.locked()


def test_a_name_that_hangs_is_left_empty_beside_those_that_answered(told):
    out = yahoo_bars.download(["AAA", "HANG", "BBB"], period="5d", bound_s=0.5)
    assert out["Close"][["AAA", "BBB"]].notna().all().all() and out["Close"]["HANG"].isna().all()
    assert any("1 of 3 names without an answer" in m and "HANG" in m for m in told)


def test_a_late_answer_lies_in_no_other_question(stand):
    with pytest.raises(TimeoutError):
        yahoo_bars.download("HANGA", period="1d", bound_s=0.2)
    stand.let_go.set()
    out = yahoo_bars.download(["AAA", "BBB"], period="1d")
    assert set(out.columns.get_level_values(1)) == {"AAA", "BBB"}


@pytest.mark.parametrize("names, asked", [
    ("AAA", {"period": "6mo"}), (["BBB", "AAA"], {"period": "8d"}), (["AAA", "BBB"], {"period": "60d", "group_by": "ticker"}),
    ("AAA", {"start": "2026-12-28", "interval": "5m"}), (["AAA", "BBB"], {"period": "5d", "interval": "5m"}), ("NONE", {"period": "1d"})])
def test_the_frame_is_yf_downloads_own(names, asked):
    """Eleven questions of the kinds the server asks were put to both on the real Yahoo on 2026-12-29: the same values in each."""
    theirs, ours = yf.download(names, progress=False, auto_adjust=True, **asked), yahoo_bars.download(names, **asked)
    pd.testing.assert_frame_equal(theirs, ours.reindex(columns=theirs.columns), check_freq=False)
    assert set(theirs.columns) == set(ours.columns) and theirs.columns.names == ours.columns.names


def test_a_name_that_fails_is_empty_and_told(told):
    out = yahoo_bars.download(["AAA", "FAIL"], period="5d")
    assert out["Close"]["AAA"].notna().all() and out["Close"]["FAIL"].isna().all()
    assert yahoo_bars.download("FAIL", period="5d").empty
    assert any("FAIL: RuntimeError: refused" in m for m in told)


def test_no_name_is_no_question():
    assert yahoo_bars.download([], period="5d").empty


def test_the_guards_refusal_reaches_the_caller(monkeypatch, _never_reach_yahoo):
    """A refusal raised in a thread and lost there was the forty minutes of 2026-12-16."""
    def refused(self, **k):
        raise YahooReachedInTest("refused")
    monkeypatch.setattr(Stand, "history", refused)
    with pytest.raises(YahooReachedInTest):
        yahoo_bars.download(["AAA", "BBB"], period="5d")


def _asks_yf_download(source: str) -> list[int]:
    return [n.lineno for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Attribute) and n.attr == "download"
            and isinstance(n.value, ast.Name) and n.value.id in ("yf", "yfinance")]


def test_nothing_the_server_runs_asks_by_yf_download():
    """One such call that hangs takes no question of yahoo_bars with it, but it waits without an end itself. The tests' own engines
    (backend/backtest) ask for years of bars in a process someone looks at, and keep it."""
    assert _asks_yf_download("import yfinance as yf\nyf.download('SPY')\npool.submit(yf.download, 'SPY')") == [2, 3]
    found = {str(p.relative_to(REPO)): at for p in (REPO / "backend").rglob("*.py") if "backtest" not in p.parts
             and (at := _asks_yf_download(p.read_text()))}
    assert found == {}
