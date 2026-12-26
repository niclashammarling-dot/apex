#!/usr/bin/env bash
# APEX audit publish, the midday run: launched by Windows Task Scheduler (task "APEX audit publish",
# scripts/windows/APEX-audit-publish.xml) via wsl.exe at 12:00 Stockholm every day, weekends and NYSE holidays
# included. Runs `python -m audit.publish_state --midday`, which needs no backend: the checks read apex.db and the
# data files directly, and the state goes to origin/audit-state like the evening run's.
#
# Why (riktning 2026-12-20, Niclas: "Det räcker med 2: kl 12 och 22:33"; vault, the Saturday 12-19 order's Inkommet 9
# and the Monday 12-21 order's Inkommet 1): the backend publishes only at 16:33 ET on weekdays, so a fix made on a
# Friday evening or a Saturday showed first on Monday evening, and the 12-21 opener read Friday 22:34's CRITICAL 6
# (fixed 54bad8d, 23:13 that Friday) as current. The backend cannot carry the noon run: it is up only inside the
# market window (from 13:15) and the EOD window (from 21:05).
#
# Rules:
#   - One instance: flock on logs/.audit_publish.lock (the task's IgnoreNew covers the scheduler, the lock covers
#     a hand run at the same time).
#   - Unbuffered, logged per day to logs/audit_publish_YYYY-MM-DD.log with start, rc and end, so a run that did not
#     happen and a run that failed read differently. The reader of a missed run: vault layer_gate.py reads a newest
#     day older than yesterday as stale (Q-OPS unclean at the opener), since this task makes a run every day.
#   - StartWhenAvailable: a run missed while the host slept starts at wake; a late run still stamps midday.
#   - After Saturday's audit, or the first one after it, the analysts' forecasts of the week (backend/data/forecasts.py, 2026-12-26): Yahoo
#     keeps them for ninety days alone. On other days it says "not due". It comes last and its failure is never the audit's; CHECK 118 reads it.
set -u
APEX=${APEX_ROOT:-/home/promenix/apex}
PY=${APEX_PYTHON:-$APEX/venv/bin/python}
LOG_DIR=${APEX_LOG_DIR:-$APEX/logs}
mkdir -p "$LOG_DIR"
LOG=$LOG_DIR/audit_publish_$(TZ=Europe/Stockholm date +%F).log
log() { echo "$(date '+%F %T %Z') | $*" >> "$LOG"; }
exec 9>"$LOG_DIR/.audit_publish.lock"
if ! flock -n 9; then
    log "another audit publish holds the lock; exit"
    exit 0
fi
log "start: publish_state --midday"
cd "$APEX" || { log "cannot cd $APEX"; exit 1; }
"$PY" -u -m audit.publish_state --midday >> "$LOG" 2>&1
rc=$?
log "end: rc=$rc"
timeout 1200 "$PY" -u -m backend.data.forecasts --if-due >> "$LOG" 2>&1
log "forecasts: rc=$?"
exit $rc
