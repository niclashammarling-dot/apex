"""R176 a's definition role (built 2026-12-14): data/tickers.json is the only sector roster and config.SECTORS is gone.
The AST guard R172 a allows when needed: four of the six dead imports sat in research scripts no test imports, so a
removal alone would have surfaced their ImportError only at the next manual run. Parent control: on the parent the
guard lists the 11 import sites and the config.py assignment, and CHECKs 5/43 read config.py's text (measured 12-14).
Prep: vault raw/notes/2026-12/2026-12-08-apex-r176-definition-role-prep.md."""
import ast
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _offenders() -> list[str]:
    files = subprocess.run(["git", "ls-files", "*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    out = []
    for rel in files:
        if rel == "tests/test_r176_no_config_sectors.py":
            continue
        src = (ROOT / rel).read_text(errors="ignore")
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for n in ast.walk(tree):
            if isinstance(n, ast.ImportFrom) and (n.module or "").endswith("config") and any(a.name == "SECTORS" for a in n.names):
                out.append(f"{rel}:{n.lineno} imports SECTORS from {n.module}")
            elif isinstance(n, ast.Attribute) and n.attr == "SECTORS" and isinstance(n.value, ast.Name) and n.value.id == "config":
                out.append(f"{rel}:{n.lineno} reads config.SECTORS")
            elif (rel == "backend/config.py" and isinstance(n, ast.Assign)
                  and any(isinstance(t, ast.Name) and t.id == "SECTORS" for t in n.targets)):
                out.append(f"{rel}:{n.lineno} defines SECTORS")
            elif rel.startswith("audit/") and isinstance(n, ast.Call) and any(
                    isinstance(a, ast.Constant) and isinstance(a.value, str) and "SECTORS" in a.value
                    and ("=" in a.value or "\\s" in a.value) for a in n.args):
                out.append(f"{rel}:{n.lineno} reads config.py's SECTORS text")   # .find("SECTORS = {"), re.search(r"SECTORS\s*=")
    return out


def test_no_reader_or_definition_of_config_sectors_remains():
    assert _offenders() == []


def test_the_roster_is_the_definition():
    import backend.config as config
    from backend.ticker_config import get_sectors
    assert not hasattr(config, "SECTORS")
    roster = get_sectors()
    assert {"Semiconductors", "Defense", "Homebuilders", "Transportation"} <= set(roster)
