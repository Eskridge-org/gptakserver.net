#!/usr/bin/env bash
# Fix the three infra-TAK issues found on 2026-06-27:
#   1. Authentik LDAP outpost wrong extra_hosts / AUTHENTIK_HOST
#   2. MediaMTX web editor missing Flask
#   3. Snapshot timer pointing at wrong port
set -euo pipefail

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "Run with sudo:"
  echo "  sudo bash $(readlink -f "$0")"
  exit 1
fi

AK_DIR="/root/authentik"
COMPOSE="${AK_DIR}/docker-compose.yml"
INTERNAL_URL="http://authentik-server-1:9000/"

_wait_for_ldap_idle() {
  local i=0
  while (( i < 30 )); do
    if ! docker ps -a --filter name=authentik-ldap-1 --format '{{.Status}}' 2>/dev/null | grep -qi 'removal'; then
      return 0
    fi
    echo "  waiting for LDAP container removal to finish..."
    sleep 2
    ((i++))
  done
  return 0
}

_recreate_ldap() {
  _wait_for_ldap_idle
  docker stop authentik-ldap-1 2>/dev/null || true
  docker rm -f authentik-ldap-1 2>/dev/null || true
  _wait_for_ldap_idle
  local attempt
  for attempt in 1 2 3 4 5; do
    if docker compose up -d --force-recreate ldap; then
      return 0
    fi
    echo "  ldap recreate attempt $attempt failed — retrying in 5s..."
    sleep 5
    _wait_for_ldap_idle
    docker rm -f authentik-ldap-1 2>/dev/null || true
  done
  echo "WARNING: LDAP recreate failed after retries"
  return 1
}

if [[ "${SKIP_STEP1:-}" == "1" ]]; then
  echo "=== 1. Fix Authentik LDAP outpost — SKIPPED (already done) ==="
else
echo "=== 1. Fix Authentik LDAP outpost ==="
if [[ ! -f "$COMPOSE" ]]; then
  echo "ERROR: $COMPOSE not found"
  exit 1
fi

cp -a "$COMPOSE" "${COMPOSE}.bak.fix-$(date +%s)"

python3 - "$COMPOSE" "$INTERNAL_URL" <<'PY'
import re, sys
path, internal = sys.argv[1], sys.argv[2]
text = open(path).read()
lines = text.splitlines(keepends=True)
out, in_ldap = [], False
for line in lines:
    stripped = line.strip()
    if re.match(r'^  ldap:\s*$', line):
        in_ldap = True
        out.append(line)
        continue
    if in_ldap and re.match(r'^  [a-zA-Z0-9_-]+:\s*$', line) and not stripped.startswith('ldap:'):
        in_ldap = False
    if in_ldap:
        if stripped.startswith('extra_hosts:'):
            continue
        if re.match(r'^      - "', stripped):
            continue
        if 'AUTHENTIK_HOST:' in line:
            indent = line[:len(line) - len(line.lstrip())]
            out.append(f'{indent}AUTHENTIK_HOST: {internal}\n')
            continue
    out.append(line)
new = ''.join(out)
if internal not in new:
    print('WARNING: AUTHENTIK_HOST may not have been patched — check compose manually')
open(path, 'w').write(new)
print(f'Patched {path}')
PY

cd "$AK_DIR"
_recreate_ldap || true
echo "Waiting 15s for LDAP outpost..."
sleep 15
docker ps --filter name=authentik-ldap --format '{{.Names}}: {{.Status}}'
docker inspect authentik-ldap-1 --format 'AUTHENTIK_HOST={{range .Config.Env}}{{println .}}{{end}}' 2>/dev/null | grep AUTHENTIK_HOST || true
if nc -z 127.0.0.1 389 2>/dev/null; then
  echo "LDAP port 389: listening"
else
  echo "WARNING: LDAP port 389 not reachable yet"
fi
fi

echo ""
echo "=== 2. Fix MediaMTX web editor (system Python packages) ==="
if ! python3 -c "import flask" 2>/dev/null; then
  apt-get install -y python3-flask 2>/dev/null \
    || pip3 install --break-system-packages Flask
fi
if ! python3 -c "from ruamel.yaml import YAML" 2>/dev/null; then
  pip3 install --break-system-packages ruamel.yaml
fi
for _pkg in requests psutil werkzeug; do
  python3 -c "import ${_pkg}" 2>/dev/null || pip3 install --break-system-packages "${_pkg}"
done
python3 -c "import flask; from ruamel.yaml import YAML; print('mediamtx deps: ok')"

if [[ -f /home/dad/infra-TAK/scripts/fix-mediamtx-webeditor-now.sh ]]; then
  bash /home/dad/infra-TAK/scripts/fix-mediamtx-webeditor-now.sh
fi

SVC=/etc/systemd/system/mediamtx-webeditor.service
if [[ -f "$SVC" ]]; then
  sed -i 's|^ExecStart=.*mediamtx_config_editor.py|ExecStart=/usr/bin/python3 /opt/mediamtx-webeditor/mediamtx_config_editor.py|' "$SVC"
  sed -i 's|^ExecStartPre=.*ensure_overlay.py|ExecStartPre=-/usr/bin/python3 /opt/mediamtx-webeditor/ensure_overlay.py|' "$SVC"
  systemctl daemon-reload
  systemctl restart mediamtx-webeditor
