// @vitest-environment jsdom
// The three books show the same facts in the same fields (Niclas 2026-10-31: "bra förslag"; what may differ, his rulings of 2026-11-23; picked
// 2026-12-26). One account, with the same money, positions, trades and gate rows, is given to demo, live and real, each in its own backend's form,
// and every card of the three pages is read whole. What one page says and another does not stands below with its reason, or the test names it; and
// a reason whose difference is gone fails too. On its first run it found real's orders under live's name, one account's change as two sums on the
// same page, a record of zero trades where nothing was known, and a demo log that did not say since when.
import React from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render } from "@testing-library/react";
import ApexTerminal from "../components/ApexTerminal.jsx";
import { buildTerminalData } from "../App.jsx";

// ── one account, in each book's own form ─────────────────────────────────────

const IN = "2026-12-01T15:00:00+00:00", OUT = "2026-12-10T16:00:00+00:00";
const position = { ticker: "NVDA", sector: "Technology", current_price: 110, unrealized_pnl: 30, unrealized_pct: 0.1, days_held: 4, sl_price: 92, id: 7 };
const won = { ticker: "AAPL", sector: "Technology", timestamp: IN, exited_at: OUT, pnl: 40, outcome: "WIN", exit_reason: "TP" };
const lost = { ...won, pnl: -20, outcome: "LOSS", exit_reason: "SL" };
const stats = { since: "2026-07-07", overall: { trades: 2, wins: 1, win_rate: 0.5, realized: 20, avg_win: 40, avg_loss: 20, a_trade: 0.025 },
  by_class: { in_session: { trades: 2, wins: 1, win_rate: 0.5, profit_factor: 2 } } };
const equity = [{ ts: "Start", balance: 10000 }, { ts: "2026-12-10", balance: 10100 }, { ts: "2026-12-17", balance: 10050 }];
const locks = { columns: [{ lock: 1, head: "ONE", label: "ELIGIBILITY" }], marks: { pass: "✓" }, config_labels: {}, detail_labels: {} };
const gate = { locks, blocked_reason: null, funnel: { total_candidates: 5, overflow_executed: 0, stages: [{ code: "X", label: "FIRST", kind: "lock", lock: 1, count: 3 }] },
  rows: [{ timestamp: "2026-12-17T15:00:00+00:00", ticker: "MSFT", sector: "Technology", signal_score: 0.7, gate_decision: "FILTERED", lock_states: ["pass"], badge: "STOPPED", badge_kind: "filtered", decision_reason: "why" }] };
const settings = { starting_balance: 10000, l2_risk_max_positions_count: 9, l2_risk_sector_cap_max: 0.3 };
const orders = [{ id: "o1", side: "buy", ticker: "NVDA", qty: 3, filled_qty: 3, filled_price: 100, status: "filled", submitted_at: IN }];
const account = { equity: 10050, cash: 9720 };
const held = [{ ...position, avg_entry_price: 100, qty: 3 }];
const facts = {
  sectors: [{ sector: "Technology", etf: "XLK", avg_signal: 0.6, tickers: [{ ticker: "NVDA", signal_score: 0.7, price: 110 }] }], regimeData: null, settings: { demo: settings, live: settings },
  wallet: { balance: 10050, starting_balance: 10000, cash: 9720, invested: 330, realized_pnl: 20, unrealized_pnl: 30, win_rate: 0.5, total_trades: 2, open_positions: [{ ...position, price: 100, shares: 3 }] },
  equity, gateHist: gate, demoStats: stats, demoTrades: [{ ...won, price: 100, price_exit: 110 }, { ...lost, price: 100, price_exit: 95 }],
  liveAccount: account, livePositions: held, liveOrders: orders, liveEquity: equity, liveGateHist: gate, liveStats: { ...stats, fees: { total: -1.87, days: 9, since: "2026-07-07", as_of: OUT } },
  liveTrades: [{ ...won, entry_price: 100, exit_price: 110 }, { ...lost, entry_price: 100, exit_price: 95 }],
  realStatus: { configured: true, connected: true }, realAccount: account, realPositions: held, realOrders: orders, realEquity: equity,
};
const risk = { positions: [{ ticker: "NVDA", id: 7, stop: 92, target: 106, anchor: 100, lock_at: 104, locked: false, sessions_left: 19 }], halt: { max: 0.16, drawdown: 0.01, peak: 10100, equity: 10050, room: 1500, halted: false } };
const today = { session: "2026-12-17", is_today: true, looked_at: 3, bought: [], sold: [], last_bought: IN, sessions_since_bought: 6, reasons: [{ code: "A", words: "already held", tickers: ["GD"], detail: null }] };
const month = { days: [{ date: "2026-12-10", pnl: 20, n: 2, wins: 1 }], unplaced: 0 };
const answers = {
  "/api/ops/cockpit": { books: { demo: { risk, today }, live: { risk, today } } },                 // backend/cockpit.py knows two books
  "/api/ops/names": { by: "order", names: 1, held: 0, asked: 0, bought: 0, next: ["NVDA"], sectors: [{ sector: "Technology", names: [{ t: "NVDA", c: "NVIDIA", rank: 1, score: 0.7, bar: 0.6, price: 110, chg: 1, state: "waiting" }] }] },
  "/api/demo/pnl_calendar": month, "/api/live/pnl_calendar": month, "/api/watchlist": [],
};

