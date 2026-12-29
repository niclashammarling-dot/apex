"""
Test configuration — redirects all DB access and every known runtime
data/ file read/write to a temp directory, and blocks every test from
ever dispatching a real alert.

Must use pytest_configure (not a fixture) so the path is set before
test modules are imported. test_wallet.py calls init_db() and imports
DB_PATH at module level during collection, both of which must see the
temp path rather than the production data/apex.db.
"""
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

# The host's .env sets LIVE_ENABLED=true; CI has no .env, so it is false there. Found 2026-11-14 (CI 328/329):
# three regime-exit tests passed on the host and failed in CI because check_live_regime_exits returns early
# when it is false. Set before backend.config is imported (load_dotenv never overrides a set variable), so the
# host suite sees CI's value; a test that needs it true patches the module binding.
os.environ["LIVE_ENABLED"] = "false"

# The audit's check modules take their root (REPO) by name when they are first loaded. Loaded here, before any test, they take the real one;
# one first loaded while a test held another root kept that root for every test after it (2026-12-29; tests/test_audit_root_stays.py).
from audit import checks_code, checks_config, checks_data, checks_gate, checks_sector  # noqa: E402, F401

# Interpreter guard (R143 a, 2026-11-24). A run under an interpreter that lacks a runtime package from requirements.txt
# is refused before collection, with one message. Found 10-23 and three times on 11-22..24: under /usr/bin/python3
# (no pandas-market-calendars) the calendar code fell back to weekdays behind `except Exception`, and the 11-24 run
# failed 111 tests in 23 files that read as holiday, session-count or window bugs. The test is the package set, not
# the interpreter's path: venv/ (production's) and CI's runner python are complete; .venv lacks pytest-mock only.
# Dev tools are named in the refusal when missing but never refused: their absence changes no result silently, and
# refusing them is what reverted the 10-23 attempt. Not covered: a package that matters but is not in
# requirements.txt, and extras' dependencies.
# Versions (2026-12-18, the row's scope 1): a runtime package whose installed version differs from requirements.lock
# (venv/'s freeze, which CI installs) is refused too, so a green run tests what production serves. Founding case: the
# hooks ran .venv/ with yfinance 0.2.66 while production served 1.2.2. A package absent from the lock is refused (the
# lock is stale); dev tools again only named.
# APEX_REQUIREMENTS_FILE and APEX_REQUIREMENTS_LOCK replace the files only for the guard's own induced-firing tests.
_DEV_TOOLS = frozenset({"pytest", "pytest-mock", "ruff"})


def _canon(name: str) -> str:
    import re
    return re.sub(r"[-_.]+", "-", name).lower()


def missing_requirements(path: Path, installed=None) -> tuple[list[str], list[str]]:
    """(runtime, dev) requirement names in `path` with no installed distribution under this interpreter."""
    import re
    from importlib import metadata

    def _installed(name: str) -> bool:
        try:
            metadata.distribution(name)
            return True
        except metadata.PackageNotFoundError:
            return False
    installed = installed or _installed
    runtime, dev = [], []
    for raw in path.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):           # comments, blank lines, pip options (-r, -e, --index-url)
            continue
        name = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", line).group(0)
        if not installed(name):
            (dev if _canon(name) in _DEV_TOOLS else runtime).append(name)
    return runtime, dev


def lock_mismatches(req: Path, lock: Path, version=None) -> tuple[list[str], list[str]]:
    """(runtime, dev) 'name installed X, lock Y' for requirements in `req` whose installed version is not the lock's.
    Only installed packages are compared (a missing one is missing_requirements' finding)."""
    import re
    from importlib import metadata

    def _version(name: str):
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return None
    version = version or _version
    pins = {}
    for raw in lock.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if "==" in line:
            name, _, ver = line.partition("==")
            pins[_canon(name)] = ver.strip()
    runtime, dev = [], []
    for raw in req.read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        name = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", line).group(0)
        have = version(name)
        if have is None or have == pins.get(_canon(name)):
            continue
        (dev if _canon(name) in _DEV_TOOLS else runtime).append(f"{name} installed {have}, lock {pins.get(_canon(name), 'absent')}")
    return runtime, dev


