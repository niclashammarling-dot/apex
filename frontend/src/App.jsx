import React, { useState, useEffect, useMemo, Component } from "react";
import ApexTerminal      from "./components/ApexTerminal.jsx";
import M4ResetTab        from "./components/M4ResetTab.jsx";
import { CONFIG_LABELS } from "./configLabels.js";
import { loadCompanyNames } from "./companyNames.js";

// ── Modal / overlay CSS only ──────────────────────────────────────────────────
const CSS = `
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body { font-family: 'Inter', system-ui, sans-serif; font-size: 14px; min-height: 100vh; -webkit-font-smoothing: antialiased; }

  :root {
    --green: #7ce0a1; --red: #ef7382;      /* the terminal's mint palette (apex-dashboard.css) */
    --bg: #151515; --bg-card: #1f1f1c; --bg-header: #282828;
    --border: #343434; --text-1: #ffffff; --text-2: #bcbcbb; --text-3: #a0a0a0;
  }
  @keyframes ping  { 0%{opacity:0.6;transform:scale(1)} 100%{opacity:0;transform:scale(2.4)} }


  /* ── Test overlay ──────────────────────────────── */
  .test-overlay {
    position: fixed; inset: 0; z-index: 1000;
    background: var(--bg); overflow: auto;
    display: flex; flex-direction: column;
  }
  .test-overlay-header {
    background: var(--bg-header); border-bottom: 1px solid var(--border);
    padding: 0 28px; height: 48px; display: flex; align-items: center;
    justify-content: space-between; position: sticky; top: 0; z-index: 10;
  }
  .test-overlay-title { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 13px; color: var(--text-2); letter-spacing: 0.08em; }
  .test-close-btn {
    background: transparent; border: 1px solid var(--border); color: var(--text-3);
    border-radius: 4px; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px;
    letter-spacing: 0.06em; padding: 5px 12px; cursor: pointer; transition: all 0.15s;
  }
  .test-close-btn:hover { color: var(--text-1); border-color: var(--text-2); }
  .test-main { padding: 24px 28px; display: grid; grid-template-columns: 1fr 360px; gap: 20px; align-items: start; }
  .test-left, .test-right { display: flex; flex-direction: column; gap: 20px; }

  /* ── Modal overlay ─────────────────────────────── */
  .modal-overlay {
    position: fixed; inset: 0; background: rgba(0,0,0,0.7);
    z-index: 2000; display: flex; align-items: center; justify-content: center;
  }
  .modal {
    background: #1a1a18; border: 1px solid var(--border); border-radius: 8px;
    padding: 24px; min-width: 520px; max-width: 90vw; max-height: 90vh;
    overflow-y: auto; color: var(--text-1);
  }
  .modal-title { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 14px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--green); margin-bottom: 8px; }
  .modal-sub { font-size: 12px; color: var(--text-3); margin-bottom: 16px; }
  .modal-actions { display: flex; gap: 10px; justify-content: flex-end; margin-top: 16px; }
  .modal-table { width: 100%; border-collapse: collapse; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 12px; }
  .modal-table th { color: var(--text-3); text-align: left; padding: 6px 8px; font-weight: 400; font-size: 10px; letter-spacing: 0.08em; text-transform: uppercase; border-bottom: 1px solid var(--border); }
  .modal-table td { padding: 5px 8px; color: var(--text-2); border-bottom: 1px solid #252523; }
  .modal-table td.changed { color: var(--green); }
  .btn-confirm {
    background: color-mix(in oklab, var(--green) 10%, transparent); border: 1px solid color-mix(in oklab, var(--green) 40%, transparent); color: var(--green);
    border-radius: 5px; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 12px;
    letter-spacing: 0.06em; padding: 8px 18px; cursor: pointer;
    text-transform: uppercase; transition: all 0.15s;
  }
  .btn-confirm:hover { background: color-mix(in oklab, var(--green) 20%, transparent); }
  .btn-cancel {
    background: transparent; border: 1px solid var(--border); color: var(--text-3);
    border-radius: 5px; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 12px;
    letter-spacing: 0.06em; padding: 8px 18px; cursor: pointer;
    text-transform: uppercase; transition: all 0.15s;
  }
  .btn-cancel:hover { color: var(--text-1); border-color: var(--text-2); }

  /* ── Settings modal ──────────────────────────────── */
  .settings-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 24px; margin-bottom: 20px; }
  .settings-col-title { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; color: var(--text-3); margin-bottom: 12px; }
  .settings-field { margin-bottom: 12px; }
  .settings-label { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; color: var(--text-3); margin-bottom: 4px; text-transform: uppercase; letter-spacing: 0.04em; }
  .settings-input { width: 100%; background: var(--bg); border: 1px solid var(--border); border-radius: 4px; color: var(--text-1); font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 13px; padding: 6px 10px; outline: none; transition: border-color 0.15s; }
  .settings-input:focus { border-color: var(--text-3); }
  .settings-save-btn { width: 100%; background: color-mix(in oklab, var(--green) 10%, transparent); border: 1px solid color-mix(in oklab, var(--green) 40%, transparent); color: var(--text-2); border-radius: 4px; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; letter-spacing: 0.06em; padding: 7px; cursor: pointer; text-transform: uppercase; transition: all 0.15s; margin-top: 4px; }
  .settings-save-btn:hover { background: color-mix(in oklab, var(--green) 20%, transparent); border-color: color-mix(in oklab, var(--green) 60%, transparent); }
  .settings-save-btn.saved { background: color-mix(in oklab, var(--green) 10%, transparent); border-color: var(--green); color: var(--green); }
  .sector-thresholds-toggle { width: 100%; background: transparent; border: 1px solid var(--border); border-radius: 5px; color: var(--text-3); cursor: pointer; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; letter-spacing: 0.07em; padding: 8px 12px; text-align: left; margin-top: 20px; display: flex; justify-content: space-between; align-items: center; transition: border-color 0.15s, color 0.15s; }
  .sector-thresholds-toggle:hover { border-color: #3a3a38; color: var(--text-2); }
  .sector-thresholds-body { margin-top: 8px; border: 1px solid var(--border); border-radius: 5px; padding: 12px 14px; }
  .sector-thresh-row { display: flex; justify-content: space-between; align-items: center; padding: 4px 0; border-bottom: 1px solid #2a2a28; font-size: 11px; }
  .sector-thresh-row:last-child { border-bottom: none; }
  .sector-thresh-name { color: var(--text-2); font-family: 'JetBrains Mono', ui-monospace, monospace; }
  .sector-thresh-val  { color: var(--text-1); font-weight: 600; font-family: 'JetBrains Mono', ui-monospace, monospace; }
  .sector-thresh-bar  { height: 3px; background: #2a2a28; border-radius: 2px; flex: 1; margin: 0 10px; overflow: hidden; }
  .sector-thresh-fill { height: 100%; background: var(--green); border-radius: 2px; opacity: 0.55; }
  .sector-thresh-fallback { color: var(--text-3); font-size: 10px; margin-top: 10px; font-family: 'JetBrains Mono', ui-monospace, monospace; }
  .sector-thresh-recal { background: transparent; border: 1px solid #2a2a28; color: var(--text-3); border-radius: 4px; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 10px; letter-spacing: 0.06em; padding: 4px 10px; cursor: pointer; margin-top: 10px; transition: all 0.15s; }
  .sector-thresh-recal:hover { background: color-mix(in oklab, var(--green) 10%, transparent); border-color: color-mix(in oklab, var(--green) 40%, transparent); color: var(--green); }
  .sector-thresh-recal:disabled { opacity: 0.5; cursor: not-allowed; }
  .settings-tabs { display: flex; gap: 2px; margin-bottom: 20px; border-bottom: 1px solid var(--border); }
  .settings-tab { background: transparent; border: none; border-bottom: 2px solid transparent; color: var(--text-3); cursor: pointer; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; letter-spacing: 0.08em; padding: 8px 16px; text-transform: uppercase; transition: all 0.15s; }
  .settings-tab:hover { color: var(--text-2); }
  .settings-tab.active { color: var(--green); border-bottom-color: var(--green); }
  .ticker-sector { margin-bottom: 16px; }
  .ticker-sector-name { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; color: var(--text-3); text-transform: uppercase; letter-spacing: 0.06em; margin-bottom: 6px; }
  .ticker-chips { display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 6px; }
  .ticker-chip { display: flex; align-items: center; gap: 5px; background: #141414; border: 1px solid #2a2a28; border-radius: 4px; padding: 3px 8px; font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 12px; color: var(--text-2); }
  .ticker-chip-remove { background: none; border: none; color: var(--text-3); cursor: pointer; font-size: 13px; line-height: 1; padding: 0; transition: color 0.15s; }
  .ticker-chip-remove:hover { color: var(--red); }
  .ticker-add-row { display: flex; gap: 6px; }
  .ticker-add-input { background: var(--bg); border: 1px solid var(--border); border-radius: 4px; color: var(--text-1); font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 12px; padding: 4px 8px; width: 80px; outline: none; text-transform: uppercase; }
  .ticker-add-input:focus { border-color: var(--text-3); }
  .ticker-add-btn { background: color-mix(in oklab, var(--green) 10%, transparent); border: 1px solid color-mix(in oklab, var(--green) 40%, transparent); border-radius: 4px; color: var(--green); font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 11px; letter-spacing: 0.06em; padding: 4px 10px; cursor: pointer; text-transform: uppercase; transition: all 0.15s; }
  .ticker-add-btn:hover { background: color-mix(in oklab, var(--green) 20%, transparent); }
  .error-banner { color: var(--red); font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 12px; padding: 8px; }
`;

