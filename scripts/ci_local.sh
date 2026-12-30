#!/bin/bash
# ci_local.sh — the local CI (2026-12-12, R180 d, Niclas 2026-12-08: "Kan vi köra de nya testerna före varje push, och
# sedan hela processen på slutet efter audit?"; prep vault raw/notes/2026-12/2026-12-08-apex-r180-ci-local-prep.md).
#
#   --changed BASE   before every push (scripts/git-hooks/pre-push calls it with the remote tip): the tests that reach
#                    what changed since BASE (tests/coverage/selection.py), then the function ratchet judged on the
#                    changed functions only (ratchet check --changed). Measured at the prep: 24.6 s against 952 s.
#   --full [BASE]    at session close, before the audit: the whole suite under the call recorder, which also writes the
#                    call map --changed reads (logs/callmap.json), then the whole ratchet with its change gate against
#                    BASE (default: the commit before HEAD, as CI does on master).
#
# Opt-in markers (R186 a, 2026-12-10): every marker registered in tests/conftest.py names a variable set here, or a
# "no runner: <why>" line below; tests/test_ci_local.py holds that true. The real-broker pagination test had been unrun
# since 10-08 because nothing set its variable.
#   real_broker -> APEX_REAL_BROKER_TESTS=1 ; real_yahoo -> APEX_REAL_YAHOO_TESTS=1
# They run in a second pass, outside the call recorder (found 2026-12-12 on the first run: with the variable set under
# the recorder, the real-broker test exercised backend/brokers/alpaca.py::_client, which CI never runs, and the ratchet
# failed "exercised now"; dropping the line would have turned CI red). The recorded pass sees what CI sees.
#
# In parts, and against what was green (2026-12-25; Niclas 2026-12-24: "En sak vi behöver fundera över är testsviten. Den ökar
# markant nu både i storlek och tidsåtgång. Alternativ?"): the tests run in APEX_TEST_PARTS processes at once (four, or the
# machine's cores when it has fewer; tests/coverage/parts.py) with their files in memory, 5 to 6 minutes for the whole suite where one
# process on the disk took 28. And
# --changed selects against the nearest green tree, BASE or a commit a run here has passed (selection.py --nearest), so a branch's
# next commit is tried by what it changes and not by everything the branch has changed since master. The ratchet on changed functions
# reads the same difference, since it asks what these tests ran; the reader-writer and book-pair gates still read all since BASE.
# Last, the audit itself (2026-12-27, audit/against_published.py, about 105 s): a finding its last published run did not have, on a file
# changed since BASE, fails the run; any other new one is told.
#
# What can be known at once is asked first (2026-12-30): the reader-writer and book-pair gates need no test and take about ten seconds, and a
# trailer in the wrong form was told after eight minutes. A refusal there ends the run before a test is started, and a run whose tests have
# failed does not ask the audit, which answers nothing until they are mended. When they pass, the audit runs beside the opt-in pass and the
# ratchet and not after them: none of the three reads what another writes.
#
# Reuse (2026-12-12, same first run: the SSH connection to GitHub closed during a 15-min hook, so a whole run cannot sit
# inside pre-push): a green run on a clean tree writes logs/ci_local_last (HEAD, mode, base); the hook reuses it for the
# same HEAD. --changed BASE --no-full exits 3 instead of running the whole suite (the hook's form): run
# scripts/ci_local.sh --changed BASE yourself, then push.
# The last line is the record: "ci_local: <mode> rc=N, Ns, <selection>, <pytest summary>, ratchet rc=N". The pre-push
# history line carries it; the APEX close's audit carries the --full line (prep item 5).
# Usage: scripts/ci_local.sh --changed BASE [--no-full] | --full [BASE]
set -o pipefail
repo=$(git rev-parse --show-toplevel) || exit 2
cd "$repo" || exit 2
py="$repo/venv/bin/python"   # production's interpreter (requirements.lock); .venv/ retired for tests 2026-12-18
[ -x "$py" ] || py=$(command -v python3)
export PYTHONPATH=.
unset APEX_REAL_BROKER_TESTS APEX_REAL_YAHOO_TESTS   # the recorded pass sees what CI sees
export APEX_CI_LOCAL_ACTIVE=1       # a hook reached from inside this run does not start a second ci_local
mode=${1:-}
base=${2:-}
nofull=${3:-}
logdir="$repo/logs"; mkdir -p "$logdir"
out="$logdir/ci_local.out"
t0=$(date +%s)
summary() { grep -E '[0-9]+ (passed|failed|error)|no tests ran' "$out" | tail -1; }
cores=$(nproc 2>/dev/null || echo 1)
parts="${APEX_TEST_PARTS:-$(( cores < 4 ? cores : 4 ))}"
opt_in() {  # the opt-in markers' pass, unrecorded; $@ = the selection (none: the whole suite)
    APEX_REAL_BROKER_TESTS=1 APEX_REAL_YAHOO_TESTS=1 APEX_CALLMON_OUT= APEX_CALLMAP_OUT= \
        "$py" -m pytest -q -rsfE -p no:cacheprovider -m "real_broker or real_yahoo" "$@" > "$logdir/ci_local_opt_in.out" 2>&1 < /dev/null \
        && orc=0 || orc=$?
    [ "$orc" -eq 5 ] && orc=0
    [ "$orc" -ne 0 ] && grep -a -E '^(FAILED|ERROR) ' "$logdir/ci_local_opt_in.out" >&2
}
finish() {  # $1 rc, $2 selection text, $3 ratchet rc
    local orcv=${orc:-0} ok=1
    echo "ci_local: ${mode#--} rc=$(( $1 > 0 ? $1 : orcv )), $(( $(date +%s) - t0 ))s, $2, $(summary), opt-in rc=$orcv, ratchet rc=$3"
    { [ "$1" -eq 0 ] && [ "$3" -eq 0 ] && [ "$orcv" -eq 0 ]; } || ok=0
    if [ $ok -eq 1 ] && [ -z "$(git status --porcelain --untracked-files=no)" ]; then
        printf '%s %s %s\n' "$(git rev-parse HEAD)" "${mode#--}" "${base:-}" > "$logdir/ci_local_last"
        printf '%s %s %s\n' "$(git rev-parse HEAD)" "${mode#--}" "$(date -Iseconds)" >> "$(git rev-parse --path-format=absolute --git-common-dir)/apex-green"
    fi
    [ $ok -eq 1 ]
}
# A test that stops for 5 minutes writes every thread's stack into the log (2026-12-16: two 40-minute hangs at 96 %
# were blind until a rerun with this set named yf.download). Kept if the caller set PYTEST_ADDOPTS.
export PYTEST_ADDOPTS="${PYTEST_ADDOPTS:--o faulthandler_timeout=300}"
rw_gate() {  # $1 base: the gates that need no test, first in both modes: the reader-writer gate (a), 2026-12-21; a failure counts as the ratchet's
    rrc=0
    "$py" -m audit.reader_writer --base "$1" > "$logdir/ci_local_reader_writer.out" 2>&1 || { rrc=1; grep -E '^FAIL' "$logdir/ci_local_reader_writer.out" >&2; }
    # The book-pair check (2026-12-22), as CI runs it after the reader-writer gate; a failure counts as the ratchet's.
    "$py" -m audit.book_pairs --base "$1" > "$logdir/ci_local_book_pairs.out" 2>&1 || { rrc=1; grep -E '^(FAIL|BOOK-PAIRS)' "$logdir/ci_local_book_pairs.out" >&2; }
    [ "$rrc" -eq 0 ] && return 0
    echo "no tests ran (a gate that needs none has refused)" > "$out"
    finish 0 "nothing selected" "$rrc"
    exit 1
}
audit_start() {  # $1 base: the audit's new findings against its last published run (2026-12-27), asked beside what is left once the tests have passed
    audit_pid=
    if [ "$prc" -ne 0 ]; then echo "AUDIT: not asked, the tests have failed" >&2; return 0; fi
    env -u APEX_CALLMON_OUT -u APEX_CALLMAP_OUT "$py" -m audit.against_published "$1" > "$logdir/ci_local_audit.out" 2>&1 < /dev/null &
    audit_pid=$!
}
audit_gate() {  # its answer, waited for: a new finding on a changed file fails the run
    local arc
    [ -n "$audit_pid" ] || return 0
    wait "$audit_pid" && arc=0 || arc=$?
    grep -E '^AUDIT' "$logdir/ci_local_audit.out" >&2 || { echo "AUDIT: no answer, see $logdir/ci_local_audit.out" >&2; arc=1; }
    [ "$arc" -eq 1 ] && rrc=1
    return 0
}
run_full() {  # $1 change-gate base
    "$py" -m tests.coverage.parts "$parts" > "$out" 2>&1 < /dev/null && prc=0 || prc=$?
    audit_start "$1"
    ( unset APEX_CALLMON_OUT APEX_CALLMAP_OUT; opt_in; exit $orc ) && orc=0 || orc=$?
    rrc=0
    "$py" -m tests.coverage.ratchet check --seen "$logdir/ci_local_seen.json" --base "$1" > "$logdir/ci_local_ratchet.out" 2>&1 || rrc=$?
    grep -E '^(FAIL|RATCHET)' "$logdir/ci_local_ratchet.out" >&2
    audit_gate
    [ -s "$logdir/callmap.json.tmp" ] && mv "$logdir/callmap.json.tmp" "$logdir/callmap.json"
}
case "$mode" in
    --full)
        [ -n "$base" ] || base=$(git rev-parse HEAD~1)
        rw_gate "$base"
        export APEX_CALLMON_OUT="$logdir/ci_local_seen.json" APEX_CALLMAP_OUT="$logdir/callmap.json.tmp"
        run_full "$base"
        finish "$prc" "full suite, map written" "$rrc"; exit $? ;;
    --changed)
        [ -n "$base" ] || { echo "ci_local: --changed needs BASE" >&2; exit 2; }
        git cat-file -e "$base^{commit}" 2>/dev/null || { echo "ci_local: base $base is not a commit here" >&2; exit 2; }
        rw_gate "$base"
        near=$("$py" -m tests.coverage.selection --nearest "$base") || near=$base
        [ "$near" = "$base" ] || echo "ci_local: selected against ${near:0:7}, green here and nearer than ${base:0:7}" >&2
        sel=$("$py" -m tests.coverage.selection "$near" "$logdir/callmap.json" 2>"$logdir/ci_local_selection.err") \
            || { cat "$logdir/ci_local_selection.err" >&2; echo "ci_local: the selection failed" >&2; exit 2; }
        cat "$logdir/ci_local_selection.err" >&2
        if [ "${sel%% *}" = "FULL" ]; then
            if [ "$nofull" = "--no-full" ]; then
                echo "ci_local: ${sel#FULL } — the whole suite is needed (about 6 min); run scripts/ci_local.sh --changed $base, then push" >&2
                exit 3
            fi
            echo "ci_local: ${sel#FULL } — the whole suite runs" >&2
            export APEX_CALLMON_OUT="$logdir/ci_local_seen.json" APEX_CALLMAP_OUT="$logdir/callmap.json.tmp"
            run_full "$base"
            finish "$prc" "whole suite (${sel#FULL })" "$rrc"; exit $?
        fi
        seen="$logdir/ci_local_seen_changed.json"; rm -f "$seen"
        n=$(printf '%s\n' "$sel" | grep -c .)
        prc=0
        if [ "$n" -gt 0 ]; then
            mapfile -t args <<< "$sel"
            APEX_CALLMON_OUT="$seen" "$py" -m tests.coverage.parts "$parts" "${args[@]}" > "$out" 2>&1 < /dev/null || prc=$?
            if [ "$prc" -eq 4 ]; then   # a node id the map knows no longer collects: run the files whole
                echo "ci_local: a selected node id did not collect; running the selected files whole" >&2
                mapfile -t args < <(printf '%s\n' "$sel" | sed 's/::.*//' | sort -u)
                prc=0
                APEX_CALLMON_OUT="$seen" "$py" -m tests.coverage.parts "$parts" "${args[@]}" > "$out" 2>&1 < /dev/null || prc=$?
            fi
            [ "$prc" -eq 5 ] && prc=0   # nothing collected is not a failure
            [ "$prc" -ne 0 ] && grep -a -E '^(FAILED|ERROR) ' "$out" | head -20 >&2
            audit_start "$base"
            opt_in "${args[@]}"
        else
            echo "no tests ran (nothing selected)" > "$out"
            audit_start "$base"
        fi
        rrc=0
        "$py" -m tests.coverage.ratchet check --changed --seen "$seen" --base "$near" > "$logdir/ci_local_ratchet.out" 2>&1 || rrc=$?
        grep -E '^(FAIL|RATCHET)' "$logdir/ci_local_ratchet.out" >&2
        "$py" -m tests.coverage.layers "$base" >&2 || true          # which layers the change acts in; informs, never fails the run
        audit_gate
        finish "$prc" "selected $n" "$rrc"; exit $? ;;
    *)
        echo "Usage: scripts/ci_local.sh --changed BASE [--no-full] | --full [BASE]" >&2; exit 2 ;;
esac