def _refuse_incomplete_interpreter() -> None:
    import sys
    req = Path(os.environ.get("APEX_REQUIREMENTS_FILE") or Path(__file__).resolve().parent.parent / "requirements.txt")
    runtime, dev = missing_requirements(req)
    if runtime:
        also = f" Dev tools also missing (not refused): {', '.join(dev)}." if dev else ""
        pytest.exit(f"APEX tests refused before collection (R143): {sys.executable} lacks runtime package(s) from "
                    f"{req.name}: {', '.join(runtime)}. Without them code falls back silently (the calendar counts "
                    f"weekdays), so the run would fail for a reason no test shows. Run with an interpreter that has "
                    f"requirements.txt installed: venv/bin/python -m pytest (production's), or pip install -r "
                    f"requirements.txt.{also}", returncode=3)
    lock = Path(os.environ.get("APEX_REQUIREMENTS_LOCK") or Path(__file__).resolve().parent.parent / "requirements.lock")
    if not lock.is_file():
        pytest.exit(f"APEX tests refused before collection: {lock} is missing; the version check has nothing to read "
                    f"(venv/bin/python scripts/write_requirements_lock.py writes it).", returncode=3)
    runtime, dev = lock_mismatches(req, lock)
    if runtime:
        also = f" Dev tools also differ (not refused): {'; '.join(dev)}." if dev else ""
        pytest.exit(f"APEX tests refused before collection: {sys.executable} runs other versions than {lock.name} "
                    f"(production's venv/): {'; '.join(runtime)}. A green run here would test code production does not "
                    f"run. Use venv/bin/python -m pytest, or pip install -r requirements.lock; an upgrade is made with "
                    f"scripts/write_requirements_lock.py.{also}", returncode=3)


_APEX_TMP: str | None = None


def pytest_unconfigure(config):
    """Remove this run's temp dir (2026-12-03, R175 a): until then every pytest process left one in /tmp, the suite,
    each pre-push hook run and each test that runs the hook, 1,012 dirs and 320 MB on 12-03. A failed removal is
    said on stderr and never fails the run."""
    if _APEX_TMP and Path(_APEX_TMP).is_dir():
        import shutil
        import sys
        try:
            shutil.rmtree(_APEX_TMP)
        except OSError as e:
            print(f"conftest: temp dir {_APEX_TMP} not removed: {e}", file=sys.stderr)


