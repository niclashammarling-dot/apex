"""A world for a rehearsal of the coming sessions: a clock, prices, a broker, and the outside judges. Nothing here reaches the net (tests/rehearsal/rehearse.py).

The coming sessions take their five-minute path from the last four that were traded, one after the other, laid on the last close; a scene may bend a day.
Import this before anything of backend: it puts its own clock, prices, broker, judges and mail in the libraries' place.

The scene, JSON in the environment's REHEARSAL (every key may be left out):
  start "2026-12-28"                 the first session; else the one after the prices end
  sessions 4                         how many
  bend {"1": {"move": -0.22, "over": 30}}   session 1 falls 22 % over its first thirty five-minute bars and stays there
  spy_history 1.05                   SPY's past lifted, so that the market stands under its average
  vix [35, 20]                       VIX a session
  yes 0.7                            how often Claude buys
  claude_down, grok_down, alpaca_down, contracts_down   true: does not answer
  faults 0.05                        the share of Yahoo's answers that fail
  lose_day "2026-12-28"              a finished session Yahoo leaves out of every series from the day after
  added true                         prices for the index's names outside the roster (demo's longer list)
  post {"1": [[12, 30, "/api/ops/m4-reset", {"book": "demo", "reason": "…"}]]}   a button pressed on the page
  seed 1                             the chance of it all
"""
import datetime as _dt
import json
import os
import pickle
import random
import re
import sqlite3
import threading
import time as _time
import types
import uuid
import zlib
from pathlib import Path

PRICES = Path(os.environ["REHEARSAL_PRICES"])
SC = json.loads(os.environ.get("REHEARSAL", "{}"))
NY = "America/New_York"

# ── libraries that keep the real classes ──
import alpaca.data.historical as _adh  # noqa: E402
import alpaca.data.historical.option as _adho  # noqa: E402
import alpaca.trading.client as _atc  # noqa: E402
import alpaca.trading.enums  # noqa: E402,F401
import alpaca.trading.requests  # noqa: E402,F401
import anthropic  # noqa: E402
import fastapi  # noqa: E402,F401
import pydantic.v1  # noqa: E402,F401
import feedparser  # noqa: E402,F401
import httpx  # noqa: E402
import loguru  # noqa: E402,F401
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pandas_market_calendars as mcal  # noqa: E402
import requests  # noqa: E402
import smtplib  # noqa: E402
import yfinance as yf  # noqa: E402
import fastapi.testclient  # noqa: E402,F401

real_dt, real_date = _dt.datetime, _dt.date
_real_time, _real_mono, _real_sleep = _time.time, _time.monotonic, _time.sleep


class Clock:
    """now() runs on with real seconds from where it was set; a sleep moves it and takes no time."""
    def __init__(self):
        self.base, self.at, self.slept, self.lock = _real_time(), _real_mono(), 0.0, threading.Lock()

    def t(self):
        return self.base + (_real_mono() - self.at) + self.slept

    def set(self, when):
        with self.lock:
            now = self.t()
            self.base, self.at, self.slept = max(when.timestamp(), now if getattr(self, "began", False) else 0), _real_mono(), 0.0
            self.began = True

    def skip(self, s):
        with self.lock:
            self.slept += max(0.0, s)
        _real_sleep(0)


CLOCK = Clock()


class _MD(type):
    def __instancecheck__(cls, o):
        return isinstance(o, real_dt)

    def __subclasscheck__(cls, c):
        return issubclass(c, real_dt)


class _Mdate(type):
    def __instancecheck__(cls, o):
        return isinstance(o, real_date)

    def __subclasscheck__(cls, c):
        return issubclass(c, real_date)


class SimDT(real_dt, metaclass=_MD):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(CLOCK.t(), tz)

    @classmethod
    def utcnow(cls):
        return cls.fromtimestamp(CLOCK.t(), _dt.timezone.utc).replace(tzinfo=None)

    @classmethod
    def today(cls):
        return cls.now()


class SimDate(real_date, metaclass=_Mdate):
    @classmethod
    def today(cls):
        d = real_dt.fromtimestamp(CLOCK.t())
        return cls(d.year, d.month, d.day)


_dt.datetime, _dt.date = SimDT, SimDate
_time.time, _time.sleep = CLOCK.t, CLOCK.skip
_mono0 = _real_mono()
_total = [0.0]


def _mono():
    return _real_mono() + CLOCK.slept


_time.monotonic = _mono


def now_ny():
    return pd.Timestamp(CLOCK.t(), unit="s", tz="UTC").tz_convert(NY)


# ── prices ──
DAILY = pd.read_pickle(PRICES / "daily.pkl")
FIVE = pd.read_pickle(PRICES / "five.pkl")
FIVE.index = FIVE.index.tz_convert(NY)


