#!/bin/bash
# Reattach cloudtak-media-1 to cloudtak_default. A stale docker-proxy can hold
# 127.0.0.1:18554 after the container loses its network namespace.
set -u
log() { echo "$(date -u '+%Y-%m-%dT%H:%M:%SZ') heal-media: $*"; logger -t takguard-boot "heal-media: $*" 2>/dev/null || true; }

# Kill leftover docker-proxy for media ports
for port in 18554 11935 18888 18890 9997; do
  pids=$(ss -lntp "sport = :$port" 2>/dev/null | sed -n 's/.*pid=\([0-9]*\).*/\1/p' | sort -u)
  for pid in $pids; do
    cmd=$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)
    case "$cmd" in
      *docker-proxy*)
        log "killing stale docker-proxy pid=$pid port=$port"
        kill "$pid" 2>/dev/null || true
        ;;
    esac
  done
done
sleep 1

if ! docker inspect cloudtak-media-1 >/dev/null 2>&1; then
  log "cloudtak-media-1 missing"
  exit 0
fi

# Ensure it is running
if [ "$(docker inspect -f '{{.State.Running}}' cloudtak-media-1)" != true ]; then
  docker start cloudtak-media-1 >/dev/null
  log "started cloudtak-media-1"
  sleep 2
fi

nets=$(docker inspect -f '{{range $k,$v := .NetworkSettings.Networks}}{{$k}} {{end}}' cloudtak-media-1)
case "$nets" in
  *cloudtak_default*)
    log "already on cloudtak_default ($nets)"
    ;;
  *)
    docker network connect --alias media cloudtak_default cloudtak-media-1
    log "connected cloudtak-media-1 to cloudtak_default alias=media"
    ;;
esac
exit 0
