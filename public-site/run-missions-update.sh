#!/bin/bash
# Twice-daily fire mission updater. Follows the newest NIFC Oregon year. Safe to run by hand.
set -euo pipefail

SEO=/home/dad/gptakserver-seo
LOGDIR="$SEO/logs"
LOCK="$SEO/state/update.lock"
mkdir -p "$LOGDIR" "$SEO/state"

export PATH="/usr/local/bin:/usr/bin:/bin"
export PYTHONUNBUFFERED=1

{
  echo "===== $(date -Is) start pid=$$ ====="
  if ! flock -n 9; then
    echo "another update is running — skip"
    exit 0
  fi
  /usr/bin/python3 "$SEO/update_missions.py"
  echo "===== $(date -Is) end rc=$? ====="
} 9>"$LOCK" >>"$LOGDIR/missions-cron.log" 2>&1
