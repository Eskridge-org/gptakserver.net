#!/bin/bash
# Recreate CloudTAK media on cloudtak_default. Host 18554/tcp is Home Assistant
# go2rtc; CloudTAK RTSP moves to 28554. Video HTTPS stays caddy → 127.0.0.1:9997.
set -eu
log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') bringup-media: $*"; }

CT=/home/takwerx/CloudTAK
ENV="$CT/.env"
[ -d "$CT" ] || { log "missing $CT"; exit 1; }

if [ -f "$ENV" ]; then
  if grep -q '^MEDIA_PORT_RTSP=' "$ENV"; then
    sed -i 's/^MEDIA_PORT_RTSP=.*/MEDIA_PORT_RTSP=28554/' "$ENV"
  else
    echo 'MEDIA_PORT_RTSP=28554' >> "$ENV"
  fi
  log "MEDIA_PORT_RTSP=28554 in .env"
fi

if command -v ufw >/dev/null 2>&1; then
  ufw allow 28554/tcp >/dev/null 2>&1 || true
  ufw allow 28554/udp >/dev/null 2>&1 || true
fi

log "docker compose up -d --no-deps media"
cd "$CT"
docker compose up -d --no-deps media
sleep 3
docker inspect cloudtak-media-1 --format 'Running={{.State.Running}} Nets={{range $k,$v := .NetworkSettings.Networks}}{{$k}} aliases={{json $v.Aliases}} ip={{$v.IPAddress}}; {{else}}NONE{{end}}'
log "done"
exit 0