// ── what may differ, and why ─────────────────────────────────────────────────

const PHASE_1 = "real's first phase reads the account alone: no gate, no booked trades, no settings of its own (Niclas 2026-12-18: \"Ja vi tar A\")";
const MAY_DIFFER = {
  "demo and live": {
    "WALLET": { demo: ["SIM · $10,000", "REALIZED · PRE-FEE"], live: ["ALPACA · PAPER", "REALIZED", "FEES", "−", "$1.87"], why: "which account it is; and the simulator charges no fees, live's stand by themselves (Niclas 2026-11-23)" },
    "ORDER HISTORY": { only: "live", why: "the simulator sends no orders to anybody" },
  },
  "live and real": {
    "WALLET": { live: ["ALPACA · PAPER", "$20.00", "WIN RATE FROM 2026-07-07", "50%", "CLOSED FROM 2026-07-07", "2", "+2.5%", "50% · n 2", "2.00", "FEES", "−", "$1.87"],
                real: ["ALPACA", "—", "WIN RATE", "—", "CLOSED", "—", "—", "—", "—"], why: PHASE_1 },
    "OPEN POSITIONS": { live: ["9", "30% SECTOR CAP BASE", "Entry", "The profit lock starts here", "−16.4%", "−3.6%", "of", "23"], real: ["—", "SECTOR CAP —", "—"], why: PHASE_1 },
    "REALISED P&L": { real: ["No trades booked for", "(phase 1 reads the account only)"], why: PHASE_1 },
    ...Object.fromEntries(["TODAY, AND WHY", "NAMES", "GATE ACTIVITY", "TRADE HISTORY", "RISK"].map(card => [card, { only: "live", why: PHASE_1 }])),
    "SIGNAL GRID": { only: "real", why: "the names by their scores, where a book has no list of its own yet; " + PHASE_1 },
  },
};

// ── the pages, read whole ────────────────────────────────────────────────────

