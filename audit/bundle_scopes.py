"""
Proposed scopes for weekend-bundle items (2026-10-10, Niclas: "When sending an
item to Saturday or Sunday there should also be a proposed scope on how to
handle the item. If not we will have to remember how from context several days
ago.").

A scope says how to handle the item: what to read first, the options, the
likely change and how to verify it. It is written while the context is live,
by the session that understood the item, and reviewed like code. The bundle
attaches it; an item without one is flagged "no proposed scope" in the Friday
mail and on the card, so the gap shows in the week, not on Saturday.

BY_CHECK: one scope per audit CHECK (applies to all its findings).
BY_KEY:   overrides for one item (bundle item key), when a finding needs more.
BY_KIND:  defaults for parity items, by kind.
"""

BY_CHECK: dict[int, str] = {
    # 6, 16, 108 and the T7 read: the six items of the 12-18 bundle that reached it without a scope (CHECK 88, 12-22).
    6: ("A test that can reach the production database. Scope: read the line first. A path under data/ in a test that "
        "opens or writes it is a real fault: point it at tmp_path or DB_PATH's temp copy, and check the file's rows and "
        "mtime for what the runs already wrote. A path that is only text (a fixture for a check, as in "
        "tests/test_audit_controls_sweep.py) is built from parts so the scan does not read it as a reference. "
        "Verify: CHECK 6 clean the next night. ~10 min."),
    16: ("yfinance scalar extraction. Scope: read the line. A column slice from yf.download is a one-column frame, so "
         "`.iloc[-1]` gives a Series: use `.values.flatten()[-1]`, with a test on a two-level frame. A source string "
         "inside a test of the check itself is built from parts. ~10 min."),
    # 32, 103, 106: the five items of the 12-24 bundle that reached it without a scope (12-25).
    32: ("The serving tree against origin/master. Scope: behind → `cd ~/apex && git merge --ff-only origin/master` with no backend "
         "running (`pgrep -f \"[u]vicorn backend.main\"`), then read the session named: what the missing commits change and what it did "
         "without them. A change that waits for its day stands on a branch, not on master. Ahead → push, and read GitHub's run. "
         "Uncommitted → find the writer first (git diff), then commit or revert. ~10 min."),
    103: ("A register line names a day ahead that no open INDEX tag holds. Scope: read the line. A day something is to be done → "
          "the day into the open tag of the INDEX entry the line quotes, or a new dated entry; a day that is only a boundary (the first "
          "day of a window) → the same tag names it beside its review day; a day that no longer holds → strike it on the line. Verify: "
          "`venv/bin/python -m audit.register_dates --all`. ~5 min."),
    117: ("The computer's clock is off, or no outside clock answered. Scope: ask again (`venv/bin/python -c \"import audit.publish_state as p; "
          "print(p.clock_ahead())\"`). Off by minutes → `timedatectl` (is it synchronized?), then `wsl --shutdown` in Windows with no session under "
          "way, and read what was written meanwhile: gate cycles, exits and rows since the last run that was well carry wrong times. Nobody "
          "answered → the line out of the computer, not the clock. ~10 min."),
    118: ("A week's forecasts are not kept. Scope: logs/audit_publish_<Saturday>.log and the two days after it, the line after `forecasts:`. Yahoo "
          "refused (429) or a name changed its answer's form → `venv/bin/python -m backend.data.forecasts --fetch` in ~/apex; under 95 of 100 names "
          "nothing is written, by intention. No copy → is Drive for desktop syncing the folder? A week missed for good costs one point of a series "
          "nobody reads before June. ~10 min."),
    119: ("Demo does not do what its tests said. Scope: `venv/bin/python -m backend.demo_watch` in ~/apex names the trades and what the test did with "
          "them. Demo sold later than the test and at a worse price → were the exits checked then (job_runs, `exits_checked_at`)? Another reason on "
          "many trades → is a setting other than the tested (demo_watch.TESTED against data/demo_config.json)? A change that never acted → its switch "
          "is read where the gate decides, or its chances were counted wrongly. More than the bar allows, and live waits (R223 a). ~20 min."),
    121: ("A read of his that is due has no price. Scope: `venv/bin/python -m backend.hand_reads` in ~/apex. The symbol changed or left the market → "
          "score it by hand from its last close and say so in the line; Alpaca did not answer → the next night asks again. ~5 min."),
    106: ("A backtest window's census. Stale → the caches' code has changed: run engine_fast.precompute for both of battery_2026_10.WINDOWS "
          "in ~/apex (1 to 7 min a window; it writes data/backtest_coverage/). A gap with no treatment, or a value that differs from the stated "
          "one → read what the consumer holds on the gap days, state it in backend/backtest/coverage_treatments.json with its PRODUCTION_GAP "
          "row, and name the results that rest on it. Handled exceptions → the precompute's log for the cause first. ~20 min."),
    108: ("A handled exception with no register row. Scope: read the catch at the named function and the log line it "
          "writes (logs/market_window_<date>.log, logs/eod_window_<date>.log). Decide: expected, with what the caller "
          "gets instead, that it is visible, and the measured count; or fault, and then fix the raise. Write the row in "
          "audit/exception_register.json with its read date. A catch that turns an error into a value the caller cannot "
          "tell from data is a fault. ~10 min each."),
    88: ("The weekend bundle's own content (evaluated on the bundle as built, 2026-10-31): items without a proposed "
         "scope, or a parity scan that failed its known-present control. Scope: write each missing scope where its "
         "item comes from (BY_CHECK / BY_KEY here, or the TODO's '— scope:' segment) while the context is live; a "
         "broken scan is fixed in audit/bundle.py with its control test before the next bundle day. ~15 min each."),
    18: ("An audit module with no reader (host chain, bundle, test or live workflow). Scope: find what wrote it and "
         "whether anything was meant to run it; options are run it (a host-chain step and a reader for its output) or "
         "retire it (the module, its workflow steps, its coverage-list rows), never a mention added to make it read. "
         "Precedent: the fixer module, retired by R184 a (2026-12-09). Verify: CHECK 18 clean the next night. ~15 min."),
    4: ("Config parity flags `live_account_since` as live-only. backend/maintenance.py already lists it in "
        "_LIVE_ONLY_KEYS with a reason; audit/checks_config.py CHECK 4 has no exception list, so the two disagree. "
        "Scope: make CHECK 4 read maintenance._LIVE_ONLY_KEYS (one exception list), suite. ~15 min."),
    36: ("An L5 POSITIONING sub-check under 5 % of a book's ticker-days (first evaluation of each day). Scope: "
         "read the finding's book and PCR mode first; for put_call_ratio on demo, compare the gate rate with the "
         "universe rate on CHECK 36's INFO line (a gap between them is the gate's selection or the estimator, "
         "not the market); then the sub-check's inputs on a failing day (fetch errors, zero OI). ~20 min."),
    39: ("Open position whose peak_price lags prices seen since entry (tracker missed a higher price), or "
         "no price since entry (no feed). Scope: read live_trades_tracker's peak update for the ticker "
         "(check_live_exits → update_live_trade_peak_price) and the exit-check job's runs; if the tracker missed "
         "it, set peak from the max price since entry (snapshot first) and fix the path; if no feed, check the "
         "ticker's polls (universe, data gaps). Premise corrected 2026-10-10 (ADI false positive)."),
    45: ("Static analysis (ruff and the `with get_db()` scan). Per finding: read the line and its references "
         "before fixing. Never `ruff --fix` blind: an F401 on a re-exported name breaks its importers (10-23: "
         "l1_eligibility's calendar aliases are imported by tests/test_l1_eligibility_macro_blackout.py; kept with a "
         "noqa and a reason). `with get_db() as conn` leaks: `conn = get_db(); try: … finally: conn.close()`. "
         "One commit, ruff clean on the touched files, full suite. ~20 min."),
    54: ("Gate lock labels have one source (backend/gate/lock_codes.py, served in the gate-history responses; lock labels "
         "phase 1, 2026-10-26). A finding is either the table disagreeing with the approved chain (A: a filter stage's "
         "label or a missing exit_lock), or the frontend holding a vocabulary of its own (B: a FILTERED_* code paired "
         "with a label; C: a lock number written as text in any frontend/src .jsx file, 'L1 threshold' and '5-LOCK' included). Scope: render the named string from the table (as_api: "
         "labels, badges, columns, config_labels, detail_labels) or correct the table row; never add a frontend map. "
         "Verify: CHECK 54 clean, tests/test_audit_check54.py. ~30 min."),
    63: ("Composite dilution monitor (level check, standing since the ticker additions). Scope: read per-ticker "
         "scores since each addition vs the sector baseline; options per sector — keep the ticker, remove it, or "
         "convert the monitor to event severity (new crossings only; memory: level alerts become wallpaper). Decide "
         "with 64/67/68/69 together."),
    65: ("A sector's posterior at its ceiling. One session is the touch the check warns of once, two in a row are critical. Scope: the line "
         "names the term that carried it. The regime layer is live's alone since 2026-12-28 and its own questions wait for the promotion's "
         "read of 2027-03-29 (Niclas 2026-12-24), so a single session stands; at a second in a row read whether live's cap for that sector "
         "let in more of it than the flat 30 % would have. ~10 min."),
    67: ("Industrials composite below its critical floor after the ETN/PWR/TT additions. Scope: as CHECK 63; the "
         "sector currently has no allocation (all L1 eligibility `regime` stops 10-05..10-09), so no live exposure — decide "
         "ticker changes or event conversion."),
    68: ("Defense composite 0.27 vs floor 0.6 after AXON/HWM. Scope: as CHECK 63; also no allocation this week."),
    69: ("Technology composite below 0.56 after ANET. Scope: as CHECK 63 — Technology holds 5 of 9 live positions, "
         "so read this one first."),
    74: ("A test with a hardcoded absolute date calling a decaying wall-clock function (the finding names it). "
         "Scope per file: run it and read whether it still exercises its branch; a clock frozen in a form the "
         "detector misses → widen the detector with a control (tests/test_check74_transitive.py); else make "
         "the dates relative to now (the d02f8ab FRZ pattern), or add a _C74_REVIEWED entry (reason, expiry, "
         "digest). ~15 min a file."),
    92: ("Live position protection fault. Scope: read the finding's ticker on Alpaca (get_positions, the bracket "
         "via get_order_by_id). No resting STOP leg → place_oco_exit at the trade's TP/SL and update_live_trade_order_id; "
         "stop at or above the last trade → check for a split or corporate action, re-level the leg with replace_stop_leg; "
         "short → close the short and book it as a reconciliation item. 'did not evaluate' → read the broker error. ~20 min."),
    91: ("Macro calendar ends within 60 days. Scope: add next year's FOMC dates (federalreserve.gov/monetarypolicy/"
         "fomccalendars.htm, decision day) and BLS CPI and Employment Situation dates (bls.gov/schedule/<year>) to "
         "backend/macro_calendar.py and tests/test_macro_calendar.py; check the current year's rows against the same pages. ~20 min."),
    90: ("L6 REVIEW prompt follow-up (rationale corrected 2026-10-17, live from 10-19). Scope: read the approval "
         "share and median notional before vs since; with about 18 L5 decisions a week (71 in the four weeks to 10-16) only a large move "
         "means anything. Read three or four L5 reasoning texts from W43 for whether they now cite the upstream "
         "allocation correctly. Decide at the 10-24 review: keep the check, re-evaluate, or retire it. ~15 min."),
    82: ("Market window interrupted. 2026-10-22 read 10-23: cause external — ISP outage (Niclas: lost ISP "
         "contact, likely weather); logs agree: NameResolutionError from 19:36 CEST, none before 19:30, yfinance "
         "\"no price data\" until 21:53; window HUP 20:04:48, relaunched 20:06:25 (97 s), so the relaunch path "
         "worked. Cost: 5 live cycles broker_unreachable (17:53–19:46 UTC), demo cycles on no fresh data; the "
         "session is flagged partial (CHECK 85 row). Scope for a new date: read the market_window log for the "
         "signal and a network-error spike in apex_<date>.log first; external cause + relaunch inside 5 min = "
         "keep with the reason; no relaunch or an internal cause = root-cause (memory: self-clearing alarms)."),
    85: ("Session flag vs coverage. Built 2026-10-24: coverage counts actionable cycles only and reads the less "
         "covered of demo and live (CHECKS.md row 85); a WARNING now is read on that count. History: "
         "2026-10-22 read 10-23: the flag is right, the check's measure is short. "
         "The ISP outage (CHECK 82 row) left the process cycling: demo coverage counts cycle starts (18/19), but "
         "live had 5 broker_unreachable cycles and demo evaluated without fresh data; the watch flagged 51 min "
         "without a live gate start. Scope: CHECK 85 counts a cycle covered only when it could act (exclude "
         "gate_cycles reason broker_unreachable; add live coverage beside demo), test with the 10-22 shape as a "
         "positive control (flag kept, no WARNING) and 10-02 unchanged. Until built: 10-22 is a correct flag. ~1 h. "
         "Definition ruled 2026-10-23 (Niclas: \"en cykel bör vara något som går att agera på\"): apply the same "
         "covered-cycle rule wherever coverage is counted (CHECK 80, the weekly report's partial-session line)."),
    89: ("Live entries without a captured fill (P&L booked on the quote). Scope: read each id's parent order "
         "(get_order_by_id); filled → scripts/backfill_entry_fills.py --apply --ids <ids> after a DB backup; "
         "partial or cancelled → decide the row (qty mismatch is a reconciliation item). If new entries keep "
         "missing, find the entry path that bypasses check_live_exits. ~20 min."),
    76: ("Backtest engines diverge (slow vs fast: 43/43 trades, 42 common; first differing NOW 2026-05-29 "
         "END_OF_BACKTEST). Scope: engine parity is ruled first in order (engine → AMZN re-test → floor test → Kelly "
         "test); diff the two engines on that entry, fix, then close PRODUCTION_GAP.md rows and the OFF-SHAPE "
         "labels. Multi-session."),
    77: ("Historical posterior gaps (none in the trailing 3 sessions). Level monitor re-reporting old gaps. "
         "Scope: decide — convert to event (new gaps only) or accept the historical gaps with a reason; a posterior "
         "gap is replayable only from the gap forward."),
    78: ("Historical PCR gaps (none in the trailing 3). OI is a snapshot, no backfill possible. Scope: as CHECK "
         "77 — convert to event or accept with a reason."),
    # 5 (now 43 C), 13, 71: the three checks of the 12-11 bundle that reached it without a scope (CHECK 88, standing 19 nights);
    # written at the Monday 12-14 planning (R188 a) from the dispositions of the 12-12 Saturday session.
    # 43 holds CHECK 5's scope since the merge (2026-12-18, sub-check C).
    43: ("Sector addition completeness. A: a roster ticker without a companyNames.js entry → add the name. B: a "
         "roster sector in neither CYCLICAL nor DEFENSIVE (CRITICAL) → classify it in backend/sector_regime.py. C "
         "(was CHECK 5): a quoted near miss of a roster key → read the line; a typo → correct it to the roster key "
         "and grep its readers (a sector key that matches nothing filters silently); a deliberate label → write it "
         "in the spaced display form, which the check does not read. A 'did not evaluate' finding is the roster "
         "unreadable: CHECK 98's scope. ~10 min."),
    5: ("Retired 2026-12-18, merged into CHECK 43 as sub-check C; a stored CHECK 5 finding is read under 43's scope "
        "(C: a quoted near miss of a roster key)."),
    110: ("A module past 2000 lines. Scope: a named proposal → build its next step (the finding names it; the way it was done with "
          "backend/db.py on 2026-12-27: names moved whole, given on by the old file, tests/test_db_parts.py); no proposal → "
          "write one (module boundary, size, importers moved) as a vault note and add it to _C110_PROPOSALS. ~1 h."),
    113: ("What the three books share came apart (audit/shared_canon.json). Scope: a copy that differs → correct the "
          "copy, never the roster or config to match it; a book not reading a shared name from its source → restore the "
          "import, or move the item to `differs` with its reason if Niclas rules it is meant to differ; a signal with "
          "two scores or sectors → read both rows by ticker and signal_ts, then the cycles that wrote them, before any "
          "fix; a config difference not listed → add it to data/config_book_differences.json with its reason, or "
          "restore the file; a real module with no reader named → name it in the canon. ~20 min."),
    13: ("A config file changed in its last commit and no later commit acknowledges it. Scope: find the commit "
         "(the finding quotes it) and the ruling behind it (vault INDEX/notes); ruled → acknowledge with an empty "
         "commit whose message holds 'config:' and the key; not ruled → revert, or put it to Niclas. Precedent: "
         "max_hold_days 30 → 25 (8dfd814, Niclas 12-11), acknowledged 12-12. ~5 min."),
    71: ("Entry-floor ceiling sweep: more than the warn share of eligible sectors cannot clear the entry floor at any "
         "posterior. A level monitor of a structural constraint, not an event. Scope: read the dark list against the "
         "last bundle's; a new persistent sector (Semiconductors, Technology are persistent since November) is a "
         "Q-SIG finding for the entry-floor card (INDEX 'APEX entry floor on P&L'); unchanged breadth is read, not "
         "acted on, until that card rules the floor. CRITICAL (at most the crit count enterable) → the same day. "
         "~10 min."),
}

