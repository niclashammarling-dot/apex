// @vitest-environment jsdom
// The dashboard's one look (Niclas 2026-12-22). Colours and fonts come from the terminal's variables: before this, 60
// colours were written out in twelve components from three palettes, and `${"var(--x)"}18` gave pills no background.
import fs from "node:fs";
import path from "node:path";
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import ApexTerminal from "../components/ApexTerminal.jsx";
import { buildTerminalData } from "../App.jsx";
import PnlCalendar from "../components/PnlCalendar.jsx";
import HoverTooltip, { TipRow } from "../components/HoverTooltip.jsx";
import { exitColor, outcomeColor, signalMeta } from "../meaning.js";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("no component writes out a colour or a font", () => {
  const dir = path.resolve(__dirname, "../components");
  // SectorRotation holds the fifteen sectors' line colours; the old Tooltip file has no importer.
  const files = fs.readdirSync(dir).filter(f => /jsx$/.test(f) && !/^Tooltip/.test(f));
  const faults = src => src.split("\n").filter(l => !l.trim().startsWith("//")).flatMap(l =>
    l.match(/#[0-9a-fA-F]{6}\b|"#[0-9a-fA-F]{3}"|rgba\((?!0,0,0)[^)]*\)|Inconsolata|\}(?:18|22|33|44|55|66)`/g) ?? []);
  it("finds a planted one", () => {
    expect(faults('color: "#faff69", border: `1px solid ${c}44`')).toEqual(["#faff69", "}44`"]);
  });
  for (const f of files) it(f, () => {
    const src = fs.readFileSync(path.join(dir, f), "utf8").replace(/const SECTOR_COLORS = \{[^}]*\};/, "");
    expect(faults(src)).toEqual([]);
  });
});

it("a signal, an exit and an outcome each have one colour, and an unknown one is quiet", () => {
  expect(signalMeta("extended")).toMatchObject({ short: "EXT", color: "var(--t-amber)" });
  expect(signalMeta("nonsense").label).toBe("—");
  expect([exitColor("SL"), outcomeColor("LOSS")]).toEqual(["var(--t-red)", "var(--t-red)"]);
  expect([exitColor("TIME"), outcomeColor("EXPIRED")]).toEqual(["var(--t-text-2)", "var(--t-text-2)"]);
});

it("a hover box is drawn inside the terminal's root, where its colours exist", () => {
  const at = pos => <div className="t-root"><HoverTooltip pos={pos}><TipRow label="Score" value="0.71" /></HoverTooltip></div>;
  const { container, rerender } = render(at(null));        // nothing under the pointer yet, as on the page
  expect(container.textContent).not.toContain("0.71");
  rerender(at({ x: 1, y: 1 }));
  expect(container.querySelector(".t-root").textContent).toContain("0.71");
});

describe("the P&L calendar", () => {
  const show = async days => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({ days, unplaced: 0 }) })));
    const ym = new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" }).slice(0, 7);
    const { container } = render(<PnlCalendar mode="demo" />);
    await screen.findByText(/closed/);
    return { ym, grid: container.querySelector("[style*='grid-template-columns']") };
  };
  const nth = (ym, weekend) => {          // the month's first weekend day, or its first weekday
    for (let d = 1; ; d++) {
      const date = `${ym}-${String(d).padStart(2, "0")}`;
      if ([0, 6].includes(new Date(`${date}T12:00:00Z`).getUTCDay()) === weekend) return date;
    }
  };
  const month = new Date().toLocaleDateString("en-CA", { timeZone: "America/New_York" }).slice(0, 7);
  it("shows the trading week, each weekday under its own letter", async () => {
    const { grid } = await show([{ date: nth(month, false), pnl: 12.4, n: 1, wins: 1 }]);
    expect(grid.style.gridTemplateColumns).toBe("repeat(5, 1fr)");
    const cells = [...grid.children].slice(5);
    cells.forEach((c, i) => {
      const day = c.textContent.match(/^\d+/)?.[0];
      if (day && !c.textContent.includes("+")) expect((new Date(`${month}-${day.padStart(2, "0")}T12:00:00Z`).getUTCDay() + 6) % 7).toBe(i % 5);
    });
    expect(grid.textContent).toContain("+12");
  });
  it("shows a weekend day when something is booked on it", async () => {
    const { grid } = await show([{ date: nth(month, true), pnl: -3, n: 1, wins: 0 }]);
    expect(grid.style.gridTemplateColumns).toBe("repeat(7, 1fr)");
    expect(grid.textContent).toContain("−3");
  });
});

