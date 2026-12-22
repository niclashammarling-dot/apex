// Even axis values (Niclas 2026-12-22: "equity kurvan behöver jämna axlar typ 200-tal mellan varje"): the largest step of
// 1, 2 or 5 times a power of ten that gives at least `minIntervals` intervals, and the axis widened to whole steps, so
// every gridline sits on a round value. Live (9,917-10,717) steps by 200; demo (1,936-2,160) by 50, since 200 there
// would leave one line inside the curve.
export function niceTicks(min, max, minIntervals = 4) {
  if (!(max > min)) {                       // a flat curve still gets an axis around its value
    const p = Math.abs(min) * 0.01 || 1;
    min -= p; max += p;
  }
  const top = Math.ceil(Math.log10(max - min));
  for (let k = top; k >= top - 3; k--) {
    for (const m of [5, 2, 1]) {
      const step = m * 10 ** k;
      const lo = Math.floor(min / step), hi = Math.ceil(max / step);
      if (hi - lo >= minIntervals) {
        return { step, lo: lo * step, hi: hi * step, ticks: Array.from({ length: hi - lo + 1 }, (_, i) => (lo + i) * step) };
      }
    }
  }
  throw new Error(`niceTicks: no step for ${min}..${max}`);
}