// ── Helpers ────────────────────────────────────────────────────────────────────

function isMarketOpen() {
  const now = new Date();
  const ny  = new Date(now.toLocaleString("en-US", { timeZone: "America/New_York" }));
  const day = ny.getDay();
  if (day === 0 || day === 6) return false;
  const mins = ny.getHours() * 60 + ny.getMinutes();
  return mins >= 9 * 60 + 30 && mins < 16 * 60;
}

class ErrorBoundary extends Component {
  constructor(props) { super(props); this.state = { hasError: false, message: "" }; }
  static getDerivedStateFromError(err) { return { hasError: true, message: err?.message || "Unknown error" }; }
  componentDidCatch(err, info) { console.error("ErrorBoundary caught:", err, info); }
  render() {
    if (this.state.hasError) {
      return <div className="error-banner">Render error: {this.state.message}</div>;
    }
    return this.props.children;
  }
}

async function fetchWithRetry(url, maxAttempts = 3) {
  let delay = 1000;
  for (let attempt = 1; attempt <= maxAttempts; attempt++) {
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      return await res.json();
    } catch (err) {
      if (attempt === maxAttempts) throw err;
      await new Promise(r => setTimeout(r, delay));
      delay *= 2;
    }
  }
}

// One request per URL at a time for the 30 s pollers (2026-10-07). /api/sectors
// took 43–46 s on the 10-07 table, so every poll started another before the
// last returned and the requests stacked (Claude in Chrome, 10-05: one tab froze
// for minutes). A poll whose previous request is still pending is skipped.
const _inFlight = new Set();
function pollOnce(url) {
  if (_inFlight.has(url)) return Promise.reject(new Error(`skipped: ${url} still pending`));
  _inFlight.add(url);
  return fetchWithRetry(url).finally(() => _inFlight.delete(url));
}

// ── Sector meta — a copy of data/tickers.json (names, ETFs) and config.EXCLUDED_SECTORS, held equal by CHECK 113 ──

const SECTOR_META = {
  Technology:      { code: "TECH",  etf: "XLK",  displayName: "Technology",    excluded: false },
  Healthcare:      { code: "HLTH",  etf: "XLV",  displayName: "Healthcare",     excluded: false },
  Energy:          { code: "ENER",  etf: "XLE",  displayName: "Energy",         excluded: false },
  Industrials:     { code: "INDU",  etf: "XLI",  displayName: "Industrials",    excluded: false },
  Financials:      { code: "FIN",   etf: "XLF",  displayName: "Financials",     excluded: true  },
  ConsumerDisc:    { code: "CDIS",  etf: "XLY",  displayName: "Consumer Disc.", excluded: false },
  ConsumerStaples: { code: "CSTP",  etf: "XLP",  displayName: "Cons. Staples",  excluded: true  },
  Communication:   { code: "COMM",  etf: "XLC",  displayName: "Communication",  excluded: false },
  Utilities:       { code: "UTIL",  etf: "XLU",  displayName: "Utilities",      excluded: true  },
  Materials:       { code: "MATR",  etf: "XLB",  displayName: "Materials",      excluded: true  },
  RealEstate:      { code: "REIT",  etf: "XLRE", displayName: "Real Estate",    excluded: false },
  Semiconductors:  { code: "SEMI",  etf: "SOXX", displayName: "Semiconductors", excluded: false },
  Defense:         { code: "DEF",   etf: "ITA",  displayName: "Defense",        excluded: false },
  Homebuilders:    { code: "HOME",  etf: "ITB",  displayName: "Homebuilders",   excluded: false },
  Transportation:  { code: "TRAN",  etf: "IYT",  displayName: "Transportation", excluded: false },
};

const EXCLUDED_CODES = new Set(
  Object.values(SECTOR_META).filter(m => m.excluded).map(m => m.code)
);

// ── Data adapters ─────────────────────────────────────────────────────────────

