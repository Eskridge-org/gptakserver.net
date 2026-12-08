#!/bin/bash
# Recreate cloudtak-media-1 on cloudtak_default without host RTSP 18554
# (127.0.0.1:18554 is held by Home Assistant go2rtc this boot).
# Video HTTPS is caddy → 127.0.0.1:9997 (media API), not 18554.
set -eu
log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') recreate-media: $*"; }

IMAGE=$(docker inspect -f '{{.Config.Image}}' cloudtak-media-1)
# env file without printing
ENVFILE=$(mktemp)
docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' cloudtak-media-1 >"$ENVFILE"
trap 'rm -f "$ENVFILE"' EXIT

log "stopping/removing old media container (image=$IMAGE)"
docker stop -t 10 cloudtak-media-1 >/dev/null 2>&1 || true
docker rm cloudtak-media-1 >/dev/null 2>&1 || true

log "creating media on cloudtak_default alias=media"
docker run -d --name cloudtak-media-1 \
  --network cloudtak_default --network-alias media \
  --restart always \
  --env-file "$ENVFILE" \
  --add-host host.docker.internal:host-gateway \
  --add-host takserver.gptakserver.net:68.116.112.215 \
  -p 127.0.0.1:9997:9997 \
  -p 127.0.0.1:18888:8888 \
  -p 11935:1935 \
  -p 18890:8890 \
  "$IMAGE" >/dev/null

sleep 2
docker inspect cloudtak-media-1 --format 'Running={{.State.Running}} Nets={{range $k,$v := .NetworkSettings.Networks}}{{$k}} aliases={{json $v.Aliases}} ip={{$v.IPAddress}}{{end}}'
log "done"
exit 0
