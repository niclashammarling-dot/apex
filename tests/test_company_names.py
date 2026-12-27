"""Every name a book may buy has its company's name on the pages (2026-12-27; vault apex Saturday 12-26 order, Inkommet 9): the trade logs and
the open positions read the roster's 103 alone, and the first of the index's 402 come into demo on 2027-01-04."""
import json
import re
from pathlib import Path

from backend.name_list import companies
from backend.routers.signals_router import get_companies
from backend.ticker_config import _INDEX_PATH

REPO = Path(__file__).resolve().parent.parent
OURS = {a or b for a, b in re.findall(r'(?:"([A-Z.\-]+)"|\b([A-Z]+)): "', (REPO / "frontend/src/companyNames.js").read_text(encoding="utf-8"))}


def without_a_name(tickers) -> list[str]:
    return sorted(set(tickers) - OURS - set(companies()))


def test_every_name_a_book_may_buy_has_its_company():
    roster = [t for s in json.loads((REPO / "data/tickers.json").read_text(encoding="utf-8")).values() for t in s["tickers"]]
    index = [t for names in json.loads(_INDEX_PATH.read_text(encoding="utf-8"))["names"].values() for t in names]
    assert len(roster) > 90 and len(index) > 300
    assert without_a_name(roster + index) == []
    assert without_a_name([*roster, "ZZZZ"]) == ["ZZZZ"]


def test_the_page_is_served_the_indexs_names():
    assert get_companies()["companies"]["ABBV"] == "AbbVie"