function adaptTickers(sectors) {
  const out = [];
  (sectors || []).forEach(s => {
    const meta = SECTOR_META[s.sector];
    if (!meta) return;
    (s.tickers || []).forEach(t => {
      const score = t.signal_score ?? 0;
      const momentum = t.momentum_score ?? score;
      const volume = t.volume_score ?? score;
      out.push({
        sym:        t.ticker,
        sector:     meta.code,
        sectorName: meta.displayName,
        etf:        s.etf || meta.etf,
        score,
        momentum,
        volume,
        ev:         t.ev ?? score,
        trend:      t.trend_score ?? momentum,
        rs:         t.rs_score ?? volume,
        rsi:        t.rsi ?? null,
        chg:        t.chg ?? 0,
        price:      t.price ?? 0,
        signal:     t.signal ?? null,
        streak_days: t.streak_days ?? 0,
        trendDir:   t.trend ?? "flat",
        watchlist:  false,
      });
    });
  });
  return out;
}

// A name the summary of the sectors does not hold (one demo's list was widened with), drawn as the others from what /api/ops/names says.
function tileOf(n) {
  return { sym: n.t, score: n.score, momentum: n.momentum ?? null, volume: n.volume ?? null, rsi: n.rsi ?? null, chg: n.chg ?? 0,
           price: n.price ?? 0, signal: null, streak_days: 0, trendDir: "flat", watchlist: false };
}

function buildSECTORS(sectors) {
  const tickersBySector = {};
  const scoresBySector  = {};
  const trendBySector   = {};
  (sectors || []).forEach(s => {
    const meta = SECTOR_META[s.sector];
    if (!meta) return;
    tickersBySector[meta.code] = (s.tickers || []).map(t => t.ticker);
    scoresBySector[meta.code]  = s.avg_signal ?? null;
    trendBySector[meta.code]   = s.trend ?? "flat";
  });
  return Object.entries(SECTOR_META)
    .filter(([, meta]) => !meta.excluded || tickersBySector[meta.code])      // a closed sector is scored only when demo opens it (R220 b)
    .map(([, meta]) => ({
      code:      meta.code,
      name:      meta.excluded ? `${meta.displayName}, demo only` : meta.displayName,
      etf:       meta.etf,
      tickers:   tickersBySector[meta.code] || [],
      avgSignal: scoresBySector[meta.code] ?? null,
      trend:     trendBySector[meta.code]  ?? "flat",
    }));
}

function adaptEquity(equityData, walletBalance) {
  if (!equityData || equityData.length === 0) return [];
  const pts = equityData.map((p, i) => ({
    day:   i,
    value: p.balance ?? p.value ?? 0,
    ts:    p.ts ?? null,
    mtm:   p.mtm ?? false,
  }));
  // Keep MTM point in sync with the wallet balance (avoids price-fetch race between endpoints)
  if (walletBalance != null && pts.length > 0 && pts[pts.length - 1].mtm) {
    pts[pts.length - 1].value = walletBalance;
  }
  return pts;
}

function _maxDD(equityPoints) {
  if (!equityPoints || equityPoints.length < 2) return 0;
  let peak = equityPoints[0].value;
  let dd = 0;
  for (const p of equityPoints) {
    if (p.value > peak) peak = p.value;
    if (peak > 0) dd = Math.max(dd, (peak - p.value) / peak);
  }
  return dd;
}

// Demo's trade figures come from /api/demo/stats (db.demo_trade_stats), in live's form, so the wallet panel shows
// the same figures for both books (2026-12-21, Niclas 12-20: "Det är bra om både demo och live visar samma saker i
// wallet modulen"): in-session win rate and profit factor from demo's own rows, average win and loss. They count the trades bought
// since demo's series began, as live's count from its reset; the older ones are `before`, a line of their own, and never added
// (2026-12-29). The balance and REALIZED are the account's and hold every trade.
function adaptWallet(wallet, equityPoints, demoStats) {
  if (!wallet) return null;
  const o = demoStats?.overall || {};
  return {
    balance:    wallet.balance ?? 0,
    starting:   wallet.starting_balance ?? null,   // the demo config's value, or unknown (M12)
    cash:       wallet.cash ?? 0,
    invested:   wallet.invested ?? 0,
    realized:   wallet.realized_pnl ?? 0,
    unrealized: wallet.unrealized_pnl ?? 0,
    winRate:    o.win_rate ?? null,   // none closed yet is not a rate of zero
    trades:     o.trades ?? null,
    aTrade:     o.a_trade ?? null,
    tests:      demoStats?.tests ?? null,
    before:     demoStats?.before ?? null,
    avgWin:     o.avg_win ?? 0,
    avgLoss:    o.avg_loss ?? 0,
    inSession:  demoStats?.by_class?.in_session || null,
    statsSince: demoStats?.since ?? null,
    drawdown:   _maxDD(equityPoints),
  };
}

// Realized, win rate and trade stats come from the backend (/api/live/stats,
// db.live_trade_stats): since the 2026-07-07 paper reset (live_config
// live_account_since; older rows belong to the old account, Niclas 2026-09-24),
// unverified rows excluded, and split by signal_class so the in-session figure is
// shown beside the all-input one (Finding 1, 2026-10-10). Computed here from raw
// rows until 2026-10-10, with its own copy of the reset date and filters.
function adaptLiveWallet(account, livePositions, starting, equityPoints, liveStats) {
  if (!account) return null;                                      // an account that has not answered is not one with nothing in it
  const unrealized = (livePositions || []).reduce((s, p) => s + (p.unrealized_pnl ?? 0), 0);
  const o  = liveStats?.overall || {};
  const is = liveStats?.by_class?.in_session || null;
  return {
    balance:    account.equity ?? 0,
    starting,
    cash:       account.cash ?? 0,
    invested:   (account.equity ?? 0) - (account.cash ?? 0),
    realized:   o.realized ?? null,   // no statistics (REAL books no trades yet, or the answer did not come) is not a trade record of zero (2026-12-26)
    unrealized,
    winRate:    o.win_rate ?? null,   // fraction, like the demo wallet
    trades:     o.trades ?? null,
    aTrade:     o.a_trade ?? null,
    avgWin:     o.avg_win ?? 0,
    avgLoss:    o.avg_loss ?? 0,
    inSession:  is,                // { trades, wins, win_rate, profit_factor, ... } or null
    statsSince: liveStats?.since ?? null,
    fees:       liveStats?.fees ?? null,  // { total, days, since, as_of, missing }; not netted into realized
    drawdown:   _maxDD(equityPoints),
  };
}

