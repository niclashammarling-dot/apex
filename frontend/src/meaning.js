// What a colour means, once (2026-12-22). A ticker's signal, a trade's exit and a trade's outcome had their own colour
// lists in five components, from three palettes: RECOVERING was yellow in the watchlist, amber in the grid and green in
// the forecast. The colours are the terminal's own (apex-dashboard.css), so they follow its theme.
const GOOD = "var(--t-accent)", CAREFUL = "var(--t-amber)", BAD = "var(--t-red)", STEADY = "var(--t-blue)", QUIET = "var(--t-text-3)";

export const SIGNAL_META = {
  breakout:   { label: "BREAKOUT",   short: "BRK", color: GOOD },
  recovering: { label: "RECOVERING", short: "REC", color: GOOD },
  trending:   { label: "TRENDING",   short: "TRD", color: STEADY },
  rising:     { label: "RISING",     short: "RIS", color: STEADY },
  extended:   { label: "EXTENDED",   short: "EXT", color: CAREFUL },
  breakdown:  { label: "BREAKDOWN",  short: "BDN", color: BAD },
  weak:       { label: "WEAK",       short: "WEK", color: QUIET },
};
// A name whose state nobody works out (one demo alone may buy: the regime layer's streaks are of the shared sectors) has none; it is not weak.
const NOT_READ = { label: "—", short: "—", color: QUIET };
export const signalMeta = signal => SIGNAL_META[signal] ?? NOT_READ;

const EXIT_COLOR = { TP: GOOD, TSL: CAREFUL, SL: BAD, REGIME: STEADY };
export const exitColor = reason => EXIT_COLOR[reason] ?? "var(--t-text-2)";

const OUTCOME_COLOR = { WIN: GOOD, LOSS: BAD };
export const outcomeColor = outcome => OUTCOME_COLOR[outcome] ?? "var(--t-text-2)";
