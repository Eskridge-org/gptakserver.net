#!/bin/bash
# Publish one FAA airport weathercam still as H.264 to local MediaMTX (runOnDemand).
# Stills typically refresh every ~8–10 minutes; we re-fetch every 30s.
set -euo pipefail

ID="${1:-${G1:-}}"
if [[ -z "$ID" || ! "$ID" =~ ^[0-9]+$ ]]; then
  echo "usage: stream-airportcams.sh <cameraId>" >&2
  exit 1
fi

SRC="http://127.0.0.1:1880/airportcams/${ID}/latest.jpg"
PORT="${RTSP_PORT:-8554}"
DEST_PATH="${MTX_PATH:-airportcams/${ID}}"
DEST="rtsp://127.0.0.1:${PORT}/${DEST_PATH}"
WORKDIR="/tmp/ac-mtx-${ID}-$(id -u)"
mkdir -p "$WORKDIR"
JPG="$WORKDIR/frame.jpg"
LIST="$WORKDIR/list.concat"

refresh() {
  if curl -fsS --max-time 8 -o "$JPG.part" "$SRC" && [[ -s "$JPG.part" ]]; then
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
  echo "stream-airportcams $ID: no snapshot from $SRC" >&2
  exit 1
fi

cat > "$LIST" <<LIST
ffconcat version 1.0
file '$JPG'
duration 2
file '$JPG'
LIST

cleanup() { kill 0 2>/dev/null || true; }
trap cleanup EXIT

(
  while true; do
    sleep 30
    refresh || true
  done
) &

ffmpeg -hide_banner -loglevel error \
  -re -f concat -safe 0 -stream_loop -1 -i "$LIST" \
  -an \
  -vf "scale=1280:-2:flags=fast_bilinear" \
  -c:v libx264 -preset ultrafast -tune stillimage -pix_fmt yuv420p \
  -threads 2 -r 2 -g 4 -bf 0 \
  -f rtsp -rtsp_transport tcp \
  "$DEST"
