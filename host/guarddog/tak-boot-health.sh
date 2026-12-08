#!/bin/bash
# Post-boot SOP report. Waits for the 45-min LDAP/Authentik path, then writes
# /home/dad/tak-boot-health-LATEST.txt and /var/log/tak-boot-health.log.
# Never fails the boot (exit 0). Does not start or bounce TAK/LDAP.
set -u

REPORT=/var/log/tak-boot-health.log
LATEST=/home/dad/tak-boot-health-LATEST.txt
STAMP=/opt/tak-guarddog/LDAPGATE_PATCH
MAX_WAIT=3000   # 50 min — longer than the 45-min client gate

_log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') boot-health: $1"; }

mkdir -p "$(dirname "$REPORT")" 2>/dev/null || true

_probe() {
  local name="$1" ok="$2"
  if [ "$ok" = 1 ]; then
    echo "PASS  $name"
  else
    echo "FAIL  $name"
  fi
}

_wait_ready() {
  local t=0
  while [ "$t" -lt "$MAX_WAIT" ]; do
    local tak=0 ldap=0 ak=0
    curl -fsS -m 3 http://127.0.0.1:8080/health 2>/dev/null | grep -q '"healthy": true' && tak=1
    ss -lnt 2>/dev/null | grep -q ':389 ' && ldap=1
    docker inspect -f '{{.State.Health.Status}}' authentik-ldap-1 2>/dev/null | grep -qx healthy && ak=1
    if [ "$tak" -eq 1 ] && [ "$ldap" -eq 1 ] && [ "$ak" -eq 1 ]; then
      # Give group probe a chance; rc=2 is not failure here.
      if [ -x /opt/tak-guarddog/_gd-tak-lib.sh ]; then
        # shellcheck disable=SC1091
        source /opt/tak-guarddog/_gd-tak-lib.sh 2>/dev/null || true
        if command -v gd_ldap_groups_ok >/dev/null 2>&1; then
          gd_ldap_groups_ok >/dev/null 2>&1
          local rc=$?
          if [ "$rc" -eq 0 ] || [ "$rc" -eq 2 ]; then
            return 0
          fi
        else
          return 0
        fi
      else
        return 0
      fi
    fi
    sleep 15
    t=$((t + 15))
    if [ $((t % 120)) -eq 0 ]; then
      _log "waiting (${t}s) tak=$tak ldap_listen=$ldap ldap_health=$ak"
    fi
  done
  return 1
}

_log "waiting up to ${MAX_WAIT}s for TAK + LDAP"
_wait_ready || _log "timed out waiting for TAK+LDAP — writing report anyway"

{
  echo "TAK boot health  $(date -Is)  uptime=$(cut -d. -f1 /proc/uptime)s"
  echo "patch: $(cat "$STAMP" 2>/dev/null || echo missing)"
  echo "hostname: $(hostname)"
  echo
  echo "=== systemd failed ==="
  systemctl --failed --no-pager --plain 2>/dev/null || true
  echo
  echo "=== TAK ==="
  curl -fsS -m 5 http://127.0.0.1:8080/health 2>/dev/null || echo HEALTH_UNREACHABLE
  echo
  systemctl is-active takserver takserver-api takserver-messaging --plain 2>/dev/null | paste -sd' ' -
  echo
  echo "=== listen ==="
  ss -lnt 2>/dev/null | grep -E ':389 |:636 |:8089 |:8443 |:8080 ' || true
  echo
  echo "=== authentik ==="
  docker ps -a --filter name=authentik --format '{{.Names}} {{.Status}}' 2>/dev/null
  echo
  echo "=== bak ==="
  docker ps -a --filter name=bak --format '{{.Names}} {{.Status}}' 2>/dev/null
  echo
  echo "=== cloudtak ==="
  docker ps -a --filter name=cloudtak --format '{{.Names}} {{.Status}}' 2>/dev/null
  echo
  echo "=== portal/nodered ==="
  docker ps -a --filter name=tak-portal --format '{{.Names}} {{.Status}}' 2>/dev/null
  docker ps -a --filter name=nodered --format '{{.Names}} {{.Status}}' 2>/dev/null
  echo
  echo "=== units ==="
  for u in tak-post-start.service tak-boot-heal.service docker-stagger.service takclientgate.timer plymouth-quit-wait.service caddy.service mediamtx.service; do
    printf '%-32s %s %s\n' "$u" "$(systemctl is-enabled "$u" 2>/dev/null || echo n/a)" "$(systemctl is-active "$u" 2>/dev/null || echo n/a)"
  done
  echo
  echo "=== ldap groups probe ==="
  if [ -f /opt/tak-guarddog/_gd-tak-lib.sh ]; then
    # shellcheck disable=SC1091
    source /opt/tak-guarddog/_gd-tak-lib.sh 2>/dev/null || true
    gd_ldap_groups_ok >/dev/null 2>&1
    echo "gd_ldap_groups_ok rc=$?"
  fi
  echo
  echo "=== load / mem / disk ==="
  uptime
  free -h | head -2
  df -h / | tail -1
  echo
  echo "=== plymouth leftover ==="
  pgrep -a plymouthd || echo none
} >"$REPORT" 2>&1

cp -f "$REPORT" "$LATEST" 2>/dev/null || true
chown dad:dad "$LATEST" 2>/dev/null || true
_log "wrote $REPORT"
cat "$REPORT"
exit 0
