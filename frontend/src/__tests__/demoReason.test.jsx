// @vitest-environment jsdom
// Demo runs on its tests' results since 2026-12-28: a change by hand says why (backend/demo_list.py), live's column asks nothing more than before.
import React from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render } from "@testing-library/react";
import { SettingsCol } from "../App.jsx";
import { ReplaysLine } from "../components/Cockpit.jsx";

afterEach(cleanup);
const config = { stop_loss_pct: 0.08, take_profit_pct: 0.06 };
const change = (page, to) => fireEvent.change([...page.container.querySelectorAll("input[type=number]")].find(i => i.value === "0.08"), { target: { value: String(to) } });

describe("a change by hand in demo's settings", () => {
  it("waits for its reason and sends it along", () => {
    const onSave = vi.fn(), page = render(<SettingsCol title="Demo" config={config} asksWhy onSave={onSave} />);
    expect(page.queryByLabelText("Why Demo is changed")).toBeNull();                       // nothing changed, nothing asked
    change(page, 0.1);
    const button = page.getByRole("button", { name: "Save Demo" });
    expect(button.disabled).toBe(true);
    fireEvent.change(page.getByLabelText("Why Demo is changed"), { target: { value: " a wider stop, as an experiment " } });
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(onSave).toHaveBeenCalledWith(expect.objectContaining({ stop_loss_pct: 0.1, take_profit_pct: 0.06, reason: "a wider stop, as an experiment" }));
  });
  it("live's column asks for none", () => {
    let sent = null;
    const page = render(<SettingsCol title="Live" config={config} onSave={vals => { sent = vals; }} />);
    change(page, 0.1);
    fireEvent.click(page.getByRole("button", { name: "Save Live" }));
    expect(sent).toEqual({ ...config, stop_loss_pct: 0.1 });
  });
});

describe("demo's closed trades sold once more by the test", () => {
  const apart = [{ id: 7, ticker: "NOC", reason: "SL", result: -0.079, test: { reason: "SL", result: -0.07 } }];
  const r = { of: 20, may_be_apart: 6, closed: 5, apart, still_held: 1, unread: [{ ticker: "HWM" }], wrong: false };
  it("says how many agree and names those that do not", () => {
    const text = render(<ReplaysLine replays={r} />).container.textContent;
    expect(text).toContain("Sold as the test would: 2 of 5 closed, 1 apart; 6 of 20 may be. The test still holds 1. 1 not read yet.");
    expect(text).toContain("NOC: SL -7.9%, the test SL -7.0%");
    expect(text).not.toContain("▲");
  });
  it("marks the bar broken, counts the last twenty, and says nothing before the first", () => {
    const text = render(<ReplaysLine replays={{ ...r, closed: 31, still_held: 0, unread: [], wrong: true }} />).container.textContent;
    expect(text).toContain("▲ Sold as the test would: 19 of 20 last of 31 closed");
    expect(render(<ReplaysLine replays={null} />).container.textContent).toBe("");
  });
});
