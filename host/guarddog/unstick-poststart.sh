#!/bin/bash
# If tak-post-start is stuck on docker compose up -d while target containers
# are already running, kill that compose so the oneshot can finish.
set -u
ppid=$(systemctl show -p MainPID --value tak-post-start.service 2>/dev/null || echo 0)
[ -n "$ppid" ] && [ "$ppid" != 0 ] || exit 0
killed=0
for pid in $(pgrep -P "$ppid" 2>/dev/null); do
  cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
  case "$cmd" in
    *compose*)
      kill "$pid" 2>/dev/null || true
      echo "killed hung compose pid=$pid cmd=$cmd"
      killed=1
      ;;
  esac
done
# grandchildren (docker-compose)
if [ "$killed" -eq 1 ]; then
  pkill -P "$ppid" -f compose 2>/dev/null || true
fi
exit 0
