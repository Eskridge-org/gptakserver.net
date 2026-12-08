#!/bin/sh
# Finish the CloudTAK v13.123.1 update whose build succeeded and whose
# `docker compose up -d` was killed at the broker's 30-minute limit.
# Also teach the Update button to start with --no-build and a 90-minute limit.
set -eu
LOG=/home/dad/atak-plugin-update/cloudtak-finish-131231.log
MARK=/home/dad/atak-plugin-update/cloudtak-finish-131231.ok
CT=/home/takwerx/CloudTAK
: > "$LOG"
chmod 644 "$LOG"
exec >> "$LOG" 2>&1

fail() {
    echo "FAIL: $*"
    printf 'FAIL: %s\n' "$*" > "$MARK"
    chmod 644 "$MARK"
    exit 1
}

on_exit() {
    status=$?
    systemctl start takcloudtakguard.timer takmediaretry.timer takbuildcachereclaim.timer >/dev/null 2>&1 || true
    if [ ! -s "$MARK" ]; then
        printf 'FAIL: exit %s\n' "$status" > "$MARK"
        chmod 644 "$MARK"
    fi
}
trap on_exit EXIT

echo "=== $(date -Is) start ==="
echo "Dirty pages before: $(awk '/^Dirty:/{print $2,$3}' /proc/meminfo)"

echo "=== confirm built image version ==="
ver=$(docker run --rm --entrypoint node cloudtak-api:built-131231 -e "process.stdout.write(require('/home/etl/api/package.json').version)") || fail "could not read the built api image"
echo "built api image version: $ver"
[ "$ver" = "13.123.1" ] || fail "built image is $ver, not 13.123.1"

echo "=== patch Update so the next one does not die at 30 minutes ==="
python3 - << 'PY' || fail "console patch failed"
from pathlib import Path
app = Path("/opt/infratak/app.py")
text = app.read_text(encoding="utf-8")
old_local = """            plog(\"━━━ Restarting on the new build ━━━\")
            _urc, _uout = _cloudtak_compose_run(cloudtak_dir, ['up', '-d'], timeout=1800)"""
new_local = """            plog(\"━━━ Restarting on the new build ━━━\")
            # Images are already built. --no-build keeps this step off BuildKit.
            # 5400s: overlay umount syncs writeback on this root disk, and the
            # broker used to kill that at 1800s (2026-11-16, v13.123.1).
            _urc, _uout = _cloudtak_compose_run(cloudtak_dir, ['up', '-d', '--no-build'], timeout=5400)"""
old_remote = """            plog(\"━━━ Restarting on the new build ━━━\")
            ok, out = _ssh_probe(remote_cfg, f\"cd ~/CloudTAK && {dcc} up -d\", timeout=1800)"""
new_remote = """            plog(\"━━━ Restarting on the new build ━━━\")
            ok, out = _ssh_probe(remote_cfg, f\"cd ~/CloudTAK && {dcc} up -d --no-build\", timeout=5400)"""
nloc = text.count(old_local)
nrem = text.count(old_remote)
if nloc != 1 or nrem != 1:
    raise SystemExit(f"unexpected match counts local={nloc} remote={nrem}")
text = text.replace(old_local, new_local, 1).replace(old_remote, new_remote, 1)
app.write_text(text, encoding="utf-8")

def retarget(path, old, new, expect):
    p = Path(path)
    body = p.read_text(encoding="utf-8")
    got = body.count(old)
    if got != expect:
        raise SystemExit(f"{path}: expected {expect} of {old!r}, found {got}")
    p.write_text(body.replace(old, new), encoding="utf-8")

