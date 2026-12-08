# gptakserver.net

Sanitized backup of the Grants Pass TAK stack running at
[gptakserver.net](https://gptakserver.net). The repository shows how the
services are wired: compose files, Caddy, firewall rules, Guard Dog, and the
host scripts that start and pause the stack.

Passwords, API tokens, private keys, and certificates are removed. Personal
account names and contact addresses are removed the same way. Look for the
literal `REDACTED` where a secret or a personal name used to be. The four
file-auth people are `redacted-user-1` through `redacted-user-4`. Service
account names that name a feed, a database role, or a path stay in place so
the wiring stays readable. Put a new value there before using a file to
rebuild a service. This tree is not a bootable copy of the server. Upstream
application source is not vendored; the running git revisions are recorded
in `VERSIONS.txt`.

## What is included

- TAK Server config from `/opt/tak` (`CoreConfig.xml`, the file-user list with
  password hashes removed, `setenv.sh`, the SysV init script, and the systemd
  drop-ins).
- Caddy site blocks for the TAK hostnames, plus the loopback proxy snippets.
- UFW user rules for the TAK, web, Mumble, and media ports.
- Guard Dog scripts and timers under `host/guarddog` and `host/systemd`.
- Authentik, CloudTAK, TAK Portal, Mumble, Node-RED, and MediaMTX runtime
  files. Environment files are `.env.example` copies with secret values removed.
- Node-RED flows, split by tab under `services/nodered/flows/`. The separate
  credentials file is not included. `services/nodered/rebuild-flows.py` joins
  the tabs back into one `flows.json` for import.
- The public site source in `public-site`, without mission-package archives.
- Plugin, map, and comms catalog publish scripts in `ops`.

## What is not included

- Private keys, PKCS#12 bundles, Java keystores, and TLS certificates. Issue
  new ones. Do not copy `/opt/tak/certs` into this repo.
- Database volumes and dumps for TAK, Authentik, CloudTAK, and TAK Portal.
- Home Assistant, Nextcloud, Jellyfin, Jellyseerr, Transmission, and the VPN
  client. Those share the machine and are outside this backup. Their Caddy
  blocks and the Home Assistant firewall allow were removed from the copies here.
- The CloudTAK, TAK Portal, and infra-TAK source trees. Check out the revisions
  in `VERSIONS.txt` from their upstream remotes, then reapply the local diffs
  in this repo.

## Running versions

Recorded when this backup was taken. See `VERSIONS.txt` for the exact commands.

| Piece | Version |
| --- | --- |
| TAK Server | 5.8-RELEASE105, OpenJDK 17 |
| PostgreSQL for TAK | 18.7 |
| infra-TAK | v10.4.13-alpha |
| CloudTAK | v14.5.2 |
| TAK Portal | 2.1.6 |
| Authentik | 2026.8.5, LDAP outpost on the same tag |
| Node-RED | 5.0.10 |
| Caddy | 2.11.9 |
| CloudTAK media | media-infra v9.15.1, Garage v2.4.1, PostGIS 17 |

## How the pieces connect

TAK Server is a native install, not a container. Streaming is TCP 8089, the
Marti API is TCP 8443, certificate enrollment is TCP 8446, and QUIC is UDP
8090. Clients use `takserver.gptakserver.net`. The web map is CloudTAK at
`map.gptakserver.net`.

Authentik at `tak.gptakserver.net` is the directory. TAK binds to its LDAP
outpost on `127.0.0.1:389`. TAK Portal (`takportal.gptakserver.net`) and
CloudTAK sit on loopback and are published by Caddy. Node-RED
(`nodered.gptakserver.net`) feeds cameras, alerts, and beacons. Mumble listens
on 64738. MediaMTX and the CloudTAK media container serve video.

Guard Dog timers watch ports, the database, and the companion containers.
`host/bin/pause-tak-stack.sh` and `resume-tak-stack.sh` stop and start the TAK
services without stopping the rest of the house.

`SOURCES.tsv` lists the live path each file was copied from.
