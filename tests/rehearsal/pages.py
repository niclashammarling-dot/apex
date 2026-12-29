"""Every name the page reads that no answer of the server holds: python pages.py CLONE 'YYYY-MM-DDTHH:MM' (New York). A name listed here is a field that is
only there at times (a halt's, a bundle's, a backtest's), or one the server no longer gives: each is looked up."""
import os
import re
import sys
from pathlib import Path

CLONE = Path(sys.argv[1]).resolve()
os.chdir(CLONE)
os.environ.update(ALPACA_API_KEY="sim", ALPACA_SECRET_KEY="sim", XAI_API_KEY="sim", ANTHROPIC_API_KEY="sim", LIVE_ENABLED="true")
sys.path[:0] = [str(CLONE), str(Path(__file__).resolve().parent)]
import world as W  # noqa: E402

W.CLOCK.set(W.pd.Timestamp(sys.argv[2], tz=W.NY))
W.take_over(CLONE)
from fastapi.testclient import TestClient  # noqa: E402
from loguru import logger  # noqa: E402

logger.remove()
import backend.db as db  # noqa: E402

assert str(db.DB_PATH).startswith(str(CLONE)), db.DB_PATH
db.init_db(allow_production=True)
import backend.main as main  # noqa: E402

W.use_in_yahoo_bars()

held: set[str] = set()


def keys(x) -> None:
    if isinstance(x, dict):
        held.update(map(str, x))
        x = list(x.values())
    for v in x if isinstance(x, list) else ():
        keys(v)


client, silent = TestClient(main.app, raise_server_exceptions=False), []
for r in main.app.routes:
    if "GET" in getattr(r, "methods", ()) and r.path.startswith("/api"):
        a = client.get(re.sub(r"\{[^}]*\}", "RTX", r.path))
        if a.status_code == 200:
            keys(a.json())
        else:
            silent.append(f"{r.path} {a.status_code}")
read: dict[str, set[str]] = {}
for f in (CLONE / "frontend/src").rglob("*.js*"):
    if "__tests__" not in f.parts:
        code = re.sub(r"/\*.*?\*/", "", re.sub(r"(^|\s)//[^\n]*", r"\1", f.read_text(encoding="utf-8")), flags=re.S)
        for m in re.finditer(r"\.([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b", code):
            read.setdefault(m[1], set()).add(f.name)
print("answered with no page:", ", ".join(silent) or "none")
for k in sorted(read.keys() - held):
    print(k, ", ".join(sorted(read[k])))
