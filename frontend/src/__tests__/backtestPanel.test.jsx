// @vitest-environment jsdom
import React from "react";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import BacktestPanel from "../components/BacktestPanel.jsx";

const OWN = {
  live: { fields: { take_profit_pct: 0.06, stop_loss_pct: 0.08, time_stop_days: 25, l3_score_threshold_min: 0.65 }, unlike: "asks nobody" },
  demo: { fields: { take_profit_pct: 0.06, stop_loss_pct: 0.08, time_stop_days: 25, l3_score_threshold_min: 0 }, unlike: "picks by score" },
};
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("an empty field shows the book's own value, and the book goes with the run", async () => {
  const posted = [];
  vi.stubGlobal("fetch", (url, opt) => {
    if (opt) { posted.push(JSON.parse(opt.body)); return Promise.resolve({ ok: false, status: 400, json: () => Promise.resolve({ detail: "stop" }) }); }
    return Promise.resolve({ ok: true, json: () => Promise.resolve(OWN[url.split("book=")[1]]) });
  });
  const { container } = render(<BacktestPanel />);
  const field = n => container.querySelector(`input[name="${n}"]`).placeholder;
  await waitFor(() => expect(field("time_stop_days")).toBe("25"));
  expect(field("l3_score_threshold_min")).toBe("0.65");
  fireEvent.change(container.querySelector('select[name="book"]'), { target: { name: "book", value: "demo" } });
  await waitFor(() => expect(field("l3_score_threshold_min")).toBe("no bar"));
  expect(screen.getByText("picks by score")).toBeTruthy();
  fireEvent.submit(container.querySelector("form"));
  await waitFor(() => expect(posted.length).toBe(1));
  expect(posted[0].book).toBe("demo");
  expect("time_stop_days" in posted[0]).toBe(false);
});

it("ends where a test may read, and says so", async () => {
  vi.stubGlobal("fetch", () => Promise.resolve({ ok: true, json: () => Promise.resolve({ ...OWN.live, until: "2024-05-17" }) }));
  const { container } = render(<BacktestPanel />);
  await waitFor(() => expect(container.querySelector('input[name="end_date"]').value).toBe("2024-05-17"));
  expect(screen.getByText(/Prices after 2024-05-17 are read by no test yet/)).toBeTruthy();
});
