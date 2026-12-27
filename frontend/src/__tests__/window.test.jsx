// @vitest-environment jsdom
// The gate cycles of a session by what they came to (2026-12-27): a book that stands still is counted as halted, whichever book it is.
import React from "react";
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { CycleReasons } from "../components/MarketWindowPanel.jsx";

afterEach(cleanup);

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