def _twins():
    """Prices for the index's names outside the roster: each the path of one of ours in its sector, on its own level and with a walk of its own
    upon it, so that no two score alike."""
    here = Path.cwd() / "data"
    more, roster = json.loads((here / "index_names.json").read_text())["names"], json.loads((here / "tickers.json").read_text())
    have = set(DAILY.columns.get_level_values(0))
    d, v = {}, {}
    for sector, names in more.items():
        ours = [t for t in roster[sector]["tickers"] if t in have] or ["SPY"]
        for i, t in enumerate(names):
            if t in have:
                continue
            twin, g = ours[i % len(ours)], np.random.default_rng(zlib.crc32(t.encode()))
            k = pd.Series(np.exp(np.cumsum(g.normal(0.0002, 0.007, len(DAILY)))) * g.uniform(0.3, 2.5), index=DAILY.index)
            by_day = {x.date(): y for x, y in k.items()}
            k5 = pd.Series([by_day.get(x.date(), k.iloc[-1]) for x in FIVE.index], index=FIVE.index)
            for f in ("Open", "High", "Low", "Close"):
                d[(t, f)], v[(t, f)] = DAILY[(twin, f)] * k, FIVE[(twin, f)] * k5
            d[(t, "Volume")], v[(t, "Volume")] = DAILY[(twin, "Volume")], FIVE[(twin, "Volume")]
    return pd.concat([DAILY, pd.DataFrame(d)], axis=1), pd.concat([FIVE, pd.DataFrame(v)], axis=1)


if SC.get("added"):
    DAILY, FIVE = _twins()
SRC = sorted(set(FIVE.index.date))[-4:]                       # the sessions whose path is walked again, and the close each began from
BEFORE = [max(t.date() for t in DAILY.index if t.date() < s) for s in SRC]
START = real_date.fromisoformat(SC["start"]) if SC.get("start") else DAILY.index[-1].date() + _dt.timedelta(days=1)
N = SC.get("sessions", 4)
_cal = mcal.get_calendar("NYSE").schedule(start_date=START, end_date=START + _dt.timedelta(days=90))
SESSIONS = [t.date() for t in _cal.index][:N]
CLOSES = {t.date(): c.tz_convert(NY) for t, c in zip(_cal.index, _cal["market_close"], strict=True)}
SYMS = sorted(DAILY.columns.get_level_values(0).unique())
F = ["Open", "High", "Low", "Close", "Volume"]


def _build():
    """Wide tables by field for the rehearsal's sessions, and the daily bars they make."""
    d = {f: DAILY.xs(f, axis=1, level=1)[SYMS].copy() for f in F}
    v = {f: FIVE.xs(f, axis=1, level=1).reindex(columns=SYMS) for f in F}
    v["Close"] = v["Close"].groupby(v["Close"].index.date).ffill()
    last = d["Close"].ffill().iloc[-1].copy()
    out = {f: [] for f in F}
    for i, s in enumerate(SESSIONS):
        src, prev = SRC[i % 4], BEFORE[i % 4]
        ref = d["Close"].ffill().loc[:pd.Timestamp(prev)].iloc[-1]
        rows = {f: v[f][[x == src and x_t >= _dt.time(9, 30) and x_t < _dt.time(16, 0) for x, x_t in zip(v[f].index.date, v[f].index.time, strict=True)]] for f in F}
        grid = pd.date_range(pd.Timestamp(s, tz=NY) + pd.Timedelta(hours=9, minutes=30), periods=78, freq="5min")
        bend = SC.get("bend", {}).get(str(i))                      # {"move": -0.08, "over": 24}: a straight fall over so many bars
        path = np.ones(78)
        if bend:
            k = bend.get("over", 24)
            path = np.concatenate([np.linspace(1, 1 + bend["move"], k), np.full(78 - k, 1 + bend["move"])])
        drift = 1 + SC.get("level", {}).get("shift", 0) if i == 0 else 1
        closes = rows["Close"].copy()
        closes.index = [t.time() for t in closes.index]
        closes = closes.reindex([t.time() for t in grid]).ffill().bfill()
        for f in F:
            x = rows[f].copy()
            x.index = [t.time() for t in x.index]
            x = x.reindex([t.time() for t in grid])
            if f == "Volume":
                x = x.fillna(0)
            else:
                x = x.fillna(closes)
                x = x.fillna(ref) / ref * last * drift
                x = x.mul(np.where(x.columns == "^VIX", 1.0, 1.0) if not bend else 1.0).mul(path, axis=0) if bend else x
            x.index = grid
            out[f].append(x)
        if "vix" in SC:
            for f in F[:4]:
                out[f][-1]["^VIX"] = SC["vix"][min(i, len(SC["vix"]) - 1)]
        elif bend:
            for f in F[:4]:
                out[f][-1]["^VIX"] = out[f][-1]["^VIX"].clip(upper=28)
        last = out["Close"][-1].iloc[-1].copy()
    five = {f: pd.concat([v[f][v[f].index < pd.Timestamp(SESSIONS[0], tz=NY)], *out[f]]) for f in F}
    coming = {f: pd.concat(out[f]) for f in F}
    day = pd.Index(coming["Close"].index.date)
    agg = {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}
    for f in F:
        days = coming[f].groupby(day).agg(agg[f])
        days.index = pd.DatetimeIndex([pd.Timestamp(x) for x in days.index])
        d[f] = pd.concat([d[f][d[f].index < pd.Timestamp(SESSIONS[0])], days])
    return five, d


