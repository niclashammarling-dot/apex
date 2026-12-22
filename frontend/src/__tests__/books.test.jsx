// @vitest-environment jsdom
// REAL tab phase 1 (2026-12-18, test tool ruled the same day: "Ja vi tar A"): every book-dependent panel reads
// D.books[mode]. Distinct sentinels are planted in demo, live and real; each mode must show its own and no other's.
// Founding risk: twelve `mode === "live" ? D.liveX : D.X` ternaries sent every other mode, REAL included, to demo's
// data with no error (memory feedback_apex_live_demo_wiring_parity; vault design note 2026-11-10).
import React from "react";
import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, cleanup } from "@testing-library/react";
import ApexTerminal from "../components/ApexTerminal.jsx";
import { buildTerminalData } from "../App.jsx";

const pos = (ticker) => ({ ticker, sector: "Technology", shares: 3, qty: 3, entry_price: 10, current_price: 11,
                           unrealized_pnl: 3, market_value: 33 });
const input = (real) => ({
  sectors: [], regimeData: null, settings: null, auditReports: [],
  wallet: { balance: 11111.11, starting_balance: 10000, open_positions: [pos("DMOX")] },
  equity: [{ ts: "Start", balance: 10000 }, { ts: "2026-12-17", balance: 11111.11 }],
  gateHist: { rows: [], funnel: null }, demoTrades: [],
  liveAccount: { equity: 22222.22, cash: 1000 }, livePositions: [pos("LVEX")], liveOrders: [], liveTrades: [],
  liveStats: null, liveGateHist: { rows: [], funnel: null },
  liveEquity: [{ ts: "Start", balance: 20000 }, { ts: "2026-12-17", balance: 22222.22 }],
  ...real,
});
const REAL_ON = { realStatus: { configured: true, connected: true }, realAccount: { equity: 33333.33, cash: 2000 },
                  realPositions: [pos("RLAX")], realOrders: [],
                  realEquity: [{ ts: "Start", balance: 30000 }, { ts: "2026-12-17", balance: 33333.33 }] };
const SENT = { demo: ["11,111.11", "DMOX"], live: ["22,222.22", "LVEX"], real: ["33,333.33", "RLAX"] };

beforeEach(() => {   // panels that fetch on their own get an empty answer
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({}) })));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const textIn = (mode, real) =>
  render(<ApexTerminal tweaks={{ mode }} data={buildTerminalData(input(real))} marketOpen={false} />).container.textContent;

describe("each book shows only its own data", () => {
  for (const mode of ["demo", "live", "real"]) {
    it(`${mode}`, () => {
      const text = textIn(mode, REAL_ON);
      for (const s of SENT[mode]) expect(text).toContain(s);
      for (const other of Object.keys(SENT).filter(m => m !== mode))
        for (const s of SENT[other]) expect(text).not.toContain(s);
    });
  }
});

describe("REAL without keys is OFFLINE, never another book's data", () => {
  it("shows OFFLINE and no demo or live sentinel", () => {
    const text = textIn("real", { realStatus: { configured: false, connected: false } });
    expect(text).toContain("OFFLINE");
    expect(text).toContain("no real-account keys");
    for (const s of [...SENT.demo, ...SENT.live]) expect(text).not.toContain(s);
  });
});

describe("the wallet shows the same in-session rows in every book, each from its own rows (2026-12-21)", () => {
  const demoStats = { since: "2026-03-30", overall: { avg_win: 41, avg_loss: 17 },
                      by_class: { in_session: { trades: 13, wins: 10, win_rate: 0.77, profit_factor: 2.34 } } };
  it("demo shows its own in-session figures; live and real do not show demo's", () => {
    const demo = textIn("demo", { ...REAL_ON, demoStats });
    expect(demo).toContain("77% · n 13");
    expect(demo).toContain("2.34");
    for (const mode of ["live", "real"]) {
      const t = textIn(mode, { ...REAL_ON, demoStats });
      expect(t).toContain("IN-SESSION WR");                // the row is there, empty for a book with no figure
      expect(t).not.toContain("77% · n 13");
    }
  });
  it("demo's adapter carries inSession and its averages from /api/demo/stats", () => {
    const w = buildTerminalData(input({ ...REAL_ON, demoStats })).books.demo.wallet;
    expect(w.inSession.trades).toBe(13);
    expect([w.avgWin, w.avgLoss]).toEqual([41, 17]);
  });
});

describe("the equity axis carries round, even values (2026-12-22)", () => {
  it("live's 20,000-22,222.22 steps by 500 and labels every step", () => {
    const text = textIn("live", REAL_ON);
    for (const v of ["$20,000", "$20,500", "$21,000", "$21,500", "$22,000", "$22,500"]) expect(text).toContain(v);
  });
});
