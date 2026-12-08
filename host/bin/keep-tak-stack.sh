#!/bin/bash
# Backup keep-alive. Guard Dog post-start/nodered-watch now start standalone
# Node-RED. CloudTAK media SOP RTSP is 18554 on LAN+WAN (loopback is HA go2rtc).
set -euo pipefail
LOG=/tmp/keep-tak-stack.log
ts() { date -u '+%Y-%m-%dT%H:%M:%SZ'; }
log() { echo "$(ts) $*" >>"$LOG"; }

if docker inspect nodered >/dev/null 2>&1; then
  st=$(docker inspect -f '{{.State.Status}}' nodered 2>/dev/null || echo missing)
  if [ "$st" != "running" ]; then
    log "nodered status=$st — starting"
    docker start nodered >>"$LOG" 2>&1 || log "nodered start failed"
  fi
fi

recreate_media_18554() {
  log "recreating cloudtak-media-1 with SOP RTSP 18554 on LAN/WAN"
  local tmp
  tmp=$(mktemp)
  docker inspect cloudtak-media-1 >"$tmp" 2>/dev/null || { log "inspect failed"; rm -f "$tmp"; return 1; }
  python3 - "$tmp" >>"$LOG" 2>&1 <<'PY'
import json, sys, subprocess
insp = json.load(open(sys.argv[1]))
env = insp["Config"]["Env"]
labels = insp["Config"]["Labels"]
image = insp["Config"]["Image"]
extra_hosts = insp["HostConfig"].get("ExtraHosts") or []
st = insp["State"]["Status"]
if st in ("created", "exited"):
    subprocess.check_call(["docker", "rm", "cloudtak-media-1"])
else:
    raise SystemExit(f"refusing to rm media in state {st}")
cmd = [
    "docker", "create",
    "--name", "cloudtak-media-1",
    "--restart", "always",
    "--network", "cloudtak_default",
    "--entrypoint", "/start",
    "--log-opt", "max-size=50m",
    "--log-opt", "max-file=3",
    "-p", "11935:1935",
    "-p", "192.168.0.100:18554:8554",
    "-p", "68.116.112.215:18554:8554",
    "-p", "127.0.0.1:18888:8888",
    "-p", "18890:8890",
    "-p", "127.0.0.1:9997:9997",
]
for eh in extra_hosts:
    cmd += ["--add-host", eh]
for e in env:
    cmd += ["-e", e]
for k, v in labels.items():
    cmd += ["--label", f"{k}={v}"]
cmd.append(image)
subprocess.check_call(cmd)
subprocess.check_call(["docker", "start", "cloudtak-media-1"])
print("media recreated on 18554 LAN/WAN")
PY
  rm -f "$tmp"
}

if docker inspect cloudtak-media-1 >/dev/null 2>&1; then
  st=$(docker inspect -f '{{.State.Status}}' cloudtak-media-1 2>/dev/null || echo missing)
  if [ "$st" != "running" ]; then
    log "cloudtak-media-1 status=$st — starting"
    if ! docker start cloudtak-media-1 >>"$LOG" 2>&1; then
      recreate_media_18554 || log "media recreate failed"
    fi
  fi
fi
