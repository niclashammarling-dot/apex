"""One session of a rehearsal in a process of its own, as the host runs the server: python session.py CLONE INDEX (tests/rehearsal/rehearse.py starts it).

The scheduler's own jobs run by their own triggers on the rehearsal's clock, the broker's resting orders meet the prices between them, and every page the
server has is asked at the start, at noon and after the close. What the broker holds is carried to the next session in CLONE/rehearsal_broker.pkl.
"""
import json
import os
import pickle
import re
import sys
import traceback
from collections import Counter
from pathlib import Path

CLONE, INDEX = Path(sys.argv[1]).resolve(), int(sys.argv[2])
os.chdir(CLONE)
os.environ.update(ALPACA_API_KEY="sim", ALPACA_SECRET_KEY="sim", XAI_API_KEY="sim", ANTHROPIC_API_KEY="sim", LIVE_ENABLED="true", ALERT_EMAIL_TO="a@b.c",
                  ALERT_EMAIL_FROM="a@b.c", ALERT_SMTP_USER="u", ALERT_SMTP_PASS="p", ALPACA_BASE_URL="https://paper-api.alpaca.markets")
os.environ.pop("SLACK_WEBHOOK_URL", None)
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(CLONE), str(HERE)]
import world as W  # noqa: E402

pd, CLOCK, BROKER = W.pd, W.CLOCK, W.BROKER
DAY = W.SESSIONS[INDEX]


def T(h, m, s=0):
    """That time of the day, in New York."""
    return pd.Timestamp(DAY, tz=W.NY) + pd.Timedelta(hours=h, minutes=m, seconds=s)


CLOCK.set(T(8, 15, 7))                                     # as the host's window starts the server
from loguru import logger  # noqa: E402

LOG = []
logger.remove()
logger.add(lambda m: LOG.append((str(W.now_ny())[11:19], m.record["level"].name, m.record["name"], m.record["message"])), level="INFO")
import backend.db as db  # noqa: E402

assert str(db.DB_PATH).startswith(str(CLONE)), db.DB_PATH
import backend.main as main  # noqa: E402
import backend.scheduler as S  # noqa: E402

W.take_over(CLONE)
W.use_in_yahoo_bars()

RAISED, PAGES, BOOKS = [], [], []
main.app.state.scheduler_lock = object()


def run(name, fn, *a):
    try:
        return fn(*a)
    except Exception as e:
        RAISED.append((str(W.now_ny())[11:19], name, f"{type(e).__name__}: {e}", traceback.format_exc()[-1500:]))


def rows(q, *a):
    c = db.get_db()
    try:
        return [dict(r) for r in c.execute(q, a)]
    finally:
        c.close()


def pages(when):
    """Every page the server has, asked as the browser asks."""
    from fastapi.testclient import TestClient
    c = TestClient(main.app, raise_server_exceptions=False)
    n = 0
    for r in main.app.routes:
        if "GET" not in getattr(r, "methods", ()) or not (r.path.startswith("/api") or r.path == "/health"):
            continue
        for path in ([r.path] if "{" not in r.path else [re.sub(r"\{[^}]*\}", "RTX", r.path)]):
            x = c.get(path)
            n += 1
            bad = x.status_code not in (200,) and not path.startswith("/api/real")
            txt = x.text
            err = re.findall(r'"error":\s*"[^"]{1,200}"', txt) if x.status_code == 200 else []
            if bad or err:
                PAGES.append((when, path, x.status_code, err[:3] or txt[:300]))
    return n


# ── the start, as main.lifespan does it, without the backups ──
from backend.demo_config import ensure_config_exists as ensure_demo  # noqa: E402
from backend.live_config import ensure_config_exists as ensure_live  # noqa: E402
from backend.market_calendar import require_calendar  # noqa: E402

run("require_calendar", require_calendar)
run("init_db", lambda: db.init_db(allow_production=True))
run("ensure", lambda: (ensure_demo(), ensure_live()))
S.scheduler.start = lambda *a, **k: None
S.publish_audit_state = lambda: LOG.append((str(W.now_ny())[11:19], "INFO", "rehearsal", "the audit would run"))      # evening.py runs it
from backend import exception_census  # noqa: E402

if S.is_session_today("Initial sector poll"):
    run("first poll", S.poll_all_sectors, True)