FIVES, DAYS = _build()
if SC.get("spy_history"):                     # lift SPY's past so that the market stands under or over its average
    k = SC["spy_history"]
    for f in F[:4]:
        c = DAYS[f]["SPY"].copy()
        c[c.index < pd.Timestamp(SRC[-1])] *= k
        DAYS[f]["SPY"] = c


def _cut():
    t = now_ny()
    return t, t.date()


_SEEN = {}


def _now_key():
    """(today, how many five-minute bars are to be seen): the tables only change with it."""
    t, today = _cut()
    return today, int(FIVES["Close"].index.searchsorted(t.ceil("s").as_unit(FIVES["Close"].index.unit), side="left")), t


def _all_now():
    today, n, t = _now_key()
    k = (today, n)
    if _SEEN.get("k") != k:
        idx = DAYS["Close"].index
        out = {f: DAYS[f].loc[idx < pd.Timestamp(today)] for f in F}
        if today in SESSIONS and t.time() >= _dt.time(9, 30):
            i5 = FIVES["Close"].index[:n]
            m = i5 >= pd.Timestamp(today, tz=NY)
            if m.any():
                p = {f: FIVES[f].iloc[:n].loc[m] for f in F}
                agg = {"Open": lambda x: x.iloc[0], "High": lambda x: x.max(), "Low": lambda x: x.min(), "Close": lambda x: x.iloc[-1], "Volume": lambda x: x.sum()}
                row = {f: agg[f](p[f]) for f in F}
                out = {f: pd.concat([out[f], pd.DataFrame([row[f]], index=[pd.Timestamp(today)])]) for f in F}
        _SEEN.update(k=k, days=out, last=FIVES["Close"].iloc[:n].ffill().iloc[-1])
    return _SEEN


def daily_wide(syms):
    d = _all_now()["days"]
    return {f: d[f][syms] for f in F}


def price(sym, at=None):
    """The last trade."""
    return float(_all_now()["last"][sym])


def _period(tab, period):
    if period is None:
        return tab
    n = re.fullmatch(r"(\d+)d", period)
    if n:
        return {f: x.iloc[-int(n[1]):] for f, x in tab.items()}
    m = re.fullmatch(r"(\d+)(mo|y)", period)
    since = pd.Timestamp(now_ny().date()) - (pd.DateOffset(months=int(m[1])) if m[2] == "mo" else pd.DateOffset(years=int(m[1])))
    return {f: x[x.index >= since] for f, x in tab.items()}


RNG = random.Random(SC.get("seed", 1))
FAULTS = SC.get("faults", 0.0)
CALLS = {}


def _count(k):
    CALLS[k] = CALLS.get(k, 0) + 1


def _wide(tab, syms, group_by):
    parts = {(s, f): tab[f][s] for s in syms for f in F}
    x = pd.DataFrame(parts)
    x.columns = pd.MultiIndex.from_tuples(x.columns, names=["Ticker", "Price"])
    x["__"] = 0
    x = x.drop(columns="__", level=0)
    if group_by != "ticker":
        x = x.swaplevel(axis=1).sort_index(axis=1)
    return x


def _between(tab, start, end):
    if start is not None:
        s = pd.Timestamp(start)
        tab = {f: x[x.index >= (s.tz_localize(NY) if x.index.tz is not None and s.tz is None else s)] for f, x in tab.items()}
    if end is not None:
        e = pd.Timestamp(end)
        tab = {f: x[x.index < (e.tz_localize(NY) if x.index.tz is not None and e.tz is None else e)] for f, x in tab.items()}
    return tab


def download(tickers, start=None, end=None, period=None, interval="1d", auto_adjust=True, progress=True, group_by="column", threads=True, timeout=10, **kw):
    if kw:
        raise TypeError(f"the rehearsal's download does not know {kw}")
    syms = tickers.split() if isinstance(tickers, str) else list(dict.fromkeys(tickers))
    _count(f"download {interval}")
    if FAULTS and RNG.random() < FAULTS:
        return _wide({f: DAYS[f].iloc[:0][[s for s in syms if s in SYMS]] for f in F}, [s for s in syms if s in SYMS], group_by)
    unknown = [s for s in syms if s not in SYMS]
    if unknown:
        CALLS.setdefault("unknown", set()).update(unknown)
    syms = [s for s in syms if s in SYMS]
    if interval == "1d":
        tab = _period(daily_wide(syms), period if start is None and end is None else None)
        tab = _between(tab, start, end)
    else:
        t = now_ny()
        tab = {f: FIVES[f].loc[FIVES[f].index < t, syms] for f in F}
        if start is None and period:
            days = sorted(set(tab["Close"].index.date))[-int(period[:-1]):]
            tab = {f: x[np.isin(x.index.date, days)] for f, x in tab.items()}
        tab = _between(tab, start, end)
        tab = {f: x.set_axis(x.index.tz_convert("UTC")) for f, x in tab.items()}
    out = _wide(tab, syms, group_by).dropna(how="all")
    out.index.name = "Date" if interval == "1d" else "Datetime"
    lose = SC.get("lose_day")                       # Yahoo leaves a finished session out of every series, as on 12-21
    if lose and interval == "1d" and str(now_ny().date()) > lose:
        out = out[out.index != pd.Timestamp(lose)]
    return out


