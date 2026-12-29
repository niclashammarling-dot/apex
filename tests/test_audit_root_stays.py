"""The audit's modules are loaded before any test: one loaded for the first time while a test holds another root kept that root for every test
after it (2026-12-29: the roster checks said tickers.json was missing in one deal of the tests and not in another)."""
import sys
from pathlib import Path


def test_every_check_module_was_loaded_under_the_real_root():
    root = Path(__file__).resolve().parents[1]
    for f in sorted((root / "audit").glob("checks_*.py")):
        module = sys.modules.get(f"audit.{f.stem}")
        assert module is not None, f"tests/conftest.py does not load audit.{f.stem}"
        assert module.REPO == root, f"audit.{f.stem} was loaded while a test held another root"
