// @vitest-environment jsdom
// The page's first questions (R221 a, 2026-12-22): each card against a case with a known answer, and what it says when a
// part could not be read.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { ChallengerCard, RiskCard, SeriesLine, StatusLine, TodayCard, statusItems } from "../components/Cockpit.jsx";
import { allStopsHit, withLevels } from "../risk.js";
import { configValue } from "../configLabels.js";
import ApexTerminal from "../components/ApexTerminal.jsx";
import { SettingsChoice, buildTerminalData } from "../App.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const level = { ticker: "GD", stop: 90, target: 110, anchor: 100, lock_at: 104, locked: false, sessions_left: 19 };
const pos = { sym: "GD", qty: 2, entry: 100, mkt: 105 };
const book = (o = {}) => ({
  risk: { positions: [level], halt: { max: 0.06, drawdown: 0.03, peak: 1000, equity: 970, room: 30, halted: false } },
  today: { session: "2026-12-22", is_today: true, looked_at: 14, bought: [], sold: [], last_bought: "2026-12-14T18:17:03", sessions_since_bought: 6,
           reasons: [{ code: "A", words: "the market is under its 50-day average", tickers: ["AMT", "DIS"], detail: "SPY 731.48 under 738.74" },
                     { code: "B", words: "already held", tickers: ["GD"], detail: null }] }, ...o });
const gate = { age_min: 5, late: false, halted: false };
const status = { gate: { demo: gate, live: gate }, scores: { age_min: 9, late: false }, criticals: { open: 0 }, night: { critical: 0, warning: 10 } };
const fig = (closed, r, pf = 1.2) => ({ closed, win_rate: 0.6, profit_factor: closed ? pf : null, mean_return: closed ? r : null });
const challenger = { since_start: { since: "2026-07-07", demo: fig(87, 0.0024), live: fig(90, 0.0055) },
  since_series: { since: "2026-12-28", demo: fig(0), live: fig(0) },
  keys: [{ key: "stop_loss_pct", demo: 0.08, live: 0.06, why: "8 % read best" }, { key: "starting_balance", demo: 2000, live: 10000, why: "size" }] };
const cockpit = { status, challenger, books: { demo: book(), live: book() } };

describe("the arithmetic", () => {
  it("measures each level from the price now, and a full stop from now and from the entry", () => {
    const [r] = withLevels([pos], [level]);
    expect(r.level.toStop).toBeCloseTo(90 / 105 - 1);
    expect([r.level.now, r.level.entry, r.level.lock]).toEqual([0.75, 0.5, 0.7]);
    expect(allStopsHit([r])).toEqual({ fromNow: -30, realised: -20, unknown: [] });
  });
  it("a name bought twice is two trades, each measured against its own stop", () => {
    const again = { ...level, id: 9, anchor: 95, stop: 87.4, target: 100.7, lock_at: 98.8 };
    const rows = withLevels([{ ...pos, id: 7 }, { ...pos, id: 9, entry: 95 }], [{ ...level, id: 7 }, again]);
    expect(rows.map(r => r.level.stop)).toEqual([90, 87.4]);
    expect(withLevels([pos], [{ ...level, id: 7 }])[0].level.stop).toBe(90);          // a position without a trade id is found by its name
  });
  it("names a position without a level and never counts it as safe", () => {
    const rows = withLevels([pos, { ...pos, sym: "RTX" }], [level]);
    expect(rows[1].level).toBeNull();
    expect(allStopsHit(rows).unknown).toEqual(["RTX"]);
  });
  it("writes shares as percent and names as words", () => {
    expect([configValue("stop_loss_pct", 0.08), configValue("max_position_size", 0.15), configValue("l2_risk_max_positions_count", 14),
            configValue("l5_positioning_leading_mode", "pooled_scalar"), configValue("l4_sentiment_grok_min", 0.2), configValue("x", null)])
      .toEqual(["8%", "15%", "14", "pooled scalar", "0.2", "—"]);
    expect([configValue("l1_eligibility_regime_on", false), configValue("l1_eligibility_market_trend_size", 0.5), configValue("sectors_opened", ["Utilities"]),
            configValue("sectors_opened", [])]).toEqual(["off", "50%", "Utilities", "none"]);
  });
});