BY_KEY: dict[str, str] = {}

BY_KIND: dict[str, str] = {
    "column": ("Column written but never read. Find the writer (grep the name in backend/); decide: stop writing "
               "(keep history), wire a reader that serves a decision, or keep with a reason and an expiry "
               "(audit/bundle.py EXCEPTIONS)."),
    "table": ("Table with no reference outside backend/db*.py. Find its writer/reader functions and their "
              "callers; decide drop-the-writes or wire a reader; keep with a reason otherwise."),
    "route": ("Route no frontend code calls. Check scripts/tests/curl use; decide: delete (a mutating route is "
              "cross-site surface), or wire the dashboard to it, or keep with a reason."),
    "component": "Component imported nowhere. Confirm with a grep from main.jsx; delete, or import it where it belongs.",
    "function": ("Function referenced nowhere. Check dynamic use (getattr, string dispatch, scheduler by name); "
                 "delete, or wire it if it was meant to run (e.g. a broker path) — read why it was written first."),
    "audit_path": "An audit check reads a file that does not exist: retarget the check to the rendered/current file.",
    "scan_broken": "A bundle scan failed its known-present control: fix audit/bundle.py before trusting that section.",
}

T7_READ_SCOPE = ("The month's T7 read is a record, not a fault. Read it in the vault note of its date "
                 "(raw/notes/<month>/<date>-apex-t7-monthly-read-<month>.md); nothing acts on it unless a layer fires, which "
                 "is an item of its own with its own scope.")

CONFIG_SCOPE = ("A config value changed since the last bundle. Find the commit (git log -S on the key) and the "
                "ruling behind it (vault INDEX/notes); if none, the change was not decided — revert or rule it.")