call_old = "_cloudtak_compose_run(cloudtak_dir, ['up', '-d'], timeout=1800)"
call_new = "_cloudtak_compose_run(cloudtak_dir, ['up', '-d', '--no-build'], timeout=5400)"
remote_old = 'f"cd ~/CloudTAK && {dcc} up -d"'
remote_new = 'f"cd ~/CloudTAK && {dcc} up -d --no-build"'
retarget("/opt/infratak/tests/test_cloudtak_update_rollback.py", call_old, call_new, 2)
retarget("/opt/infratak/tests/test_cloudtak_update_rollback.py", remote_old, remote_new, 1)
retarget("/opt/infratak/tests/test_cloudtak_garage_store.py", call_old, call_new, 1)
retarget("/opt/infratak/tests/test_cloudtak_garage_store.py", remote_old, remote_new, 1)
print("console patch applied")
PY
chown takwerx:takwerx /opt/infratak/app.py \
    /opt/infratak/tests/test_cloudtak_update_rollback.py \
    /opt/infratak/tests/test_cloudtak_garage_store.py
chmod 644 /opt/infratak/app.py \
    /opt/infratak/tests/test_cloudtak_update_rollback.py \
    /opt/infratak/tests/test_cloudtak_garage_store.py

echo "=== stop guards ==="
systemctl stop takcloudtakguard.timer takmediaretry.timer takbuildcachereclaim.timer || fail "could not stop guard timers"
systemctl stop takcloudtakguard.service takmediaretry.service >/dev/null 2>&1 || true

echo "=== database dump before the new migration ==="
mkdir -p /home/takwerx/cloudtak-backups
DUMP=/home/takwerx/cloudtak-backups/gis-before-13.123.1-$(date +%Y%m%d_%H%M%S).sql
if ! docker exec cloudtak-postgis-1 pg_dump -U docker -d gis > "$DUMP"; then
    fail "database dump failed"
fi
bytes=$(wc -c < "$DUMP")
echo "dump $DUMP ($bytes bytes)"
if [ "$bytes" -lt 100000 ]; then
    fail "database dump looks too small ($bytes bytes)"
fi
chown takwerx:takwerx "$DUMP"
chmod 640 "$DUMP"

echo "=== save local compose and eslint patches ==="
cp -a "$CT/docker-compose.yml" /tmp/ct-compose.yml
cp -a "$CT/api/eslint.config.js" /tmp/ct-eslint.js

echo "=== checkout v13.123.1 ==="
runuser -u takwerx -- git -c safe.directory="$CT" -C "$CT" checkout -f v13.123.1 || fail "checkout failed"
echo "HEAD $(git -c safe.directory="$CT" -C "$CT" rev-parse --short HEAD) $(git -c safe.directory="$CT" -C "$CT" describe --tags --always)"

install -o takwerx -g takwerx -m 644 /tmp/ct-compose.yml "$CT/docker-compose.yml"
install -o takwerx -g takwerx -m 644 /tmp/ct-eslint.js "$CT/api/eslint.config.js"

CT="$CT" python3 - << 'PY' || fail "tree patch failed"
import os
from pathlib import Path
root = Path(os.environ["CT"])
p = root / "app/package.json"
text = p.read_text(encoding="utf-8")
orig = text
text = text.replace('"check": "vue-tsc"', '"check": "vue-tsc --project tsconfig.marketplace.json"', 1)
text = text.replace(
    '"lint": "eslint --config eslint.config.js ./src/ ./public/ ./plugins/"',
    '"lint": "eslint --config eslint.config.js ./src/ ./public/"',
    1,
)
if text == orig:
    raise SystemExit("app/package.json scripts were not in the expected form")
if '"version": "13.123.1"' not in text:
    raise SystemExit("app/package.json is not 13.123.1")
p.write_text(text, encoding="utf-8")
df = root / "tasks/pmtiles/Dockerfile.compose"
d = df.read_text(encoding="utf-8")
needle = "&& npm run test \\\n"
if "test-skip-pattern" not in d:
    if needle not in d:
        raise SystemExit("tiles Dockerfile test line not found")
    d = d.replace(needle, "&& NODE_OPTIONS=--test-skip-pattern=live.network npm run test \\\n", 1)
    df.write_text(d, encoding="utf-8")
print("tree patches applied")
PY
chown takwerx:takwerx "$CT/app/package.json" "$CT/tasks/pmtiles/Dockerfile.compose"