describe("the status line", () => {
  it("says WORKING when nothing is wrong, and opens the checks", () => {
    const open = vi.fn();
    render(<StatusLine cockpit={cockpit} onOpen={open} />);
    fireEvent.click(screen.getByText("WORKING"));
    expect(open).toHaveBeenCalled();
  });
  it("counts what is wrong in words: a late gate, a halt, an open CRITICAL", () => {
    const c = { status: { ...status, gate: { demo: { ...gate, halted: true }, live: { age_min: 70, late: true } }, criticals: { open: 2 } } };
    const { container } = render(<StatusLine cockpit={c} />);
    expect(container.textContent).toContain("3 TO LOOK AT");
    expect(container.textContent).toMatch(/halted.*70 min ago, late.*2 open/);
  });
  it("an unread status is something to look at, never WORKING", () => {
    for (const c of [{ error: "HTTP 500" }, { status: { error: "locked" } }]) expect(statusItems(c)).toMatchObject([{ bad: true }]);
  });
});

describe("the risk card", () => {
  const card = b => render(<RiskCard cockpit={{ books: { demo: b } }} mode="demo" positions={[pos]} balance={1000} />).container.textContent;
  it("gives the loss at every stop and the room before the halt", () => {
    const t = card(book());
    expect(t).toContain("−$30.00");
    expect(t).toContain("−3.0% of the account");
    expect(t).toContain("$30.00 more in realised losses halts the book.");
    expect(t).toContain("CLOSED TRADES, FROM PEAK3.0% of 6% allowed");        // the curve's own fall, with the open ones in it, is another number (2026-12-30: 1.39 % and 1.1 % under one name)
    expect(t).not.toContain("would do it");
  });
  it("warns when the open stops alone would halt the book", () => {
    const b = book();
    b.risk.halt = { ...b.risk.halt, room: 15 };
    expect(card(b)).toContain("The open stops alone would do it.");
  });
  it("says that a halted book buys nothing", () => {
    const b = book();
    b.risk.halt = { ...b.risk.halt, halted: true, lifts_itself_on: "2027-01-05" };
    expect(card(b)).toContain("no new purchases until M4 is reset, by hand or by itself on 2027-01-05");
  });
  it("says why it could not be read", () => {
    expect(card(book({ risk: { error: "DemoConfigUnavailable: gone" } }))).toContain("DemoConfigUnavailable: gone");
  });
});

it("the day's card names the largest reason and lists its tickers on a click", () => {
  const { container } = render(<TodayCard cockpit={cockpit} mode="demo" funnel={<i>ALLTIME</i>} />);
  expect(container.textContent).toContain("Nothing bought. 2 of 14 stopped because the market is under its 50-day average.");
  expect(container.textContent).toContain("Last purchase 2026-12-14, 6 sessions ago");
  fireEvent.click(screen.getByText("the market is under its 50-day average"));
  expect(container.textContent).toContain("AMT, DIS");
  expect(container.textContent).toContain("SPY 731.48 under 738.74");
  fireEvent.click(screen.getByText("ALL TIME"));
  expect(container.textContent).toContain("ALLTIME");
});

it("the day's card counts the names under their sector's bar, once the gate has counted them", () => {
  const show = today => render(<TodayCard cockpit={{ books: { demo: { today } } }} mode="demo" />).container.textContent;
  expect(show({ ...book().today, under_bar: 71 })).toContain("71 more had a score under their sector's bar at the last look");
  cleanup();
  expect(show(book().today)).not.toContain("sector's bar");
});