fi
sleep 3
if systemctl is-active --quiet mediamtx-webeditor; then
  echo "mediamtx-webeditor: running"
else
  echo "WARNING: mediamtx-webeditor still not active — check: journalctl -u mediamtx-webeditor -n 20"
fi

echo ""
echo "=== 3. Fix snapshot timer (HTTPS + correct port) ==="
CONSOLE_PORT=5001
if systemctl cat takwerx-console &>/dev/null; then
  PORT_FROM_UNIT=$(systemctl show takwerx-console --property=ExecStart 2>/dev/null | grep -oE '0\.0\.0\.0:[0-9]+' | head -1 | cut -d: -f2)
  [[ -n "${PORT_FROM_UNIT:-}" ]] && CONSOLE_PORT="$PORT_FROM_UNIT"
fi
cat > /etc/systemd/system/takserver-snapshot.service <<EOF
[Unit]
Description=infra-TAK Scheduled TAK Server Snapshot
After=network.target

[Service]
Type=oneshot
ExecStart=/usr/bin/curl -sk -X POST -H "Content-Type: application/json" \\
    -b /opt/tak-console-session.cookie \\
    https://127.0.0.1:${CONSOLE_PORT}/api/takserver/snapshot/run \\
    -d '{"source":"scheduled"}'
User=takwerx

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
echo "Snapshot timer now targets https://127.0.0.1:${CONSOLE_PORT}"
echo "NOTE: /opt/tak-console-session.cookie must exist — log into the console once to create it"

echo ""
echo "=== 4. Refresh LDAP outpost token (fetch real outpost key from API) ==="
if [[ -f "${AK_DIR}/.env" ]]; then
  python3 - "$AK_DIR" "$COMPOSE" <<'PY'
import json, os, sys, urllib.request, urllib.error

ak_dir, compose_path = sys.argv[1], sys.argv[2]
token = None
with open(os.path.join(ak_dir, ".env")) as f:
    for line in f:
        line = line.strip()
        if line.startswith("AUTHENTIK_BOOTSTRAP_TOKEN="REDACTED"=", 1)[1].strip().strip('"').strip("'")
            break
        if line.startswith("AUTHENTIK_TOKEN="REDACTED"=", 1)[1].strip().strip('"').strip("'")
if not token:
    print("SKIP: no bootstrap token in .env")
    sys.exit(0)

url = "http://127.0.0.1:9090"
headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
try:
    req = urllib.request.Request(url + "/api/v3/outposts/instances/?search=LDAP", headers=headers)
    with urllib.request.urlopen(req, timeout=15) as r:
        results = json.loads(r.read().decode()).get("results", [])
except urllib.error.HTTPError as e:
    print(f"SKIP: Authentik API {e.code} — use console: Connect TAK Server to LDAP")
    sys.exit(0)

outpost = next((o for o in results if o.get("name") == "LDAP" and o.get("type") == "ldap"), None)
if not outpost:
    print("SKIP: LDAP outpost not found in API")
    sys.exit(0)

tid = outpost.get("token_identifier") or outpost.get("token")
if not tid:
    req2 = urllib.request.Request(url + f"/api/v3/outposts/instances/{outpost['pk']}/", headers=headers)
    with urllib.request.urlopen(req2, timeout=10) as r2:
        detail = json.loads(r2.read().decode())
    tid = detail.get("token_identifier") or detail.get("token")
if not tid:
    print("SKIP: no token_identifier on LDAP outpost")
    sys.exit(0)

req3 = urllib.request.Request(url + f"/api/v3/core/tokens/{tid}/view_key/", headers=headers, method="GET")
with urllib.request.urlopen(req3, timeout=10) as r3:
    key = json.loads(r3.read().decode()).get("key", "")
if not key:
    print("SKIP: view_key returned empty")
    sys.exit(0)

lines = open(compose_path).read().splitlines(keepends=True)
out, in_ldap = [], False
for line in lines:
    if line.strip() == "ldap:":
        in_ldap = True
    elif in_ldap and line.startswith("  ") and not line.startswith("    ") and line.strip().endswith(":"):
        in_ldap = False
    if in_ldap and "AUTHENTIK_TOKEN:" in line:
        indent = line[: len(line) - len(line.lstrip())]
        out.append(f"{indent}AUTHENTIK_TOKEN: {key}\n")
        continue
    out.append(line)
open(compose_path, "w").write("".join(out))
print("Updated AUTHENTIK_TOKEN with outpost key from API")
PY
  cd "$AK_DIR"
  _recreate_ldap || true
  sleep 10
  docker ps --filter name=authentik-ldap --format '{{.Names}}: {{.Status}}'
  docker logs authentik-ldap-1 --tail 3 2>/dev/null || true
fi

echo ""
echo "=== Done ==="
echo "If LDAP still shows token errors, open infra-TAK console → Authentik → Connect TAK Server to LDAP"