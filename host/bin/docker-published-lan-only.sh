#!/bin/bash
# Docker published ports skip UFW. Keep the house services that are also
# reached through Caddy on the LAN, and drop them from the public internet.
# Mumble (64738) stays open on purpose.
set -u

if [ "$(id -u)" -ne 0 ]; then
  echo "Run: sudo /home/dad/bin/docker-published-lan-only.sh"
  exit 1
fi

for _ in $(seq 1 30); do
  iptables -L DOCKER-USER >/dev/null 2>&1 && break
  sleep 1
done
iptables -L DOCKER-USER >/dev/null 2>&1 || exit 0

iptables -N tak-lan-only 2>/dev/null || true
iptables -F tak-lan-only
iptables -A tak-lan-only -s 192.168.0.0/24 -j RETURN
iptables -A tak-lan-only -s 127.0.0.0/8 -j RETURN
iptables -A tak-lan-only -s 172.16.0.0/12 -j RETURN
iptables -A tak-lan-only -j DROP

# Nextcloud AIO admin, Gluetun API, Jellyfin direct, Nextcloud Apache direct.
# Caddy on 443 reaches the local ones. LAN clients still can.
for port in 8081 9091 8096 11000; do
  while iptables -D DOCKER-USER -p tcp -m conntrack --ctstate NEW \
      -m conntrack --ctorigdstport "$port" -j tak-lan-only 2>/dev/null; do
    :
  done
  iptables -I DOCKER-USER 1 -p tcp -m conntrack --ctstate NEW \
    -m conntrack --ctorigdstport "$port" -j tak-lan-only
done

# Node-RED has no editor password. Other containers on the default bridge
# must not open port 1880. Host Caddy uses docker-proxy, which does not
# cross docker0-to-docker0 forwarding.
if ! iptables -C DOCKER-USER -i docker0 -o docker0 -p tcp --dport 1880 -j DROP 2>/dev/null; then
  iptables -I DOCKER-USER 1 -i docker0 -o docker0 -p tcp --dport 1880 -j DROP
fi

if ip6tables -L DOCKER-USER >/dev/null 2>&1; then
  ip6tables -N tak-lan-only6 2>/dev/null || true
  ip6tables -F tak-lan-only6
  ip6tables -A tak-lan-only6 -s ::1/128 -j RETURN
  ip6tables -A tak-lan-only6 -s fe80::/10 -j RETURN
  ip6tables -A tak-lan-only6 -s fc00::/7 -j RETURN
  ip6tables -A tak-lan-only6 -j DROP
  for port in 8081 9091 8096 11000; do
    while ip6tables -D DOCKER-USER -p tcp -m conntrack --ctstate NEW \
        -m conntrack --ctorigdstport "$port" -j tak-lan-only6 2>/dev/null; do
      :
    done
    ip6tables -I DOCKER-USER 1 -p tcp -m conntrack --ctstate NEW \
      -m conntrack --ctorigdstport "$port" -j tak-lan-only6
  done
fi
