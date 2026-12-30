// @vitest-environment jsdom
// The watchlist's place on the page (2026-12-30): its answer takes three seconds, and until then the card was not there, on demo the first tab.
import React from "react";
import { it, expect, afterEach, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import Watchlist from "../components/Watchlist.jsx";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("stands in its place while the list is read, and says so when it is opened", async () => {
  let answer;
  vi.stubGlobal("fetch", vi.fn(() => new Promise(r => { answer = r; })));
  const { container } = render(<Watchlist />);
  expect(container.textContent).toContain("WATCHLIST…");
  fireEvent.click(screen.getByText(/WATCHLIST/));
  expect(container.textContent).toContain("The list is being read.");
  expect(container.textContent).not.toContain("No tickers");
  await act(async () => answer({ ok: true, json: async () => [] }));
  expect(container.textContent).toContain("No tickers");
  fireEvent.click(screen.getByText(/WATCHLIST/));
  expect(container.textContent).not.toContain("…");
});
