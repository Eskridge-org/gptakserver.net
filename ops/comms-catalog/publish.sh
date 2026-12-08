#!/bin/sh
# Copy /home/dad/Downloads/local.json to the public Comms catalog.
set -eu
src=/home/dad/Downloads/local.json
test -f "$src"
python3 -c 'import json,sys; p=json.load(open(sys.argv[1])); assert p.get("format")==1 and p.get("sites"), "catalog must be format 1 with sites"' "$src"
cp -f "$src" /tmp/comms-catalog.json
chmod 644 /tmp/comms-catalog.json
cat > /tmp/gptak-publish-comms-catalog.sh << 'EOF'
#!/bin/sh
set -eu
install -d -m 755 /var/www/gptak-comms
install -m 644 /tmp/comms-catalog.json /var/www/gptak-comms/catalog.json
echo OK > /tmp/gptak-publish-comms-catalog.sh.ok
EOF
chmod 755 /tmp/gptak-publish-comms-catalog.sh
python3 /home/dad/atak-plugin-update/host_exec.py /tmp/gptak-publish-comms-catalog.sh
curl -fsS --max-time 20 https://takserver.gptakserver.net/comms/catalog.json -o /tmp/comms-catalog-check.json
cmp /tmp/comms-catalog.json /tmp/comms-catalog-check.json
echo published https://takserver.gptakserver.net/comms/catalog.json
