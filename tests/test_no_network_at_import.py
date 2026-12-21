"""A test module that reaches Yahoo at import fails collection (conftest pytest_collection, 2026-12-21; founding case
tests/test_wallet.py until 016b757). The planted module lives under tests/ so the real conftest applies."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def _collect(body: str) -> subprocess.CompletedProcess:
    d = Path(tempfile.mkdtemp(prefix="_planted_import_", dir=TESTS))
    try:
        (d / "test_planted.py").write_text(body)
        return subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", str(d)],
                              cwd=TESTS.parent, capture_output=True, text=True, timeout=120)
    finally:
        shutil.rmtree(d)


def test_a_module_that_fetches_yahoo_at_import_fails_collection():
    r = _collect("import curl_cffi.requests as cr\n"
                 "cr.Session().get('https://query1.finance.yahoo.com/v8/finance/chart/NVDA')\n"
                 "def test_x():\n    pass\n")
    assert r.returncode != 0
    assert "called Yahoo at import" in r.stdout + r.stderr


def test_a_module_without_a_fetch_collects():
    r = _collect("def test_x():\n    pass\n")
    assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]