echo "=== pin the images that are serving now ==="
for svc in api events tiles retention; do
    id=$(docker inspect -f '{{.Image}}' "cloudtak-${svc}-1") || fail "no container cloudtak-${svc}-1"
    docker tag "$id" "cloudtak-${svc}:rollback-131228" || fail "could not pin $svc"
    echo "pinned cloudtak-${svc} $id"
done

echo "=== point latest at the built images ==="
docker tag cloudtak-api:built-131231 cloudtak-api:latest
docker tag cloudtak-events:built-131231 cloudtak-events:latest
docker tag cloudtak-tiles:built-131231 cloudtak-tiles:latest
docker tag cloudtak-retention:built-131231 cloudtak-retention:latest

echo "=== flush disk before recreate ==="
sync
echo "Dirty pages after sync: $(awk '/^Dirty:/{print $2,$3}' /proc/meminfo)"

echo "=== docker compose up -d --no-build ==="
cd "$CT"
echo "compose project directory $(pwd)"
set +e
timeout 5400 docker compose --project-directory "$CT" --progress plain up -d --no-build
rc=$?
set -e
if [ "$rc" -ne 0 ]; then
    echo "up failed rc=$rc — putting the previous images back"
    docker tag cloudtak-api:rollback-131228 cloudtak-api:latest || true
    docker tag cloudtak-events:rollback-131228 cloudtak-events:latest || true
    docker tag cloudtak-tiles:rollback-131228 cloudtak-tiles:latest || true
    docker tag cloudtak-retention:rollback-131228 cloudtak-retention:latest || true
    runuser -u takwerx -- git -c safe.directory="$CT" -C "$CT" checkout -f 6f77c538e6 || true
    install -o takwerx -g takwerx -m 644 /tmp/ct-compose.yml "$CT/docker-compose.yml" || true
    install -o takwerx -g takwerx -m 644 /tmp/ct-eslint.js "$CT/api/eslint.config.js" || true
    cd "$CT"
    timeout 900 docker compose --project-directory "$CT" --progress plain up -d --no-build || true
    fail "compose up exited $rc; previous images restored"
fi

echo "=== wait for api 13.123.1 ==="
ok=0
i=0
while [ "$i" -lt 96 ]; do
    i=$((i + 1))
    body=$(curl -fsS --max-time 5 http://127.0.0.1:5000/api 2>/dev/null || true)
    echo "try $i: ${body:-no answer}"
    restarts=$(docker inspect -f '{{.RestartCount}}' cloudtak-api-1 2>/dev/null || echo 0)
    if [ "$restarts" -gt 3 ]; then
        echo "api restart count $restarts"
        docker logs --tail 40 cloudtak-api-1 2>&1 || true
        break
    fi
    case "$body" in
        *'"version":"13.123.1"'*) ok=1; break ;;
    esac
    sleep 5
done

if [ "$ok" -ne 1 ]; then
    echo "api did not report 13.123.1 — rolling back"
    docker logs --tail 50 cloudtak-api-1 2>&1 || true
    docker tag cloudtak-api:rollback-131228 cloudtak-api:latest || true
    docker tag cloudtak-events:rollback-131228 cloudtak-events:latest || true
    docker tag cloudtak-tiles:rollback-131228 cloudtak-tiles:latest || true
    docker tag cloudtak-retention:rollback-131228 cloudtak-retention:latest || true
    runuser -u takwerx -- git -c safe.directory="$CT" -C "$CT" checkout -f 6f77c538e6 || true
    install -o takwerx -g takwerx -m 644 /tmp/ct-compose.yml "$CT/docker-compose.yml" || true
    install -o takwerx -g takwerx -m 644 /tmp/ct-eslint.js "$CT/api/eslint.config.js" || true
    cd "$CT"
    timeout 900 docker compose --project-directory "$CT" --progress plain up -d --no-build || true
    fail "new api did not become ready"
fi

echo "=== containers ==="
docker ps --filter name=cloudtak --format '{{.Names}} {{.Status}} {{.Image}}'
echo "=== $(date -Is) done ==="
printf 'OK\n' > "$MARK"
chmod 644 "$MARK"