def seed(t, *more):
    return random.Random(zlib.crc32("|".join([t, *map(str, more)]).encode()))


class Ticker:
    def __init__(self, t):
        self.ticker = t

    def history(self, period=None, start=None, end=None, interval="1d", auto_adjust=True, **kw):
        _count("history")
        if FAULTS and RNG.random() < FAULTS:
            raise RuntimeError("the rehearsal's Yahoo did not answer")
        if self.ticker not in SYMS:
            CALLS.setdefault("unknown", set()).add(self.ticker)
            return pd.DataFrame(columns=F)
        tab = _between(_period(daily_wide([self.ticker]), period if start is None else None), start, end)
        x = pd.DataFrame({f: tab[f][self.ticker] for f in F})
        x = x.dropna(subset=["Close"])
        lose = SC.get("lose_day")
        if lose and str(now_ny().date()) > lose:
            x = x[x.index != pd.Timestamp(lose)]
        x.index = x.index.tz_localize(NY)
        x.index.name = "Date"
        x["Dividends"], x["Stock Splits"] = 0.0, 0.0
        return x

    @property
    def info(self):
        r = seed(self.ticker, "info")
        p = price(self.ticker) if self.ticker in SYMS else 100.0
        return {"longName": f"{self.ticker} Corporation", "shortPercentOfFloat": round(r.random() * 0.1, 4), "shortRatio": round(r.random() * 5, 2),
                "targetMeanPrice": round(p * (1 + r.random() * 0.3 - 0.05), 2), "currentPrice": p, "recommendationMean": round(1.2 + r.random() * 2.5, 2), "numberOfAnalystOpinions": r.randint(5, 40)}

    @property
    def calendar(self):
        r = seed(self.ticker, "cal")
        return {"Earnings Date": [START + _dt.timedelta(days=15 + r.randint(0, 40))]}

    @property
    def upgrades_downgrades(self):
        n = now_ny().tz_localize(None).normalize()
        return pd.DataFrame({"Firm": ["Firm A"], "ToGrade": ["Buy"], "FromGrade": ["Hold"], "Action": ["up"], "currentPriceTarget": [0.0]}, index=pd.DatetimeIndex([n - pd.Timedelta(days=3)], name="GradeDate"))

    @property
    def options(self):
        return tuple(expiries())

    def option_chain(self, exp):
        r = seed(self.ticker, exp, now_ny().date())
        def side(k):
            m = 6
            return pd.DataFrame({"contractSymbol": [f"{self.ticker}{exp}{k}{i}" for i in range(m)], "lastTradeDate": [pd.Timestamp(CLOCK.t(), unit="s", tz="UTC")] * m,
                                 "volume": [float(r.randint(0, 900)) for _ in range(m)], "openInterest": [float(r.randint(10, 3000)) for _ in range(m)]})
        return types.SimpleNamespace(calls=side("C"), puts=side("P"))


def expiries():
    """The options' two next weeks: each ends with its Friday, or with the session before it where that day is closed."""
    d = now_ny().date()
    friday = d + _dt.timedelta(days=(4 - d.weekday()) % 7)
    return [max((s for s in CLOSES if s <= f), default=f).isoformat() for f in (friday, friday + _dt.timedelta(days=7))]


yf.download, yf.Ticker = download, Ticker


def use_in_yahoo_bars():
    """The server's own question for bars (backend/data/yahoo_bars.py) is answered by the same stand-in, in this thread: its clock and its
    threads have tests of their own, and answers drawn in the order threads happen to run would not be the same twice."""
    from backend.data import yahoo_bars
    yahoo_bars.download = lambda tickers, bound_s=None, **asked: download(tickers, **asked)


# ── Alpaca ──
class Session:
    def request(self, *a, **k):
        raise RuntimeError("the rehearsal's client asked the net")


def _utc(x):
    t = pd.Timestamp(x)
    return t.tz_localize("UTC") if t.tz is None else t.tz_convert("UTC")