def pytest_configure(config):
    """Redirect DB to a temp file before any test modules are imported."""
    # First, before any backend import or temp dir (R143 a): a wrong interpreter ends the run here, with one message.
    _refuse_incomplete_interpreter()
    # Opt-in call recorder for the function ratchet (2026-11-07, tests/coverage): only with APEX_CALLMON_OUT set,
    # registered here, in the one pytest_configure (see below), before collection imports any code.
    if os.environ.get("APEX_CALLMON_OUT") or os.environ.get("APEX_CALLMAP_OUT"):   # map mode: R180 d, 2026-12-12
        import importlib.util
        spec = importlib.util.spec_from_file_location("apex_callmon", Path(__file__).parent / "coverage/callmon.py")
        callmon = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(callmon)
        config.pluginmanager.register(callmon, "apex_callmon")
    # Marker for the opt-in real-endpoint test (2026-10-08). Registered here, in the one
    # pytest_configure: a second definition of this hook further down silently replaced
    # this one, the DB/data redirect never ran, and the 10-08 merge-window test runs wrote
    # to and deleted from production data/apex.db (restored from the 07:28 snapshot).
    config.addinivalue_line(
        "markers",
        "real_broker: reads the real paper-account Alpaca endpoint; runs only with "
        "APEX_REAL_BROKER_TESTS=1 and is then exempt from the broker guard",
    )
    config.addinivalue_line(
        "markers",
        "real_yahoo: calls Yahoo through yfinance; runs only with APEX_REAL_YAHOO_TESTS=1 and is then exempt "
        "from the Yahoo guard",
    )
    tmp = tempfile.mkdtemp(prefix="apex_test_")
    global _APEX_TMP
    _APEX_TMP = tmp                                   # removed at the session's end (pytest_unconfigure)
    # Before any backend import: backend.main attaches its file sink at module
    # load, to logs/ unless APEX_LOG_DIR says otherwise (2026-09-26).
    os.environ["APEX_LOG_DIR"] = str(Path(tmp) / "logs")
    import backend.db as db_module
    db_module.DB_PATH = Path(tmp) / "apex_test.db"
    # The runtime CRITICAL record (R160 a, 2026-11-29): every _dispatch of a ledger-class alert appends to it, and tests
    # raise alerts; production's file is audit/state/runtime_criticals.jsonl, folded into the ledger nightly.
    import backend.alerts as alerts_module
    alerts_module.RUNTIME_CRITICALS = Path(tmp) / "runtime_criticals.jsonl"
    # Give the temp DB its schema here, not per test file. Found 2026-09-16:
    # two test_gate_runners.py tests failed on `no such table: alert_latches`
    # when the file ran alone (-k, single file) and passed in full-suite order
    # because an earlier file's init_db() had created the table — so a green
    # full suite was partly an ordering artifact. init_db() is idempotent
    # (CREATE IF NOT EXISTS; ADD COLUMN failures swallowed), so the per-file
    # calls that remain are harmless.
    db_module.init_db()
    # The database as every test file finds it (_each_file_its_own_runtime_files, 2026-12-25).
    with closing(sqlite3.connect(db_module.DB_PATH)) as conn:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copy(db_module.DB_PATH, Path(tmp) / _PRISTINE)
    # No test may own the scheduler. TestClient(app) enters the lifespan; only
    # a process with APEX_SERVE=1 (the launcher scripts) may schedule, so make
    # sure no inherited environment turns a test into the trader. Found
    # 2026-09-21: an ad-hoc script that imported the app ran a live exit check
    # at 15:26 ET. Tests of the serve path set the env and hold the lock
    # explicitly (tests/test_scheduler_lock.py).
    os.environ.pop("APEX_SERVE", None)

    # Same reasoning, one level later: regime_bayes.py's two JSON/JSONL
    # runtime outputs were git-tracked (not gitignored like apex.db), which
    # let test runs silently write real-shaped content to production paths
    # under data/ — indistinguishable in `git status` from genuine live
    # accumulation, and the reason regime_signal_trace.jsonl sat pinned at
    # its 2026-07-16 committed content through 5+ weeks of live daily
    # writes (each session's routine "clean up test pollution" reflex
    # erasing it before anyone diffed first). Untracking+gitignoring closes
    # the destroy-by-git-checkout path; this closes the write-in-the-first-
    # place path. See 2026-08-16 CHECKS.md trace-gap entry.
    import backend.regime.regime_bayes as regime_module
    regime_module.RESULT_CACHE_PATH = Path(tmp) / "regime_result_cache.json"
    regime_module.SIGNAL_TRACE_PATH = Path(tmp) / "regime_signal_trace.jsonl"

    # Same pattern, remainder of the class (2026-09-10): confirmed directly
    # this session — three separate test runs against the un-redirected
    # data/ paths below wrote real content to tracked, live-consumed files
    # (bayesian_multiplier_stats.json feeds live sizing), caught only by
    # `git status` after the fact, not by anything in the test harness.
    # Each read/write site references its module attribute at call time
    # (confirmed by inspection — not a function-default captured at import),
    # same as RESULT_CACHE_PATH/SIGNAL_TRACE_PATH above, so reassigning here
    # redirects every call site with no code change in the modules themselves.
    import backend.gate.gate_runner as gate_runner_module
    gate_runner_module._MULTIPLIER_STATS_PATH = Path(tmp) / "bayesian_multiplier_stats.json"

    import backend.regime.ipo_sentiment as ipo_sentiment_module
    ipo_sentiment_module.CACHE_PATH   = Path(tmp) / "ipo_sentiment_cache.json"
    ipo_sentiment_module.HISTORY_PATH = Path(tmp) / "ipo_sentiment_history.json"

    import backend.weekly_report as weekly_report_module
    weekly_report_module._SENT_MARKER = Path(tmp) / "weekly_report_sent.txt"

    import backend.ticker_threshold_calibration as calibration_module
    calibration_module._CALIBRATION_MARKER = Path(tmp) / "calibration_done.txt"

    # Demo's last good config (R162 a, 2026-11-30): every valid read of data/demo_config.json refreshes it, and tests
    # read the tracked file; production's copy is the one demo's exits fall back to.
    import backend.demo_config as demo_config_module
    demo_config_module._LAST_GOOD_PATH = Path(tmp) / "demo_config.last_good.json"

    # The roster's last good copy (R176 a, 2026-12-07): every valid read of the tracked data/tickers.json refreshes it.
    import backend.ticker_config as ticker_config_module
    ticker_config_module._LAST_GOOD_PATH = Path(tmp) / "tickers.last_good.json"


