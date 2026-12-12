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
# The last line is the record: "ci_local: <mode> rc=N, Ns, <selection>, <pytest summary>, ratchet rc=N". The pre-push
# history line carries it; the APEX close's audit carries the --full line (prep item 5).
# Usage: scripts/ci_local.sh --changed BASE | --full [BASE]
set -o pipefail
repo=$(git rev-parse --show-toplevel) || exit 2
cd "$repo" || exit 2
py="$repo/.venv/bin/python"
[ -x "$py" ] || py=$(command -v python3)
export PYTHONPATH=.
export APEX_REAL_BROKER_TESTS=1
export APEX_REAL_YAHOO_TESTS=1
export APEX_CI_LOCAL_ACTIVE=1       # a hook reached from inside this run does not start a second ci_local
mode=${1:-}
base=${2:-}
logdir="$repo/logs"; mkdir -p "$logdir"
out="$logdir/ci_local.out"
t0=$(date +%s)
summary() { grep -E '[0-9]+ (passed|failed|error)|no tests ran' "$out" | tail -1; }
finish() {  # $1 rc, $2 selection text, $3 ratchet rc
    echo "ci_local: ${mode#--} rc=$1, $(( $(date +%s) - t0 ))s, $2, $(summary), ratchet rc=$3"
    [ "$1" -eq 0 ] && [ "$3" -eq 0 ]
}
run_full() {  # $1 change-gate base
    "$py" -m pytest -q -rsfE -p no:cacheprovider \
        > "$out" 2>&1 < /dev/null \
        && prc=0 || prc=$?
    rrc=0
    "$py" -m tests.coverage.ratchet check --seen "$logdir/ci_local_seen.json" --base "$1" > "$logdir/ci_local_ratchet.out" 2>&1 || rrc=$?
    grep -E '^(FAIL|RATCHET)' "$logdir/ci_local_ratchet.out" >&2
    [ -s "$logdir/callmap.json.tmp" ] && mv "$logdir/callmap.json.tmp" "$logdir/callmap.json"
}
case "$mode" in
    --full)
        [ -n "$base" ] || base=$(git rev-parse HEAD~1)
        export APEX_CALLMON_OUT="$logdir/ci_local_seen.json" APEX_CALLMAP_OUT="$logdir/callmap.json.tmp"
        run_full "$base"
        finish "$prc" "full suite, map written" "$rrc"; exit $? ;;
    --changed)
        [ -n "$base" ] || { echo "ci_local: --changed needs BASE" >&2; exit 2; }
        git cat-file -e "$base^{commit}" 2>/dev/null || { echo "ci_local: base $base is not a commit here" >&2; exit 2; }
        sel=$("$py" -m tests.coverage.selection "$base" "$logdir/callmap.json" 2>"$logdir/ci_local_selection.err") \
            || { cat "$logdir/ci_local_selection.err" >&2; echo "ci_local: the selection failed" >&2; exit 2; }
        cat "$logdir/ci_local_selection.err" >&2
        if [ "${sel%% *}" = "FULL" ]; then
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
            APEX_CALLMON_OUT="$seen" "$py" -m pytest -q -rsfE -p no:cacheprovider "${args[@]}" > "$out" 2>&1 < /dev/null || prc=$?
            if [ "$prc" -eq 4 ]; then   # a node id the map knows no longer collects: run the files whole
                echo "ci_local: a selected node id did not collect; running the selected files whole" >&2
                mapfile -t args < <(printf '%s\n' "$sel" | sed 's/::.*//' | sort -u)
                prc=0
                APEX_CALLMON_OUT="$seen" "$py" -m pytest -q -rsfE -p no:cacheprovider "${args[@]}" > "$out" 2>&1 < /dev/null || prc=$?
            fi
            [ "$prc" -eq 5 ] && prc=0   # nothing collected is not a failure
            [ "$prc" -ne 0 ] && grep -E '^(FAILED|ERROR) ' "$out" | head -20 >&2
        else
            echo "no tests ran (nothing selected)" > "$out"
        fi
        rrc=0
        "$py" -m tests.coverage.ratchet check --changed --seen "$seen" --base "$base" > "$logdir/ci_local_ratchet.out" 2>&1 || rrc=$?
        grep -E '^(FAIL|RATCHET)' "$logdir/ci_local_ratchet.out" >&2
        finish "$prc" "selected $n" "$rrc"; exit $? ;;
    *)
        echo "Usage: scripts/ci_local.sh --changed BASE | --full [BASE]" >&2; exit 2 ;;
esac