class SimStock:
    def __init__(self, *a, raw_data=False, **k):
        self.raw, self._session = raw_data, Session()

    def get_stock_bars(self, req):
        _count("alpaca bars")
        if SC.get("alpaca_down"):
            raise RuntimeError("the rehearsal's Alpaca did not answer")
        syms = req.symbol_or_symbols if isinstance(req.symbol_or_symbols, list) else [req.symbol_or_symbols]
        t = pd.Timestamp(CLOCK.t(), unit="s", tz="UTC")
        end = _utc(req.end) if req.end is not None else t
        if (t - end) < pd.Timedelta(minutes=15) and end <= t:
            raise RuntimeError("subscription does not permit querying recent SIP data")
        if end > t:
            raise RuntimeError("the rehearsal: a question that ends in the future")
        start = _utc(req.start)
        minutes = str(req.timeframe) if not hasattr(req.timeframe, "value") else req.timeframe.value
        out = {}
        for s in syms:
            y = s.replace(".", "-")
            if y not in SYMS:
                continue
            if "Day" in minutes:
                w = daily_wide([y])
                x = pd.DataFrame({f: w[f][y] for f in F}).dropna(subset=["Close"])
                x.index = x.index.tz_localize(NY).tz_convert("UTC")
                keep = (x.index >= start) & (x.index <= end)
                now = t.tz_convert(NY)                                          # the session's bar is out a minute after the open (seen 2026-12-24 to 31)
                if now.time() < _dt.time(9, 31):
                    keep &= x.index < now.normalize()
            else:
                x = pd.DataFrame({f: FIVES[f][y] for f in F}).dropna()          # a bar without a trade is left out, as at Alpaca
                x.index = x.index.tz_convert("UTC")
                keep = (x.index >= start) & (x.index <= end)
            rows = [{"t": i.isoformat().replace("+00:00", "Z"), "o": r.Open, "h": r.High, "l": r.Low, "c": r.Close, "v": int(r.Volume), "n": 1, "vw": r.Close} for i, r in x[keep].iterrows()]
            if rows:
                out[s] = rows
        if self.raw:
            return out
        obj = {s: [types.SimpleNamespace(timestamp=pd.Timestamp(r["t"]).to_pydatetime(), open=r["o"], high=r["h"], low=r["l"], close=r["c"], volume=r["v"]) for r in rows] for s, rows in out.items()}

        class Bars(dict):
            data = obj
        return Bars(obj)


class SimOption:
    def __init__(self, *a, **k):
        self._session = Session()

    def get_option_chain(self, req):
        _count("alpaca chain")
        out = {}
        for c in _contracts(req.underlying_symbol):
            if str(req.expiration_date_gte) <= c.expiration_date <= str(req.expiration_date_lte):
                r = seed(c.symbol, now_ny().date())
                out[c.symbol] = {"dailyBar": {"v": r.randint(0, 900), "t": pd.Timestamp(CLOCK.t(), unit="s", tz="UTC").isoformat()}, "latestQuote": {}}
        return out


def _contracts(t):
    out = []
    bias = seed(t, "bias").random()                     # half the names have more calls than puts
    for e in expiries():
        for k in ("call", "put"):
            for i in range(5):
                r = seed(t, e, k, i)
                oi = r.randint(10, 3000) * (1.0 if k == "call" else 0.4 + bias)
                out.append(types.SimpleNamespace(symbol=f"{t}{e.replace('-', '')}{k[0].upper()}{i}", expiration_date=e, type=k, open_interest=str(int(oi)), open_interest_date=SRC[-1].isoformat()))
    return out


class Broker:
    def __init__(self):
        self.cash, self.pos, self.orders, self.acts, self.lock, self.last_equity, self.curve = 0.0, {}, {}, [], threading.RLock(), None, []

    def equity(self):
        return self.cash + sum(p["qty"] * price(s) for s, p in self.pos.items())


BROKER = Broker()
Thing = types.SimpleNamespace


def _pd(t=None):
    return (t or pd.Timestamp(CLOCK.t(), unit="s", tz="UTC")).to_pydatetime()


def new_order(sym, side, kind, qty, status, client_id=None, limit=None, stop=None, legs=None, at=None):
    o = Thing(id=uuid.uuid4(), symbol=sym, side=side, order_type=kind, qty=str(qty), filled_qty=None, filled_avg_price=None, status=status, submitted_at=at or _pd(), filled_at=None,
          legs=legs or [], client_order_id=client_id or str(uuid.uuid4()), limit_price=limit, stop_price=stop, parent=None)
    BROKER.orders[str(o.id)] = o
    for leg in o.legs:
        leg.parent = o
    return o


def _fill(o, px, at):
    o.status, o.filled_qty, o.filled_avg_price, o.filled_at = "filled", o.qty, f"{px:.4f}", at
    q = float(o.qty)
    BROKER.acts.append({"id": f"{len(BROKER.acts):09d}", "symbol": o.symbol, "side": o.side, "qty": o.qty, "price": f"{px:.4f}", "transaction_time": at.isoformat().replace("+00:00", "Z"), "order_id": str(o.id), "leaves_qty": "0"})
    if o.side == "buy":
        p = BROKER.pos.setdefault(o.symbol, {"qty": 0.0, "cost": 0.0, "day": now_ny().date()})
        p["qty"] += q
        p["cost"] += q * px
        BROKER.cash -= q * px
    else:
        p = BROKER.pos[o.symbol]
        p["cost"] *= (p["qty"] - q) / p["qty"]
        p["qty"] -= q
        BROKER.cash += q * px
        if p["qty"] < 1e-9:
            del BROKER.pos[o.symbol]


OPEN = {"new", "held", "accepted", "pending_new", "partially_filled"}


