// @vitest-environment jsdom
// The gate cycles of a session by what they came to (2026-12-27): a book that stands still is counted as halted, whichever book it is.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import MarketWindowPanel, { CycleReasons } from "../components/MarketWindowPanel.jsx";
import WeekendBundlePanel from "../components/WeekendBundlePanel.jsx";
import { stockholm } from "../stockholm.js";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const said = r => render(<CycleReasons r={{ demo: {}, live: {}, manual: { demo: 0, live: 0 }, ...r }} />).container.textContent.replace(/\s+/g, " ").trim();

describe("What a session's cycles came to", () => {
  it("counts demo's halts beside live's", () => {
    expect(said({ demo: { loss_cap: 16, evaluated: 2 }, live: { evaluated: 18 } })).toBe("Q 0H 16");
    expect(said({ demo: { data_unreachable: 1 }, live: { broker_unreachable: 2 } })).toBe("Q 0H 3");
  });
  it("knows the last stop, which somebody has to lift", () => {
    expect(said({ demo: { drawdown_guard: 5 }, live: { drawdown_guard: 6 } })).toBe("Q 0H 11");
  });
  it("calls a full book quiet and shows no halt where there is none", () => {
    expect(said({ demo: { book_full: 12 }, live: { no_candidates: 3 } })).toBe("Q 15");
    expect(screen.queryByText(/^H/)).toBeNull();
  });
});

const answered = d => vi.stubGlobal("fetch", async () => ({ ok: true, json: async () => d }));

describe("What the operations tab says of a day that is not over, and of what is already done", () => {
  it("has no red cross for a job whose hour has not been", async () => {
    const s = { date: "2026-12-30", cycles: 16, expected: 20, launcher: "running", events: [], eod: { regime: null, pcr_rows: 0, pcr: null, audit: true, watcher: null } };
    answered({ sessions: [{ ...s, date: "2026-12-29", eod: { ...s.eod, pcr: false } }, s], as_of: "2026-12-30T19:40:00+00:00" });
    let t; await act(async () => { t = render(<MarketWindowPanel />); });
    const cells = [...t.container.querySelectorAll("tbody tr")].map(r => r.textContent);
    expect(cells[0]).toContain("P·");
    expect(cells[1]).toContain("P✗");
  });
  it("tells a CRITICAL that was mended after the bundle was built as mended", async () => {
    const i = { key: "act:32|.git/|2026-12-23", section: "act", severity: "CRITICAL", where: ".git/", text: "CHECK 32", scope: null, first_seen: "2026-12-23" };
    answered({ present: true, generated_at: "2026-12-24T21:35:00+00:00", host_commit: "b096271", counts: { act: 1 }, excepted: [],
      items: [{ ...i, done: "fixed d0b9466" }, { ...i, key: "act:65|x|2026-12-24", text: "CHECK 65" }] });
    let t; await act(async () => { t = render(<WeekendBundlePanel />); });
    const rows = [...t.container.querySelectorAll("tbody tr")].map(r => r.textContent);
    expect(rows.find(r => r.includes("CHECK 32"))).toContain("ACTED ON");
    expect(rows.find(r => r.includes("CHECK 32"))).toContain("Since then: fixed d0b9466");
    expect(rows.find(r => r.includes("CHECK 65"))).toContain("NO PROPOSED SCOPE");
  });
  it("gives the server's time by the desk's clock", () => {
    expect(stockholm("2026-12-30T11:06:19+00:00")).toBe("30/12 12:06");
    expect(stockholm(undefined)).toBe("—");
  });
});