// The terminal's data, one entry per book (REAL tab phase 1, 2026-12-18; vault design note 2026-11-10). Every
// book-dependent panel reads D.books[mode]; a book without a key shows that, never another book's value (until 12-18
// twelve `mode === "live" ? D.liveX : D.X` ternaries sent every other mode, REAL included, to demo's data).
export function buildTerminalData(s) {
  const eq     = adaptEquity(s.equity,     s.wallet?.balance);
  const liveEq = adaptEquity(s.liveEquity, s.liveAccount?.equity);
  const realEq = adaptEquity(s.realEquity, s.realAccount?.equity);
  const rs = s.realStatus;
  const realOffline = !rs ? "status not read yet"
    : rs.configured === false ? "no real-account keys"
    : !rs.connected ? (rs.message || "not connected") : null;
  return {
    SECTORS:       buildSECTORS(s.sectors),
    EXCLUDED:      EXCLUDED_CODES,
    tickers:       adaptTickers(s.sectors),
    sectorMeta:    name => SECTOR_META[name] ?? { code: name, displayName: name },
    tickerOf:      n => adaptTickers(s.sectors).find(t => t.sym === n.t) ?? tileOf(n),
    gateLocks:     s.gateHist?.locks || s.liveGateHist?.locks || null,
    settings:      s.settings,
    books: {
      demo: { label: "DEMO", kind: "sim", offline: null, equity: s.equity ? eq : null,
              wallet: adaptWallet(s.wallet, eq, s.demoStats), funnel: adaptFunnel(s.gateHist?.funnel),
              positions: adaptPositions(s.wallet?.open_positions ?? []), gateRows: adaptGateRows(s.gateHist?.rows), gateDay: s.gateHist?.earlier_day ?? null, gateRead: !!s.gateHist?.locks,
              gateBlocked: null, trades: s.demoTrades, stats: s.demoStats ?? null, orders: null },
      live: { label: "LIVE", kind: "paper", offline: null, equity: s.liveEquity ? liveEq : null,
              wallet: adaptLiveWallet(s.liveAccount, s.livePositions, s.settings?.live?.starting_balance ?? null, liveEq, s.liveStats),     // the file's, or unknown (M12)
              funnel: adaptFunnel(s.liveGateHist?.funnel), positions: adaptPositions(s.livePositions),
              gateRows: adaptGateRows(s.liveGateHist?.rows), gateDay: s.liveGateHist?.earlier_day ?? null, gateRead: !!s.liveGateHist?.locks, gateBlocked: s.liveGateHist?.blocked_reason || null,
              trades: s.liveTrades, stats: s.liveStats, orders: s.liveOrders },
      // Phase 1 reads only: no gate, no booked trades. No file says what the account began with, so it is where its own curve begins, as the card
      // above the wallet says; until 2026-12-26 the two gave one account's change as +$50.00 and +$30.00 (tests: bookFields.test.jsx).
      real: { label: "REAL", kind: "real", offline: realOffline, equity: realOffline || !s.realEquity ? null : realEq,
              wallet: realOffline ? null : adaptLiveWallet(s.realAccount, s.realPositions, realEq[0]?.value ?? null, realEq, null),
              funnel: null, positions: realOffline ? null : adaptPositions(s.realPositions),
              gateRows: null, gateBlocked: null, trades: null, stats: null,
              orders: realOffline ? null : s.realOrders },
    },
  };
}

function adaptPositions(openPositions) {
  return (openPositions || []).map(p => ({
    sym:    p.ticker,
    id:     p.id,
    sector: (Object.entries(SECTOR_META).find(([, m]) => m.code === (SECTOR_META[p.sector ?? ""]?.code)) || [])[1]?.code ?? "",
    qty:    p.shares ?? p.qty ?? 1,
    entry:  p.avg_entry_price ?? p.price ?? 0,
    mkt:    p.current_price ?? p.avg_entry_price ?? p.price ?? 0,
    pnl:    p.unrealized_pnl ?? 0,
    pct:    p.unrealized_pct == null ? null : p.unrealized_pct * 100,   // unknown, not +0.00 % (M12)
    peak:   p.peak_price ?? p.current_price ?? p.avg_entry_price ?? p.price ?? 0,
    // null (not 0) when no internal OPEN row exists to compute this from —
    // e.g. a broker-side position with no matching live_trades row (untracked
    // or UNRECONCILED). Silently defaulting to 0 here is the same
    // fabricated-value anti-pattern as the 2026-08-06 reconciliation bug,
    // just in the display layer: "0d held" is indistinguishable from a
    // genuinely fresh same-day position. Render unknown as "—", not "0d".
    held:   p.days_held ?? null,
    tp:     null,
    sl:     p.sl_price ?? null,
    trail:  false,
  }));
}

function adaptFunnel(funnel) {
  if (!funnel || Object.keys(funnel).length === 0) return [];
  // Stages, labels and counts are computed in the backend from the one lock table
  // (backend/gate/lock_codes.py funnel_stages: stops per lock L0–L6, then executed and unknown; lock labels
  // phase 2). The executed row names how many entries used an overflow slot.
  const stages = (funnel.stages || []).map(s => ({
    stage: s.code,
    label: s.kind === "executed" ? `${s.label} · ${funnel.overflow_executed} overflow`
      : s.lock === 3 && funnel.l3_counted_since ? `${s.label} · counted since ${funnel.l3_counted_since.slice(0, 10)}` : s.label,
    count: s.count,
  }));
  return [{ stage: "POLLED", label: "Tickers polled", count: funnel.total_candidates ?? 0 }, ...stages];
}

// The lock prefix of a Settings/Promote label comes from the backend table, never a copy here.
function lockLabel(locks, key, label) {
  const lock = locks?.config_labels?.[key];
  return lock ? `${lock} — ${label}` : label;
}

function adaptGateRows(rows) {
  return (rows || []).map(r => ({
    ts:                  new Date(r.timestamp).getTime(),
    sym:                 r.ticker,
    sector:              SECTOR_META[r.sector]?.code ?? r.sector ?? "",
    score:               r.signal_score ?? 0,
    outcome:             r.gate_decision ?? "",
    overflow_slot:       !!r.overflow_slot,
    l3_score_threshold_min: r.l3_score_threshold_min ?? null,
    l1_eligibility_reason:        r.l1_eligibility_reason ?? null,
    l4_sentiment_summary:          r.l4_sentiment_summary ?? null,
    l5_positioning_checks: r.l5_positioning_checks ?? null,
    decision_reason:     r.decision_reason ?? null,
    stop_code:           r.stop_code ?? null,
    lock_states:         r.lock_states ?? null,
    badge:               r.badge ?? null,
    badge_kind:          r.badge_kind ?? null,
    reason_label:        r.reason_label ?? null,
  }));
}

// ── Settings modal ────────────────────────────────────────────────────────────

