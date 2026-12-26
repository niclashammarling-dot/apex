// @vitest-environment jsdom
// Claude's answers (2026-12-28, R245 a): which purchases it settled either way, and which another rule did.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import ReviewPanel, { ReviewAnswers, bookText } from "../components/ReviewPanel.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const demo = { asked: 5, bought: { n: 2, change: 1.25 }, refused: { n: 1, change: -0.5 }, silent: 1, others: { "sector cap": 1 } };
const live = { asked: 0, bought: { n: 0, change: null }, refused: { n: 0, change: null }, silent: 0, others: {} };
const row = o => ({ at: "2026-12-28T14:50:00+00:00", book: "demo", room: "yes", decision: "BUY", confidence: 0.8, reasoning: "Fits.", question: "{ the payload }", change: 1.2, sold: null, outcome: "bought", ...o });
const d = {
  as_of: "2026-12-28T15:00:00+00:00", since: "2026-12-28T14:40:00+00:00", days: 90, form: "2026-12-28", model: "claude-sonnet-4-6", asked: 5, names: 5, books: { demo, live },
  room: { yes: { yes: 3, no: 0 }, no: { yes: 0, no: 1 }, unknown: { yes: 0, no: 0 } },
  latest: [row({ ticker: "HII", sold: "TP", change: 6 }), row({ ticker: "GD", room: "no", decision: "HOLD", confidence: 0.7, reasoning: "Agreed to be bought.", change: -0.5, outcome: "not bought, Claude alone" }),
    row({ ticker: "XOM", room: null, decision: null, confidence: null, reasoning: null, change: null, outcome: "not bought, no answer from Claude" })],
};

describe("Claude's answers", () => {
  it("says per book what its yes and its no alone settled, and what another rule did", () => {
    expect(bookText(demo)).toBe("5 ASKED · 2 BOUGHT ON ITS YES (since then +1.3 % on average) · 1 NOT BOUGHT ON ITS NO ALONE (since then -0.5 %)"
      + " · ANOTHER RULE DECIDED: sector cap 1 · 1 WITHOUT AN ANSWER");
    expect(bookText(live)).toBe("0 ASKED · 0 BOUGHT ON ITS YES · 0 NOT BOUGHT ON ITS NO ALONE");
  });
  it("shows each answer with what came of it, how the share has moved and the whole question", () => {
    render(<ReviewAnswers d={d} />);
    expect(screen.getByText("bought (BUY 0.80)")).toBeTruthy();
    expect(screen.getByText("+6.0 % TP")).toBeTruthy();
    expect(screen.getByText("not bought, Claude alone (HOLD 0.70)")).toBeTruthy();
    expect(screen.getByText("Agreed to be bought.")).toBeTruthy();
    expect(screen.getByText("not bought, no answer from Claude")).toBeTruthy();
    expect(screen.getByText("no reason given")).toBeTruthy();
    expect(screen.getByText("?")).toBeTruthy();
    expect(screen.getAllByText("{ the payload }").length).toBe(3);
    expect(screen.getByText(/yes: 3 bought or approved, 0 refused · no: 0 bought or approved, 1 refused/)).toBeTruthy();
  });
  it("says so before the first answer, and when the backend is away", async () => {
    render(<ReviewAnswers d={{ ...d, asked: 0 }} />);
    expect(screen.getByText(/No answer kept yet/)).toBeTruthy();
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
    await act(async () => { render(<ReviewPanel />); });
    expect(screen.getByText("BACKEND OFFLINE (down)")).toBeTruthy();
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve(d) })));
    await act(async () => { render(<ReviewPanel />); });
    expect(screen.getByText("Agreed to be bought.")).toBeTruthy();
  });
});
