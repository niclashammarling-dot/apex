#!/usr/bin/env bash
# APEX T7 monthly read (R028, Niclas 2026-11-10: "B är bäst … senare på kvällen att föredra, förslagsvis efter de
# andra jobben"; automate the run, not the decision): launched by Windows Task Scheduler (task "APEX T7 monthly read",
# scripts/windows/APEX-T7-monthly-read.xml) via wsl.exe at 22:50 Stockholm on weekdays, after the evening audit
# (22:33). The read's own due guard (`--if-due`, rejected_candidates_2026_10.due_month) decides whether anything runs:
# the oldest passed month with no archive first, else the current month from the 20th; on any other evening it prints
# "not due" and exits 0. A due read writes data/t7_reads/YYYY-MM.json (about 6 min); audit/bundle.py monthly_items
# evaluates the act rule from it and asks for a ruling only when a layer fires or a control fails.
#
# Rules:
#   - One instance: flock on logs/.t7_monthly_read.lock.
#   - Unbuffered, logged per day to logs/t7_monthly_read_YYYY-MM-DD.log with start, rc and end. The reader of a
#     missed run: the bundle's monthly_items (TODO for the current month from the 20th, WARNING once it has passed).
#   - The DB is read with mode=ro; the read writes only data/t7_reads/ and its logs/ output.
set -u
APEX=${APEX_ROOT:-/home/promenix/apex}
PY=${APEX_PYTHON:-$APEX/venv/bin/python}
LOG_DIR=${APEX_LOG_DIR:-$APEX/logs}
mkdir -p "$LOG_DIR"
DAY=$(TZ=Europe/Stockholm date +%F)
LOG=$LOG_DIR/t7_monthly_read_$DAY.log
log() { echo "$(date '+%F %T %Z') | $*" >> "$LOG"; }
exec 9>"$LOG_DIR/.t7_monthly_read.lock"
if ! flock -n 9; then
    log "another T7 read holds the lock; exit"
    exit 0
fi
log "start: rejected_candidates_2026_10 --if-due"
cd "$APEX" || { log "cannot cd $APEX"; exit 1; }
"$PY" -u -m backend.backtest.rejected_candidates_2026_10 "$LOG_DIR/t7_monthly_read_$DAY.json" \
    --unit event --end latest --if-due --why "T7 monthly read, R028 scheduled run" >> "$LOG" 2>&1
rc=$?
log "end: rc=$rc"
exit $rc