const SETTINGS_FIELDS = [
  { key: "l3_score_threshold_min",      label: "Fallback Threshold", step: 0.01, min: 0,    max: 1,
    hint: "The bar for a sector that has no calibrated one." },
  { key: "l4_sentiment_grok_min",  label: "Sentiment Min",  step: 0.01, min: -1, max: 1,
    hint: "Minimum Grok sentiment score to pass. 0.0 = neutral or better." },
  { key: "l6_review_claude_min", label: "Confidence Min", step: 0.01, min: 0, max: 1,
    hint: "Minimum Claude confidence score to pass. At 0.7 Claude must be fairly certain." },
  { key: "l0_portfolio_drawdown_guard_max",     label: "Last Stop, Under Highest",  step: 0.01, min: 0.01, max: 1,
    hint: "The last stop: when closed trades have taken the account this far under the highest it has had, the book buys nothing until somebody lifts it in M4 reset. M4's own halt at 16 % lifts itself after five sessions and does not move the highest (R242)." },
  { key: "take_profit_pct",      label: "Take Profit %",         step: 0.01, min: 0.01, max: 1, nullable: false,
    hint: "Sells when the price has risen this share over the entry." },
  { key: "stop_loss_pct",        label: "Stop Loss %",           step: 0.01, min: 0.01, max: 0.5, nullable: false,
    hint: "Hard exit if price falls this % below entry." },
  { key: "profit_lock_trigger_pct", label: "Profit-Lock Trigger %", step: 0.005, min: 0.005, max: 0.5, nullable: true,
    hint: "Once peak gain reaches this level, tighten trailing stop to Profit-Lock Trail %." },
  { key: "profit_lock_trail_pct",   label: "Profit-Lock Trail %",   step: 0.005, min: 0.005, max: 0.5, nullable: true,
    hint: "Trailing stop distance after profit-lock activates." },
  { key: "l2_risk_max_positions_count",        label: "Max Positions",         step: 1, min: 1, max: 20,
    hint: "How many names the book holds before it is full." },
  { key: "l2_risk_overflow_step", label: "Overflow Quant Step", step: 0.01, min: 0, max: 0.5,
    hint: "Each position beyond l2_risk_max_positions_count raises the quant threshold by this multiplier." },
  { key: "max_position_size",    label: "Max Position Size",     step: 0.01, min: 0.01, max: 0.5,
    hint: "Maximum fraction of account balance in a single position." },
  { key: "starting_balance",     label: "Starting Balance ($)",  step: 100,  min: 100,  max: 10000000,
    hint: "Account starting balance for position sizing and drawdown calculations." },
  { key: "max_hold_days",        label: "Time Stop (sessions)",  step: 1,    min: 1,    max: 90,
    hint: "Sells a trade after this many sessions." },
  { key: "l1_eligibility_vix_max",        label: "VIX Block Threshold",   step: 1,    min: 10,   max: 80,
    hint: "No new purchase while the VIX is at or over this." },
  { key: "l1_eligibility_macro_event_days",    label: "CPI/NFP Pre-Event Penalty Window (days)", step: 1, min: 0, max: 5,
    hint: "CPI and NFP block new entries on the release day only. In the N days before, entries are not blocked: the score takes the pre-event penalty (l1_eligibility_macro_pre_event_penalty) before the score test. FOMC blocks from 2 days before through the decision day. Post-event sessions are never blocked." },
  { key: "l2_risk_earnings_days", label: "Earnings Hard Block (days)", step: 1, min: 0, max: 7,
    hint: "Hard block: new entries within this many days of earnings are rejected. Pre-event only. Pairs with the near-term window below. Not firing in live: the earnings date never arrives (PRODUCTION_GAP row 8)." },
  { key: "l2_risk_earnings_near_days",    label: "Earnings Near-Term Window (days)", step: 1, min: 0, max: 30,
    hint: "Entries within this window (but outside the hard block) pass but receive a score penalty. Range: hard_block+1 to near_days." },
  { key: "l2_risk_earnings_near_penalty", label: "Earnings Near-Term Penalty", step: 0.05, min: 0, max: 0.5,
    hint: "Score multiplier reduction applied in the near-term window. 0.15 = 15% score reduction before the score test. Neither earnings rule has fired in live: the earnings date never arrives (PRODUCTION_GAP rows 8 and 9)." },
  { key: "l1_eligibility_cooloff_hours",   label: "Gate Cooloff (hours)",  step: 1,    min: 0,   max: 24,
    hint: "Prevents gate from re-evaluating same ticker within this many hours." },
  { key: "l2_risk_sector_cap_max",  label: "Max Sector Exposure",   step: 0.05, min: 0.05, max: 1,
    hint: "Maximum fraction of total account value in a single sector." },
  { key: "l1_eligibility_regime_on", label: "Regime Layer", kind: "switch",
    hint: "Off: every open sector may enter, the sector cap is flat, no size by the score within a sector, no lower bar for the watchlist, and no exit when a sector leaves the board (R225)." },
  { key: "l1_eligibility_market_trend_size", label: "Size Under SPY's Average", step: 0.1, min: 0, max: 1,
    hint: "The share of a position bought while SPY is under its 50-day average. 0 stops new entries (R226)." },
  { key: "l1_eligibility_position_open_count", label: "Trades a Name", step: 1, min: 1, max: 2,
    hint: "At 2 a held name that passes every lock again at or under what was paid is bought once more, with its own exits (S23). Demo only: live refuses it, since one bracket a name rests at the broker." },
  { key: "l3_score_threshold_on", label: "Score Bar", kind: "switch",
    hint: "Off, every name with a fresh signal may be bought: the book asks in an order of its own, five at a time, until its places are taken (S29). Demo only." },
  { key: "l5_positioning_leading_price", label: "L5's Price Checks", kind: "switch",
    hint: "Off, relative strength and volume are recorded and judge nothing; the options still do (S29). Demo only." },
  { key: "sectors_opened", label: "Closed Sectors Opened", kind: "sectors",
    hint: "The closed sectors this book may buy all the same (R220)." },
  { key: "names_added_count", label: "Names Added", step: 1, min: 0, max: 402,
    hint: "How many of the S&P 500's other members the book may buy beside our own names, by one lot over its open sectors (S37). Demo only: live refuses it." },
  { key: "report_hold_days", label: "Held After a Report", step: 1, min: 0, max: 60,
    hint: "Sessions a trade that stood open at its company's report is held after the market's answer, the stop loss alone in force; what would have sold it in between sells it then (R241). 0: its own exits. Demo only: live refuses it." },
];
const CLOSED_SECTORS = Object.keys(SECTOR_META).filter(s => SECTOR_META[s].excluded);

// The fields that are not a number: a rule that is on or off, and the closed sectors a book opens.
export function SettingsChoice({ field, value, onChange }) {
  if (field.kind === "switch") return (
    <select className="settings-input" aria-label={field.label} value={value ? "on" : "off"} onChange={e => onChange(e.target.value === "on")}>
      <option value="on">on</option><option value="off">off</option>
    </select>
  );
  const open = value || [];
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: "4px 12px" }}>
      {CLOSED_SECTORS.map(s => (
        <label key={s} style={{ fontSize: 11, color: "var(--text-2)" }}>
          <input type="checkbox" checked={open.includes(s)}
                 onChange={e => onChange(e.target.checked ? [...open, s].sort() : open.filter(x => x !== s))} /> {SECTOR_META[s].displayName}
        </label>
      ))}
    </div>
  );
}

