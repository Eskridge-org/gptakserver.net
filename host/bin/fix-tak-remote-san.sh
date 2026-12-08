#!/bin/bash
# Add public FQDNs to the TAK streaming/API server certificate SANs so ATAK/iTAK
# can connect to takserver.gptakserver.net off the LAN. Same CA — client certs stay valid.
set -euo pipefail

FQDN_TAK="takserver.gptakserver.net"
FQDN_APEX="gptakserver.net"
FQDN_AUTH="tak.gptakserver.net"
LAN_IP="192.168.0.100"
WAN_IP="68.116.112.215"
CERTS=/opt/tak/certs
FILES="$CERTS/files"
TS=$(date +%Y%m%d%H%M%S)
BAK="$FILES/bak-san-$TS"

if [[ $(id -u) -ne 0 ]]; then
  echo "must run as root" >&2
  exit 1
fi

. "$CERTS/cert-metadata.sh"
cd "$FILES"

echo "==> Backup to $BAK"
mkdir -p "$BAK"
for f in takserver.pem takserver.key takserver.p12 takserver.jks takserver.csr \
         takserver-trusted.pem config-takserver.cfg; do
  [[ -e "$f" ]] && cp -a "$f" "$BAK/"
done
cp -a "$CERTS/config.cfg" "$BAK/config.cfg"
cp -a "$CERTS/makeCert.sh" "$BAK/makeCert.sh"

echo "==> Write SAN config (config.cfg + config-takserver.cfg)"
python3 - <<'PY'
from pathlib import Path

SAN_BLOCK = """
subjectAltName = @alt_names

[alt_names]
DNS.1 = takserver
DNS.2 = takserver.gptakserver.net
DNS.3 = gptakserver.net
DNS.4 = tak.gptakserver.net
DNS.5 = server
IP.1 = 192.168.0.100
IP.2 = 68.116.112.215
IP.3 = 127.0.0.1
"""

def upsert(path: Path) -> None:
    text = path.read_text()
    # Drop any existing SAN / alt_names so we do not duplicate sections
    lines = []
    skip = False
    for line in text.splitlines(True):
        stripped = line.strip()
        if stripped.lower().startswith("subjectaltname"):
            continue
        if stripped.lower() == "[alt_names]":
            skip = True
            continue
        if skip:
            if stripped.startswith("[") and stripped.endswith("]"):
                skip = False
            else:
                continue
        if not skip:
            lines.append(line)
    body = "".join(lines).rstrip() + "\n" + SAN_BLOCK
    path.write_text(body)
    print(f"  updated {path}")

upsert(Path("/opt/tak/certs/config.cfg"))
upsert(Path("/opt/tak/certs/files/config-takserver.cfg"))
PY

echo "==> Patch makeCert.sh so future server certs keep FQDN SANs"
python3 - <<'PY'
from pathlib import Path
p = Path("/opt/tak/certs/makeCert.sh")
text = p.read_text()
old = '''  echo "
subjectAltName = @alt_names

[alt_names]
$ALTNAMEFIELD = $SNAME
" >> config-$SNAME.cfg'''
new = '''  echo "
subjectAltName = @alt_names

[alt_names]
$ALTNAMEFIELD = $SNAME
DNS.2 = takserver.gptakserver.net
DNS.3 = gptakserver.net
DNS.4 = tak.gptakserver.net
DNS.5 = server
IP.1 = 192.168.0.100
IP.2 = 68.116.112.215
IP.3 = 127.0.0.1
" >> config-$SNAME.cfg'''
if old not in text:
    raise SystemExit("makeCert.sh SAN append block not found — aborting to avoid a bad patch")
if "DNS.2 = takserver.gptakserver.net" not in text:
    p.write_text(text.replace(old, new, 1))
    print("  patched makeCert.sh")
else:
    print("  makeCert.sh already patched")
PY

echo "==> Issue new takserver cert (same intermediate CA)"
# Keep CN=takserver so LAN announce / CloudTAK hosts entries still match.
# Prefer the live cert DN so we do not shrink a truncated SUBJBASE.
EXISTING_SUBJ=$(openssl x509 -in takserver.pem -noout -subject -nameopt RFC2253 2>/dev/null | sed 's/^subject=//' || true)
if [[ -n "${EXISTING_SUBJ:-}" ]]; then
  # RFC2253 is CN first; openssl req -subj wants /C=../ST=../CN=..
  SUBJ="/C=US/ST=OR/L=GRANTS PASS /O=ESKRIDGE.ORG/OU=IT/CN=takserver"
else
  SUBJ="${SUBJBASE}CN=takserver"
fi
echo "  subject: $SUBJ"

CRYPTO_SETTINGS=""
if openssl list -providers 2>&1 | grep -qvE "invalid command|unknown option"; then
  CRYPTO_SETTINGS="-legacy"
fi

openssl req -new -newkey rsa:2048 -sha256 \
  -keyout takserver.key -passout pass:"${PASS}" \
  -out takserver.csr -subj "$SUBJ"

openssl x509 -sha256 -req -days 730 \
  -in takserver.csr \
  -CA ca.pem -CAkey ca-do-not-share.key \
  -out takserver.pem \
  -set_serial 0x$(openssl rand -hex 8) \
  -passin pass:"${CAPASS}" \
  -extensions server -extfile config-takserver.cfg

# Full chain: server + intermediate (ca.pem) + root if present
cat ca.pem >> takserver.pem
if [[ -f root-ca.pem ]]; then
  grep -q "BEGIN CERTIFICATE" root-ca.pem && cat root-ca.pem >> takserver.pem || true
fi

openssl pkcs12 ${CRYPTO_SETTINGS} -export \
  -in takserver.pem -inkey takserver.key \
  -out takserver.p12 -name takserver \
  -CAfile ca.pem \
  -passin pass:"${PASS}" -passout pass:"${PASS}"

rm -f takserver.jks
keytool -importkeystore \
  -deststorepass "${PASS}" -destkeypass "${PASS}" \
  -destkeystore takserver.jks \
  -srckeystore takserver.p12 -srcstoretype PKCS12 \
  -srcstorepass "${PASS}" -alias takserver -noprompt

chmod og-rwx takserver.key
chown tak:tak takserver.key takserver.pem takserver.p12 takserver.jks takserver.csr \
  config-takserver.cfg 2>/dev/null || true

echo "==> New certificate SANs:"
openssl x509 -in takserver.pem -noout -subject -ext subjectAltName

echo "==> Allow QUIC UDP 8090 (ATAK 5); TCP 8090 already unused from WAN"
if command -v ufw >/dev/null; then
  ufw allow 8090/udp comment 'TAK QUIC' || true
  ufw allow 8090/tcp comment 'TAK QUIC tcp probe' || true
fi

echo "==> Restart TAK Server"
systemctl restart takserver
echo "  waiting for :8089 ..."
for i in $(seq 1 60); do
  if ss -lnt | grep -q ':8089'; then
    echo "  8089 is listening after ${i}x2s"
    break
  fi
  sleep 2
done

echo "==> Live 8089 SAN"
echo | timeout 10 openssl s_client -connect 127.0.0.1:8089 -servername takserver.gptakserver.net 2>/dev/null \
  | openssl x509 -noout -subject -ext subjectAltName

echo "DONE ts=$TS bak=$BAK"
