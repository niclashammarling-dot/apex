"""The long record others have published of what the order leans on, every US share by the decade (the order's own edge, part D; decides nothing).

    venv/bin/python -m backend.backtest.published_record_2026_12 OUTDIR --files DIR                    # published.json

DIR holds three tables of Kenneth French's library as it gives them, each a zip with one CSV: the shares of a month in five classes of size and,
within each, in five of what they did in the year before (the last month left out), in the last month, or of how much they swung over the last 60
sessions. Read among the two largest classes, weighted by value. No cost is taken off, and a class changes its shares every month: it says which way
the order's sides have pointed, not what demo would have earned.
"""
from __future__ import annotations

import argparse
import io
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from backend.backtest import archive, unread

WHY = "raw/notes/2026-12/2026-12-30-apex-the-orders-own-edge-on-names-no-test-has-read-preregistration.md"
MONTHLY = "Average Value Weighted Returns -- Monthly"
SIDES = {"the year's winners less its losers": ("25_Portfolios_ME_Prior_12_2_CSV.zip", "PRIOR5", "PRIOR1"),
         "last month's losers less its winners": ("25_Portfolios_ME_Prior_1_0_CSV.zip", "PRIOR1", "PRIOR5"),
         "the calm less the restless": ("25_Portfolios_ME_VAR_5x5_CSV.zip", "VAR1", "VAR5")}


def monthly(path: Path) -> pd.DataFrame:
    """The table's months of value-weighted returns in per cent, a class of size and of the other sorting to a column (ME4 PRIOR5). Months that touch the
    unread quarter are left out."""
    with zipfile.ZipFile(path) as z:
        text = z.read(z.namelist()[0]).decode("latin-1").replace("\r", "")
    rows = text[text.index(MONTHLY):].split("\n")[1:]
    end = next(i for i, r in enumerate(rows) if not r.strip())
    t = pd.read_csv(io.StringIO("\n".join(rows[:end])), index_col=0, skipinitialspace=True)
    other = "VAR" if "VAR" in t.columns[1] else "PRIOR"
    t.columns = [f"ME{i // 5 + 1} {other}{i % 5 + 1}" for i in range(len(t.columns))]             # the corners are called SMALL and BIG, Lo and Hi
    t.index = [f"{str(m)[:4]}-{str(m)[4:]}" for m in t.index]
    return t[t.index < unread.until()[:7]].where(lambda x: x > -99)                              # -99.99 is a class without shares


def side(t: pd.DataFrame, over: str, under: str) -> pd.Series:
    """One end less the other each month, the two largest classes of size at the same weight."""
    return (t[[f"ME4 {over}", f"ME5 {over}"]].mean(axis=1) - t[[f"ME4 {under}", f"ME5 {under}"]].mean(axis=1)).dropna()


def told(x: pd.Series) -> dict:
    """What a month gave and how far that is from nought in standard errors."""
    return {"a month": float(x.mean()), "t": float(x.mean() / (x.std() / np.sqrt(len(x)))), "months": len(x)}


def by_decade(x: pd.Series) -> dict[str, dict]:
    return {**{f"{d}s": told(g) for d, g in x.groupby(x.index.str[:3] + "0")}, "all": told(x), "since 2017": told(x[x.index >= "2017"])}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outdir", type=Path)
    ap.add_argument("--files", type=Path, required=True, help="the folder with the three zips")
    a = ap.parse_args(argv)
    got = {name: by_decade(side(monthly(a.files / f), over, under)) for name, (f, over, under) in SIDES.items()}
    a.outdir.mkdir(parents=True, exist_ok=True)
    archive.write(a.outdir / "published.json", {"per cent a month": got, "from": "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html"}, why=WHY)
    for name, x in got.items():
        print(name, {k: (round(v["a month"], 2), round(v["t"], 1)) for k, v in x.items()})
    return 0


if __name__ == "__main__":
    sys.exit(main())