def tick(prev, now):
    """What the resting legs met between two moments."""
    with BROKER.lock:
        idx = FIVES["Close"].index
        m = (idx >= prev) & (idx < now)
        if not m.any():
            return
        rows = idx[m]
        for o in [x for x in BROKER.orders.values() if x.legs]:
            live = [leg for leg in o.legs if leg.status in OPEN]
            if not live or o.symbol not in BROKER.pos:
                continue
            for t in rows:
                hi, lo, op = (float(FIVES[f].at[t, o.symbol]) for f in ("High", "Low", "Open"))
                stop = next((x for x in o.legs if x.stop_price and x.status in OPEN), None)
                take = next((x for x in o.legs if x.limit_price and x.status in OPEN), None)
                at = _pd((t + pd.Timedelta(minutes=2)).tz_convert("UTC"))
                if stop is not None and lo <= float(stop.stop_price):
                    _fill(stop, min(float(stop.stop_price), op), at)
                    if take is not None:
                        take.status = "canceled"
                    break
                if take is not None and hi >= float(take.limit_price):
                    _fill(take, max(float(take.limit_price), op), at)
                    if stop is not None:
                        stop.status = "canceled"
                    break


class SimTrading:
    def __init__(self, *a, **k):
        self._session = Session()

    def get_account(self):
        _count("account")
        e = BROKER.equity()
        return Thing(equity=str(e), cash=str(BROKER.cash), buying_power=str(2 * BROKER.cash), last_equity=str(BROKER.last_equity or e), pattern_day_trader=False, trading_blocked=False, account_blocked=False, status="ACTIVE")

    def get_all_positions(self):
        out = []
        for s, p in BROKER.pos.items():
            px = price(s)
            today = now_ny().date()
            prev = float(DAYS["Close"].loc[DAYS["Close"].index < pd.Timestamp(today), s].dropna().iloc[-1])
            base = p["cost"] / p["qty"] if p["day"] == today else prev
            out.append(Thing(symbol=s, qty=str(p["qty"]), side="long", avg_entry_price=str(p["cost"] / p["qty"]), current_price=str(px), market_value=str(px * p["qty"]), cost_basis=str(p["cost"]),
                         unrealized_pl=str(px * p["qty"] - p["cost"]), unrealized_plpc=str(px * p["qty"] / p["cost"] - 1), unrealized_intraday_pl=str((px - base) * p["qty"]), change_today=str(px / prev - 1)))
        return out

    def get_orders(self, filter=None):
        r = filter
        status = getattr(r.status, "value", r.status)
        legs = {str(x.id) for o in BROKER.orders.values() for x in o.legs}
        rows = [o for o in BROKER.orders.values() if (not r.nested or str(o.id) not in legs)]
        if r.symbols:
            rows = [o for o in rows if o.symbol in r.symbols]
        if status == "open":
            rows = [o for o in rows if o.status in OPEN]
        rows.sort(key=lambda o: o.submitted_at, reverse=True)
        return rows[: r.limit or 50]

    def get_order_by_id(self, order_id, filter=None):
        o = BROKER.orders.get(str(order_id))
        if o is None:
            raise RuntimeError("order not found")
        return o

    def get_order_by_client_id(self, cid):
        for o in BROKER.orders.values():
            if o.client_order_id == cid:
                return o
        raise RuntimeError("order not found")

    def submit_order(self, req):
        with BROKER.lock:
            sym, qty = req.symbol, float(req.qty)
            if any(o.client_order_id == req.client_order_id for o in BROKER.orders.values() if req.client_order_id):
                raise RuntimeError("client_order_id must be unique")
            if now_ny().time() < _dt.time(9, 30) or now_ny().time() >= _dt.time(16, 0):
                CALLS["orders outside the session"] = CALLS.get("orders outside the session", 0) + 1
            px = price(sym) * 1.0003
            if px * qty > BROKER.cash * 2:
                raise RuntimeError("insufficient buying power")
            tp, sl = float(req.take_profit.limit_price), float(req.stop_loss.stop_price)
            if not sl < px < tp:
                raise RuntimeError(f"bracket prices wrong: {sl} {px} {tp}")
            legs = [new_order(sym, "sell", "limit", req.qty, "new", limit=str(tp)), new_order(sym, "sell", "stop", req.qty, "held", stop=str(sl))]
            o = new_order(sym, "buy", "market", req.qty, "accepted", client_id=req.client_order_id, legs=legs)
            _fill(o, px, _pd())
            return o

    def replace_order_by_id(self, order_id, order_data):
        with BROKER.lock:
            old = BROKER.orders[str(order_id)]
            if old.status not in OPEN:
                raise RuntimeError("terminal")
            if float(order_data.stop_price) >= price(old.symbol):
                raise RuntimeError(f"stop price must be below the current price: {order_data.stop_price} {price(old.symbol)}")
            new = new_order(old.symbol, "sell", "stop", old.qty, "held", stop=str(order_data.stop_price))
            old.status = "replaced"
            new.parent = old.parent
            if old.parent is not None:
                old.parent.legs = [x for x in old.parent.legs if x is not old] + [new]
            return new

    def cancel_order_by_id(self, order_id):
        with BROKER.lock:
            o = BROKER.orders[str(order_id)]
            fam = o.parent.legs if o.parent is not None else [o]
            for x in fam:
                if x.status in OPEN:
                    x.status = "canceled"

    def close_position(self, sym):
        with BROKER.lock:
            if sym not in BROKER.pos:
                raise RuntimeError('{"code":40410000,"message":"position not found"}')
            o = new_order(sym, "sell", "market", BROKER.pos[sym]["qty"], "accepted")
            _fill(o, price(sym) * 0.9997, _pd())
            return Thing(id=o.id, filled_avg_price=None)

    def get(self, path, params=None):
        if "FILL" in path:
            rows = sorted(BROKER.acts, key=lambda a: a["transaction_time"], reverse=True)
            if params and params.get("after"):
                a = pd.Timestamp(params["after"])
                rows = [r for r in rows if pd.Timestamp(r["transaction_time"]) > (a if a.tz else a.tz_localize("UTC"))]
            if params and params.get("page_token"):
                ids = [r["id"] for r in rows]
                rows = rows[ids.index(params["page_token"]) + 1:] if params["page_token"] in ids else []
            return rows[: (params or {}).get("page_size", 100)]
        return []

    def get_portfolio_history(self, history_filter=None):
        return Thing(base_value=str(10000), timestamp=[int(pd.Timestamp(d).timestamp()) for d, _ in BROKER.curve], equity=[e for _, e in BROKER.curve])

    def get_option_contracts(self, req):
        _count("alpaca contracts")
        if SC.get("contracts_down"):
            raise RuntimeError("the rehearsal's contracts did not answer")
        return Thing(option_contracts=_contracts(req.underlying_symbols[0]), next_page_token=None)


