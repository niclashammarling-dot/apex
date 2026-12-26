// @vitest-environment jsdom
// What runs beside the trading and decides nothing (2026-12-26): each line whole, one that cannot be read, and what demo has switched off.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import ShadowsPanel, { Shadows } from "../components/ShadowsPanel.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const line = o => ({ name: "Close to a report", would: "Buys nothing in the last two days", since: "2026-11-16", said: ["live: 27 asked about, 0 it would have stopped"], last: "2026-12-16",
  waits_for: "Answered 2026-12-25", due: "2027-01-12", row: "INDEX \"APEX demo holds a trade\"", runs_in: "the rule's file", error: null, ...o });
const d = {
  as_of: "2026-12-28T15:00:00+00:00",
  shadows: [line(), line({ name: "The news alone", said: ["nothing written yet"], last: null, due: "2027-03-29" }), line({ name: "The flat sector cap", said: [], last: null, error: "ValueError: no such column", due: "each month" })],
  off: [{ key: "l1_eligibility_regime_on", since: "demo 2026-12-26", why: "The book grows more without it.", shadow: null },
    { key: "l5_positioning_leading_price", since: "demo 2026-12-26", why: "The bar over again.", shadow: "Price checks in demo" }],
  resting: { alpaca_shadow: "Read 2026-12-23" },
};

describe("In shadow", () => {
  it("shows each with what it would do, what it has said, when it last wrote and when it is read", () => {
    render(<Shadows d={d} />);
    expect(screen.getByText(/3 RUNNING · COUNTED AS NAMES AND DAYS/)).toBeTruthy();
    expect(screen.getByText("live: 27 asked about, 0 it would have stopped")).toBeTruthy();
    expect(screen.getByText("2026-12-16")).toBeTruthy();
    expect(screen.getByText("2027-01-12").getAttribute("title")).toBe("INDEX \"APEX demo holds a trade\" · the rule's file");
    expect(screen.getByText("nothing written yet")).toBeTruthy();
    expect(screen.getByText("could not be read: ValueError: no such column")).toBeTruthy();
    expect(screen.getAllByText("—").length).toBe(2);
  });
  it("tells what demo has switched off, and whether it still writes down what it would have said", () => {
    const { rerender } = render(<Shadows d={d} />);
    expect(screen.getByText(/writes down nothing/)).toBeTruthy();
    expect(screen.getByText(/still written down: Price checks in demo/)).toBeTruthy();
    expect(screen.getByText("The bar over again.")).toBeTruthy();
    expect(screen.getByText("NAMED A SHADOW AND NOT RUNNING: alpaca_shadow. Read 2026-12-23.")).toBeTruthy();
    rerender(<Shadows d={{ ...d, off: [] }} />);
    expect(screen.getByText("none")).toBeTruthy();
  });
  it("says so when the backend is away, and keeps what it had", async () => {
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
    await act(async () => { render(<ShadowsPanel />); });
    expect(screen.getByText("BACKEND OFFLINE (down)")).toBeTruthy();
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve(d) })));
    await act(async () => { render(<ShadowsPanel />); });
    expect(screen.getByText("The news alone")).toBeTruthy();
  });
});