it("demo against live: the results over the same days, the keys that are a contest, and why each differs", () => {
  const { container } = render(<ChallengerCard cockpit={cockpit} />);
  expect(container.textContent).toContain("Since demo runs on the tests' results, 2026-12-28");
  expect(container.textContent).toContain("1 KEYS DIFFER");
  expect(container.textContent).toMatch(/LIVE ahead.*\+0\.55%/);
  expect(container.textContent).not.toContain("2000");
  fireEvent.click(screen.getByText("Stop Loss %"));
  expect(container.textContent).toContain("8 % read best");
});

it("the challenger's card shows what demo gets next, with its odds and its risk when it is opened", () => {
  const next = [{ key: "l1_eligibility_regime_on", day: "2026-12-26", from: true, to: false, why: "no better than all open", odds: "98 of 100", risk: "5 points deeper" }];
  render(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, next } }} />);
  const row = screen.getByText("Regime Layer").closest("tr");
  expect(row.textContent).toBe("Regime Layeronoff12-26");
  expect(screen.queryByText("Odds: 98 of 100")).toBeNull();
  fireEvent.click(row);
  expect(screen.getByText("Odds: 98 of 100")).toBeTruthy();
  expect(screen.getByText("Risk: 5 points deeper")).toBeTruthy();
});

it("one setting that changes on four days has four rows, each opened by itself", () => {
  // 2026-12-30: the new companies come on four Mondays under one key. A click on one opened all four, and React drops rows that share a key.
  const errors = vi.spyOn(console, "error").mockImplementation(() => {});
  const next = ["2027-01-04", "2027-01-11", "2027-01-19", "2027-01-25"].map((day, i) => (
    { key: "names_added_count", day, from: i * 78, to: (i + 1) * 78, why: `group ${i + 1}`, odds: `odds ${i + 1}`, risk: "r" }));
  render(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, next } }} />);
  fireEvent.click(screen.getByText("01-11").closest("tr"));
  expect(["Odds: odds 1", "Odds: odds 2", "Odds: odds 3", "Odds: odds 4"].map(o => !!screen.queryByText(o))).toEqual([false, true, false, false]);
  fireEvent.click(screen.getByText("01-25").closest("tr"));
  expect(screen.queryByText("Odds: odds 2")).toBeNull();
  expect(screen.getByText("Odds: odds 4")).toBeTruthy();
  expect(errors).not.toHaveBeenCalled();
  errors.mockRestore();
});

it("a change that fell when it was asked again promises no day, and says that it waits for his answer", () => {
  const next = [{ key: "report_hold_days", day: "2027-01-12", from: 0, to: 20, why: "w", odds: "45 of 100", risk: "r", waits: "R257" }];
  render(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, next } }} />);
  const row = screen.getByText("Held After a Report").closest("tr");
  expect(row.textContent).toContain("waits for your answer, R257");
  expect(row.textContent).not.toContain("01-12");
});

it("a book that asks down its order says how many it asked for what it bought, and one with a bar says nothing", () => {
  const asks = { days: 7, asked: 42, bought: 6, under_bar: 4, ended: "filled", cause: null };
  const { container, rerender } = render(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, asks } }} />);
  expect(container.textContent).toContain("7 days: 42 names asked, 6 bought, 4 of them under the old bar. Last stop: the last place was taken.");
  rerender(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, asks: { ...asks, ended: "order_unavailable", cause: "no closes for 9 of 80" } } }} />);
  expect(container.textContent).toContain("Last stop: no order could be made (no closes for 9 of 80).");
  rerender(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, asks: null } }} />);
  expect(container.textContent).not.toContain("names asked");
});

it("the names bought once more are counted toward the twenty they are read on", () => {
  const { container, rerender } = render(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, added: { open: 1, closed: 3, a_trade: 0.0042 } } }} />);
  expect(container.textContent).toContain("Bought once more: 1 open, 3 closed of the 20 it is read on, 0.42% a trade.");
  rerender(<ChallengerCard cockpit={{ ...cockpit, challenger: { ...challenger, added: { open: 2, closed: 0, a_trade: null } } }} />);
  expect(container.textContent).toContain("Bought once more: 2 open, 0 closed of the 20 it is read on.");
  rerender(<ChallengerCard cockpit={cockpit} />);
  expect(container.textContent).not.toContain("Bought once more");
});

