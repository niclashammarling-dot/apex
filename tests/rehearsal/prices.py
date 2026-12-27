"""The real prices a rehearsal lays its coming sessions on: python tests/rehearsal/prices.py FOLDER [LAST-DAY]. Daily bars for nineteen months and
five-minute bars for the last fortnight up to LAST-DAY (default: today), for every name of the roster, its funds, SPY and VIX; from Yahoo, as the server asks."""
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(folder: str, last: str | None = None) -> None:
    import yfinance as yf
    sys.path.insert(0, str(ROOT))
    from backend.ticker_config import get_sectors
    end, to = date.fromisoformat(last) if last else date.today(), Path(folder)
    to.mkdir(parents=True, exist_ok=True)
    names = sorted({"SPY", "^VIX"} | {x for c in get_sectors().values() for x in (c["etf"], *c["tickers"])})
    asked = {"end": (end + timedelta(days=1)).isoformat(), "auto_adjust": True, "progress": False, "group_by": "ticker"}
    for name, bars in (("daily", yf.download(names, start=(end - timedelta(days=575)).isoformat(), **asked)),
                       ("five", yf.download(names, start=(end - timedelta(days=14)).isoformat(), interval="5m", **asked))):
        bars.to_pickle(to / f"{name}.pkl")
        print(f"{name}: {bars.shape[0]} bars, {bars.columns.get_level_values(0).nunique()} of {len(names)} names, {bars.index[0]} to {bars.index[-1]}")


if __name__ == "__main__":
    main(*sys.argv[1:])