function SectorThresholds({ fallback }) {
  const [open,       setOpen]       = React.useState(false);
  const [thresholds, setThresholds] = React.useState(null);
  const [recaling,   setRecaling]   = React.useState(false);

  React.useEffect(() => {
    fetch("/api/calibrate/ticker-thresholds").then(r => r.json()).then(d => setThresholds(d.thresholds || {})).catch(() => {});
  }, []);

  async function recalibrate() {
    setRecaling(true);
    try {
      const r = await fetch("/api/calibrate/ticker-thresholds", { method: "POST" });
      const d = await r.json();
      setThresholds(d.thresholds || {});
    } finally { setRecaling(false); }
  }

  const sorted = thresholds
    ? Object.entries(thresholds).sort((a, b) => b[1] - a[1])
    : null;

  return (
    <>
      <button className="sector-thresholds-toggle" onClick={() => setOpen(o => !o)}>
        <span>Per-Sector Thresholds</span>
        <span>{open ? "▲" : "▼"}</span>
      </button>
      {open && (
        <div className="sector-thresholds-body">
          {sorted && sorted.map(([k, v]) => (
            <div className="sector-thresh-row" key={k}>
              <span className="sector-thresh-name">{k}</span>
              <span className="sector-thresh-bar"><span className="sector-thresh-fill" style={{ width: `${v * 100}%` }} /></span>
              <span className="sector-thresh-val">{v.toFixed(3)}</span>
            </div>
          ))}
          {fallback != null && (
            <div className="sector-thresh-fallback">Fallback threshold: {fallback}</div>
          )}
          <button className="sector-thresh-recal" disabled={recaling} onClick={recalibrate}>
            {recaling ? "Recalibrating…" : "↻ Recalibrate"}
          </button>
        </div>
      )}
    </>
  );
}

// asksWhy: demo runs on its tests' results since 2026-12-28, so a change by hand says why and goes into demo's list with it
// (backend/demo_list.py). The server refuses one without; here the button waits for it.
const shown = v => Array.isArray(v) ? v.join(", ") || "none" : typeof v === "boolean" ? (v ? "on" : "off") : String(v);

// sources: what is known of each value (audit/PARAMETERS.json by /ops/config-sources). A field says when it holds another value than the one the
// tests stand behind, and when nobody has tested it; the rest is under the question mark.
export function SettingsCol({ title, config, accentColor, onSave, locks, sources, asksWhy = false }) {
  const [vals, setVals] = React.useState({});
  const [saved, setSaved] = React.useState(false);
  const [why, setWhy] = React.useState("");
  const changed = !!config && Object.keys(vals).some(k => JSON.stringify(vals[k]) !== JSON.stringify(config[k]));
  const waits = asksWhy && changed && why.trim().length < 10;

  React.useEffect(() => {
    if (config) setVals(config);
  }, [config]);

  function handleSave() {
    onSave(asksWhy ? { ...vals, reason: why.trim() } : vals);
    setWhy("");
    setSaved(true);
    setTimeout(() => setSaved(false), 2000);
  }

  return (
    <div>
      <div className="settings-col-title" style={{ color: accentColor }}>{title}</div>
      {SETTINGS_FIELDS.map(f => {
        const val = vals[f.key] ?? "";
        const isEnabled = val !== null && val !== "" && !(f.nullable === true && Number(val) === 0);
        const isNullable = f.nullable === true;
        const known = sources?.[f.key];
        const other = known?.kind === "measured" && val !== "" && JSON.stringify(vals[f.key]) !== JSON.stringify(known.value);
        const borderColor = other ? "#e8a020" : undefined;
        return (
          <div className="settings-field" key={f.key}>
            <div className="settings-label">
              {lockLabel(locks, f.key, f.label)}
              {f.hint && <span style={{ marginLeft: 6, opacity: 0.5, fontSize: 9, fontStyle: "italic" }} title={[f.hint, known?.source].filter(Boolean).join("\n\n")}>?</span>}
            </div>
            {f.kind ? <SettingsChoice field={f} value={vals[f.key]} onChange={v => setVals(p => ({ ...p, [f.key]: v }))} /> : <input
              className="settings-input" type="number"
              step={f.step} min={f.min} max={f.max}
              value={val}
              placeholder={isNullable ? "disabled" : ""}
              onChange={e => {
                const raw = e.target.value;
                // 12-18: the old `|| raw` form kept "" (NaN) and turned 0 into "0"; the backend now refuses both.
                const num = raw === "" ? NaN : parseFloat(raw);
                // A cleared nullable field is 0 (off to the exit code), never null: a null config value halts the book.
                setVals(p => ({ ...p, [f.key]: raw === "" ? (isNullable ? 0 : "") : (Number.isNaN(num) ? raw : num) }));
              }}
              style={{
                ...(isNullable && !isEnabled ? { opacity: 0.35 } : {}),
                ...(borderColor ? { borderColor, boxShadow: `0 0 0 1px ${borderColor}` } : {}),
              }}
            />}
            {other && <div style={{ fontSize: 10, color: borderColor, marginTop: 3, fontWeight: 600 }}>⚠ The tests stand behind {shown(known.value)}</div>}
            {known?.kind === "chosen" && <div style={{ fontSize: 10, color: "var(--text-3)", marginTop: 3 }}>never tested, chosen by hand</div>}
          </div>
        );
      })}
      {asksWhy && changed && (
        <div className="settings-field">
          <div className="settings-label">Why</div>
          <input className="settings-input" type="text" value={why} aria-label={`Why ${title} is changed`}
            placeholder="goes into demo's list as your word" onChange={e => setWhy(e.target.value)} />
        </div>
      )}
      <button className={`settings-save-btn ${saved ? "saved" : ""}`} onClick={handleSave} disabled={waits}
        title={waits ? "Say why first: demo runs on its tests' results" : undefined}>
        {saved ? "✓ Saved" : `Save ${title}`}
      </button>
    </div>
  );
}

function TickersTab({ tickers, onAdd, onRemove }) {
  const [inputs, setInputs] = React.useState({});
  if (!tickers) return <p style={{ color: "var(--text-3)" }}>Loading…</p>;
  return (
    <div style={{ maxHeight: 400, overflowY: "auto", paddingRight: 4 }}>
      {Object.entries(tickers).map(([sector, cfg]) => (
        <div className="ticker-sector" key={sector}>
          <div className="ticker-sector-name">{sector} <span style={{ color: "var(--text-3)" }}>· ETF: {cfg.etf}</span></div>
          <div className="ticker-chips">
            {cfg.tickers.map(t => (
              <div className="ticker-chip" key={t}>
                {t}
                <button className="ticker-chip-remove" onClick={() => onRemove(sector, t)}>×</button>
              </div>
            ))}
          </div>
          <div className="ticker-add-row">
            <input className="ticker-add-input" placeholder="AAPL"
              value={inputs[sector] || ""}
              onChange={e => setInputs(p => ({ ...p, [sector]: e.target.value.toUpperCase() }))}
              onKeyDown={e => {
                if (e.key === "Enter" && inputs[sector]?.trim()) {
                  onAdd(sector, inputs[sector].trim());
                  setInputs(p => ({ ...p, [sector]: "" }));
                }
              }}
            />
            <button className="ticker-add-btn" onClick={() => {
              if (inputs[sector]?.trim()) {
                onAdd(sector, inputs[sector].trim());
                setInputs(p => ({ ...p, [sector]: "" }));
              }
            }}>+ Add</button>
          </div>
        </div>
      ))}
    </div>
  );
}

