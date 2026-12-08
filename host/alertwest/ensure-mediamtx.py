#!/usr/bin/env python3
"""Ensure MediaMTX has on-demand camera paths + anonymous read."""
import json
import urllib.error
import urllib.parse
import urllib.request

API = "http://127.0.0.1:9898"
CADDY_ADMIN = "http://127.0.0.1:2019"
PUBLIC_CADDY_PATHS = [
    "/ipaws/alerts.kml",
    "/icons/ipaws/*",
    "/outages/*",
    "/alertwest/*",
    "/towerview/*",
    "/tripcheck/*",
    "/roxyann/*",
    "/airportcams/*",
    "/kdrv/*",
]
PATHS = [
    (r"~^alertwest/([0-9]+)$", "/opt/tak-alertwest/stream-cam.sh $G1"),
    (r"~^towerview/([a-z0-9-]+)$", "/opt/tak-alertwest/stream-towerview.sh $G1"),
    (r"~^tripcheck/([0-9]+)$", "/opt/tak-alertwest/stream-tripcheck.sh $G1"),
    (r"~^roxyann/(ptz|medford)$", "/opt/tak-alertwest/stream-roxyann.sh $G1"),
    (r"~^airportcams/([0-9]+)$", "/opt/tak-alertwest/stream-airportcams.sh $G1"),
    (r"~^kdrv/([a-z0-9-]+)$", "/opt/tak-alertwest/stream-kdrv.sh $G1"),
]
PULL_PATHS = [
    (
        "roxyann/live",
        "https://roxyannpeak.com/streams/roxy/tower1/1080p.m3u8",
    ),
]
ANON_READ = (
    "~^alertwest",
    "~^towerview",
    "~^tripcheck",
    "~^roxyann",
    "~^airportcams",
    "~^kdrv",
)


def req(method, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(
        API + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(r, timeout=8) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"raw": raw.decode("utf-8", "replace")[:300]}
        return e.code, parsed


def upsert_path(name, path_body, names):
    if name in names:
        quoted = urllib.parse.quote(name, safe="")
        st, body = req("POST", "/v3/config/paths/patch/" + quoted, path_body)
        if st >= 400:
            st, body = req("POST", "/v3/config/paths/replace/" + name, path_body)
        action = "patched" if st < 400 else "patch-failed"
        print("path", name, action, st, body)
        if st >= 400:
            raise SystemExit(1)
    else:
        st, body = req("POST", "/v3/config/paths/add/" + urllib.parse.quote(name, safe=""), path_body)
        if st >= 400:
            st, body = req("POST", "/v3/config/paths/add/" + name, path_body)
        print("path add", name, st, body)
        if st >= 400:
            raise SystemExit(1)


def ensure_caddy_public():
    """Keep camera stills/KML off Authentik so ATAK can fetch them.

    infra-TAK Caddyfile regen only publishes /ipaws and /outages as public.
    Live-patch the nodered matcher; the 5-minute cron re-applies after regen.
    """
    try:
        with urllib.request.urlopen(CADDY_ADMIN + "/config/apps/http/servers", timeout=8) as resp:
            cfg = json.loads(resp.read())
    except Exception as e:
        print("caddy servers get failed:", e)
        return
    srv_name = srv = None
    for name, s in cfg.items():
        if "nodered.gptakserver.net" in json.dumps(s):
            srv_name, srv = name, s
            break
    if srv is None:
        print("caddy: nodered host not found")
        return
    idx = None
    for i, rt in enumerate(srv.get("routes") or []):
        if "nodered.gptakserver.net" in json.dumps(rt):
            idx = i
            break
    if idx is None:
        print("caddy: nodered route not found")
        return
    found = []

    def walk(obj, path):
        if isinstance(obj, dict):
            paths = obj.get("path")
            if isinstance(paths, list) and any(
                any(k in str(p) for k in ("ipaws", "outages", "alertwest", "kdrv"))
                for p in paths
            ):
                found.append((path, paths))
            for k, v in obj.items():
                walk(v, path + "/" + str(k))
        elif isinstance(obj, list):
            for i, v in enumerate(obj):
                walk(v, path + "/" + str(i))

    walk(srv["routes"][idx], "")
    if not found:
        print("caddy: public matcher not found")
        return
    api = "/config/apps/http/servers/%s/routes/%s%s/path" % (srv_name, idx, found[0][0])
    paths = list(found[0][1])
    missing = [p for p in PUBLIC_CADDY_PATHS if p not in paths]
    if not missing:
        print("caddy public camera paths already present")
        return
    for p in missing:
        paths.append(p)
    r = urllib.request.Request(
        CADDY_ADMIN + api,
        data=json.dumps(paths).encode(),
        method="PATCH",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(r, timeout=8) as resp:
            print("caddy public paths patched", resp.status, "added", missing)
    except urllib.error.HTTPError as e:
        print("caddy public patch failed", e.code, e.read()[:300])


def main():
    ensure_caddy_public()
    status, listing = req("GET", "/v3/config/paths/list")
    if status != 200:
        raise SystemExit("paths/list failed: %s %s" % (status, listing))
    names = [i.get("name") for i in (listing.get("items") or [])]
    for PATH_NAME, run_cmd in PATHS:
        upsert_path(PATH_NAME, {
            "name": PATH_NAME,
            "source": "publisher",
            "runOnDemand": run_cmd,
            "runOnDemandRestart": True,
            "runOnDemandStartTimeout": "45s",
            "runOnDemandCloseAfter": "15s",
            "overridePublisher": True,
            "record": False,
        }, names)
    for PATH_NAME, src in PULL_PATHS:
        upsert_path(PATH_NAME, {
            "name": PATH_NAME,
            "source": src,
            "sourceOnDemand": True,
            "sourceOnDemandStartTimeout": "30s",
            "sourceOnDemandCloseAfter": "15s",
            "record": False,
        }, names)

    st, glob = req("GET", "/v3/config/global/get")
    if st != 200:
        raise SystemExit("global/get failed: %s %s" % (st, glob))
    users = list(glob.get("authInternalUsers") or [])
    changed = False
    for u in users:
        if u.get("user") == "any" and u.get("pass") == "" and not u.get("ips"):
            perms = list(u.get("permissions") or [])
            have_paths = {
                str(p.get("path") or "")
                for p in perms
                if p.get("action") == "read"
            }
            for prefix in ANON_READ:
                if prefix not in have_paths:
                    perms.append({"action": "read", "path": prefix})
                    changed = True
            if changed:
                u["permissions"] = perms
    if changed:
        st, body = req("PATCH", "/v3/config/global/patch", {"authInternalUsers": users})
        print("auth patch", st, body)
        if st >= 400:
            raise SystemExit(1)
    else:
        print("auth already allows anonymous read of camera prefixes")
    # Browsers on takserver/map hosts are a different origin than stream.gptakserver.net.
    if glob.get("hlsAllowOrigin") != "*":
        st, body = req("PATCH", "/v3/config/global/patch", {"hlsAllowOrigin": "*"})
        print("hlsAllowOrigin patch", st, body)
        if st >= 400:
            raise SystemExit(1)
    else:
        print("hlsAllowOrigin already *")
    print("MediaMTX camera paths ready")


if __name__ == "__main__":
    main()
