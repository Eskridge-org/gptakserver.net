#!/usr/bin/env bash
# Persist LDAP outpost token in /root/authentik/docker-compose.yml
# Run once with: sudo bash /home/dad/persist-ldap-token-fix.sh
set -euo pipefail

AK_DIR="/root/authentik"
COMPOSE="${AK_DIR}/docker-compose.yml"
TOKEN_ID="REDACTED"

[[ -f "$COMPOSE" ]] || { echo "ERROR: $COMPOSE not found"; exit 1; }

KEY=$(docker exec authentik-server-1 python3 -c "
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'authentik.root.settings')
django.setup()
from authentik.core.models import Token
print(Token.objects.get(identifier='${TOKEN_ID}').key)
" 2>/dev/null | tail -1)

[[ -n "$KEY" ]] || { echo "ERROR: could not read outpost token from DB"; exit 1; }

cp -a "$COMPOSE" "${COMPOSE}.bak.$(date +%s)"
python3 - "$COMPOSE" "$KEY" <<'PY'
import re, sys
path, key = sys.argv[1], sys.argv[2]
lines = open(path).read().splitlines(keepends=True)
out, in_ldap = [], False
for line in lines:
    if re.match(r'^  ldap:\s*$', line):
        in_ldap = True
        out.append(line)
        continue
    if in_ldap and re.match(r'^  [a-zA-Z0-9_-]+:\s*$', line) and not line.strip().startswith('ldap:'):
        in_ldap = False
    if in_ldap and 'AUTHENTIK_TOKEN:' in line:
        indent = line[: len(line) - len(line.lstrip())]
        out.append(f'{indent}AUTHENTIK_TOKEN: {key}\n')
        continue
    out.append(line)
open(path, 'w').write(''.join(out))
print('Updated AUTHENTIK_TOKEN in docker-compose.yml')
PY

bash /home/dad/fix-ldap-outpost.sh

echo "Done. Future 'docker compose up' will use the correct LDAP outpost token."