function SettingsModal({ settings, tickers, locks, onSave, onTickerAdd, onTickerRemove, onClose }) {
  const [activeTab, setActiveTab] = React.useState("thresholds");
  const [sources, setSources] = React.useState(null);
  React.useEffect(() => { fetch("/api/ops/config-sources").then(r => (r.ok ? r.json() : null)).then(setSources).catch(() => {}); }, []);
  return (
    <div className="modal-overlay" onClick={onClose}>
      <div className="modal" style={{ width: 660 }} onClick={e => e.stopPropagation()}>
        <div className="modal-title" style={{ marginBottom: 12 }}>Settings</div>
        <div className="settings-tabs">
          <button className={`settings-tab ${activeTab === "thresholds" ? "active" : ""}`} onClick={() => setActiveTab("thresholds")}>Thresholds</button>
          <button className={`settings-tab ${activeTab === "tickers"    ? "active" : ""}`} onClick={() => setActiveTab("tickers")}>Tickers</button>
          <button className={`settings-tab ${activeTab === "m4reset"    ? "active" : ""}`} onClick={() => setActiveTab("m4reset")}>M4 reset</button>
        </div>
        {activeTab === "thresholds" && (
          <>
            <div className="modal-sub" style={{ marginBottom: 16 }}>Changes take effect on the next gate cycle. No restart required.</div>
            <div className="settings-grid">
              <SettingsCol title="Demo" config={settings?.demo} accentColor="var(--text-2)" locks={locks} sources={sources?.demo} asksWhy onSave={vals => onSave("demo", vals)} />
              <SettingsCol title="Live" config={settings?.live} accentColor="var(--green)"  locks={locks} sources={sources?.live} onSave={vals => onSave("live", vals)} />
              <SectorThresholds fallback={settings?.demo?.l3_score_threshold_min} />
            </div>
          </>
        )}
        {activeTab === "tickers" && (
          <>
            <div className="modal-sub" style={{ marginBottom: 16 }}>Add or remove tickers per sector. Changes apply on the next poll cycle.</div>
            <TickersTab tickers={tickers} onAdd={onTickerAdd} onRemove={onTickerRemove} />
          </>
        )}
        {activeTab === "m4reset" && (
          <>
            <div className="modal-sub" style={{ marginBottom: 16 }}>Resets M4 rule 1 (the realised drawdown) in one book, or lifts its last stop, only while it stands failed. The expectancy rule and the daily cap are not reset (R174 a, R242).</div>
            <M4ResetTab />
          </>
        )}
        <div className="modal-actions" style={{ marginTop: 16 }}>
          <button className="btn-cancel" onClick={onClose}>Close</button>
        </div>
      </div>
    </div>
  );
}

// ── Promote modal ─────────────────────────────────────────────────────────────

