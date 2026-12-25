// @vitest-environment jsdom
// The sentiment's questions (2026-12-25): what each source gave, the whole question behind an answer, and what stands when nothing is there.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import SentimentPanel, { NewsJudged, SentimentAnswers, sourcesText } from "../components/SentimentPanel.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const d = {
  as_of: "2026-12-28T15:00:00+00:00", since: "2026-12-28T14:40:00+00:00", days: 90, form: "2026-12-28", model: "grok-4.3", questions: 2, no_answer: 1, names: 2, score: 0.65, certainty: { high: 1 },
  given: { analysts: { answered: 2 }, "Seeking Alpha": { answered: 1, titles: 4 } }, faults: ["Seeking Alpha gave nothing to 1 of 2 questions"],
  latest: [{ at: "2026-12-28T14:50:00+00:00", ticker: "GD", score: null, conviction: null, summary: null, question: "Today is 2026-12-28. GD" },
    { at: "2026-12-28T14:40:00+00:00", ticker: "HII", score: 0.65, conviction: "high", summary: "Backlog is strong", question: "Today is 2026-12-28. HII" }],
};

const beside = {
  form: "news 2026-12-28", questions: 3, names: 3, without_a_piece: 1, no_answer: 1, pieces: 4, good: 1, bad: 0, clearly_bad: 0, given: { Alpaca: 3, "Yahoo Finance": 2 },
  latest: [{ at: "2026-12-28T14:50:00+00:00", ticker: "O", score: null, about: null, bad: null, sentence: null, items: [] },
    { at: "2026-12-28T14:40:00+00:00", ticker: "NKE", score: -0.5, about: 1, bad: 1, sentence: "Jobs go.", items: [
      { source: "alpaca", day: "2026-12-24", title: "Nike cuts jobs", about: true, way: -2, again: false }, { source: "yahoo", day: "2026-12-23", title: "Ten shares", about: false, way: 1, again: false },
      { source: "yahoo", day: "2026-12-22", title: "Nike to cut", about: true, way: -1, again: true }, { source: "yahoo", day: "2026-12-21", title: "Unread", about: null, way: null, again: null }] }],
};
d.beside = beside;

describe("the news judged beside the lock", () => {
  it("shows every piece with its verdict, and a name without one", () => {
    render(<NewsJudged d={beside} />);
    expect(screen.getByText("Jobs go.")).toBeTruthy();
    expect(screen.getByText(/-2 2026-12-24 Nike cuts jobs/)).toBeTruthy();
    expect(screen.getByText(/\+1 2026-12-23 Ten shares \(not about the company\)/)).toBeTruthy();
    expect(screen.getByText(/Nike to cut \(told before\)/)).toBeTruthy();
    expect(screen.getByText(/\? 2026-12-21 Unread/)).toBeTruthy();
    expect(screen.getByText("1 (1 clearly bad)")).toBeTruthy();
    expect(screen.getByText("nothing told")).toBeTruthy();
    expect(screen.getByText(/1 WITHOUT A PIECE, SO WITHOUT A SCORE · 1 WITHOUT AN ANSWER/)).toBeTruthy();
  });
  it("says so before the first", () => {
    render(<NewsJudged d={{ ...beside, questions: 0 }} />);
    expect(screen.getByText(/Nothing judged piece by piece yet/)).toBeTruthy();
  });
});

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
