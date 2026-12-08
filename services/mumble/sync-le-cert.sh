#!/bin/bash
# Copy Caddy's Let's Encrypt cert for mumble.gptakserver.net into the
# Mumble certs dir and restart the container if the files changed.
set -euo pipefail

CERTDIR="/home/dad/mumble-server/certs"
NAME="mumble.gptakserver.net"
COMPOSE_DIR="/home/dad/mumble-server"
CADDY_SRC="/caddy/.local/share/caddy/certificates/acme-v02.api.letsencrypt.org-directory/${NAME}"

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

docker run --rm \
  -v /var/lib/caddy:/caddy:ro \
  -v "$tmp":/out \
  alpine:3.20 \
  sh -c "cp '${CADDY_SRC}/${NAME}.crt' /out/${NAME}.crt && cp '${CADDY_SRC}/${NAME}.key' /out/${NAME}.key && chmod 644 /out/${NAME}.crt /out/${NAME}.key && chown 1000:1000 /out/${NAME}.crt /out/${NAME}.key"

if [ ! -s "$tmp/${NAME}.crt" ] || [ ! -s "$tmp/${NAME}.key" ]; then
  echo "sync-le-cert: failed to read Caddy certs" >&2
  exit 1
fi

changed=0
if ! cmp -s "$tmp/${NAME}.crt" "$CERTDIR/${NAME}.crt" 2>/dev/null; then
  changed=1
fi
if ! cmp -s "$tmp/${NAME}.key" "$CERTDIR/${NAME}.key" 2>/dev/null; then
  changed=1
fi

if [ "$changed" -eq 0 ]; then
  echo "sync-le-cert: already up to date"
  exit 0
fi

cp "$tmp/${NAME}.crt" "$CERTDIR/${NAME}.crt"
cp "$tmp/${NAME}.key" "$CERTDIR/${NAME}.key"

cd "$COMPOSE_DIR"
docker compose restart mumble
echo "sync-le-cert: installed renewed cert and restarted mumble"
