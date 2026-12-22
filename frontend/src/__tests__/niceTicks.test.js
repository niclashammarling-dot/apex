import { describe, it, expect } from "vitest";
import { niceTicks } from "../niceTicks.js";

describe("niceTicks: every gridline on a round value", () => {
  it("live's range on 2026-12-22 steps by 200", () => {
    expect(niceTicks(9917, 10717)).toEqual({ step: 200, lo: 9800, hi: 10800, ticks: [9800, 10000, 10200, 10400, 10600, 10800] });
  });
  it("demo's range steps by 50", () => {
    const t = niceTicks(1936, 2160);
    expect([t.step, t.lo, t.hi, t.ticks.length]).toEqual([50, 1900, 2200, 7]);
  });
  it("holds the data, evenly, within 4-10 intervals across scales; a flat curve gets an axis", () => {
    for (const [a, b] of [[10000, 11111.11], [20000, 22222.22], [95000, 131000], [1999, 2003], [2000, 2000], [0, 1]]) {
      const t = niceTicks(a, b);
      expect(t.lo).toBeLessThanOrEqual(a);
      expect(t.hi).toBeGreaterThanOrEqual(b);
      expect(t.ticks.length - 1).toBeGreaterThanOrEqual(4);
      expect(t.ticks.length - 1).toBeLessThanOrEqual(10);
      t.ticks.slice(1).forEach((v, i) => expect(v - t.ticks[i]).toBeCloseTo(t.step, 6));
    }
  });
});
