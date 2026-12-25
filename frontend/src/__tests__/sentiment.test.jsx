// @vitest-environment jsdom
// The sentiment's questions (2026-12-25): what each source gave, the whole question behind an answer, and what stands when nothing is there.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import SentimentPanel, { SentimentAnswers, sourcesText } from "../components/SentimentPanel.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const d = {
  as_of: "2026-12-28T15:00:00+00:00", since: "2026-12-28T14:40:00+00:00", days: 90, form: "2026-12-28", model: "grok-4.3", questions: 2, no_answer: 1, names: 2, score: 0.65, certainty: { high: 1 },
  given: { analysts: { answered: 2 }, "Seeking Alpha": { answered: 1, titles: 4 } }, faults: ["Seeking Alpha gave nothing to 1 of 2 questions"],
  latest: [{ at: "2026-12-28T14:50:00+00:00", ticker: "GD", score: null, conviction: null, summary: null, question: "Today is 2026-12-28. GD" },
    { at: "2026-12-28T14:40:00+00:00", ticker: "HII", score: 0.65, conviction: "high", summary: "Backlog is strong", question: "Today is 2026-12-28. HII" }],
};

describe("the sentiment's questions", () => {
  it("counts what each source gave", () => {
    expect(sourcesText(d)).toBe("analysts 2 of 2 · Seeking Alpha 1 of 2 (4 titles)");
  });
  it("shows each answer with its whole question, and one that never came", () => {
    render(<SentimentAnswers d={d} />);
    expect(screen.getByText("Backlog is strong")).toBeTruthy();
    expect(screen.getByText("Today is 2026-12-28. HII")).toBeTruthy();
    expect(screen.getByText("no answer that could be used")).toBeTruthy();
    expect(screen.getByText("Seeking Alpha gave nothing to 1 of 2 questions")).toBeTruthy();
    expect(screen.getByText(/MIDDLE SCORE 0.65 · CERTAINTY 1 high, 0 medium, 0 low · 1 WITHOUT AN ANSWER/)).toBeTruthy();
  });
  it("says so before the first question, and when the backend is away", async () => {
    render(<SentimentAnswers d={{ ...d, questions: 0 }} />);
    expect(screen.getByText(/No question kept yet/)).toBeTruthy();
    vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("down"))));
    await act(async () => { render(<SentimentPanel />); });
    expect(screen.getByText("BACKEND OFFLINE (down)")).toBeTruthy();
    vi.stubGlobal("fetch", vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve(d) })));
    await act(async () => { render(<SentimentPanel />); });
    expect(screen.getByText("Backlog is strong")).toBeTruthy();
  });
});
