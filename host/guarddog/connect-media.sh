#!/bin/bash
set -x
ss -lntp | grep -E '18554|11935|18888|18890' || true
for port in 18554 11935 18888 18890 9997; do
  fuser -k "${port}/tcp" 2>/dev/null || true
done
sleep 1
ss -lnt | grep -E '18554|11935' || echo ports_free
docker network disconnect cloudtak_default cloudtak-media-1 2>/dev/null || true
docker network connect --alias media cloudtak_default cloudtak-media-1
echo connect_rc=$?
docker inspect cloudtak-media-1 --format 'Nets={{range $k,$v := .NetworkSettings.Networks}}{{$k}} ip={{$v.IPAddress}}; {{else}}NONE{{end}}'
