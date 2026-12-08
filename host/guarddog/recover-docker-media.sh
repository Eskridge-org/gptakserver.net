#!/bin/bash
# Unwedge dockerd (container-create hung), then restore Authentik + CloudTAK media.
# Does NOT touch native TAK systemd units.
set -eu
log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') recover-docker: $*"; logger -t takguard-boot "recover-docker: $*" 2>/dev/null || true; }

log "restarting docker (create path wedged)"
systemctl restart docker
ok=0
for i in $(seq 1 45); do
  if docker info >/dev/null 2>&1; then ok=1; break; fi
  sleep 2
done
[ "$ok" = 1 ] || { log "docker did not come back"; exit 1; }
log "docker is up"

# Bak stacks must not grab :389 / :1880
for c in authentik-ldap-1.bak-20260827-1053 nodered.bak-20260827; do
  docker update --restart=no "$c" >/dev/null 2>&1 || true
  docker stop "$c" >/dev/null 2>&1 || true
done

# LDAP must not start before authentik-server is healthy
docker stop authentik-ldap-1 >/dev/null 2>&1 || true

AK=/root/authentik
if [ -d "$AK" ]; then
  cd "$AK"
  log "starting Authentik postgresql"
  docker compose up -d postgresql redis pgbouncer 2>/dev/null || docker start authentik-postgresql-1 authentik-redis-1 authentik-pgbouncer-1
  for i in $(seq 1 60); do
    if docker compose exec -T postgresql pg_isready -U authentik >/dev/null 2>&1; then
      log "postgresql ready (${i}s)"
      break
    fi
    sleep 5
  done
  log "starting Authentik server/worker"
  docker compose up -d server worker 2>/dev/null || docker start authentik-server-1 authentik-worker-1
  for i in $(seq 1 90); do
    hs=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' authentik-server-1 2>/dev/null || echo down)
    if [ "$hs" = healthy ]; then
      log "authentik-server healthy (${i}s)"
      break
    fi
    sleep 5
  done
  log "starting Authentik LDAP"
  docker compose up -d ldap 2>/dev/null || docker start authentik-ldap-1
  for i in $(seq 1 36); do
    hs=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' authentik-ldap-1 2>/dev/null || echo down)
    if [ "$hs" = healthy ]; then
      log "authentik-ldap healthy (${i}s)"
      break
    fi
    sleep 5
  done
fi

CT=/home/takwerx/CloudTAK
if [ -d "$CT" ]; then
  if [ -f "$CT/.env" ]; then
    sed -i 's/^MEDIA_PORT_RTSP=.*/MEDIA_PORT_RTSP=28554/' "$CT/.env" || true
  fi
  cd "$CT"
  log "starting CloudTAK (compose)"
  timeout 120 docker compose up -d 2>/dev/null || true
  docker start cloudtak-api-1 cloudtak-events-1 cloudtak-retention-1 \
    e19680ac170d_cloudtak-postgis-1 020c37c6cdb4_cloudtak-store-1 bc3d6d35688c_cloudtak-tiles-1 \
    >/dev/null 2>&1 || true
  log "starting CloudTAK media --no-deps"
  timeout 90 docker compose up -d --no-deps media || \
    docker start cloudtak-media-1 >/dev/null 2>&1 || true
fi

docker start tak-portal nodered >/dev/null 2>&1 || true

log "done"
docker ps --format '{{.Names}} {{.Status}}' | grep -E 'authentik-ldap-1$|authentik-server|cloudtak-media|cloudtak-api' || true
exit 0
