import json
import math
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from backend.code_identity import identity_line, read_code_identity
from backend.db import init_db
from backend.routers.live_router import router as live_router
from backend.routers.real_router import router as real_router
from backend.routers.signals_router import router as signals_router
from backend.scheduler import is_session_today, poll_all_sectors, scheduler, start_scheduler


def _sanitize(obj: Any) -> Any:
    """Replace float NaN/Inf with None so json.dumps never raises ValueError."""
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return None
    if isinstance(obj, dict):
        return {k: _sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_sanitize(v) for v in obj]
    return obj


class _NaNSafeResponse(JSONResponse):
    def render(self, content: Any) -> bytes:
        return json.dumps(_sanitize(content), allow_nan=False).encode("utf-8")

# ── Logging ───────────────────────────────────────────────────────────────────
# Stdout sink is provided by loguru by default.
# Add a rotating file sink so logs survive process restarts.

# APEX_LOG_DIR overrides the directory; tests/conftest.py points it at the
# test temp dir. Found 2026-09-26: any test importing backend.main attached this
# sink to the production logs/, so suite runs wrote "Scheduler started" and
# "EOD regime missed … running" lines into apex_<date>.log — the file the halt
# track record and scheduler-start counts are read from. Test-written halt lines
# were kept out only by collection order. Set before import: the sink is added
# at module load.
_LOG_DIR = Path(os.environ.get("APEX_LOG_DIR") or Path(__file__).parent.parent / "logs")
_LOG_DIR.mkdir(parents=True, exist_ok=True)

logger.add(
    _LOG_DIR / "apex_{time:YYYY-MM-DD}.log",
    rotation="00:00",       # new file each midnight
    # Inert in production (2026-10-16): loguru applies retention only on an in-process
    # rotation, and the launched backend never runs across midnight. The retention that
    # runs is scripts/prune_logs.py, called by scripts/market_window.sh at launch
    # (KEEP_DAYS 90 since 2026-10-22; kept equal here so the two never read differently).
    retention="90 days",
    level="INFO",
    format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | {name}:{function}:{line} - {message}",
)


# ── App ───────────────────────────────────────────────────────────────────────

SCHEDULER_LOCK = Path(__file__).parent.parent / "data" / "scheduler.lock"

# Read once, at import: the code this process loaded, not what the checkout
# says later (backend/code_identity.py).
CODE_IDENTITY = read_code_identity()


