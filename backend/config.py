import os

from dotenv import load_dotenv

load_dotenv()

OPENAI_API_KEY    = os.getenv("OPENAI_API_KEY", "")
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
XAI_API_KEY       = os.getenv("XAI_API_KEY", "")
NEWS_API_KEY      = os.getenv("NEWS_API_KEY", "")

# --- Alpaca (live trading) ---
ALPACA_API_KEY    = os.getenv("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = os.getenv("ALPACA_SECRET_KEY", "")
# Paper trading URL: https://paper-api.alpaca.markets
# Live trading URL:  https://api.alpaca.markets
ALPACA_BASE_URL   = os.getenv("ALPACA_BASE_URL", "https://paper-api.alpaca.markets")
# The REAL account (REAL tab phase 1, read-only; backend/brokers/alpaca_real.py): its own keys, always paper=False.
# Unset = the tab shows OFFLINE.
ALPACA_REAL_API_KEY    = os.getenv("ALPACA_REAL_API_KEY", "")
ALPACA_REAL_SECRET_KEY = os.getenv("ALPACA_REAL_SECRET_KEY", "")
# Master kill switch — set LIVE_ENABLED=true in .env to allow real order placement
LIVE_ENABLED      = os.getenv("LIVE_ENABLED", "false").lower() == "true"

# --- Signal thresholds ---
# A gate constant is its config key in capitals (lock_codes.constant_name); a value that belongs to one
# book carries the book's name (DEMO_, LIVE_; a shadow or real-money book takes its own), a value every
# book shares carries none (Niclas 2026-11-01: "Skilj demo och live genom boknamn").
DEMO_L3_SCORE_THRESHOLD_MIN = 0.70
DEMO_L4_SENTIMENT_GROK_MIN  = 0.1
DEMO_L6_REVIEW_CLAUDE_MIN   = 0.60

# Sectors excluded from entry evaluation — no validated momentum edge.
# Determined by 2021-2026 threshold sweep (2026-05-07): PF < 1.0 across all
# viable threshold levels; structurally incompatible with momentum-based signals.
# L1 ELIGIBILITY blocks these before any further evaluation. Materials is the exception: excluded, never tested.
EXCLUDED_SECTORS: dict[str, str] = {
    "Financials":      "Rate-driven sector; momentum signal has no structural validity; PF 0.46 at baseline, no crossover at any threshold. Re-read 2026-12-22 on today's score, exits and engine (vault R219): PF 0.91 on 2019-2026, 0.69 on 2015-2018.",
    "Utilities":       "Rate-driven sector; PF never crosses 1.0 across 0.55–0.80 sweep; incompatible with momentum model. Anti-correlation confirmed: post≥0.50 PF 0.690 (2026-05-18 conditioned sweep) — same defensive rotation mechanism as ConsumerStaples. Re-read 2026-12-22 on today's score, exits and engine (vault R219): PF 1.51 on 2019-2026, 0.89 on 2015-2018, so the May figures no longer describe it; open as vault R220.",
    "ConsumerStaples": "Anti-correlated with regime posterior: post≥0.60 PF 0.554 (2026-05-17 conditioned sweep). High posterior = defensive rotation = momentum entry conditions worst. Exclusion revalidated. KO exception: PF 2.025 at post≥0.50 (4 trades), manual-only. Re-read 2026-12-22 on today's score, exits and engine (vault R219): PF 1.38 on 2019-2026, 1.52 on 2015-2018, so the May figures no longer describe it; open as vault R220.",
    "Materials":       "Tested 2026-12-22 on its own entries with demo's exits and the regime layer open (vault R219, backend/backtest/excluded_sectors_2026_12.py): PF 1.11 on 2019-2026 (154 trades), 0.47 on 2015-2018 (62 trades, whole 95 % interval under 1). NEM and FCX are not the cause: 0.92 and 0.76 without them. Excluded since 2026-07-07, first by mistake on the sweep of another basket, Metals (XME).",
}

# Minimum L3 SCORE floors per sector, applied above the calibrated
# threshold when calibration landed below a sweep-validated edge threshold.
SECTOR_THRESHOLD_FLOORS: dict[str, float] = {
    # ConsumerDisc: floor 0.75 removed 2026-10-10 (Niclas: "Keep the 0.59 for now"), so the
    # calibrated threshold (0.5976 at 2026-10-09) governs. The 0.75 came from the 05-07
    # portfolio sweep; the 05-22 isolated sweep (AMZN excluded) found 9 trades at 0.75 and
    # its commit (329025a) meant to drop to 0.70 but changed only this comment. Any future
    # floor is set by a test on an engine that matches the live config, not by choice.
    # Defense: floor removed 2026-05-18. Portfolio sweep PF 2.76 at 0.75 was contaminated.
    # Isolated sweep: 0.75 → 22 trades PF 3.504 (noise; cliff to 0 at 0.80); 0.70 → 80 trades PF 1.692.
    # Per-ticker drag from NOC (0.634) and GD (0.728) at baseline; LMT (6.696) and RTX (2.249) carry it.
    # Best stable edge is 0.65 (PF 1.923, 257 trades) but below-baseline floors require separate mechanism.
}

# Tickers blocked from new live entries only — not a sector/backtest exclusion
# (demo trades HON normally; SECTORS/tickers.json unchanged). Distinct from
# EXCLUDED_SECTORS: this is a live-broker-integrity quarantine, not a signal-
# quality one, and is meant to be temporary/reversible pending an external
# answer, not a calibration finding.
#
# HON removed 2026-10-08 (Niclas: "Case settled"). It was quarantined after three
# account/positions snapshot omissions (2026-08-04/06, 08-07, 08-10/11); Alpaca's
# 2026-08-14 answer to ticket #333617 explains them as a known paper-only sync bug
# between fills and the position snapshot ("filled orders remain on record … does
# not affect live trading accounts"). The 08-11 corroboration gate stays in place.
LIVE_TICKER_BLOCKLIST: dict[str, str] = {}

# --- Polling intervals (minutes) ---
POLL_INTERVAL_SECTORS = 15
GATE_INTERVAL         = 20
EXIT_CHECK_INTERVAL   = 5
GROK_CACHE_TTL        = 60  # minutes

# --- Wallet ---
# The demo starting balance is data/demo_config.json's starting_balance only (2026-11-30, M12's remainder).
DEMO_L2_RISK_MAX_POSITIONS_COUNT = 4
DEMO_L2_RISK_SECTOR_CAP_MAX      = 0.25
DEMO_MAX_POSITION_SIZE           = 0.15  # max 15% of balance per trade (~$300 on $2k)

# --- Exit conditions ---
DEMO_TAKE_PROFIT_PCT = 0.06
DEMO_STOP_LOSS_PCT   = 0.05

# Realized payoffs from 2021-2026 backtest (clean sector mix, 2026-05-07).
# Used as Kelly B inputs in place of nominal TP/SL — actual exit quality
# exceeds config thresholds because daily close prices overshoot TP/undershoot SL.
AVG_WIN_PCT   = 0.077   # realized avg win  (nominal TP = 0.06)
AVG_LOSS_PCT  = 0.057   # realized avg loss (nominal SL = 0.05)
TIME_STOP_DAYS          = 40
PROFIT_LOCK_TRIGGER_PCT = 0.04   # peak gain that activates tighter TSL — sweep-validated 2026-05-27
PROFIT_LOCK_TRAIL_PCT   = 0.01   # drawdown from peak once profit-lock activates — sweep-validated 2026-05-27

# --- L1 ELIGIBILITY (VIX, macro calendar, cooloffs) and L2 RISK (earnings, ETF) ---
L1_ELIGIBILITY_VIX_MAX                 = 30.0
L1_ELIGIBILITY_MACRO_EVENT_DAYS        = 1     # days before CPI/NFP that count as pre-event (FOMC: fixed 2-day hard block, l1_eligibility._FOMC_PRE_EVENT_DAYS)
L2_RISK_EARNINGS_DAYS                  = 2     # days before a ticker's earnings (hard block); R065 a 2026-11-14:
                                               # demo, live and this default one value (tests/test_earnings_window_parity.py)
L2_RISK_EARNINGS_NEAR_DAYS             = 14    # near-term earnings window above hard block
L2_RISK_EARNINGS_NEAR_PENALTY          = 0.15  # score multiplier reduction in near-term window
L1_ELIGIBILITY_MACRO_PRE_EVENT_PENALTY = 0.05  # score multiplier reduction in the CPI/NFP pre-event window (FOMC never reaches it: hard block)
L1_ELIGIBILITY_COOLOFF_HOURS           = 4     # hours before re-evaluating a ticker that failed L2/L3/MACRO
L1_ELIGIBILITY_EXIT_COOLOFF_HOURS      = 24    # hours before a LOSS/EXPIRED ticker can re-enter the gate
L1_ELIGIBILITY_EXIT_COOLOFF_WIN_HOURS  = 168   # hours before a WIN ticker can re-enter (7d — sweep-validated 2026-06-03)
L2_RISK_ETF_FLOOR                      = -1.0  # sector ETF 5d return (%) below which penalty fires; -0.3% is noise
L2_RISK_ETF_PENALTY                    = 0.0   # score multiplier reduction when ETF is below floor (0 = off; 0.20 blocks LRCX-shape entries)
                                      # live_config.json carries 0.15, set by the 2026-07-17 sweep. Evidential status
                                      # (2026-09-16): resting on an unreproducible run — the sweep's engine had a NaN-
                                      # poisoned ETF regime multiplier (CHECK 76 finding c) and its window/universe have
                                      # since moved. Not validated, not invalidated; re-run queued in apex-moc OT.

# --- L5 POSITIONING ---
# PCR sub-check threshold form: "pooled_scalar" (PCR_THRESHOLD=0.85 for every ticker) or
# "per_ticker_p25" (partial-pooled per-ticker P25, backend/gate/pcr_baseline.py). Demo ran
# per-ticker from 2026-09-17 to 2026-12-22 and is back on the pooled limit with live (R218): on the
# 150 ticker-days read, the two rules agreed on 133 and the rest did not separate them.
DEMO_L5_POSITIONING_LEADING_MODE = "pooled_scalar"
LIVE_L5_POSITIONING_LEADING_MODE = "pooled_scalar"

# --- Portfolio roof overflow ---
# For each position slot beyond l2_risk_max_positions_count, the quant threshold multiplies by
# (1 + overflow_level * L2_RISK_OVERFLOW_STEP).
# Position 6 = ×1.05, position 7 = ×1.10, etc. No hard cap — the escalating bar
# is self-limiting.
L2_RISK_OVERFLOW_STEP = 0.05

# --- L0 PORTFOLIO, the last stop (l0_portfolio.last_stop; R242 c) ---
L0_PORTFOLIO_DRAWDOWN_GUARD_MAX = 0.20  # under the highest the account has had; what a book runs is its file's

# --- P(win) base rate (decoupled from signal score) ---
BASE_WIN_RATE        = 0.55
WIN_RATE_MIN_TRADES  = 20  # use rolling win rate only after this many closed trades

# The live starting balance is data/live_config.json's starting_balance only: LIVE_STARTING_BALANCE (100000, env)
# stood here with no reader, labelled as L6 REVIEW's drawdown input, against the file's 10000; removed 2026-11-30.

# --- Live gate thresholds — defaults only. Runtime values live in data/live_config.json
# (written by the Promote feature). Import get_live_config() to read effective values.
LIVE_L3_SCORE_THRESHOLD_MIN = float(os.getenv("LIVE_L3_SCORE_THRESHOLD_MIN", "0.65"))
LIVE_L4_SENTIMENT_GROK_MIN  = float(os.getenv("LIVE_L4_SENTIMENT_GROK_MIN", "0.2"))
LIVE_L6_REVIEW_CLAUDE_MIN   = float(os.getenv("LIVE_L6_REVIEW_CLAUDE_MIN", "0.75"))

# --- Live wallet / risk controls ---
LIVE_L2_RISK_MAX_POSITIONS_COUNT = int(os.getenv("LIVE_L2_RISK_MAX_POSITIONS_COUNT", "4"))
LIVE_L2_RISK_SECTOR_CAP_MAX      = float(os.getenv("LIVE_L2_RISK_SECTOR_CAP_MAX", "0.20"))
LIVE_MAX_POSITION_SIZE           = float(os.getenv("LIVE_MAX_POSITION_SIZE", "0.10"))
# --- L0 Portfolio: the M4 stop rules (ruled 2026-10-24; backend/gate/l0_portfolio.py) ---
# Drawdown on realised equity: Niclas 2026-10-24 "6 %" ("i överkant men det är värdefullt att veta", live's to 2026-12-27),
# "m4: realiserat". Daily loss cap as a share of current equity: ruled as a share ("5% av aktuellt
# kapital kan skala upp och ner"), level 4 % or 6 % open until the 2026-11-21 review; 5 % is the
# interim, equal to the $500 fixed cap it replaces at the $10,000 starting balance. No day in 26 years has cost
# live's form or demo's 5 % (worst -3.8 and -4.5 %, S41's books, vault 2026-12-24 M4 § Result A): it guards against a fault.
# The loss cap is this share of equity in both books (demo since 2026-11-21, R067 a). l0_portfolio_loss_cap_max is
# no config key: it is L0's dollar product, put on each runner's cfg every cycle for L6 REVIEW's risk_limits.
# One per book since 2026-12-23, both 0.16 from 2026-12-28. Demo's: its first session without the regime layer (R225 a with
# Niclas's addition 2026-12-22: "så sätter vi gränsen på 16%"). Live's: R238 c (Niclas 2026-12-24: "238: 16%"; 0.06 until then).
# Live's own form meets 6 % within a year from 57 of 100 starts, 10 % from 12 and 16 % from 0.5, and a halt lifted within a
# week costs nothing and takes nothing off the worst fall (vault 2026-12-24, S41 § E). Real money's level is another
# question: it is set with G7's thresholds (audit/QUESTIONS.md).
LIVE_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX = 0.16
DEMO_L0_PORTFOLIO_HALT_M4_DRAWDOWN_MAX = 0.16
# Sessions a halt by the drawdown stands before the system lifts it, if nobody has (both books; Niclas 2026-12-24: "Kan vi ställa in
# så den öppnar sig efter max 5 dagar då"). Lifted after five sessions a halt at 16 % costs -0.05 % a year on our own list and +0.04 on
# the index against never halted (S41); waiting for SPY to stand over its average costs 0.2.
L0_PORTFOLIO_HALT_M4_DRAWDOWN_DAYS = 5
L0_PORTFOLIO_LOSS_CAP_MAX             = 0.05
# Expectancy (R239 b, Niclas 2026-12-24: "239: b"): from the fortieth trade on (Niclas 2026-10-24: "sätt den på 40") the mean return on
# notional may not lie under what one run in twenty of the book's own form falls under at that number of trades: [trades, per trade], read
# in 26 years of the form (backend/backtest/stops_2026_12.py at 57bef60, vault 2026-12-24 M4 § Result B and Part C). Past the last row the
# newest so many trades are read. Until 2026-12-27 the bound was the one-sided 95 % of a frozen sample, live's 34 trades at 1.85 %: 0.74 %
# a trade, over the 0.58 the form earns, so it halted 75 of 100 runs that work within 120 trades and 98 that have lost a point a trade;
# this one halts 16 and 51. Live counts its in-session trades closed since 2026-10-23, as before.
L0_PORTFOLIO_HALT_M4_EXPECTANCY_COUNT = 40
LIVE_L0_PORTFOLIO_HALT_M4_EXPECTANCY_FLOOR = [[40, -0.0184], [50, -0.0137], [60, -0.0111], [70, -0.0103], [80, -0.0085], [90, -0.0084], [100, -0.0072], [110, -0.0069], [120, -0.0065]]
LIVE_L0_PORTFOLIO_EXPECTANCY_SINCE_EXIT = "2026-10-23T13:58:48.412222+00:00"
# The demo book runs the same three rules (R067 a, 2026-11-14: "Demo finns för att spegla live"; built 2026-11-21).
# The loss-cap share and the count are the shared constants above (one source: they transfer). Demo's drawdown is read over the trades
# entered since live's 2026-07-07 reset (R127 a, Niclas 2026-11-21).
DEMO_L0_PORTFOLIO_M4_SINCE                 = "2026-07-07"
# Its expectancy has its own form's floor and counts the trades bought from the form's first day (R239 b): the 15 closed since 2026-11-20
# at -2.00 % were another book's, with the regime layer. Its trades are bought and sold more at the same time than live's, so the floor
# lies lower. Demo has no signal_class: every closed trade counts.
DEMO_L0_PORTFOLIO_HALT_M4_EXPECTANCY_FLOOR = [[40, -0.0280], [50, -0.0246], [60, -0.0224], [70, -0.0185], [80, -0.0166], [90, -0.0150], [100, -0.0132], [110, -0.0126], [120, -0.0117]]
DEMO_L0_PORTFOLIO_EXPECTANCY_SINCE_ENTRY = "2026-12-28"
LIVE_TAKE_PROFIT_PCT     = float(os.getenv("LIVE_TAKE_PROFIT_PCT", "0.12"))
LIVE_STOP_LOSS_PCT       = float(os.getenv("LIVE_STOP_LOSS_PCT", "0.04"))
# A daily-loss-cap trip where broker-reported day P&L and APEX's own
# realized+unrealized reconstruction diverge by more than this is treated as
# a data-quality halt, not a genuine loss-cap halt (2026-08-11 HON third
# snapshot-omission: $978 broker-side day-loss vs. $0 APEX-side — see
# gate_runner_live._compute_apex_day_pnl).
LIVE_DATA_QUALITY_DIVERGENCE = float(os.getenv("LIVE_DATA_QUALITY_DIVERGENCE", "150.0"))

# --- Sectors ---
# No sector roster here (R176 a definition role, removed 2026-12-14; Niclas 2026-12-03: "Under (a) behövs
# standardlistan inte längre för något, så den bör tas bort helt i samma ändring"): data/tickers.json is the only
# source, read through backend.ticker_config.get_sectors(). tests/test_r176_no_config_sectors.py refuses a return.

# SPY ticker used for market regime check in P(win) adjustment
SPY_TICKER = "SPY"

# Which source the poll asks first for our own names, their funds and SPY (R235 a, Niclas 2026-12-23: "lägg alpaca som primär och Yahoo som
# backup då"). "yahoo" until Tuesday 2027-01-19, while both are read side by side (backend/data/two_sources.py); then "alpaca", and Yahoo is
# asked for what Alpaca does not give. The names a book has beside ours (names_added_count) are Alpaca's alone.
PRICE_SOURCE_FIRST = "yahoo"

# Yahoo Finance RSS — primary news fallback when NewsAPI quota is exhausted
# Pattern: substitute {ticker} before use
RSS_URL_TEMPLATE = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US"

# Weekly research (R029, Niclas 2026-11-10): sweep and optimizer paused, threshold
# calibration kept. Neither job writes config, every result has been OFF-SHAPE since
# 2026-09-29, and the machine has no calibration target until cards and S-rows set one.
# Revival is decided when G1-G6 reach 100 % (R030). run_weekly_research and the weekly
# report both read this one value; False revives both jobs and the report's sections.
WEEKLY_SWEEP_OPTIMIZER_PAUSED = True

# Earnings rules in shadow mode (Niclas 2026-10-18: "ja det är min ruling"; built 2026-11-14). The blackout and the
# near-term penalty never fired in recorded history (the date source tested `cal.empty` on yfinance's dict calendar).
# While True, check_earnings records days_to_earnings and blocks or penalises nothing. Activation (False) only after
# the pre-registered battery cell or the shadow read: >= 20 distinct ticker-reports among past-L1 candidates
# (vault INDEX earnings line), counted by CHECK 99.
L2_RISK_EARNINGS_SHADOW = True