describe("the wallet and the positions say one thing per fact (2026-12-22)", () => {
  const day = { session: "2026-12-22", is_today: true, looked_at: 0, bought: [], sold: [], reasons: [], last_bought: null };
  const show = wallet => {
    vi.stubGlobal("fetch", vi.fn(u => Promise.resolve({ ok: String(u).includes("cockpit"), status: 503,
      json: () => Promise.resolve({ books: { demo: { today: day } } }) })));
    const data = buildTerminalData({ sectors: [], regimeData: null, settings: null, equity: [], demoTrades: [],
      gateHist: { rows: [], funnel: { total_candidates: 34533, overflow_executed: 2, l3_counted_since: "2026-12-23T14:20:00+00:00",
        stages: [{ code: "FILTERED_L2_RISK", label: "L2", kind: "lock", lock: 2, count: 86 }, { code: "FILTERED_L3_SCORE", label: "L3 · Score", kind: "lock", lock: 3, count: 1410 }] } },
      liveAccount: null, livePositions: [], liveOrders: [], liveTrades: [], liveStats: null, liveGateHist: null, liveEquity: [], wallet });
    return render(<ApexTerminal tweaks={{ mode: "demo" }} data={data} marketOpen={false} />).container.textContent;
  };
  const text = () => show({ balance: 2060, starting_balance: 2000, realized_pnl: 51.23, unrealized_pnl: -0.26,
    open_positions: [{ ticker: "GD", sector: "Defense", shares: 0.4468743298305811, price: 373.04, unrealized_pnl: 0.82 }] });
  it("the amount beside the percent is the account's own change", () => {
    const t = text();
    expect(t).toContain("+60.00+3.00%");          // 51.23 − 0.26 stood beside the percent of 60
  });
  it("a loss carries its sign", () => expect(text()).toContain("−$0.26"));
  it("a fraction of a share is three decimals", () => { const t = text(); expect(t).toContain("0.447"); expect(t).not.toContain("0.44687"); });
  it("the funnel says it counts all time, and a small share is not zero", async () => {
    text();
    fireEvent.click(await screen.findByText("ALL TIME"));
    const t = document.body.textContent;
    expect(t).toContain("34,533");
    expect(t).toContain("86<1%");
    expect(t).toContain("L3 · Score · counted since 2026-12-23");     // the other lines reach back to April (lock labels 4b M6)
  });
});

describe("the gate's card on a day nobody is asked (Niclas 2026-12-29: \"ser jag ingen gate activity på demo? Togs den modulen bort?\")", () => {
  const row = { ticker: "NEE", sector: "Utilities", timestamp: "2026-12-28T14:39:20+00:00", signal_score: 0.4969, gate_decision: "TRADE_EXECUTED", badge: "EXECUTED", badge_kind: "executed" };
  const show = async (gateHist, asks = { days: 7, asked: 35, bought: 12, under_bar: 12, ended: "book_full" }) => {
    vi.stubGlobal("fetch", vi.fn(u => Promise.resolve({ ok: String(u).includes("cockpit"), status: 503,
      json: () => Promise.resolve({ books: {}, challenger: { keys: [], since_start: { since: "2026-07-07", demo: { closed: 0 }, live: { closed: 0 } }, asks } }) })));
    const data = buildTerminalData({ sectors: [], settings: null, equity: [], demoTrades: [], gateHist, wallet: null });
    const { container } = render(<ApexTerminal tweaks={{ mode: "demo" }} data={data} marketOpen={false} />);
    await screen.findByText("DEMO AGAINST LIVE");
    return [...container.querySelectorAll(".t-card")].find(c => c.querySelector(".t-card-title")?.textContent === "GATE ACTIVITY");
  };
  const locks = { columns: [], marks: {} };
  it("says that nobody is asked and why, and keeps the last day's rows a press away", async () => {
    const card = await show({ rows: [row], earlier_day: "2026-12-28", funnel: null, locks });
    expect(card.textContent).toContain("NOBODY ASKED TODAY: EVERY PLACE WAS TAKEN · LAST ASKED 2026-12-28 · 1 · DEMO");
    fireEvent.click(card.querySelector(".t-card-head"));
    expect(card.textContent).toContain("NEE");
  });
  it("a server that gives no earlier day still says why", async () => {
    expect((await show({ rows: [], funnel: null, locks })).textContent).toBe("GATE ACTIVITYDEMO · NOBODY ASKED TODAYLast stop: every place was taken.");
  });
  it("rows that were never read are not a quiet day", async () => {
    expect((await show({ rows: [], funnel: null }, null)).textContent).toBe("GATE ACTIVITYDEMO · NOT READ YET");
  });
  it("a day with rows is today's", async () => {
    expect((await show({ rows: [row], earlier_day: null, funnel: null, locks })).textContent).toBe("GATE ACTIVITYTODAY · 1 · DEMO▼");
  });
});
