#!/bin/bash
set -eu
cd /home/takwerx/CloudTAK
timeout 90 docker compose up -d --no-deps media
docker ps -a --filter name=media --format "{{.Names}} {{.Status}}"
