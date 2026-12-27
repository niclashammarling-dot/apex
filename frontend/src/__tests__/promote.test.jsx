// @vitest-environment jsdom
// The Promote window (2026-12-27): what demo tries stays in demo until its own ruling (R223 a), and the window says which. Until then the button
// took four of the eleven keys of demo's new form into live.
import { afterEach, describe, it, expect, vi } from "vitest";
import { cleanup, render, screen, fireEvent } from "@testing-library/react";
import { PromoteModal } from "../App.jsx";

const live = { l2_risk_max_positions_count: 9, l4_sentiment_grok_min: 0.1, max_hold_days: 25, sectors_opened: [], l3_score_threshold_on: true };
const demo = { ...live, l2_risk_max_positions_count: 14, l4_sentiment_grok_min: 0.3, sectors_opened: ["Utilities"], l3_score_threshold_on: false };
const own_ruling = ["l2_risk_max_positions_count", "l4_sentiment_grok_min", "sectors_opened", "l3_score_threshold_on", "starting_balance"];
const open = (config, onConfirm = vi.fn()) => ({ ...render(<PromoteModal config={config} locks={null} onConfirm={onConfirm} onCancel={() => {}} />), onConfirm });

afterEach(cleanup);

describe("the Promote window", () => {
  it("names what demo tries, offers none of it and promotes nothing when nothing else differs", () => {
    const { container, onConfirm } = open({ live, demo, own_ruling });
    expect(screen.getByTestId("held-back").textContent).toMatch(/Max Positions/);
    expect(screen.getByTestId("held-back").textContent).toMatch(/Sentiment Min/);
    expect(container.querySelector("tbody").textContent).not.toMatch(/Max Positions|Sentiment Min|Score Bar/);
    fireEvent.click(screen.getByText("Confirm Promote"));
    expect(onConfirm).not.toHaveBeenCalled();
  });
  it("promotes a setting that is no experiment", () => {
    const { container, onConfirm } = open({ live, demo: { ...demo, max_hold_days: 30 }, own_ruling });
    expect(container.querySelector("td.changed").textContent).toBe("25");
    fireEvent.click(screen.getByText("Confirm Promote"));
    expect(onConfirm).toHaveBeenCalledTimes(1);
  });
  it("promotes nothing when demo's list cannot be read", () => {
    const { onConfirm } = open({ live, demo: { ...demo, max_hold_days: 30 }, own_ruling: null });
    expect(screen.getByTestId("held-back").textContent).toMatch(/could not be read/);
    fireEvent.click(screen.getByText("Confirm Promote"));
    expect(onConfirm).not.toHaveBeenCalled();
  });
});
