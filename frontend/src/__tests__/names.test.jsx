// @vitest-environment jsdom
// Every name a book may buy, one field each (Niclas 2026-12-23): what a field says, what a search finds, and what stands when it cannot be read.
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import Names, { NameMap, outcome, step, where } from "../components/NameMap.jsx";
import { leftOut, sourcesLine } from "../components/SignalFreshnessPanel.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const n = (t, o = {}) => ({ t, c: null, rank: 1, score: 0.5, bar: 0.6, price: 10, chg: 1.5, state: "waiting", new: false, ...o });
const order = { book: "demo", by: "order", names: 5, held: 1, asked: 2, bought: 1, next: ["AAPL", "NEWT"], sectors: [
  { sector: "Technology", names: [n("AAPL"), n("MSFT", { rank: 2, state: "stopped", why: "the sentiment is weak" }), n("NVDA", { rank: 5, state: "held" })] },
  { sector: "Energy", names: [n("NEWT", { rank: 3, c: "Newton Oil", new: true }), n("XOMX", { rank: null, state: "bought" })] }] };
const meta = s => ({ code: s.slice(0, 4).toUpperCase(), displayName: s });

describe("what a field says", () => {
  it("is greener the sooner its turn, by the list's own length", () => {
    const d = { by: "order", names: 100 };
    expect([1, 10, 11, 25, 50, 75, 76, null].map(rank => step({ rank }, d))).toEqual([0, 0, 1, 1, 2, 3, 4, 4]);
  });
  it("goes by the bar where the book has one, and a name without a score is last", () => {
    const d = { by: "bar" };
    expect([0.6, 0.56, 0.5, 0.2, null].map(score => step({ score, bar: 0.6 }, d))).toEqual([0, 1, 3, 4, 4]);
    expect(where({ score: null, bar: 0.6 }, d)).toBe("score none, its sector's bar 0.60");
  });
  it("tells what happened in words", () => {
    expect([n("A", { state: "held" }), n("A", { state: "bought" }), n("A", { state: "stopped", why: "x" }), n("A", { state: "resting", why: "y" }), n("A")].map(outcome))
      .toEqual(["held", "bought today", "asked today, not bought: x", "rests, not asked for now: y", "waiting"]);
    expect(where(n("A", { rank: null }), order)).toBe("no place yet: less than a year of prices");
  });
});

describe("the card", () => {
  it("says the day in one sentence, who is next, and each sector's count", () => {
    render(<NameMap d={order} meta={meta} />);
    expect(screen.getByText("2 held, 2 asked today, 1 bought.")).toBeTruthy();
    expect(screen.getByText("Next in turn: AAPL, NEWT")).toBeTruthy();
    expect(screen.getByText("1 held · 1 asked · 3 names")).toBeTruthy();
    expect(screen.getByRole("button", { name: "MSFT, number 2 of 5 in the order, asked today, not bought: the sentiment is weak" }).dataset.state).toBe("stopped");
    expect(screen.queryByText(/rests: sold/)).toBeNull();
  });
  it("finds a name by its letters or its company, dims the rest and tells about it", () => {
    render(<NameMap d={order} meta={meta} />);
    fireEvent.change(screen.getByLabelText("Find a name"), { target: { value: "newton" } });
    expect(screen.getByRole("status").textContent).toBe("NEWT Newton Oil · Energy · number 3 of 5 in the order · $10.00, +1.50% today · waiting");
    expect(screen.getByText("AAPL").dataset.dim).toBe("true");
    fireEvent.change(screen.getByLabelText("Find a name"), { target: { value: "zz" } });
    expect(screen.getByRole("status").textContent).toBe('No name on the list matches "zz"');
  });
  it("a pressed field is told about until it is pressed again, and a sector opens its tiles", () => {
    render(<NameMap d={order} meta={meta} tiles={(s, names) => <div>tiles of {s}: {names.length}</div>} />);
    fireEvent.click(screen.getByText("NVDA"));
    expect(screen.getByRole("status").textContent).toContain("NVDA");
    fireEvent.click(screen.getByText("NVDA", { selector: "button" }));
    expect(screen.queryByRole("status")).toBeNull();
    fireEvent.click(screen.getByText("Energy"));
    expect(screen.getByText("tiles of Energy: 2")).toBeTruthy();
  });
  it("with a bar it counts those over it, and an order that could not be read is told", () => {
    render(<NameMap d={{ ...order, by: "bar", next: [], sectors: [{ sector: "Energy", names: [n("A", { score: 0.7 }), n("B"), n("C", { score: null })] }], names: 3 }} meta={meta} />);
    expect(screen.getByText("1 of 3 names have a score over their sector's bar.")).toBeTruthy();
    cleanup();
    render(<NameMap d={{ ...order, cause: "no stored closes" }} meta={meta} />);
    expect(screen.getByText("The order could not be read: no stored closes")).toBeTruthy();
  });
});

describe("where it comes from", () => {
  it("asks for the book's own list, and shows the old grid with the cause when it cannot be read", async () => {
    const asked = [];
    vi.stubGlobal("fetch", url => { asked.push(url); return Promise.resolve({ ok: url.endsWith("demo"), status: 503, json: () => Promise.resolve(order) }); });
    const { rerender } = render(<Names book="demo" meta={meta} fallback={<div>the grid</div>} />);
    await act(async () => {});
    expect(screen.getByText("NAMES · 5")).toBeTruthy();
    rerender(<Names book="live" meta={meta} fallback={<div>the grid</div>} />);
    await act(async () => {});
    expect(asked).toEqual(["/api/ops/names?book=demo", "/api/ops/names?book=live"]);
    expect(screen.getByText(/could not be read: HTTP 503/)).toBeTruthy();
    expect(screen.getByText("the grid")).toBeTruthy();
  });
});

describe("the two sources", () => {
  it("says how often they agreed and whether the added names' prices came, and nothing before the first row", () => {
    expect([undefined, { agree: { polls: 0 }, week: { asked: 0 } }].map(sourcesLine)).toEqual(["", ""]);
    const agree = { polls: 27, since: "2026-12-28", ordered: 26, same: 25, other_side: 3, names: 2511 };
    expect(sourcesLine({ agree, week: { asked: 2106, scored: 2100, sessions: 1 } })).toBe(
      "TWO SOURCES since 2026-12-28: the order's first 14 the same but for one in 25 of 26 polls, 3 of 2511 names on the other side of their bar · ADDED NAMES, last 1 sessions: 2100 of 2106 prices came");
    expect(sourcesLine({ agree: { ...agree, ordered: 0 } })).toBe("TWO SOURCES since 2026-12-28: 3 of 2511 names on the other side of their bar");
  });
});

describe("a session Yahoo left out", () => {
  it("is told by the day's polls, and a day that does not say is not called whole", () => {
    expect([null, { polls: 0 }, { polls: 27, laid: 0, lacking: 0 }, { polls: 27, laid: 26, lacking: 0 }, { polls: 27, laid: 20, lacking: 2 }].map(leftOut))
      .toEqual(["not recorded", "not recorded", "—", "laid in, 26 of 27 polls", "2 of 27 polls lacked one"]);
  });
});