_PRISTINE = "pristine.db"


@pytest.fixture(autouse=True, scope="module")
def _each_file_its_own_runtime_files():
    """
    Every test file begins with the same empty database and with no runtime file another one left (2026-12-25).

    Until then all files of a run shared one database, so what a test read depended on the files before it. The suite then began to run
    in parts dealt by the files' times (tests/coverage/parts.py), which gives a file other neighbours whenever the times change, and
    GitHub's first run in parts fell on it (589): test_rejections_endpoint_round_trip reads the newest day of the gate's rows, and a
    file before it had left a later one.
    """
    home = Path(_APEX_TMP)
    for p in home.iterdir():
        if p.is_dir() and p.name != "logs":
            shutil.rmtree(p)
        elif p.is_file() and p.name != _PRISTINE:
            p.unlink()
    shutil.copy(home / _PRISTINE, home / "apex_test.db")
    yield


@pytest.fixture(autouse=True, scope="session")
def _never_send_real_alerts():
    """
    Blanket safety net at the transport layer, not the call-site layer.
    DB isolation (above) has existed since this file's creation; alert
    isolation did not — every test that exercises a code path ending in
    backend.alerts._dispatch() relied on that specific test mocking the
    specific alert_*() function it expected to be called, one level above
    the transport. That's fine for tests written with the alert in mind; it
    is silently absent for any test that happens to hit an alert-dispatching
    branch it wasn't written to anticipate.

    Confirmed 2026-08-11: adding alert_data_quality_divergence() to
    gate_runner_live's daily-loss-cap path caused two pre-existing
    test_gate_runners.py tests (test_daily_loss_cap_exceeded_returns_empty,
    test_daily_loss_at_cap_returns_empty) — written before that function
    existed, with no reason to mock it — to fall through to a real,
    unmocked alert_data_quality_divergence() call and dispatch real SMTP
    email on every full-suite run. Four identical "Data-Quality Halt"
    emails reached Niclas's real inbox from two full-suite test runs.

    Patched at the transport functions (_send_slack/_send_email), not at
    _dispatch, so _dispatch's real routing/logging logic still runs and is
    still exercised by tests that assert on it — only the network I/O is
    replaced.
    """
    with patch("backend.alerts._send_slack", return_value=False), \
         patch("backend.alerts._send_email", return_value=False):
        yield


def pytest_sessionstart(session):
    """Refuse the whole run, before collection, unless pytest_configure's redirect
    actually happened (2026-10-08). A second pytest_configure definition added further
    down this file silently replaced the first, the redirect never ran, and the
    merge-window test runs wrote to and deleted from production data/apex.db (restored
    from the 07:28 snapshot). Collection itself writes (test modules call init_db() at
    import), so a fixture is too late: this hook runs after configure, before collection."""
    import backend.alerts as alerts_module
    import backend.db as db_module
    import backend.demo_config as demo_config_module
    import backend.gate.gate_runner as gate_runner_module
    import backend.regime.regime_bayes as regime_module
    import backend.ticker_config as ticker_config_module
    repo_data = (Path(__file__).resolve().parent.parent / "data").resolve()
    repo_state = (Path(__file__).resolve().parent.parent / "audit" / "state").resolve()
    paths = {
        "backend.alerts.RUNTIME_CRITICALS": alerts_module.RUNTIME_CRITICALS,
        "backend.db.DB_PATH": db_module.DB_PATH,
        "backend.demo_config._LAST_GOOD_PATH": demo_config_module._LAST_GOOD_PATH,
        "backend.ticker_config._LAST_GOOD_PATH": ticker_config_module._LAST_GOOD_PATH,
        "regime RESULT_CACHE_PATH": regime_module.RESULT_CACHE_PATH,
        "regime SIGNAL_TRACE_PATH": regime_module.SIGNAL_TRACE_PATH,
        "gate_runner _MULTIPLIER_STATS_PATH": gate_runner_module._MULTIPLIER_STATS_PATH,
    }
    leaking = {k: str(v) for k, v in paths.items() if Path(v).resolve().parent in (repo_data, repo_state)}
    if leaking:
        pytest.exit(f"test isolation broken — production paths not redirected: {leaking}", returncode=3)


