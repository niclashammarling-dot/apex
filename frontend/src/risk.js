// What the open positions can cost, from the levels the backend gives and the prices the page already holds.

// Each position with its level beside its price: distances as shares of the price, the place on the line from stop to target.
// A name bought twice (demo's add, S23) is two trades with a stop each, so a position is found by its trade first, then its name.
export function withLevels(positions, levels) {
  const by = new Map((levels ?? []).flatMap(l => [[l.ticker, l], ...(l.id == null ? [] : [[`#${l.id}`, l]])]));
  return (positions ?? []).map(p => {
    const l = by.get(`#${p.id}`) ?? by.get(p.sym);
    if (!l || !p.mkt || l.stop == null || l.target == null) return { ...p, level: null };
    const at = v => Math.min(1, Math.max(0, (v - l.stop) / (l.target - l.stop)));
    return { ...p, level: { ...l, toStop: l.stop / p.mkt - 1, toTarget: l.target / p.mkt - 1,
                            now: at(p.mkt), entry: at(p.entry), lock: l.lock_at == null ? null : at(l.lock_at) } };
  });
}

// Every stop hit at once: what the account loses from now, and what the book then realises (from the entries), which is
// what the halt counts. Positions without a level are named, never counted as safe.
export function allStopsHit(rows) {
  const known = rows.filter(r => r.level);
  return { fromNow: known.reduce((s, r) => s + (r.level.stop - r.mkt) * r.qty, 0),
           realised: known.reduce((s, r) => s + (r.level.stop - r.entry) * r.qty, 0),
           unknown: rows.filter(r => !r.level).map(r => r.sym) };
}
