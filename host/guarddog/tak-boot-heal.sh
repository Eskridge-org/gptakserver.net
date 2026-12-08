#!/bin/bash
# Early boot hygiene. Idempotent. Must not start Authentik/LDAP/CloudTAK —
# tak-post-start.sh owns that sequencing.
set -u

_log() {
  echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') boot-heal: $1"
  logger -t takguard-boot "heal: $1" 2>/dev/null || true
}

_log "start"

# Leftover Plymouth splash (headless) burns CPU for the whole uptime.
if pgrep -x plymouthd >/dev/null 2>&1; then
  plymouth quit 2>/dev/null || true
  if [ -r /run/plymouth/pid ]; then
    kill "$(cat /run/plymouth/pid)" 2>/dev/null || true
  fi
  pkill -TERM -x plymouthd 2>/dev/null || true
  sleep 1
  pkill -KILL -x plymouthd 2>/dev/null || true
  _log "killed leftover plymouthd"
fi
systemctl reset-failed plymouth-quit-wait.service 2>/dev/null || true

# Bak stacks must never hold production ports (389 / 1880).
for pat in 'authentik-ldap-1.bak' 'nodered.bak'; do
  docker ps -aq --filter "name=${pat}" 2>/dev/null | while read -r _id; do
    [ -n "$_id" ] || continue
    docker update --restart=no "$_id" >/dev/null 2>&1 || true
    docker stop "$_id" >/dev/null 2>&1 || true
    _log "pinned/stopped bak ${_id} (${pat})"
  done
done

# Compose recreate leftovers: 92490ce49e3b_cloudtak-media-1 etc.
docker ps -a --filter status=created --format '{{.Names}}' 2>/dev/null | while read -r _n; do
  case "$_n" in
    [0-9a-f]*_cloudtak-*|[0-9a-f]*_authentik-*)
      docker rm "$_n" >/dev/null 2>&1 && _log "removed leftover Created ${_n}" || true
      ;;
  esac
done

# If the racing stagger unit is still enabled, disable it. Guard Dog owns boot.
if [ -f /etc/systemd/system/docker-stagger.service ] && \
   grep -q 'authentik-ldap-1' /etc/systemd/system/docker-stagger.service 2>/dev/null; then
  systemctl disable docker-stagger.service >/dev/null 2>&1 || true
  _log "disabled racing docker-stagger (starts LDAP without Authentik health)"
fi
systemctl reset-failed docker-stagger.service 2>/dev/null || true
systemctl reset-failed tak-post-start.service 2>/dev/null || true

_log "done"
exit 0
