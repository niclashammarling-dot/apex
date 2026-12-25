"""
Values an archived analysis was run with, kept so the run reproduces after production moved on. No production reader.
"""

# What the engines take where a run names no value of its own: demo's book as it stood in May 2026. backend/config.py held them as
# demo's own constants until 2026-12-25, beside a file that had said other values since then (M12: one value per live fact). A run that
# asks about a book gives that book's values (live_shape, battery_2026_10); those that give none are the archived analyses here.
HISTORICAL_DEMO_L3_SCORE_THRESHOLD_MIN = 0.70
HISTORICAL_DEMO_L2_RISK_MAX_POSITIONS_COUNT = 4
HISTORICAL_DEMO_L2_RISK_SECTOR_CAP_MAX = 0.25
HISTORICAL_DEMO_MAX_POSITION_SIZE = 0.15
HISTORICAL_DEMO_TAKE_PROFIT_PCT = 0.06
HISTORICAL_DEMO_STOP_LOSS_PCT = 0.05
HISTORICAL_TIME_STOP_DAYS = 40

# The demo wallet's fixed daily loss cap: config.DEMO_L0_PORTFOLIO_LOSS_CAP_MAX until 2026-11-21, when the demo book
# moved to L0's share of equity (R067 a, R111 a). Read by the archived *_analysis.py / *_diagnostic.py runs and
# engine_sharpe.
HISTORICAL_DEMO_LOSS_CAP_USD = 100.0
