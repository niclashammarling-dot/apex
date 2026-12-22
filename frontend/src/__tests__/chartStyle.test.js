import { describe, it, expect } from "vitest";
import { dateLabel, dateTicks, evenAxis, tint } from "../chartStyle.js";

describe("evenAxis", () => {
  it("steps a score axis evenly with no binary residue", () => {
    // founding case: recharts put ticks at 0, 0.25, 0.5, 0.75, 1 and the one-decimal label read 0.0 0.3 0.5 0.8 1.0
    expect(evenAxis([0.1184, 0.7548])).toEqual({ domain: [0, 0.8], ticks: [0, 0.2, 0.4, 0.6, 0.8], decimals: 1 });
  });
  it("covers every value and ignores gaps", () => {
    const a = evenAxis([null, undefined, NaN, 9917, 10717]);
    expect(a.domain[0]).toBeLessThanOrEqual(9917);
    expect(a.domain[1]).toBeGreaterThanOrEqual(10717);
    expect(new Set(a.ticks.slice(1).map((t, i) => t - a.ticks[i])).size).toBe(1);
  });
  it("has no axis without values", () => expect(evenAxis([null])).toBeNull());
});

describe("dateTicks", () => {
  const day = i => new Date(Date.UTC(2026, 10, 1 + i, 12)).toISOString().slice(0, 19);
  it("puts the dates the same distance apart, at most six, the newest always there", () => {
    for (const n of [1, 2, 6, 7, 20, 21, 250]) {
      const keys = Array.from({ length: n }, (_, i) => day(i));
      const t = dateTicks(keys);
      expect(t.length).toBeLessThanOrEqual(6);
      expect(t[t.length - 1]).toBe(keys[n - 1]);
      expect(new Set(t.slice(1).map((k, i) => keys.indexOf(k) - keys.indexOf(t[i]))).size).toBeLessThanOrEqual(1);
    }
  });
  it("writes a day once however many points it has", () => {
    const keys = [0, 1, 2].flatMap(d => ["09", "12", "15"].map(h => day(d).replace("T12", `T${h}`)));
    expect(dateTicks(keys).map(k => dateLabel(k))).toEqual(["11-01", "11-02", "11-03"]);
  });
  it("labels a long range by month", () => expect(dateLabel("2026-11-23T12:00:00", true)).toBe("2026-11"));
});

it("tint works on a CSS variable", () => expect(tint("var(--t-accent)")).toBe("color-mix(in oklab, var(--t-accent) 12%, transparent)"));