beforeEach(() => {
  vi.useFakeTimers({ now: new Date("2026-12-17T20:00:00Z"), toFake: ["Date"] });
  vi.stubGlobal("fetch", vi.fn(url => Promise.resolve({ ok: true, json: () => Promise.resolve(answers[String(url).split("?")[0]] ?? {}) })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

// {card: every text in it, in order}, the book's own name left out; a card is named by its title up to the first dot. Folded cards are opened first.
async function page(mode, given = facts) {
  let got;
  await act(async () => { got = render(<ApexTerminal tweaks={{ mode }} data={buildTerminalData(given)} marketOpen={false} />); });
  const own = new RegExp(`\\s*·?\\s*\\b${mode.toUpperCase()}\\b`), root = got.container.querySelector(".t-grid"), cards = {};
  for (const fold of root.querySelectorAll(".t-card-head[style*='pointer']")) fireEvent.click(fold);
  for (const card of root.querySelectorAll(".t-card")) {
    const texts = [], walk = document.createTreeWalker(card, NodeFilter.SHOW_TEXT);
    while (walk.nextNode()) texts.push(walk.currentNode.textContent.replace(own, "").trim());
    cards[card.querySelector(".t-card-title").textContent.split("·")[0].trim()] = texts.filter(t => t && t !== "·");
  }
  cleanup();
  return cards;
}

// What stands in `a` and not in `b`, counted: a text twice in one and once in the other stands once.
function onlyIn(a, b) {
  const left = [...b];
  return a.filter(t => { const i = left.indexOf(t); if (i >= 0) left.splice(i, 1); return i < 0; });
}
function differences(a, b, x, y) {
  const out = {};
  for (const card of new Set([...Object.keys(x), ...Object.keys(y)])) {
    if (!x[card] || !y[card]) { out[card] = { only: x[card] ? a : b }; continue; }
    const [ours, theirs] = [onlyIn(x[card], y[card]), onlyIn(y[card], x[card])];
    if (ours.length || theirs.length) out[card] = { [a]: ours, [b]: theirs };
  }
  return out;
}
const allowed = pair => Object.fromEntries(Object.entries(MAY_DIFFER[pair]).map(([card, { why, ...d }]) => [card, d]));

describe("one account shown as each of the three books", () => {
  it("demo and live say the same but for what stands in the list", async () => {
    expect(differences("demo", "live", await page("demo"), await page("live"))).toEqual(allowed("demo and live"));
  });
  it("live and real say the same but for what stands in the list", async () => {
    const got = differences("live", "real", await page("live"), await page("real"));
    got["REALISED P&L"] = { real: got["REALISED P&L"].real };                          // live's month, day by day, against one sentence
    expect(got).toEqual(allowed("live and real"));
  });
  it("demo and live hold the same cards in the same places, gate activity between the sectors and the watchlist", async () => {
    const [demo, live] = [Object.keys(await page("demo")), Object.keys(await page("live"))];
    expect(demo).toEqual(live.filter(card => card !== "ORDER HISTORY"));
    expect(demo.slice(demo.indexOf("SECTORS"), demo.indexOf("SECTORS") + 3)).toEqual(["SECTORS", "GATE ACTIVITY", "WATCHLIST"]);
  });
  it("the allocation by sector stands only where the regime layer is on, and the floor is said only where there is one", async () => {
    answers["/api/sectors/regime-bayes"] = { available: true, date: "2026-12-16", stale: false, leaderboard: [{ sector: "Technology", rank: 1, posterior: 0.6, adjusted_score: 0.4, allocation: 0.5, delta: 0.01, signal_trace: {} }] };
    try {
      const given = { ...facts, settings: { live: { ...settings, l1_eligibility_regime_on: true, l3_score_threshold_on: true }, demo: { ...settings, l1_eligibility_regime_on: false, l3_score_threshold_on: false } } };
      const [demo, live, unknown] = [await page("demo", given), await page("live", given), await page("demo")];
      expect([demo, live, unknown].map(p => p.SECTORS.includes("ALLOCATION"))).toEqual([false, true, true]);          // a setting not read yet hides nothing
      expect([demo, live].map(p => p.SECTORS.some(t => t.includes("stops nobody here")))).toEqual([true, false]);
    } finally { delete answers["/api/sectors/regime-bayes"]; }
  });
  it("control: a field one book loses is named with its card", async () => {
    const lacks = { ...facts, livePositions: [{ ...held[0], days_held: null }], demoStats: null };
    const got = differences("demo", "live", await page("demo", lacks), await page("live", lacks));
    expect(got["OPEN POSITIONS"]).toEqual({ demo: ["4d", "23"], live: ["—", "19"] });
    expect(got["TRADE HISTORY"]).toEqual({ demo: ["STATS UNAVAILABLE"], live: ["1", "W", "1", "L", "SINCE", "2026-07-07"] });
  });
  it("every difference has its reason", () => {
    for (const pair of Object.values(MAY_DIFFER)) for (const d of Object.values(pair)) expect(d.why.length).toBeGreaterThan(20);
  });
});

describe("what the first run found (2026-12-26)", () => {
  it("one account's change is one sum on real's page", async () => {
    const real = await page("real");
    for (const card of ["EQUITY", "WALLET"]) expect(real[card]).toEqual(expect.arrayContaining(["50.00", "+0.50%"]));
  });
  it("demo's log counts the trades bought since its series began, and keeps the older ones under their own line", async () => {      // 2026-12-30: "73W 41L SINCE 2026-12-28", all of them older
    const trade = (id, ticker, day, outcome) => ({ id, ticker, sector: "Technology", timestamp: `${day}T15:00:00+00:00`, exited_at: outcome === "OPEN" ? null : OUT, price: 100, price_exit: outcome === "OPEN" ? null : 110, pnl: 1, outcome });
    const series = { ...stats, since: "2026-12-08", overall: { ...stats.overall, trades: 1, wins: 1 }, before: { since: "2026-03-30", overall: { ...stats.overall, trades: 3, wins: 2 } } };
    const log = async demoStats => (await page("demo", { ...facts, demoStats, demoTrades: [trade(1, "OLDX", "2026-12-07", "WIN"), trade(2, "HELD", "2026-12-07", "OPEN"), trade(3, "NEWX", "2026-12-08", "WIN")] }))["TRADE HISTORY"].join(" ");
    const said = await log(series);
    expect(said).toMatch(/^TRADE HISTORY 1 W 0 L SINCE 2026-12-08 1 OPEN /);
    expect(["HELD", "NEWX", "BOUGHT BEFORE", "2 W 1 L", "OLDX"].map(s => said.indexOf(s))).toEqual(["HELD", "NEWX", "BOUGHT BEFORE", "2 W 1 L", "OLDX"].map(s => said.indexOf(s)).sort((x, y) => x - y));
    expect(said).toContain("BOUGHT BEFORE 2026-12-08 , KEPT AS DATA");
    const unread = await log(null);
    expect(unread).toContain("STATS UNAVAILABLE");
    expect(unread).not.toContain("BOUGHT BEFORE");
    expect(unread).toContain("OLDX");                                              // nothing is hidden for want of the figures
  });
  it("an account that has not answered is not one with nothing in it", async () => {
    const live = await page("live", { ...facts, liveAccount: null });
    expect(live["WALLET"]).toEqual(["WALLET", "OFFLINE", "no answer from the account yet"]);
  });
});
