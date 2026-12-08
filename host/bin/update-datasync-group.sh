#!/usr/bin/env bash
# Switch DataSync subscription group from DATASYNC-FEEDS to NodeRED_WRITE
# (Authentik LDAP group: tak_NodeRED_WRITE)
set -euo pipefail

UAF="/opt/tak/UserAuthenticationFile.xml"
GROUP="NodeRED_WRITE"

if [ "$EUID" -ne 0 ]; then
  echo "Run with: sudo bash $0"
  exit 1
fi

cp "$UAF" "$UAF.pre-nodered-write-$(date +%Y%m%d-%H%M%S).bak"
python3 - "$UAF" "$GROUP" <<'PY'
import sys, xml.etree.ElementTree as ET
uaf, group = sys.argv[1], sys.argv[2]
tree = ET.parse(uaf)
root = tree.getroot()
changed = 0
for user in root.iter():
    if not user.tag.endswith('user'):
        continue
    ident = user.get('identifier') or ''
    if ident == 'admin':
        continue
    for gl in list(user):
        if gl.tag.endswith('groupList') and (gl.text or '').strip() == 'DATASYNC-FEEDS':
            gl.text = group
            changed += 1
            print(f"  {ident}: DATASYNC-FEEDS -> {group}")
tree.write(uaf, xml_declaration=True, encoding='UTF-8')
print(f"Updated {changed} flat-file user(s) in {uaf}")
PY

echo "Restarting TAK Server..."
systemctl restart takserver
for i in $(seq 1 18); do
  if ss -tlnp 2>/dev/null | grep -q ':8089\b'; then
    echo "TAK Server ready (~$((i*5))s)"
    exit 0
  fi
  sleep 5
done
echo "WARNING: TAK Server may still be starting — check: sudo systemctl status takserver" >&2