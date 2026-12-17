"""The backend refuses to start without the NYSE calendar (2026-12-17, Niclas: "jag tror på a, som du säger det ger
fel dagar"). Founding: 2026-11-24, sessions_after(11-25, 11-27) counted 2 under an interpreter without
pandas-market-calendars (NYSE: 1, Thanksgiving), with only a log WARNING."""
import ast
import builtins
from pathlib import Path

import pytest

from backend import market_calendar


def test_require_calendar_passes_with_the_package():
    market_calendar.require_calendar()


def test_require_calendar_refuses_without_the_package(monkeypatch):
    real_import = builtins.__import__

    def no_mcal(name, *a, **k):
        if name == "pandas_market_calendars":
            raise ModuleNotFoundError("No module named 'pandas_market_calendars'")
        return real_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", no_mcal)
    with pytest.raises(RuntimeError, match="refusing to start"):
        market_calendar.require_calendar()


def test_lifespan_calls_it_before_the_database_and_the_scheduler():
    # Read from source, not by running the lifespan (it would migrate production and start the scheduler).
    tree = ast.parse((Path(__file__).resolve().parent.parent / "backend/main.py").read_text())
    life = next(n for n in ast.walk(tree) if isinstance(n, ast.AsyncFunctionDef) and n.name == "lifespan")
    calls = [n.func.id for n in ast.walk(life) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
    assert "require_calendar" in calls and calls.index("require_calendar") < calls.index("init_db")
