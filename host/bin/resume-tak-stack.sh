#!/bin/bash
# Start the TAK stack that pause-tak-stack.sh stopped.
# If apt is still running, wait and try again. Does not reboot.
set -u
if [ "$(id -u)" -ne 0 ]; then
  echo "Run: sudo /home/dad/bin/resume-tak-stack.sh"
  exit 1
fi

STATE=/home/dad/tak-stack-pause
LOG=$STATE/pause.log
mkdir -p "$STATE"
touch "$LOG"
exec > >(tee -a "$LOG") 2>&1

exec 9>"$STATE/lock"
if ! flock -n 9; then
  echo "$(date -Is) resume already running"
  exit 0
fi

if [ ! -f "$STATE/paused" ]; then
  echo "$(date -Is) TAK stack is not paused"
  exit 0
fi

busy=0
systemctl is-active --quiet apt-safe-upgrade.service && busy=1
pgrep -x dpkg >/dev/null && busy=1
pgrep -x apt >/dev/null && busy=1
pgrep -x apt-get >/dev/null && busy=1
if [ "$busy" -eq 1 ]; then
  echo "$(date -Is) apt still running, TAK stays down, retry in 20 minutes"
  systemd-run --on-active=20min --unit="tak-stack-resume-$(date +%s)" --collect \
    /home/dad/bin/resume-tak-stack.sh
  exit 0
fi

echo "===== RESUME $(date -Is) ====="

if [ -s "$STATE/postgres.txt" ]; then
  echo "starting host PostgreSQL"
  systemctl start postgresql@15-main.service
fi

echo "starting takserver"
systemctl start takserver.service || echo "takserver start returned $?"

# Databases first, then apps. Reverse of the pause list.
START_ORDER=(
  authentik-redis-1
  authentik-postgresql-1
  cloudtak-postgis-1
  tak-portal-postgres
  authentik-pgbouncer-1
  authentik-worker-1
  authentik-server-1
  authentik-ldap-1
  cloudtak-store-1
  cloudtak-media-1
  cloudtak-tiles-1
  cloudtak-retention-1
  cloudtak-events-1
  cloudtak-api-1
  tak-portal-worker
  tak-portal
  nodered
)
declare -A POLICY
while read -r name policy; do
  [ -n "$name" ] || continue
  POLICY["$name"]=$policy
done <"$STATE/containers.txt"

# Boot heal recreates this outpost and leaves it Created. Pause does not
# record it, and a Created container with unless-stopped never starts itself.
if [ -z "${POLICY[authentik-ldap-1]:-}" ]; then
  POLICY[authentik-ldap-1]=unless-stopped
fi

for name in "${START_ORDER[@]}"; do
  [ -n "${POLICY[$name]:-}" ] || continue
  echo "starting $name (restart=${POLICY[$name]})"
  docker update --restart="${POLICY[$name]}" "$name" >/dev/null || true
  docker start "$name" || echo "start failed: $name"
done

if [ -s "$STATE/services.txt" ]; then
  echo "starting companion services"
  mapfile -t SERVICES <"$STATE/services.txt"
  # takserver is already started. Start the rest.
  rest=()
  for s in "${SERVICES[@]}"; do
    [ "$s" = "takserver.service" ] && continue
    rest+=("$s")
  done
  if [ "${#rest[@]}" -gt 0 ]; then
    systemctl start "${rest[@]}" || echo "companion start returned $?"
  fi
fi

if [ -f "$STATE/crontab.bak" ]; then
  crontab -u dad "$STATE/crontab.bak"
  echo "crontab restored"
fi

if [ -s "$STATE/timers.txt" ]; then
  echo "waiting up to 3 minutes for TAK 8089 before guards"
  for _ in $(seq 1 18); do
    if ss -lnt | awk '/:8089 / {found=1} END {exit !found}'; then
      break
    fi
    sleep 10
  done
  mapfile -t TIMERS <"$STATE/timers.txt"
  echo "starting ${#TIMERS[@]} timers"
  systemctl start "${TIMERS[@]}" || echo "timer start returned $?"
fi

rm -f "$STATE/paused"
echo "RESUMED $(date -Is)"
