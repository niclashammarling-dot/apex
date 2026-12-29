// @vitest-environment jsdom
// Demo's new form on the old page (2026-12-27): places are names though a name may hold two trades, and a name whose state nobody works out is not weak.
import { afterEach, describe, it, expect } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { overPlaces, Positions } from "../components/ApexTerminal.jsx";
import { buildTerminalData } from "../App.jsx";
import { signalMeta } from "../meaning.js";

afterEach(cleanup);
const settings = { demo: { l2_risk_max_positions_count: 14, l2_risk_sector_cap_max: 0.5 }, live: { l2_risk_max_positions_count: 9, l2_risk_sector_cap_max: 0.3 } };
const trade = (id, ticker) => ({ id, ticker, sector: "Utilities", shares: 1, price: 100, current_price: 101, unrealized_pnl: 1, unrealized_pct: 0.01, days_held: 2 });
const show = open_positions => render(<Positions mode="demo" cockpit={null} D={buildTerminalData({ settings, wallet: { balance: 10000, open_positions } })} />).container.textContent;

describe("demo's new form on the page", () => {
  it("says why a book holds more names than it has places", () => {
    expect([overPlaces(11, 9), overPlaces(9, 9), overPlaces(3, null)]).toEqual([" · 2 PAST THE 9 PLACES, ON A HIGHER SCORE", "", ""]);
  });
  it("counts places by name and says how many trades they hold", () => {
    expect(show([trade(1, "DUK"), trade(2, "KO"), trade(3, "DUK")])).toContain("OPEN POSITIONS · 2/14 · 3 TRADES");
    cleanup();
    expect(show([trade(1, "DUK"), trade(2, "KO")])).toContain("OPEN POSITIONS · 2/1450% SECTOR CAP BASE");
  });
  it("a state that is not worked out is a dash and never weak", () => {
    expect([signalMeta(null).label, signalMeta(undefined).short, signalMeta("weak").label]).toEqual(["—", "—", "WEAK"]);
    const d = buildTerminalData({ settings, sectors: [{ sector: "Utilities", etf: "XLU", tickers: [{ ticker: "DUK", signal_score: 0.4, signal: null }] }] });
    expect(d.tickers[0].signal).toBeNull();
  });
});