_atc.TradingClient = SimTrading
_adh.StockHistoricalDataClient = SimStock
_adho.OptionHistoricalDataClient = SimOption


_open = sqlite3.connect
CARRIED = "rehearsal_broker.pkl"


def take_over(clone: Path) -> None:
    """The broker as the session before left it. Before the first: as the live book stands, its open trades with their resting orders, and the cash the
    realised result and those trades leave."""
    if (clone / CARRIED).exists():
        BROKER.cash, BROKER.pos, BROKER.orders, BROKER.acts, BROKER.last_equity, BROKER.curve = pickle.loads((clone / CARRIED).read_bytes())
        return
    cfg = json.loads((clone / "data/live_config.json").read_text(encoding="utf-8"))
    c = _open(clone / "data/apex.db")
    try:
        c.row_factory = sqlite3.Row
        won = c.execute("SELECT COALESCE(SUM(pnl), 0) FROM live_trades WHERE timestamp >= ?", (cfg["live_account_since"],)).fetchone()[0]
        held = c.execute("SELECT * FROM live_trades WHERE outcome = 'OPEN'").fetchall()
        moved = dict(c.execute("SELECT trade_id, new_stop FROM stop_ratchet_log ORDER BY id").fetchall())
    finally:
        c.close()
    BROKER.cash = float(cfg["starting_balance"]) + won - sum(r["qty"] * r["entry_price"] for r in held)
    for r in held:
        at, qty = pd.Timestamp(r["timestamp"]).to_pydatetime(), r["qty"]
        BROKER.pos[r["ticker"]] = {"qty": qty, "cost": qty * r["entry_price"], "day": at.date()}
        legs = [new_order(r["ticker"], "sell", "limit", qty, "new", limit=str(r["tp_price"]), at=at),
                new_order(r["ticker"], "sell", "stop", qty, "held", stop=str(moved.get(r["id"], r["sl_price"])), at=at)]
        o = new_order(r["ticker"], "buy", "market", qty, "filled", legs=legs, at=at)
        o.filled_qty, o.filled_avg_price, o.filled_at = str(qty), str(r["entry_price"]), at
        del BROKER.orders[str(o.id)]
        o.id = uuid.UUID(r["alpaca_order_id"])
        BROKER.orders[str(o.id)] = o
    BROKER.last_equity = BROKER.equity()


def _quick(*a, **k):
    c = _open(*a, **k)
    try:
        c.execute("PRAGMA synchronous=OFF")          # the disk's own care costs a third of a second a row here, and a rehearsal needs none
    except sqlite3.Error:
        pass
    return c


sqlite3.connect = _quick

# ── the judges, the feeds, the mail ──
QUESTIONS = {"grok": [], "news": [], "claude": [], "mail": []}


def _resp(url, body, status=200, method="GET", **k):
    return httpx.Response(status, request=httpx.Request(method, url), **({"json": body} if not isinstance(body, str) else {"text": body}), **k)