class BrokerReachedInTest(BaseException):
    """BaseException, not Exception: brokers/alpaca.py wraps calls in
    `except Exception` and returns a default, which would swallow the guard and
    let the test pass on the fallback path."""


def _real_broker_opted_in(request) -> bool:
    """A real_broker test runs only on explicit opt-in (2026-10-08). Credentials
    alone were the old gate, and .env supplies them on the host, so the pagination
    test ran against the real paper account in every local suite since 09-10 while
    its docstring said it never did; the 10-08 merge-window suite found it when the
    guard refused it."""
    return (request.node.get_closest_marker("real_broker") is not None
            and os.environ.get("APEX_REAL_BROKER_TESTS") == "1")


@pytest.fixture(autouse=True)
def _never_reach_the_broker(request):
    """
    Same shape as the alert guard, one resource over: no test may construct an
    Alpaca client. Found 2026-10-05 (frozen-date sweep): the DB was redirected
    but nothing blocked the broker, and test_live_exit_lock's FRZ test, once its
    fixed-date trade aged past max_hold_days, sent real close_position /
    cancel_open_orders calls with the paper keys from .env ("symbol not found:
    FRZ"). A ticker the paper book holds would have been closed at market.

    Patched at alpaca.common.rest.RESTClient.__init__, the base of both
    TradingClient and StockHistoricalDataClient, so it holds for every import
    alias and every construction site. Tests that replace the client classes
    with mocks never reach it. A reach also fails the test at teardown, in case
    something catches BaseException.
    """
    if _real_broker_opted_in(request):
        yield
        return
    reached = []

    def _refuse(self, *args, **kwargs):
        reached.append(type(self).__name__)
        raise BrokerReachedInTest(f"test constructed a real Alpaca {type(self).__name__}; patch the broker call")

    with patch("alpaca.common.rest.RESTClient.__init__", _refuse):
        yield
    assert not reached, f"test constructed a real Alpaca client: {reached}"


class YahooReachedInTest(BaseException):
    """BaseException for the reason BrokerReachedInTest is: the price fetchers wrap yfinance in
    `except Exception` and fall back, which would swallow the guard."""


@pytest.hookimpl(hookwrapper=True)
def pytest_collection(session):
    """
    The Yahoo refusal during collection too (2026-12-21, the Monday 12-21 order's row 6): `_never_reach_yahoo` is a
    fixture and guards only a running test, while a module-level fetch runs at import, before any fixture. Founding
    case: tests/test_wallet.py was a module-level script that fetched NVDA and MSFT at collection until 2026-12-17
    (016b757). A module that reaches Yahoo at import is now a collection error naming the module.
    """
    import curl_cffi.requests as cr
    real = cr.Session.request

    def _refuse(self, method, url, *args, **kwargs):
        if "yahoo." in str(url):
            raise YahooReachedInTest(f"a test module called Yahoo at import ({method} {str(url)[:80]}); "
                                     "move the fetch into a test and patch it")
        return real(self, method, url, *args, **kwargs)

    with patch.object(cr.Session, "request", _refuse):
        yield


