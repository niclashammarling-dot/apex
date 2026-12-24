// @vitest-environment jsdom
// Settings → M4 reset: what a halt has cost stands beside the button while a book is halted, and only then (2026-12-23).
import React from "react";
import { describe, it, expect, afterEach, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import M4ResetTab from "../components/M4ResetTab.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const book = (name, failed) => ({ book: name, rule: 1, failed, max: 0.16, drawdown: { drawdown: failed ? 0.17 : 0.02, peak: 10000, equity: failed ? 8300 : 9800 },
                                  guard: { drawdown: 0.05, peak: 10000, max: 0.2, room: 0.15, failed: false, basis: "account" }, reset: null,
                                  failed_since: failed ? "2026-12-28T15:40:00+00:00" : null, lifts_itself_on: failed ? "2027-01-05" : null });
const serve = (live, demo) => vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ books: { live: book("live", live), demo: book("demo", demo) }, records: [] }) })));

describe("M4 reset", () => {
  it("says what a halt has cost in the book that is halted", async () => {
    serve(false, true);
    render(<M4ResetTab />);
    expect((await screen.findAllByTestId("halt-cost")).map(e => e.textContent)).toHaveLength(1);
    expect(screen.getByTestId("halt-cost").textContent).toMatch(/within five sessions cost nothing that can be seen/);
    expect(screen.getAllByTestId("lifts-itself").map(e => e.textContent)).toEqual([expect.stringMatching(/Halted since 2026-12-28 .*Lifts itself on 2027-01-05 unless somebody does it before/)]);
    expect(screen.getByText("Reset rule 1…").disabled).toBe(true);
  });
  it("says at the last stop that nobody else lifts it, and what to look for", async () => {
    const stood = { ...book("live", true), lifts_itself_on: null, drawdown: { drawdown: 0.17, peak: 10000, equity: 8300 },
                    guard: { drawdown: 0.21, peak: 10506, max: 0.2, room: -0.01, failed: true, basis: "account" } };
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ books: { live: stood, demo: book("demo", false) }, records: [] }) })));
    render(<M4ResetTab />);
    expect((await screen.findByTestId("last-stop-cost")).textContent).toMatch(/lost 20.00% of the most it has had.*look for a fault first/);
    expect(screen.queryByTestId("halt-cost")).toBeNull();
    expect(screen.queryByTestId("lifts-itself")).toBeNull();
    expect(screen.getByText(/entries halted until somebody lifts it/)).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText("Reason (required)"), { target: { value: "read the trades" } });
    fireEvent.click(screen.getByText("Lift the last stop…"));
    expect(screen.getByText(/rule drawdown_guard, equity \$8,300.00, peak \$10,506.00/).textContent).toMatch(/Rule 1 and the last stop restart with \$8,300.00/);
  });
  it("says nothing of it while neither book is halted", async () => {
    serve(false, false);
    render(<M4ResetTab />);
    expect(await screen.findAllByText("passes")).toHaveLength(2);
    expect(screen.queryByTestId("halt-cost")).toBeNull();
  });
});
