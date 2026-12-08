#!/bin/bash
# Publish ATAK-Maps from GitHub onto GPTAK.
# Usage:
#   ./push.sh
#   ./push.sh --check
#   ./push.sh --tag v1.8.0
set -euo pipefail
cd "$(dirname "$0")"
exec python3 ./sync_atak_maps.py "$@"
