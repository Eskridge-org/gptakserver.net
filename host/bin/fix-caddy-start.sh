#!/bin/bash
# Fix Caddy not starting: systemd was expanding $ADDR/$IFACE/$i in ExecStartPre
# before bash ran, so the LAN IP wait loop never succeeded and Caddy never bound
# ports 80/443 (all public sites dead).
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run with: sudo bash $0"
  exit 1
fi

OVERRIDE_DIR=/etc/systemd/system/caddy.service.d
OVERRIDE="$OVERRIDE_DIR/override.conf"
mkdir -p "$OVERRIDE_DIR"
cp -a "$OVERRIDE" "$OVERRIDE.bak.$(date +%Y%m%d%H%M%S)" 2>/dev/null || true

cat > "$OVERRIDE" << 'EOF'
[Unit]
# network-online can become active before enp8s0 has carrier/IP.
# Caddyfile binds video.gptakserver.net:9997 specifically to 192.168.0.100.
After=network-online.target NetworkManager.service
Wants=network-online.target
StartLimitIntervalSec=120
StartLimitBurst=15

[Service]
# Wait until the LAN bind address is present (up to ~90s).
# $$ escapes systemd variable expansion so bash receives $ADDR/$IFACE/$i.
ExecStartPre=/bin/bash -c 'IFACE=enp8s0; ADDR=192.168.0.100; echo "caddy: waiting for $${ADDR} on $${IFACE}..."; for i in $$(seq 1 90); do if ip -4 -o addr show dev "$$IFACE" 2>/dev/null | grep -q "inet $${ADDR}/"; then echo "caddy: $${ADDR} ready ($${i}s)"; exit 0; fi; sleep 1; done; echo "caddy: timed out waiting for $${ADDR} on $${IFACE}" >&2; exit 1'
Restart=on-failure
RestartSec=3
EOF

systemctl daemon-reload
systemctl reset-failed caddy
systemctl restart caddy
sleep 2

echo "=== caddy status ==="
systemctl --no-pager -l status caddy | head -30
echo "=== ports 80/443 ==="
ss -tlnp | grep -E ':80 |:443 ' || echo "(not listening yet)"
echo "=== local HTTPS probe ==="
curl -skI --max-time 8 -H 'Host: gptakserver.net' https://127.0.0.1/ | head -5 || true
echo "Done. If Active: active (running) and ports show, sites should load again."
