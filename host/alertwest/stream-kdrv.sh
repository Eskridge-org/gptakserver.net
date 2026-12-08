#!/bin/bash
# Restream one KDRV / NewsWatch 12 weather cam into local MediaMTX (runOnDemand).
# The station page embeds a Videstra player. When that player is live, publish
# its HLS. When Videstra returns 404, the page shows an ftp2.kdrv.com still
# instead — publish that still so the camera does not sit at "not ready".
set -euo pipefail

ID="${1:-${G1:-}}"
if [[ -z "$ID" || ! "$ID" =~ ^[a-z0-9-]+$ ]]; then
  echo "usage: stream-kdrv.sh <slug>" >&2
  exit 1
fi

PAGE="https://www.kdrv.com/weather/maps-cams/${ID}/"
PORT="${RTSP_PORT:-8554}"
DEST_PATH="${MTX_PATH:-kdrv/${ID}}"
DEST="rtsp://127.0.0.1:${PORT}/${DEST_PATH}"
UA="infra-TAK-kdrv/1.0 (Grants Pass TAK)"
SNAP_DIR="/opt/tak-alertwest/kdrv-snaps"
SNAP="$SNAP_DIR/${ID}.jpg"
WORKDIR="/tmp/kdrv-mtx-${ID}-$(id -u)"

html="$(curl -fsS --max-time 20 -A "$UA" -e 'https://www.kdrv.com/weather/maps-cams/' "$PAGE")"
meta="$(printf '%s' "$html" | python3 -c '
import re, sys
html = sys.stdin.read()
cam_id = token = still = ""
m = re.search(r"plyamb2\.videstra\.live[^\"'\''<\s]*", html, re.I)
if m:
    iframe = m.group(0).replace("&amp;", "&")
    idm = re.search(r"[?&]id=([0-9a-f-]{36})", iframe, re.I)
    tm = re.search(r"[?&]token=([A-Za-z0-9_-]+)", iframe)
    if idm and tm:
        cam_id, token = idm.group(1), tm.group(1)
# The still that replaces a dead player sits just after that player.
# An earlier tncms-block in the page header is unrelated.
anchor = html.lower().find("plyamb2.videstra")
window = html[anchor:] if anchor >= 0 else html
window = re.sub(r"<!--.*?-->", "", window.split("tncms-block", 1)[0], flags=re.S)
sm = re.search(r"https://ftp2\.kdrv\.com/[A-Za-z0-9._-]+\.jpg", window)
if sm:
    still = sm.group(0)
print("CAM_ID=" + cam_id)
print("TOKEN="REDACTED"STILL=" + still)
')"

CAM_ID="$(printf '%s\n' "$meta" | sed -n 's/^CAM_ID=//p')"
TOKEN="REDACTED"$meta" | sed -n 's/^TOKEN=//p')"
STILL="$(printf '%s\n' "$meta" | sed -n 's/^STILL=//p')"

HLS=""
if [[ -n "$CAM_ID" && -n "$TOKEN" ]]; then
  HLS="https://svramb2.videstra.live/hls_output/${CAM_ID}_${TOKEN}/index.m3u8"
fi

live=0
if [[ -n "$HLS" ]] && curl -fsS --max-time 8 -o /dev/null -A "$UA" -e 'https://www.kdrv.com/' "$HLS"; then
  live=1
fi

mkdir -p "$WORKDIR"
cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT

if [[ "$live" == 1 ]]; then
  mkdir -p "$SNAP_DIR" 2>/dev/null || true
  ffmpeg -hide_banner -loglevel fatal -y \
    -user_agent "$UA" -headers $'Referer: https://www.kdrv.com/\r\n' \
    -i "$HLS" -frames:v 1 -q:v 5 "$SNAP" >/dev/null 2>&1 || true
  exec ffmpeg -hide_banner -loglevel fatal \
    -user_agent "$UA" -headers $'Referer: https://www.kdrv.com/\r\n' \
    -fflags +genpts+discardcorrupt -i "$HLS" \
    -an \
    -c:v libx264 -preset ultrafast -tune zerolatency -pix_fmt yuv420p \
    -threads 2 -g 48 -bf 0 \
    -f rtsp -rtsp_transport tcp \
    "$DEST"
fi

if [[ -z "$STILL" ]]; then
  echo "stream-kdrv $ID: no live Videstra playlist and no station still" >&2
  exit 1
fi

echo "stream-kdrv $ID: Videstra playlist unavailable, publishing still $STILL" >&2
JPG="$WORKDIR/frame.jpg"

refresh() {
  if curl -fsS --max-time 10 -A "$UA" -o "$JPG.part" "$STILL" && [[ -s "$JPG.part" ]]; then
    local magic
    magic=$(head -c 2 "$JPG.part" | od -An -tx1 | tr -d ' \n')
    if [[ "$magic" == "ffd8" ]]; then
      mv -f "$JPG.part" "$JPG"
      return 0
    fi
  fi
  return 1
}

for _ in 1 2 3 4 5 6 7 8; do
  refresh && break
  sleep 1
done
if [[ ! -s "$JPG" ]]; then
  echo "stream-kdrv $ID: no JPEG from $STILL" >&2
  exit 1
fi

LIST="$WORKDIR/list.concat"
cat > "$LIST" <<LIST
ffconcat version 1.0
file '$JPG'
duration 2
file '$JPG'
LIST

(
  while true; do
    sleep 20
    refresh || true
  done
) &

ffmpeg -hide_banner -loglevel fatal \
  -re -f concat -safe 0 -stream_loop -1 -i "$LIST" \
  -an \
  -vf "scale=1280:-2:flags=fast_bilinear" \
  -c:v libx264 -preset ultrafast -tune stillimage -pix_fmt yuv420p \
  -threads 2 -r 2 -g 4 -bf 0 \
  -f rtsp -rtsp_transport tcp \
  "$DEST"
