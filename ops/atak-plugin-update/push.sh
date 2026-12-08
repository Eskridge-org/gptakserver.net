#!/bin/bash
# Push a GitHub release APK onto the GPTAK ATAK plugin update server.
# Usage:
#   ./push.sh                         # anything newer than last sync
#   ./push.sh --check                 # list latest GitHub tags only
#   ./push.sh --source htcommander --tag v0.1.68
#   ./push.sh --source tak-uv-pro --tag v2.0.19
set -euo pipefail
cd "$(dirname "$0")"
exec ./venv/bin/python ./sync_github_plugins.py "$@"
