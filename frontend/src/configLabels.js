// A config key's name for people, one copy: the Promote window and the demo-against-live card read it.
export const CONFIG_LABELS = {
  l3_score_threshold_min: "Fallback Threshold", l4_sentiment_grok_min: "Sentiment Min",
  l6_review_claude_min: "Confidence Min",
  l0_portfolio_drawdown_guard_max: "Last Stop, Under Highest", take_profit_pct: "Take Profit %", stop_loss_pct: "Stop Loss %",
  profit_lock_trigger_pct: "Profit-Lock Trigger %",
  profit_lock_trail_pct: "Profit-Lock Trail %", l2_risk_max_positions_count: "Max Positions",
  l2_risk_overflow_step: "Overflow Quant Step", max_position_size: "Max Position Size",
  max_hold_days: "Time Stop (days)", l1_eligibility_vix_max: "VIX Block Threshold",
  l1_eligibility_macro_event_days: "CPI/NFP Pre-Event Penalty Window (days)", l2_risk_earnings_days: "Earnings Hard Block (days)",
  l2_risk_earnings_near_days: "Earnings Near-Term Window (days)", l2_risk_earnings_near_penalty: "Earnings Near-Term Penalty",
  l1_eligibility_cooloff_hours: "Gate Cooloff (hours)", l2_risk_sector_cap_max: "Max Sector Exposure",
  l5_positioning_leading_mode: "PCR Threshold Mode",
  l1_eligibility_regime_on: "Regime Layer", l1_eligibility_market_trend_size: "Size Under SPY's Average",
  sectors_opened: "Closed Sectors Opened", l1_eligibility_position_open_count: "Trades a Name",
  l3_score_threshold_on: "Score Bar", l5_positioning_leading_price: "L5's Price Checks",
  names_added_count: "Names Added", report_hold_days: "Held After a Report",
};

// Demo's experiments: each reaches live by its own ruling (R223 a), never with Promote (live_config._PROMOTE_EXCLUDE).
export const NOT_PROMOTED = new Set(["l1_eligibility_regime_on", "l1_eligibility_market_trend_size", "sectors_opened",
  "l1_eligibility_position_open_count", "l3_score_threshold_on", "l5_positioning_leading_price", "names_added_count",
  "report_hold_days"]);

// Shares of the account or of a price read as percent; counts, hours, scores and names as they are.
const SHARES = new Set(["l0_portfolio_drawdown_guard_max", "take_profit_pct", "stop_loss_pct", "profit_lock_trigger_pct",
  "profit_lock_trail_pct", "max_position_size", "l2_risk_sector_cap_max", "l1_eligibility_market_trend_size"]);
export const configValue = (key, v) => v == null ? "—" : typeof v === "boolean" ? (v ? "on" : "off") : Array.isArray(v) ? (v.join(", ") || "none")
  : SHARES.has(key) ? `${+(v * 100).toFixed(1)}%` : String(v).replaceAll("_", " ");
