#!/usr/bin/env bash
# LDAP stabilization — run without sudo for container fixes; sudo only for .env/compose persist.
set -euo pipefail

TOKEN_ID="REDACTED"
IMAGE="ghcr.io/goauthentik/ldap:2026.8.3"
NETWORK="authentik_default"

echo "=== 1. Read LDAP outpost token + service-account password ==="
TOKEN=REDACTED
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'authentik.root.settings')
django.setup()
from authentik.core.models import Token
print(Token.objects.get(identifier='${TOKEN_ID}').key)
" 2>/dev/null | tail -1)
[[ -n "$TOKEN" ]] || { echo "ERROR: could not read LDAP outpost token"; exit 1; }

CC_PASS=$(python3 -c "import re; cc=open('/opt/tak/CoreConfig.xml').read(); m=re.search(r'serviceAccountCredential=\"([^\"]*)\"', cc); print(m.group(1))")
[[ -n "$CC_PASS" ]] || { echo "ERROR: could not read serviceAccountCredential from CoreConfig.xml"; exit 1; }

echo "=== 2. Sync adm_ldapservice password in Authentik DB ==="
printf '%s' "$CC_PASS" > /tmp/ldap_sa_pass.txt
docker cp /tmp/ldap_sa_pass.txt authentik-server-1:/tmp/ldap_sa_pass.txt
docker exec authentik-server-1 python3 -c "
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'authentik.root.settings')
django.setup()
from authentik.core.models import User
pw=open('/tmp/ldap_sa_pass.txt').read().strip()
u=User.objects.get(username='adm_ldapservice')
u.set_password(pw)
u.is_active=True
u.save()
print('password synced')
"

echo "=== 3. Recreate LDAP outpost (internal AUTHENTIK_HOST) ==="
docker rm -f authentik-ldap-1 2>/dev/null || true
docker run -d \
  --name authentik-ldap-1 \
  --network "$NETWORK" \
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

echo "=== 4. Clear Authentik PG cache + ensure ldap flow auth=none ==="
docker exec authentik-postgresql-1 psql -U authentik -d authentik -c 'TRUNCATE django_postgres_cache_cacheentry;' >/dev/null || true
python3 - <<'PY'
import json, urllib.request
bt = next(l.split('=',1)[1].strip() for l in open('/home/dad/~/authentik/.env') if l.startswith('AUTHENTIK_BOOTSTRAP_TOKEN='REDACTED'http://127.0.0.1:9090/api/v3'
h={'Authorization':f'Bearer {bt}','Content-Type':'application/json'}
req=urllib.request.Request(base+'/flows/instances/ldap-authentication-flow/', data=json.dumps({'authentication':'none'}).encode(), headers=h, method='PATCH')
urllib.request.urlopen(req, timeout=60)
print('ldap-authentication-flow patched')
PY

echo "=== 5. Wait for LDAP healthy ==="
for _ in $(seq 1 20); do
  st=$(docker inspect authentik-ldap-1 --format '{{.State.Health.Status}}' 2>/dev/null || echo starting)
  nc -z -w1 127.0.0.1 389 2>/dev/null && port=up || port=down
  echo "  health=$st port=$port"
  [[ "$st" == healthy && "$port" == up ]] && break
  sleep 3
done

echo "=== 6. Bind test ==="
if timeout 12 ldapwhoami -x -H ldap://127.0.0.1:389 \
  -D 'cn=adm_ldapservice,ou=users,dc=takldap' -w "$CC_PASS" >/dev/null 2>&1; then
  echo "LDAP bind: OK"
else
  echo "LDAP bind: FAILED (Authentik PG cache may still be contended — try: sudo bash /home/dad/infra-TAK/scripts/fix-infra-tak-issues.sh)"
  exit 1
fi

echo ""
echo "Optional (requires sudo): persist token + password to /root/authentik:"
echo "  sudo bash /home/dad/persist-ldap-token-fix.sh"
echo "  sudo bash -c 'grep -q AUTHENTIK_BOOTSTRAP_LDAPSERVICE_PASSWORD /root/authentik/.env || echo AUTHENTIK_BOOTSTRAP_LDAPSERVICE_PASSWORD=$CC_PASS >> /root/authentik/.env'"