def http_get(url, **k):
    if "alpaca.markets" in url and "news" in url:
        s = k["params"]["symbols"]
        r = seed(s, now_ny().date(), "news")
        if r.random() < 0.05:
            raise httpx.ConnectTimeout("the rehearsal", request=httpx.Request("GET", url))
        t = pd.Timestamp(CLOCK.t(), unit="s", tz="UTC")
        return _resp(url, {"news": [{"created_at": (t - pd.Timedelta(hours=9 * (i + 1))).isoformat().replace("+00:00", "Z"), "headline": f"{s} says something new, part {i}", "summary": "It said it."} for i in range(r.randint(0, 5))]})
    if "yahoo" in url or "seekingalpha" in url:
        t = pd.Timestamp(CLOCK.t(), unit="s", tz="UTC")
        items = "".join(f"<item><title>A headline {i}</title><pubDate>{(t - pd.Timedelta(hours=5 * i + 1)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>" for i in range(6))
        return _resp(url, f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{items}</channel></rss>', headers={"content-type": "application/rss+xml"})
    raise httpx.ConnectError(f"the rehearsal does not know {url}")


def http_post(url, **k):
    if "x.ai" not in url:
        raise httpx.ConnectError(f"the rehearsal does not know {url}")
    q = k["json"]["messages"][-1]["content"]
    if '"pieces"' in q:
        QUESTIONS["news"].append(q)
        n = len(re.findall(r"^\d+\. ", q, re.M))
        body = {"pieces": {str(i + 1): {"about": i % 3 != 2, "way": [1, 0, -1, 2, -2][i % 5], "again": i % 4 == 3} for i in range(n)}, "sentence": "nothing"}
    elif '{"ok": true}' in q:
        if SC.get("grok_down"):
            return _resp(url, {"error": "Too many credits used: the spending limit is reached"}, 403, "POST")
        body = {"ok": True}
    else:
        QUESTIONS["grok"].append(q)
        if SC.get("grok_down"):
            return _resp(url, {"error": "Too many credits used: the spending limit is reached"}, 403, "POST")
        r = seed(q[:200], now_ny().date())
        x = r.random()
        if x < 0.03:
            return _resp(url, "overloaded", 503, "POST")
        body = {"score": round(r.uniform(-0.2, 0.9), 2), "conviction": r.choice(["low", "medium", "high", "high"]), "sentiment": "bullish", "summary": "Said.", "key_themes": ["one", "two"]}
        if x > 0.97:
            body["summary"] = ["a list", "where a text was asked for"]
    return _resp(url, {"model": "grok-4.3", "choices": [{"message": {"content": json.dumps(body)}}], "usage": {"prompt_tokens": 900, "completion_tokens": 90}}, 200, "POST")


httpx.get, httpx.post = http_get, http_post


class Messages:
    def create(self, model=None, max_tokens=None, system=None, messages=None, **k):
        q = messages[-1]["content"]
        if SC.get("claude_down"):
            raise anthropic.BadRequestError("Your credit balance is too low to access the Anthropic API", response=_resp("https://api.anthropic.com", {}, 400, "POST"), body=None)
        if q == "Say yes.":
            text = "Yes"
        elif system and "room" in str(system):
            p = json.loads(q)
            QUESTIONS["claude"].append((str(system), p))
            r = seed(p["ticker"], now_ny().date(), now_ny().hour)
            x = r.random()
            d = "BUY" if x < SC.get("yes", 0.7) else "HOLD"
            a = {"room": r.choice(["yes", "yes", "no", "unknown"]), "decision": d, "confidence": round(r.uniform(0.55, 0.9), 2), "position_size_pct": r.choice([0.15, 0.15, 0.15, 0.1, 0.2]) if d == "BUY" else 0.0, "reasoning": "Because."}
            text = json.dumps(a) if r.random() < 0.7 else f"I weigh it first.\n```json\n{json.dumps(a)}\n```"
        else:
            text = "The week was a week."
        return Thing(content=[Thing(text=text, type="text")], usage=Thing(input_tokens=2000, output_tokens=120), stop_reason="end_turn")


class SimAnthropic:
    def __init__(self, *a, **k):
        self.messages = Messages()

    def with_options(self, **k):
        return self


anthropic.Anthropic = SimAnthropic


class SMTP:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def ehlo(self, *a):
        pass

    def starttls(self, *a, **k):
        pass

    def login(self, *a):
        pass

    def quit(self):
        pass

    def sendmail(self, a, b, msg):
        import email
        import email.header
        m = email.message_from_string(msg if isinstance(msg, str) else msg.decode())
        s = "".join(p.decode(c or "utf-8") if isinstance(p, bytes) else p for p, c in email.header.decode_header(m["Subject"]))
        QUESTIONS["mail"].append((str(now_ny())[:16], s, m))

    def send_message(self, m, *a, **k):
        QUESTIONS["mail"].append((str(now_ny())[:16], str(m["Subject"]), m))


smtplib.SMTP = SMTP


def _no_net(*a, **k):
    raise requests.exceptions.ConnectionError("the rehearsal has no net")


requests.get = _no_net
import socket  # noqa: E402

_connect = socket.socket.connect
ASKED_THE_NET = []


def _refused(self, address):
    if self.family == socket.AF_UNIX:
        return _connect(self, address)
    import traceback
    ASKED_THE_NET.append((str(address), "".join(traceback.format_stack(limit=6)[:-1])[-600:]))
    raise ConnectionRefusedError(f"the rehearsal: {address}")


socket.socket.connect = _refused
socket.create_connection = lambda *a, **k: Thing(close=lambda: None)
