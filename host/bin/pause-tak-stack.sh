#!/bin/bash
# Stop the TAK stack so apt can use the disk. Leaves media, Nextcloud,
# Home Assistant, Mumble, and Transmission running.
# Schedules a resume in 3 hours. The resume waits if apt is still running.
set -u
if [ "$(id -u)" -ne 0 ]; then
  echo "Run: sudo /home/dad/bin/pause-tak-stack.sh"
  exit 1
fi

STATE=/home/dad/tak-stack-pause
LOG=$STATE/pause.log
mkdir -p "$STATE"
chmod 755 "$STATE"
touch "$LOG"
chmod 644 "$LOG"
exec > >(tee -a "$LOG") 2>&1

echo "===== PAUSE $(date -Is) ====="

mapfile -t TIMERS < <(systemctl list-units --type=timer --state=active --no-legend --plain 'tak*' | awk 'NF {print $1}')
printf '%s\n' "${TIMERS[@]}" >"$STATE/timers.txt"
echo "stopping ${#TIMERS[@]} timers"
if [ "${#TIMERS[@]}" -gt 0 ]; then
  systemctl stop "${TIMERS[@]}"
fi

crontab -u dad -l >"$STATE/crontab.bak"
python3 - <<'PY'
import subprocess
text = subprocess.check_output(["crontab", "-u", "dad", "-l"], text=True)
needles = ("keep-tak-stack.sh", "cloudtak-tak-trust.sh", "ensure-mediamtx.py")
out = []
for line in text.splitlines(True):
    body = line.lstrip()
    if body.startswith("#") or not any(n in line for n in needles):
        out.append(line)
    else:
        out.append("# paused-tak-stack " + line)
subprocess.run(["crontab", "-u", "dad", "-"], input="".join(out), text=True, check=True)
PY
echo "crontab keep-alives commented"

SERVICES=(
  takserver.service
  tak-health.service
  tak-metrics-collector.service
  mediamtx.service
  mediamtx-webeditor.service
  meshcore-tak-publish.service
  takwerx-broker.service
  takwerx-console.service
  authentik-log-forwarder.service
)
: >"$STATE/services.txt"
for s in "${SERVICES[@]}"; do
  if systemctl is-active --quiet "$s"; then
    echo "$s" >>"$STATE/services.txt"
  fi
done
echo "stopping takserver and companion services"
systemctl stop "${SERVICES[@]}" || true

# Apps before databases.
CONTAINERS=(
  nodered
  tak-portal
  tak-portal-worker
  cloudtak-api-1
  cloudtak-events-1
  cloudtak-retention-1
  cloudtak-tiles-1
  cloudtak-media-1
  cloudtak-store-1
  authentik-server-1
  authentik-worker-1
  authentik-pgbouncer-1
  tak-portal-postgres
  cloudtak-postgis-1
  authentik-postgresql-1
  authentik-redis-1
)
: >"$STATE/containers.txt"
for c in "${CONTAINERS[@]}"; do
  st=$(docker inspect -f '{{.State.Status}}' "$c" 2>/dev/null || echo missing)
  if [ "$st" = "running" ]; then
    pol=$(docker inspect -f '{{.HostConfig.RestartPolicy.Name}}' "$c")
    echo "$c $pol" >>"$STATE/containers.txt"
  fi
done
echo "stopping containers"
while read -r name policy; do
  [ -n "$name" ] || continue
  docker update --restart=no "$name" >/dev/null
  docker stop -t 40 "$name" || echo "stop failed: $name"
done <"$STATE/containers.txt"

if systemctl is-active --quiet postgresql@15-main.service; then
  echo postgresql@15-main >"$STATE/postgres.txt"
  echo "stopping host PostgreSQL 15 (TAK database)"
  systemctl stop postgresql@15-main.service || echo "postgres stop failed"
else
  : >"$STATE/postgres.txt"
fi

echo "remaining tak/java/postgres processes:"
ps -eo user,pid,stat,etime,cmd | awk '$1=="tak" || $1=="postgres" || /mediamtx|node-red/ {print}' | head -40
echo "listeners:"
ss -lnt | awk '/:8089|:8443|:8446|:5432|:1880|:5000|:3000|:8554/ {print}'
date -Is >"$STATE/paused"
echo "PAUSED $(date -Is)"

systemctl reset-failed tak-stack-resume.service tak-stack-resume.timer 2>/dev/null || true
systemd-run --on-active=3h --unit=tak-stack-resume --collect \
  --description="Resume TAK stack if apt is finished" \
  /home/dad/bin/resume-tak-stack.sh
echo "resume scheduled in 3 hours"
