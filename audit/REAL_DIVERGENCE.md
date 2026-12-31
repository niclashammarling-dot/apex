# REAL divergence register

Every behaviour where the real Alpaca account is known or suspected to differ from paper, with the phase that first
touches it, its check and its result. Niclas 2026-12-18: "vi behöver noga kontrollera real för varje steg. Ja de flesta
funktioner fungerar på samma sätt men några gör det inte, och missar där har riktiga kostnader." Record: vault
raw/notes/2026-12/2026-12-18-apex-three-books-real-step-checks-book-pairs-shared-canon.md § A.

Gate (`tests/test_real_divergence_register.py`): a commit from 2026-12-22 that touches a real writer
(`backend/brokers/alpaca_real.py`, `backend/routers/real_router.py`, or any later `backend/**/real_*.py` /
`*_real.py`) adds in the same commit a row here dated that day (a new row, or a row whose Dated cell is updated)
for each behaviour the change reaches, or carries the trailer `Real-divergence: none reached — <why>`. Which
behaviours a change reaches is the author's reading, stated in the row; the test reads that a row was dated.

Status: `suspected` (named, not measured), `verified-same` (measured, real behaves as paper), `verified-differs`
(measured, the difference and how the code handles it in Result), `unverifiable-yet` (needs real keys or a real
fill; keys come when the go-live criteria are met, Niclas 2026-12-18 point 5).

| ID | Behaviour | Status | First phase | Check | Result | Dated |
|---|---|---|---|---|---|---|
| RD-1 | Regulatory fees (SEC fee, FINRA TAF) charged on sells; paper charges none | suspected | the first phase that places real orders | the activities feed's fee rows (`FEE` activity type) against a sell's notional; P&L read net of them | not measured; the paper P&L the go-live criteria read is gross of fees | 2026-12-22 |
| RD-2 | The day-trade count is gone: FINRA replaced the pattern-day-trader rule and its 25,000 dollars on 2026-06-04 with an intraday margin rule (Regulatory Notice 26-10; a broker may take until 2027-10-20), and Alpaca writes that it no longer counts day trades. Left: a purchase may not exceed what the account's margin carries during the day | suspected | the first phase that places real orders | `buying_power` read before each order; a refusal's reason in the order row (RD-7) | read in FINRA's notice and Alpaca's page on the intraday margin rule 2026-12-31, not measured on an account; APEX buys for the account's own money, so no margin is used | 2026-12-31 |
| RD-3 | Cash vs margin settlement: unsettled proceeds (T+1) not reusable in a cash account; good-faith violations | suspected | the first phase that places real orders | the real account's type (`multiplier`, `cash` vs `buying_power`); a sell then a buy in one session | Alpaca opens every account as a margin account, with margin from 2,000 dollars in equity (its page on account plans, read 2026-12-31): over that a sale's money is there the same day, under it the cash rules hold, which matters for the size it starts with (G7); not measured | 2026-12-31 |
| RD-4 | Fill price and partial fills: real fills at the market with slippage and partials; paper simulates full fills | suspected | the first phase that places real orders | each real fill's price against the quote at submit and paper's fill for the same signal; `filled_qty` < `qty` handled by the tracker | not measured | 2026-12-22 |
| RD-5 | Market-data feed: the account's data subscription (IEX vs SIP) differs from what paper reads | suspected | the first phase that reads quotes from the real client | the real client's quote for a ticker against the feed APEX uses, same second | not measured; phase 1 reads no quotes | 2026-12-22 |
| RD-6 | `last_equity`, portfolio history and activities semantics: base values, deposits and the day boundary on a real account | unverifiable-yet | phase 1 (apex a4a54a7, 2026-12-18: `get_account`, `get_portfolio_history` through the real client) | the REAL tab's equity and day P&L against the Alpaca web dashboard for the same session, once keys exist | phase 1 shipped read-only with the New York session date on history points; no real keys yet, so unread | 2026-12-22 |
| RD-7 | Order rejections paper does not raise (insufficient settled funds, PDT, fractional or extended-hours limits, account restrictions) | suspected | the first phase that places real orders | every rejection reason persisted in the durable order row and surfaced; the gate treats a reject as a hold, never a retry loop | not measured | 2026-12-22 |