// What demo tries reaches live by its own ruling (R223 a): the server leaves those keys alone (live_config.own_ruling) and the window says which.
export function PromoteModal({ config, locks, onConfirm, onCancel }) {
  const { live, demo } = config;
  const held = config.own_ruling ? new Set(config.own_ruling) : null;            // null: demo's list could not be read, and nothing is promoted
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const goes = held ? Object.keys(CONFIG_LABELS).filter(key => !held.has(key)) : [];
  const stays = Object.keys(CONFIG_LABELS).filter(key => held?.has(key) && !same(demo?.[key], live?.[key]));
  const nothing = !goes.some(key => !same(demo?.[key], live?.[key]));
  const pct = v => `${(v * 100).toFixed(1)}%`;
  const fmt = (key, v) => {
    if (key === "l2_risk_max_positions_count")  return v;
    if (typeof v === "number" && v < 2) return pct(v);
    return v;
  };
  return (
    <div className="modal-overlay" onClick={onCancel}>
      <div className="modal" onClick={e => e.stopPropagation()}>
        <div className="modal-title">Promote Demo Settings to Live</div>
        <div className="modal-sub">This will overwrite the live gate config with the current demo thresholds. Changes take effect on the next gate cycle.</div>
        <table className="modal-table">
          <thead><tr><th>Setting</th><th>Demo (source)</th><th>Live (after promote)</th></tr></thead>
          <tbody>
            {goes.map(key => {
              const liveVal = live?.[key], demoVal = demo?.[key];
              const changed = liveVal !== demoVal;
              return (
                <tr key={key}>
                  <td>{lockLabel(locks, key, CONFIG_LABELS[key])}</td>
                  <td>{demoVal != null ? fmt(key, demoVal) : "—"}</td>
                  <td className={changed ? "changed" : ""}>{liveVal != null ? fmt(key, liveVal) : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div className="modal-sub" data-testid="held-back">
          {!held ? "Demo's list of differences could not be read, so nothing can be promoted."
            : stays.length ? `Demo's own, each with a ruling of its own to come: ${stays.map(key => CONFIG_LABELS[key]).join(", ")}. They stay in demo.` : ""}
          {held && nothing ? " Nothing else differs, so there is nothing to promote." : ""}
        </div>
        <div className="modal-actions">
          <button className="btn-cancel" onClick={onCancel}>Cancel</button>
          <button className="btn-confirm" onClick={onConfirm} disabled={nothing}>Confirm Promote</button>
        </div>
      </div>
    </div>
  );
}

// ── Terminal display ──────────────────────────────────────────────────────────
// Fixed since 2026-10-10 (Niclas: "drop the tweak knobs, I'm happy either way design as
// is"): the Tweaks panel and its localStorage-backed knobs are gone; these were its
// defaults.
const TERMINAL_DISPLAY = {
  density: "comfortable",
  theme:   "dark",
  palette: "mint",
  font:    "mono",
  layout:  "regime-hero",
};

// ── App ───────────────────────────────────────────────────────────────────────

export default function App() {
  const [, setNamesKnown] = useState(0);                 // the index's names have come: every page is drawn once more with them
  useEffect(() => { loadCompanyNames().then(setNamesKnown).catch(() => {}); }, []);     // without them a ticker stands alone, as before

  // ── Demo state ─────────────────────────────────────────────────────────────
  const [sectors,     setSectors]     = useState([]);
  const [wallet,      setWallet]      = useState(null);
  const [gateHist,    setGateHist]    = useState({ rows: [], funnel: null });
  const [equity,      setEquity]      = useState(null);          // null until it has answered
  const [demoTrades,  setDemoTrades]  = useState([]);

  // ── Live state ─────────────────────────────────────────────────────────────
  const [liveStatus,    setLiveStatus]    = useState(null);
  const [liveAccount,   setLiveAccount]   = useState(null);
  const [livePositions, setLivePositions] = useState([]);
  const [liveOrders,    setLiveOrders]    = useState([]);
  const [liveTrades,    setLiveTrades]    = useState([]);
  const [liveStats,     setLiveStats]     = useState(null);
  const [demoStats,     setDemoStats]     = useState(null);
  const [liveGateHist,  setLiveGateHist]  = useState({ rows: [], funnel: null });
  const [liveEquity,    setLiveEquity]    = useState(null);

  // ── REAL state (phase 1, read-only: backend/routers/real_router.py) ─────────
  const [realStatus,    setRealStatus]    = useState(null);
  const [realAccount,   setRealAccount]   = useState(null);
  const [realPositions, setRealPositions] = useState([]);
  const [realOrders,    setRealOrders]    = useState([]);
  const [realEquity,    setRealEquity]    = useState(null);

  // ── UI state ────────────────────────────────────────────────────────────────
  const [settings,      setSettings]      = useState(null);
  const [tickers,       setTickers]       = useState(null);
  const [showSettings,  setShowSettings]  = useState(false);
  const [showPromote,   setShowPromote]   = useState(false);


  // ── Fetch ───────────────────────────────────────────────────────────────────
  function fetchDemoData() {
    pollOnce("/api/sectors").then(d => setSectors(d || [])).catch(() => {});
    pollOnce("/api/wallet").then(d => setWallet(d || null)).catch(() => {});
    pollOnce("/api/gate/history").then(d => setGateHist(d || { rows: [], funnel: null })).catch(() => {});
    pollOnce("/api/wallet/equity").then(d => setEquity(d || [])).catch(() => {});
    pollOnce("/api/demo/stats").then(d => setDemoStats(d || null)).catch(() => {});
    pollOnce("/api/demo/trades").then(d => setDemoTrades(Array.isArray(d) ? d : d?.trades || [])).catch(() => {});
  }

  function fetchLiveData() {
    pollOnce("/api/live/status").then(d => setLiveStatus(d)).catch(() => setLiveStatus({ enabled: false, connected: false }));
    pollOnce("/api/live/account").then(d => setLiveAccount(d)).catch(() => {});
    pollOnce("/api/live/positions").then(d => setLivePositions(d || [])).catch(() => {});
    pollOnce("/api/live/orders").then(d => setLiveOrders(d || [])).catch(() => {});
    pollOnce("/api/live/trades").then(d => setLiveTrades(d || [])).catch(() => {});
    pollOnce("/api/live/stats").then(d => setLiveStats(d || null)).catch(() => {});
    pollOnce("/api/live/gate/history").then(d => setLiveGateHist(d || { rows: [], funnel: null })).catch(() => {});
    pollOnce("/api/live/equity").then(d => setLiveEquity(d || [])).catch(() => {});
  }

  function fetchRealData() {
    // Status first: without keys the other endpoints answer 503 and are not asked (the tab shows OFFLINE).
    pollOnce("/api/real/status").then(st => {
      setRealStatus(st);
      if (!st?.configured || !st?.connected) return;
      pollOnce("/api/real/account").then(d => setRealAccount(d)).catch(() => {});
      pollOnce("/api/real/positions").then(d => setRealPositions(d || [])).catch(() => {});
      pollOnce("/api/real/orders").then(d => setRealOrders(d || [])).catch(() => {});
      pollOnce("/api/real/equity").then(d => setRealEquity(d || [])).catch(() => {});
    }).catch(() => setRealStatus({ configured: null, connected: false, message: "status unreadable" }));
  }

  function fetchSettings() {
    fetchWithRetry("/api/settings").then(d => setSettings(d || null)).catch(() => {});
    fetchWithRetry("/api/tickers").then(d => setTickers(d || null)).catch(() => {});
  }

  function fetchAuditReports() {
  }

  useEffect(() => {
    fetchDemoData();
    fetchLiveData();
    fetchRealData();
    fetchSettings();
    fetchAuditReports();
    const iv = setInterval(() => { fetchDemoData(); fetchLiveData(); fetchRealData(); }, 30_000);
    return () => clearInterval(iv);
  }, []);

  // ── Adapted data ────────────────────────────────────────────────────────────
  const adaptedData = useMemo(() => buildTerminalData({
    sectors, wallet, gateHist, liveGateHist, equity, liveEquity, liveAccount, livePositions,
    settings, demoTrades, liveTrades, liveOrders, liveStats, demoStats,
    realStatus, realAccount, realPositions, realOrders, realEquity,
  }), [sectors, wallet, gateHist, liveGateHist, equity, liveEquity, liveAccount, livePositions, settings, demoTrades, liveTrades, liveOrders, liveStats, demoStats, realStatus, realAccount, realPositions, realOrders, realEquity]);

  const marketOpen = isMarketOpen();

  return (
    <>
      <style>{CSS}</style>

      {/* ── Main dashboard ──────────────────────────────────────────────── */}
      {/* Terminal is the only design (Atlas removed 2026-10-10; ruled 06-25 in a TODO that lost its
          only reader, the CI nightly audit's LLM check, two days later). */}
      <ErrorBoundary label="Terminal">
        <ApexTerminal
          tweaks={TERMINAL_DISPLAY}
          data={adaptedData}
          marketOpen={marketOpen}
          onSettings={() => setShowSettings(true)}
          onPromote={liveStatus?.enabled ? () => setShowPromote(true) : null}
        />
      </ErrorBoundary>


      {/* ── Modals ──────────────────────────────────────────────────────── */}
      {showSettings && (
        <SettingsModal
          settings={settings}
          tickers={tickers}
          locks={gateHist.locks || liveGateHist.locks}
          onSave={(side, updates) => {
            fetch(`/api/settings/${side}`, {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify(updates),
            }).then(r => r.ok ? fetchSettings()
              : r.json().then(d => window.alert(`${side} settings not saved: ${d.detail}`)));
          }}
          onTickerAdd={(sector, ticker) =>
            fetch(`/api/tickers/${sector}/add?ticker=${ticker}`, { method: "POST" }).then(() => fetchDemoData())
          }
          onTickerRemove={(sector, ticker) =>
            fetch(`/api/tickers/${sector}/remove?ticker=${ticker}`, { method: "POST" }).then(() => fetchDemoData())
          }
          onClose={() => setShowSettings(false)}
        />
      )}

      {showPromote && settings && (
        <PromoteModal
          config={settings}
          locks={gateHist.locks || liveGateHist.locks}
          onConfirm={async () => {
            await fetch("/api/live/config/promote", { method: "POST" });
            setShowPromote(false);
            fetchLiveData();
          }}
          onCancel={() => setShowPromote(false)}
        />
      )}
    </>
  );
}
