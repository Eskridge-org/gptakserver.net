#!/bin/bash
# Retry CloudTAK media until docker can create containers again.
set -u
if docker inspect -f "{{.State.Running}}" cloudtak-media-1 2>/dev/null | grep -qx true; then
  exit 0
fi
if docker inspect -f "{{.State.Running}}" cloudtak-media 2>/dev/null | grep -qx true; then
  exit 0
fi
cd /home/takwerx/CloudTAK || exit 0
timeout 25 docker compose up -d --no-deps media >/dev/null 2>&1 || true
exit 0