def _acquire_scheduler_lock():
    """Exclusive flock on data/scheduler.lock, or None if another process holds it.
    The handle must stay referenced for the life of the process (the OS releases
    the lock when it closes — including on a uvicorn --reload restart)."""
    import fcntl
    SCHEDULER_LOCK.parent.mkdir(parents=True, exist_ok=True)
    fh = open(SCHEDULER_LOCK, "w")  # noqa: SIM115 — held for the process lifetime on purpose
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    fh.write(str(os.getpid()))
    fh.flush()
    return fh

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("APEX backend starting…")
    logger.info(identity_line(CODE_IDENTITY))
    from backend.market_calendar import require_calendar
    require_calendar()   # 2026-12-17: no serving process on the weekday fallback (market_calendar.require_calendar)
    init_db(allow_production=True)   # the one caller that migrates production (OT-apex-113)
    from backend.demo_config import ensure_config_exists as ensure_demo
    from backend.live_config import ensure_config_exists as ensure_live
    ensure_demo()
    ensure_live()
    # The scheduler is the launcher's role, never a default. Every backend
    # instance used to run the full job set (gate, exits, EOD regime,
    # collect_pcr, publish_audit_state); on 2026-09-21 a --reload dev instance
    # on :8001 started "for viewing" placed three live bracket orders (MU,
    # QCOM, ANET) from its own phase-shifted cycles. A first fix made the
    # API-only role opt-in (APEX_NO_SCHEDULER=1) — a default that trades.
    # Now: only a process started with APEX_SERVE=1 (scripts/market_window.sh,
    # scripts/eod_window.sh) may schedule, and only under an exclusive lock on
    # data/scheduler.lock; everything else — dev instances, ad-hoc scripts,
    # tests — serves the API and says so. Niclas, 2026-09-22: "the dev
    # instance should never trade, since it's essentially the developer and
    # not the production."
    app.state.scheduler_lock = None
    if os.environ.get("APEX_SERVE") != "1":
        logger.warning("APEX_SERVE not set — API only, no initial poll, no scheduled jobs "
                       "(the launcher scripts set it; a dev instance never schedules)")
    elif (lock := _acquire_scheduler_lock()) is None:
        logger.warning("APEX_SERVE=1 but the scheduler lock is held by another instance — API only")
    else:
        app.state.scheduler_lock = lock
        try:
            from backend.db_backup import backup_once
            backup_once()
        except Exception as e:
            logger.warning(f"DB backup failed (non-fatal; CHECK 95 reads its age): {e!r}")
        try:
            from backend.db_backup import offhost_copy
            offhost_copy()
        except Exception as e:
            logger.warning(f"Off-host backup copy failed (non-fatal; CHECK 95 reads its age): {e!r}")
        # force=True skips the hours check (a 08:15 ET start polls pre-open);
        # it must not skip the session check — 2026-09-07 Labor Day row.
        if is_session_today("Initial sector poll"):
            logger.info("Running initial sector poll…")
            try:
                poll_all_sectors(force=True)
            except Exception as e:
                logger.warning(f"Initial poll failed (non-fatal): {e}")
        start_scheduler()
        # Handled-exception census (2026-12-18): the serving process only; CHECK 108 reads its rows.
        from backend import exception_census
        if exception_census.start():
            scheduler.add_job(exception_census.flush, "interval", minutes=10, id="exception_census_flush",
                              replace_existing=True)
    yield
    from backend import exception_census as _census
    if app.state.scheduler_lock is not None:
        _census.flush()
        _census.stop()
    if scheduler.running:
        scheduler.shutdown(wait=False)
    if app.state.scheduler_lock is not None:
        app.state.scheduler_lock.close()
    logger.info("APEX backend stopped")


app = FastAPI(title="APEX", version="1.0", lifespan=lifespan,
              default_response_class=_NaNSafeResponse)
# The serving code's identity for routes that record it (the M4 reset, R174 a): routers cannot import backend.main.
app.state.code_identity = CODE_IDENTITY

# Read CORS origins from the environment so production deployments don't need
# to modify source code. Falls back to the standard local dev addresses.
_cors_origins_raw = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:5173,http://localhost:3000",
)
_cors_origins = [o.strip() for o in _cors_origins_raw.split(",") if o.strip()]

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Finding 3 (2026-10-07 review, built 2026-10-31): mutating routes require a custom header. Several take no
# body or only query params (/api/live/config/promote, /api/live/gate/run, /api/tickers/{sector}/add …), so
# without it they are CORS "simple requests" that any page open in the desk browser can send; CORS blocks
# reading the answer, not the request. A custom header forces a preflight, which only _cors_origins pass.
# The dashboard adds it to every non-GET /api call (frontend/src/main.jsx).
CLIENT_HEADER = "X-APEX-Client"
MUTATING = {"POST", "PUT", "PATCH", "DELETE"}


@app.middleware("http")
async def require_client_header(request, call_next):
    if request.method in MUTATING and request.url.path.startswith("/api") \
            and request.headers.get(CLIENT_HEADER) != "dashboard":
        return JSONResponse({"detail": f"{request.method} {request.url.path} needs the {CLIENT_HEADER} header"},
                            status_code=403)
    return await call_next(request)


app.include_router(signals_router)
app.include_router(live_router)
app.include_router(real_router)


@app.get("/health")
def health():
    """Health check — also reports scheduler status."""
    from backend.scheduler import scheduler as _sched
    jobs = [
        {"id": j.id, "next_run": str(j.next_run_time)}
        for j in _sched.get_jobs()
    ]
    return {"status": "ok", "scheduler_jobs": jobs,
            "scheduler_owner": app.state.scheduler_lock is not None,
            "code": CODE_IDENTITY}
