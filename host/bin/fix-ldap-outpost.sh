#!/usr/bin/env bash
# Recreate authentik-ldap-1 with the current LDAP outpost token from the DB.
# Does not require sudo. Run: bash /home/dad/fix-ldap-outpost.sh
set -euo pipefail

IMAGE="${AUTHENTIK_LDAP_IMAGE:-ghcr.io/goauthentik/ldap:2026.8.3}"

# Discover LDAP outpost token id dynamically (UUID changes on recreate)
TOKEN=REDACTED
import os, django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "authentik.root.settings")
django.setup()
from authentik.outposts.models import Outpost
from authentik.core.models import Token
op = Outpost.objects.filter(type="ldap").first()
if not op:
    raise SystemExit("no ldap outpost")
tok = Token.objects.filter(identifier=f"ak-outpost-{op.pk}-api").first()
if not tok:
    raise SystemExit("no token for ldap outpost")
print(tok.key)
' 2>/dev/null | tail -1)

[[ -n "${TOKEN}" && ${#TOKEN} -gt 20 ]] || { echo "ERROR: could not read LDAP outpost token from DB"; exit 1; }

# Ensure server is up first
if ! curl -sf --connect-timeout 3 http://127.0.0.1:9090/-/health/live/ >/dev/null; then
  echo "Starting Authentik core containers first..."
  docker start authentik-postgresql-1 authentik-pgbouncer-1 authentik-server-1 2>/dev/null || true
  for _ in $(seq 1 30); do
    curl -sf --connect-timeout 2 http://127.0.0.1:9090/-/health/live/ >/dev/null && break
    sleep 2
  done
fi

docker stop authentik-ldap-1 2>/dev/null || true
docker rm authentik-ldap-1 2>/dev/null || true

docker run -d \
  --name authentik-ldap-1 \
  --network authentik_default \
  --restart unless-stopped \
  -p 127.0.0.1:389:3389 \
  -p 127.0.0.1:636:6636 \
  -e "AUTHENTIK_TOKEN=${TOKEN}" \
  -e AUTHENTIK_HOST=http://authentik-server-1:9000/ \
  -e AUTHENTIK_INSECURE=true \
  --health-cmd='wget --spider -q http://localhost:9300/outpost.goauthentik.io/ping' \
  --health-interval=30s \
  --health-timeout=5s \
  --health-start-period=30s \
  --health-retries=3 \
  --label com.docker.compose.project=authentik \
  --label com.docker.compose.service=ldap \
  "$IMAGE"

# Optional second network (no-op if missing)
docker network connect infratak authentik-ldap-1 2>/dev/null || true

echo "LDAP outpost recreated (token prefix: ${TOKEN:0:12}...)"
echo "Waiting for healthcheck..."
for _ in $(seq 1 15); do
  status=$(docker inspect authentik-ldap-1 --format '{{.State.Health.Status}}' 2>/dev/null || echo starting)
  [[ "$status" == "healthy" ]] && break
  sleep 3
done
docker ps --filter name=authentik-ldap --format '{{.Names}}: {{.Status}}'
docker logs authentik-ldap-1 --tail 5 2>/dev/null || true
