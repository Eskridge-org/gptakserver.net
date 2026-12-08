#!/bin/bash
# Keep CloudTAK able to talk to TAK Server after container restarts.
# 8446 uses Let's Encrypt (takserver.gptakserver.net).
# 8443/8089 use the TAK PKI cert (CN/SAN=takserver), so the container
# needs a hosts entry and the TAK CA in Node's default trust store.
set -euo pipefail

CA_SRC=""
for cand in \
  /opt/tak/certs/files/ca.pem \
  /opt/tak/certs/files/GPTAKSERVER-INTERMEDIATE.pem \
  /tmp/tak-ca.pem
do
  if [ -s "$cand" ]; then
    CA_SRC="$cand"
    break
  fi
done
if [ -z "$CA_SRC" ]; then
  timeout 20 docker cp tak-portal:/usr/src/app/data/certs/tak-ca.pem /tmp/tak-ca.pem 2>/dev/null || true
  [ -s /tmp/tak-ca.pem ] && CA_SRC=/tmp/tak-ca.pem
fi

for c in cloudtak-api-1 cloudtak-events-1 cloudtak-retention-1 cloudtak-media-1; do
  docker inspect "$c" >/dev/null 2>&1 || continue
  running=$(docker inspect -f '{{.State.Running}}' "$c" 2>/dev/null || echo false)
  [ "$running" = "true" ] || continue
  HOSTIP=$(timeout 15 docker exec "$c" getent hosts host.docker.internal 2>/dev/null | awk '{print $1; exit}')
  [ -n "${HOSTIP:-}" ] || HOSTIP=172.17.0.1
  timeout 15 docker exec "$c" sh -c "grep -q ' takserver$' /etc/hosts || echo '$HOSTIP takserver' >> /etc/hosts" || true
  if [ -n "$CA_SRC" ]; then
    # Alpine/Debian update-ca-certificates skips PEMs that contain more than one
    # cert. Split the chain into single files first.
    splitdir=$(mktemp -d)
    python3 - "$CA_SRC" "$splitdir" <<'PY' 2>/dev/null || true
import re, sys, pathlib
src, dest = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
parts = re.findall(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", src.read_text(), re.S)
for i, c in enumerate(parts):
    (dest / f"takca-{i}.crt").write_text(c + "\n")
PY
    n=0
    for f in "$splitdir"/takca-*.crt; do
      [ -f "$f" ] || continue
      timeout 20 docker cp "$f" "$c:/usr/local/share/ca-certificates/takca-$n.crt" 2>/dev/null || true
      n=$((n+1))
    done
    rm -rf "$splitdir"
    timeout 20 docker exec "$c" sh -c 'command -v update-ca-certificates >/dev/null && update-ca-certificates >/dev/null 2>&1 || true' || true
  fi
done