it("the page answers in the ruled order: works, money and risk, positions, challenger, today, market, record", async () => {
  vi.stubGlobal("fetch", vi.fn(u => Promise.resolve({ ok: String(u).includes("cockpit"), status: 503, json: () => Promise.resolve(cockpit) })));
  const p = { ticker: "GD", sector: "Defense", shares: 2, avg_entry_price: 100, current_price: 105, unrealized_pnl: 10 };
  const data = buildTerminalData({ sectors: [], wallet: { balance: 1000, starting_balance: 1000, open_positions: [p] },
    equity: [{ ts: "Start", balance: 1000 }, { ts: "2026-12-17", balance: 1000 }], gateHist: { rows: [], funnel: null }, demoTrades: [] });
  const { container } = render(<ApexTerminal tweaks={{ mode: "demo" }} data={data} marketOpen={false} />);
  await screen.findByText("WORKING");
  const t = container.textContent;
  const at = ["WORKING", "EQUITY", "OPEN POSITIONS", "TODAY, AND WHY", "SECTORS"].map(x => t.indexOf(x));
  expect(at.every(i => i >= 0)).toBe(true);
  expect(at).toEqual([...at].sort((a, b) => a - b));
  const side = container.querySelector(".t-col-side").textContent;
  const s = ["WALLET", "RISK", "DEMO AGAINST LIVE"].map(x => side.indexOf(x));
  expect(s.every(i => i >= 0) && s[0] < s[1] && s[1] < s[2]).toBe(true);
  expect(t).not.toContain("SECTOR REGIME · BAYES");
});

describe("demo's series since its three changes", () => {
  const series = (o = {}) => ({ since: "2026-12-28", after: 21, sessions: 4, spy_at_start: "under", mark: 13,
    books: { demo: { bought: 6, holds: 5 }, live: { bought: 1, holds: 1 } }, ...o });
  const text = s => render(<SeriesLine series={s} />).container.textContent;
  it("counts purchases beside live's and says how long is left", () => {
    expect(text(series())).toBe("SINCE 2026-12-28, SESSION 4Bought 6 against live's 1. Holds 5 against 1.5 more than live; the test says at least 13 after 21 sessions, 17 to go.");
  });
  it("marks a build that did not take, and only when its month has passed", () => {
    expect(text(series({ sessions: 21 }))).toContain("▲ 5 more than live");
    expect(text(series({ sessions: 21, books: { demo: { bought: 15, holds: 9 }, live: { bought: 1, holds: 1 } } }))).not.toContain("▲");
  });
  it("shows nothing before the first session, no mark before it is known, and the cause when it cannot be read", () => {
    expect(text(null)).toBe("");
    expect(text(series({ mark: null, spy_at_start: null }))).not.toContain("the test says");
    expect(text({ error: "disk" })).toContain("disk");
  });
});

describe("the two settings that are not numbers", () => {
  it("turns a rule off", () => {
    const got = vi.fn();
    render(<SettingsChoice field={{ kind: "switch", label: "Regime Layer" }} value={true} onChange={got} />);
    fireEvent.change(screen.getByLabelText("Regime Layer"), { target: { value: "off" } });
    expect(got).toHaveBeenCalledWith(false);
  });
  it("opens and closes a closed sector, and offers only those", () => {
    const got = vi.fn();
    render(<SettingsChoice field={{ kind: "sectors", label: "Closed Sectors Opened" }} value={["Utilities"]} onChange={got} />);
    expect(screen.getAllByRole("checkbox")).toHaveLength(4);
    fireEvent.click(screen.getByLabelText("Cons. Staples"));
    expect(got).toHaveBeenLastCalledWith(["ConsumerStaples", "Utilities"]);
    fireEvent.click(screen.getByLabelText("Utilities"));
    expect(got).toHaveBeenLastCalledWith([]);
  });
});