exception_census.start()
run("start_scheduler", S.start_scheduler)
start_pages = pages("start")
jobs = {j.id: j for j in S.scheduler.get_jobs()}
now = W.now_ny().to_pydatetime()
due = {k: j.trigger.get_next_fire_time(None, now) for k, j in jobs.items()}
prev = T(9, 30)
END = T(16, 40)
gates, spent = Counter(), Counter()
asked_pages = set()
POSTS = [list(x) for x in W.SC.get("post", {}).get(str(INDEX), [])]
while True:
    for j in S.scheduler.get_jobs():
        if j.id not in jobs:
            jobs[j.id] = j
            due[j.id] = j.trigger.get_next_fire_time(None, W.now_ny().to_pydatetime())
    k = min((x for x in due if due[x] is not None), key=lambda x: due[x])
    t = pd.Timestamp(due[k]).tz_convert(W.NY)
    if t >= END:
        break
    if t > prev:
        W.tick(prev, t)
        prev = t
    CLOCK.set(t)
    j = jobs[k]
    before = len(LOG)
    r0 = W._real_mono()
    run(k, j.func, *j.args)
    spent[k] += W._real_mono() - r0
    gates[k] += 1
    due[k] = j.trigger.get_next_fire_time(due[k], max(due[k], W.now_ny().to_pydatetime()))
    if k in ("run_gate", "run_live_gate") and T(9, 30) <= t < T(16, 0):
        BOOKS.append((str(t)[11:16], k, len(rows("select 1 from trades where exited_at is null")), len(rows("select 1 from live_trades where exited_at is null")), round(BROKER.cash)))
    for x in list(POSTS):
        if t >= T(x[0], x[1]):                                      # somebody presses a button on the page
            POSTS.remove(x)
            from fastapi.testclient import TestClient
            y = TestClient(main.app, raise_server_exceptions=False).post(x[2], json=x[3], headers={main.CLIENT_HEADER: "dashboard"})
            print("POSTED", str(t)[11:16], x[2], x[3], y.status_code, y.text[:400])
    for h, m in ((12, 0),):
        if t >= T(h, m) and (h, m) not in asked_pages:
            asked_pages.add((h, m))
            pages(f"{h}:{m:02d}")
CLOSED = pages("after the close")
exception_census.flush()
exception_census.stop()

for th in __import__("threading").enumerate():
    if th.name.startswith("news-judged"):
        th.join(5)
BROKER.last_equity = BROKER.equity()
BROKER.curve.append((str(DAY), BROKER.last_equity))
import datetime as _d  # noqa: E402

_d.datetime, _d.date = W.real_dt, W.real_date
(CLONE / W.CARRIED).write_bytes(pickle.dumps((BROKER.cash, BROKER.pos, BROKER.orders, BROKER.acts, BROKER.last_equity, BROKER.curve)))
_d.datetime, _d.date = W.SimDT, W.SimDate

# ── what came of it ──
print(f"=== {DAY} jobs {dict(gates)} pages {start_pages}; asked Grok {len(W.QUESTIONS['grok'])}, Grok on the news {len(W.QUESTIONS['news'])}, Claude {len(W.QUESTIONS['claude'])}")
for r in RAISED:
    print("RAISED", r[0], r[1], r[2], "\n", r[3])
for p in PAGES:
    print("PAGE", p)
for a in W.ASKED_THE_NET[:5]:
    print("NET", a)
if W.CALLS.get("unknown"):
    print("UNKNOWN SYMBOLS", sorted(W.CALLS["unknown"]))
print("calls", {k: v for k, v in W.CALLS.items() if k != "unknown"})
norm = Counter()
first = {}
for at, lv, name, msg in LOG:
    if lv in ("WARNING", "ERROR", "CRITICAL"):
        key = (lv, name, re.sub(r"\b[A-Z][A-Z.-]{0,5}\b(?=[\]:,' ])", "T", re.sub(r"\d+(\.\d+)?", "#", msg.splitlines()[0]))[:150])
        norm[key] += 1
        first.setdefault(key, (at, msg.splitlines()[0][:260]))
for k, n in norm.most_common():
    print(f"LOG x{n} {k[0]} {k[1]} | first {first[k][0]}: {first[k][1]}")
print("MAILS", [(a[11:], s) for a, s, _ in W.QUESTIONS["mail"]])
print("BOOKS", BOOKS)
print("SECONDS", {k: round(v) for k, v in spent.most_common()})
(CLONE / f"rehearsal_{DAY}.json").write_text(json.dumps({"log": LOG, "mail": [(a, s, m.as_string()) for a, s, m in W.QUESTIONS["mail"]], "claude": W.QUESTIONS["claude"][:3], "grok": W.QUESTIONS["grok"][:2]}, default=str))
for tb, cols in (("trades", "id,ticker,sector,substr(timestamp,1,16) at,round(price,2) price,round(amount) amount,added_to,exit_reason,round(pnl,2) pnl,substr(exited_at,1,16) sold"),
                 ("live_trades", "id,ticker,sector,substr(timestamp,1,16) at,round(entry_price,2) price,round(notional) amount,qty,tp_price,sl_price,exit_reason,round(pnl,2) pnl,substr(exited_at,1,16) sold")):
    for r in rows(f"select {cols} from {tb} where timestamp >= ? or exited_at >= ? order by id", str(DAY), str(DAY)):
        print(tb, " ".join(f"{k}={v}" for k, v in r.items() if v is not None))
