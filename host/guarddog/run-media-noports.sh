#!/bin/bash
set -eu
cd /home/takwerx/CloudTAK
set -a
. ./.env
set +a
NAME=cloudtak-media
timeout 15 docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" \
  --network cloudtak_default --network-alias media \
  --restart always \
  -e API_URL=http://api:5000 \
  -e SigningSecret="REDACTED" \
  -e MEDIAMTX_LOGLEVEL="${MEDIAMTX_LOGLEVEL:-info}" \
  -e CLOUDTAK_Config_media_url="$CLOUDTAK_Config_media_url" \
  --add-host host.docker.internal:host-gateway \
  --add-host takserver.gptakserver.net:68.116.112.215 \
  ghcr.io/dfpc-coe/media-infra:v9.7.0
docker inspect "$NAME" --format "Running={{.State.Running}} IP={{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}} aliases={{range .NetworkSettings.Networks}}{{json .Aliases}}{{end}}"
IP=$(docker inspect -f "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}" "$NAME")
echo "$IP" > /opt/tak-guarddog/cloudtak-media.ip
CF=/etc/caddy/Caddyfile
cp -a "$CF" "$CF.bak-media-ip"
sed -i -E "s/reverse_proxy 127\\.0\\.0\\.1:9997/reverse_proxy ${IP}:9997/g" "$CF"
sed -i -E "s/reverse_proxy 172\\.24\\.0\\.[0-9]+:9997/reverse_proxy ${IP}:9997/g" "$CF"
systemctl reload caddy || true
echo CADDY_TO=$IP