@pytest.fixture(autouse=True)
def _never_reach_yahoo(request):
    """
    Finding 5 (2026-10-07 review, built 2026-10-31): no test may call Yahoo. A real call makes a test depend on
    the network and on today's prices, and a test that passes on a fallback after a failed fetch hides the
    path it meant to test. A socket hook misses it: yfinance (1.2.2) talks through curl_cffi, not the stdlib
    socket module's Python layer. Patched at curl_cffi.requests.Session.request, which Session.get/post and
    yfinance's data layer go through; only Yahoo hosts are refused, so other curl_cffi users are untouched.
    A test that needs Yahoo is marked real_yahoo and runs only with APEX_REAL_YAHOO_TESTS=1.
    """
    if request.node.get_closest_marker("real_yahoo") is not None and os.environ.get("APEX_REAL_YAHOO_TESTS") == "1":
        yield
        return
    import curl_cffi.requests as cr
    real = cr.Session.request
    reached = []

    def _refuse(self, method, url, *args, **kwargs):
        if "yahoo." in str(url):
            reached.append(str(url)[:120])
            raise YahooReachedInTest(f"test called Yahoo ({method} {str(url)[:80]}); patch the price fetch")
        return real(self, method, url, *args, **kwargs)

    # yf.download fetches in worker threads and then waits until every ticker has a result; a refusal raised in a
    # worker kills that thread silently and the wait never ends. A full local run hung 40 minutes twice on it
    # (2026-12-16: a leaked OPEN trade sent test_weekly_render_stored into yf.download). Forced single-threaded,
    # the refusal reaches the test that made the call.
    import yfinance as yf
    real_download = yf.download

    def _download_in_this_thread(*args, **kwargs):
        kwargs["threads"] = False
        return real_download(*args, **kwargs)

    with patch.object(cr.Session, "request", _refuse), patch.object(yf, "download", _download_in_this_thread):
        yield reached               # the guard's own control test clears what it provoked
    assert not reached, f"test called Yahoo: {reached}"


@pytest.fixture(autouse=True)
def _no_bars_from_alpaca(monkeypatch):
    """Every reader of a daily series asks Alpaca for a session the series lacks (backend/data/daily_bars.py, 2026-12-23), and a test's
    made-up series lacks many. Without a client the question fails as it does when Alpaca is down: the series stays as the test made it.
    tests/test_daily_bars.py hands in its own answers."""
    from backend.data import daily_bars

    def _none():
        raise RuntimeError("no Alpaca in tests")
    monkeypatch.setattr(daily_bars, "_client", _none)
    daily_bars.forget()
    yield
    daily_bars.forget()


@pytest.fixture(autouse=True)
def _nothing_judged_beside(monkeypatch):
    """The sentiment lock starts a question to Grok in a thread of its own beside the one it waits for (backend/gate/news_judged.py, 2026-12-28).
    In a test of the lock it would go on the network after the test is over. tests/test_news_judged_beside.py takes the real one."""
    from backend.gate import news_judged
    monkeypatch.setattr(news_judged, "ask_beside", lambda *a: None)


@pytest.fixture(autouse=True)
def _demo_data_preflight_offline(monkeypatch):
    """The demo gate's data pre-flight (gate_runner._data_reachable, 2026-11-14) opens a stdlib socket to Yahoo, below
    the curl_cffi guard above. Yahoo hosts answer as reachable without a connection, so the real function runs in
    every test; other hosts pass through. tests/test_demo_data_unreachable.py makes the connection fail itself."""
    import socket
    real = socket.create_connection

    class _Open:
        def close(self):
            pass

    def _fake(address, *args, **kwargs):
        return _Open() if "yahoo." in str(address[0]) else real(address, *args, **kwargs)
    monkeypatch.setattr(socket, "create_connection", _fake)


@pytest.fixture(autouse=True)
def _no_protection_hook_in_exit_tests(monkeypatch):
    """CHECK 92's first-cycle hook in check_live_exits (2026-10-18) reads the wall clock
    (is_market_open) and calls broker.get_order_by_id per open trade. Left on, every test
    that drives check_live_exits would make extra broker calls on weekdays in market
    hours only: the clock-dependent test class CHECK 74 hunts. tests/test_protection_health.py
    imports the real hook before this fixture runs and tests it directly."""
    import backend.live_trades_tracker as ltt
    monkeypatch.setattr(ltt, "_protection_first_cycle", lambda *a, **k: None)
