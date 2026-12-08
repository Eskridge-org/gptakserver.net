#!/bin/bash
# No host -p mappings: dockerd hangs programming iptables for this container
# (18554 vs go2rtc, leftover compose create). Reach it at 172.24.0.10:9997.
set -eu
log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') run-media: $*"; }

CT=/home/takwerx/CloudTAK
set -a
# shellcheck disable=SC1091
. "$CT/.env"
set +a

NAME="cloudtak-media-$(date +%s)"
log "docker run --name $NAME alias=media (no host ports)"
docker run -d --name "$NAME" \
  --network cloudtak_default --network-alias media \
  --restart always \
  -e "API_URL=http://api:5000" \
  -e "SigningSecret=${SigningSecret}" \
  -e "MEDIAMTX_LOGLEVEL=${MEDIAMTX_LOGLEVEL:-info}" \
  -e "CLOUDTAK_Config_media_url=${CLOUDTAK_Config_media_url}" \
  --add-host host.docker.internal:host-gateway \
  --add-host takserver.gptakserver.net:68.116.112.215 \
  ghcr.io/dfpc-coe/media-infra:v9.7.0

sleep 2
docker inspect "$NAME" --format 'Running={{.State.Running}} Nets={{range $k,$v := .NetworkSettings.Networks}}{{$k}} aliases={{json $v.Aliases}} ip={{$v.IPAddress}}; {{else}}NONE{{end}}'

CF=/etc/caddy/Caddyfile
if grep -q 'reverse_proxy 127.0.0.1:9997' "$CF"; then
  cp -a "$CF" "$CF.bak-media-172-24-0-10"
  sed -i 's/reverse_proxy 127.0.0.1:9997/reverse_proxy 172.24.0.10:9997/g' "$CF"
  systemctl reload caddy
  log "caddy video.gptakserver.net -> 172.24.0.10:9997"
fi
log "done"
exit 0
