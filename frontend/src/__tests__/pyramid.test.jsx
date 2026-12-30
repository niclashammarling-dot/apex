// @vitest-environment jsdom
// The pyramid (2026-12-25): a number nobody has a source for stands in its layer and says so, a check no run has seen fire is told
// apart from one that has, and what the counts leave out is written beside them.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import OverviewPyramid, { Breaks, come, limit, machinery, notes, refName } from "../components/OverviewPyramid.jsx";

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
  it("shows a go group's own state when its rows are answered, and says beside it that its limit is not set", async () => {
    const g5 = { ...layer("G5", [], {}), state: "answered", scored: false, threshold: "not set (clean sessions)", rows_answered: 137, rows_total: 137 };
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ ...data, questions: { ...data.questions, G5: g5 } }) })));
    render(<OverviewPyramid />);
    fireEvent.click((await screen.findAllByText(/GO LIVE/))[0]);
    expect(screen.getByText("ANSWERED")).toBeTruthy();
    expect(screen.getByText("137 of 137 rows answered · limit not set yet: clean sessions")).toBeTruthy();
    expect(screen.queryByText("UNSCORED")).toBeNull();
  });
  it("says of a limit that it is set, partly set or not set, and nothing of rows that are not there", () => {
    expect([{ scored: true, threshold: "set (a long ruling)" }, { threshold: "partly set (a long ruling)" }, { threshold: "not set" }, { threshold: "scored after the port" }].map(limit))
      .toEqual(["limit set", "limit partly set", "limit not set yet", "limit not set yet"]);
    expect(come({ rows_total: 0 })).toBe("");
  });
  it("counts the notes it cannot read, with their names behind a press", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, json: async () => ({ ...data, cards_invalid: [{ slug: "a-note" }, { slug: "b-note" }], cards_unfielded: ["c-note"] }) })));
    render(<OverviewPyramid />);
    const line = await screen.findByText("2 test notes without a verdict the page can read");
    expect(line.tagName).toBe("SUMMARY");
    expect(line.parentElement.open).toBe(false);
    expect(line.parentElement.textContent).toContain("a-noteb-note");
    expect(screen.getByText("1 without the question they answer")).toBeTruthy();
  });
  describe("whether the machinery runs as intended", () => {
    const day = (date, more = {}) => ({ date, cycles: 19, expected: 19, live_cycles: 20, live_expected: 20, launcher: "closed", ...more });
    const clean = { tabs: [{ id: "Q-OPS", findings: [] }] };
    const days = [day("2026-10-06", { launcher: "not_started" }), day("2026-10-07"), day("2026-10-08", { live_cycles: 19 }), day("2026-10-09"), day("2026-10-12"), day("2026-10-13", { launcher: "running", cycles: 3 })];
    it("is yes when tonight found nothing and the last finished session was whole, and names the days that were not", () => {
      expect(machinery(clean, { sessions: days })).toEqual({ yes: true, why: "tonight's checks found nothing · every cycle run 2 sessions in a row · 3 of 4 since 2026-10-07, not 2026-10-08" });
    });
    it("is no after a finding, a missed cycle, a launcher that ended early or one that never started", () => {
      expect(machinery({ tabs: [{ id: "Q-OPS", findings: [{}] }] }, { sessions: days })).toMatchObject({ yes: false });
      for (const broken of [{ cycles: 18 }, { live_cycles: 19 }, { launcher: "ended_early" }, { launcher: "not_started" }]) {
        expect(machinery(clean, { sessions: [day("2026-10-07"), day("2026-10-08", broken)] }).yes).toBe(false);
      }
    });
    it("says nothing when a source could not be read", () => {
      expect([machinery(null, { sessions: days }), machinery(clean, null), machinery({ ...clean, error: "x" }, { sessions: days }), machinery(clean, { sessions: [] })]).toEqual([null, null, null, null]);
    });
    it("stands on the page as a yes, not as answered", async () => {
      const answers = { "/api/ops/layers": clean, "/api/ops/window?days=90": { sessions: days } };
      vi.stubGlobal("fetch", vi.fn(async (u) => ({ ok: true, json: async () => answers[u] ?? data })));
      render(<OverviewPyramid />);
      expect(await screen.findByText("YES")).toBeTruthy();
      expect(screen.getByText(/every cycle run 2 sessions in a row/)).toBeTruthy();
    });
  });
  it("lists the missing rows by their state, a sentence each, with what a waiting one waits for", () => {
    const { container } = render(<Breaks rows={[{ id: "M9", what: "beats chance?", state: "waits", until: "the monthly read" }, { id: "M1", what: "a list", state: "open", until: "" }, { id: "M13", what: "which days?", state: "set aside", until: "live's form" }]} />);
    expect(container.textContent).toBe("OPEN · 1M1a listWAITS · 1M9beats chance?until: the monthly readSET ASIDE · 1M13which days?until: live's form");
  });
});
