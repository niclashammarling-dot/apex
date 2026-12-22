// What every chart on the dashboard shares (Niclas 2026-12-22, after the equity curve: "Kan du gå igenom dashboard och
// snygga till den på samma sätt?"): round, evenly spaced axis values, gridlines that can be seen, axis text in the text
// colour, and dates that never repeat or touch.
import { niceTicks } from "./niceTicks.js";

export const AXIS_TEXT = { fontFamily: "var(--mono)", fontSize: 10, fill: "var(--t-text-2)" };
export const AXIS_LINE = { stroke: "var(--t-text-3)" };
export const GRID = { vertical: false, stroke: "var(--t-text-3)", strokeOpacity: 0.35 };
export const TOOLTIP_BOX = {
  background: "var(--t-bg-3)", border: "1px solid var(--t-text-3)", borderRadius: 4, padding: "8px 12px",
  fontFamily: "var(--mono)", fontSize: 12, color: "var(--t-text-1)",
};

// A wash of a colour for a pill or a cell. Works on a CSS variable, where `${color}18` gave an invalid value and no
// background at all.
export const tint = (color, percent = 12) => `color-mix(in oklab, ${color} ${percent}%, transparent)`;

// {domain, ticks, decimals} for the values drawn: niceTicks' round steps, free of binary residue (0.30000000000000004).
export function evenAxis(values, minIntervals = 4) {
  const v = values.filter(Number.isFinite);
  if (!v.length) return null;
  const axis = niceTicks(v.reduce((a, b) => Math.min(a, b)), v.reduce((a, b) => Math.max(a, b)), minIntervals);
  const decimals = Math.max(0, -Math.floor(Math.log10(axis.step) + 1e-9));
  const ticks = axis.ticks.map(t => Number(t.toFixed(decimals)));
  return { domain: [ticks[0], ticks[ticks.length - 1]], ticks, decimals };
}

// "MM-DD" on a short range, "YYYY-MM" on a long one: the form the equity curve uses.
export const dateLabel = (ts, long = false) => long ? String(ts).slice(0, 7) : String(ts).slice(5, 10);

// The points that carry a date: at most `n`, one per distinct label, the same number of points apart, counted back from
// the newest, which always carries its date.
export function dateTicks(keys, label = dateLabel, n = 6) {
  const firsts = keys.filter((k, i) => i === 0 || label(k) !== label(keys[i - 1]));
  const step = Math.max(1, Math.ceil((firsts.length - 1) / (n - 1)));
  return firsts.filter((_, i) => (firsts.length - 1 - i) % step === 0);
}
