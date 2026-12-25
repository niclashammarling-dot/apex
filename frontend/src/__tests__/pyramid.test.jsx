// @vitest-environment jsdom
// The pyramid (2026-12-25): a number nobody has a source for stands in its layer and says so, a check no run has seen fire is told
// apart from one that has, and what the counts leave out is written beside them.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import OverviewPyramid, { notes, refName } from "../components/OverviewPyramid.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const layer = (id, rows, counts) => ({ id, question: `${id}?`, answers: ["G5"], state: "partial", children: [], counts, rows, cards: [], scored: true, threshold: "set" });
const rows = [{ ref: "CHECK-2", state: "clean, fired only in its test", answered: true }, { ref: "PARAM:data/live_config.json:stop_loss_pct", state: "no source", answered: false }];
const data = { questions: { O3: layer("O3", [], {}), "Q-OPS": layer("Q-OPS", rows, { "CHECK:clean, fired only in its test": 1, "PARAM:no source": 1 }) },
  breaks: [], as_of: { checks_run: "2026-12-25T11:00" }, finished_tests: 578, unknown_words: { S7: "struck" }, fired_unread: true };

describe("the pyramid", () => {
  it("says what its counts leave out, and nothing when nothing is left out", () => {
    expect(notes(data)).toEqual([
      "578 numbers of finished tests stand in no layer: they say how a test was made, and its note holds them",
      'status words the map does not know, read as open: S7 "struck"',
      "which checks have fired outside their tests is not written yet: the next audit run writes it"]);
    expect(notes({ finished_tests: 0, unknown_words: {}, fired_unread: false })).toEqual([]);
  });
  it("calls a number by its name and a book's value by its book", () => {
    expect(["PARAM:a/b::MAX_DAYS", "PARAM:data/demo_config.json:max_hold_days", "CHECK-32"].map(refName)).toEqual(["PARAM MAX_DAYS", "demo max_hold_days", "CHECK-32"]);
  });
  it("shows a value without a source, and a check that has fired only in its test, in the layer they stand in", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => data })));
    render(<OverviewPyramid />);
    fireEvent.click((await screen.findAllByText(/OPERATIONS/))[0]);
    expect(screen.getAllByText(/fired only in its test/).length).toBeGreaterThan(1);
    expect(screen.getAllByText("no source").length).toBe(1);
    expect(screen.getByText(/live stop_loss_pct/)).toBeTruthy();
    expect(screen.getByText(/578 numbers of finished tests/)).toBeTruthy();
  });
});
