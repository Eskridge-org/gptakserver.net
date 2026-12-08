#!/usr/bin/env python3
"""Watch joshuafuller/ATAK-Maps GitHub releases and publish them on GPTAK.

Downloads atak-maps.zip, wraps it as an ATAK mission package (map sources in
the directories ATAK actually scans), then:

  * copies it to https://takserver.gptakserver.net:8443/maps/GPTAK_ATAK_Maps.zip
  * uploads it as a public TAK data package
  * attaches it to enrollment + on-connect device profiles so every EUD gets it

Examples:
  sync_atak_maps.py                  # push if GitHub is newer
  sync_atak_maps.py --check          # print latest tag only
  sync_atak_maps.py --tag v1.8.0     # pin a specific release
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE_PATH = HERE / "state.json"
LOG_DIR = HERE / "logs"
README_PATH = HERE / "README.txt"
UPLOAD_JS = HERE / "upload_to_tak.js"
OWNER = "joshuafuller"
REPO = "ATAK-Maps"
ASSET_NAME = "atak-maps.zip"
PKG_NAME = "GPTAK_ATAK_Maps"
PKG_FILE = "GPTAK_ATAK_Maps.zip"
PKG_UID = "a7c4e2b1-9f18-4d6e-8c3a-1b5d7e9f0a22"
WEB_DIR = "/opt/tak/webcontent/maps"
TAK_UID = 889
TAK_GID = 889
UA = "GPTAK-atak-maps-sync/1.0 (+https://gptakserver.net)"
PORTAL = "tak-portal"
PORTAL_TMP = "/tmp/atak-maps-upload"


def log(msg: str) -> None:
    print(msg, flush=True)


def load_json(path: Path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def github_get(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=120) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_release(tag: str | None) -> dict:
    if tag:
        url = f"https://api.github.com/repos/{OWNER}/{REPO}/releases/tags/{tag}"
    else:
        url = f"https://api.github.com/repos/{OWNER}/{REPO}/releases/latest"
    try:
        return github_get(url)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit(f"GitHub {e.code} for {url}: {body}") from e


def pick_asset(release: dict) -> dict:
    for a in release.get("assets") or []:
        if a.get("name") == ASSET_NAME:
            return a
    names = ", ".join(a.get("name", "") for a in (release.get("assets") or []))
    raise SystemExit(f"No {ASSET_NAME} on {release.get('tag_name')}. Assets: {names}")


def dest_entry(src_name: str) -> str | None:
    if src_name.endswith("/") or not src_name.lower().endswith(".xml"):
        return None
    base = Path(src_name).name
    parts = Path(src_name).parts
    in_grg = any(p.lower() == "grg" for p in parts[:-1]) or base.lower().startswith("grg_")
    if in_grg:
        return f"grg/{base}"
    return f"imagery/mobile/mapsources/{base}"


def manifest(contents: list[str], version: str) -> bytes:
    rows = "\n".join(f'    <Content ignore="false" zipEntry="{c}"/>' for c in contents)
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<MissionPackageManifest version="2">
  <Configuration>
    <Parameter name="uid" value="{PKG_UID}"/>
    <Parameter name="name" value="{PKG_NAME}"/>
    <Parameter name="onReceiveAction" value="import"/>
    <Parameter name="onReceiveDelete" value="false"/>
  </Configuration>
  <Contents>
{rows}
  </Contents>
</MissionPackageManifest>
"""
    return xml.encode("utf-8")


def wrap_package(src_zip: Path, out_zip: Path, version: str, readme: bytes) -> dict:
    contents: list[str] = []
    files: dict[str, bytes] = {}
    with zipfile.ZipFile(src_zip) as z:
        for name in z.namelist():
            dest = dest_entry(name)
            if not dest:
                continue
            files[dest] = z.read(name)
            contents.append(dest)
    if not files:
        raise SystemExit(f"No XML map sources in {src_zip}")
    contents.sort()
    readme_name = "README.txt"
    files[readme_name] = readme
    contents.append(readme_name)
    files["MANIFEST/manifest.xml"] = manifest(contents, version)
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    n_maps = sum(1 for c in contents if c.startswith("imagery/"))
    n_grg = sum(1 for c in contents if c.startswith("grg/"))
    return {"maps": n_maps, "overlays": n_grg, "bytes": out_zip.stat().st_size}


def docker_copy_web(pkg: Path) -> None:
    script = r"""
set -eu
mkdir -p /dest
cp -f /stage/GPTAK_ATAK_Maps.zip /dest/GPTAK_ATAK_Maps.zip
chown "$1:$2" /dest /dest/GPTAK_ATAK_Maps.zip
chmod 755 /dest
chmod 644 /dest/GPTAK_ATAK_Maps.zip
"""
    cmd = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{pkg.parent}:/stage:ro",
        "-v",
        f"{WEB_DIR}:/dest",
        "alpine:3.20",
        "sh",
        "-c",
        script,
        "sh",
        str(TAK_UID),
        str(TAK_GID),
    ]
    subprocess.run(cmd, check=True)


def portal_upload(pkg: Path, prev_hash: str) -> None:
    subprocess.run(["docker", "exec", PORTAL, "rm", "-rf", PORTAL_TMP], check=False)
    subprocess.run(["docker", "exec", PORTAL, "mkdir", "-p", PORTAL_TMP], check=True)
    subprocess.run(["docker", "cp", str(pkg), f"{PORTAL}:{PORTAL_TMP}/{PKG_FILE}"], check=True)
    subprocess.run(["docker", "cp", str(UPLOAD_JS), f"{PORTAL}:{PORTAL_TMP}/upload_to_tak.js"], check=True)
    env = [
        "docker",
        "exec",
        "-e",
        f"ATAK_MAPS_ZIP={PORTAL_TMP}/{PKG_FILE}",
        "-e",
        f"ATAK_MAPS_PREV_HASH={prev_hash}",
        PORTAL,
        "node",
        f"{PORTAL_TMP}/upload_to_tak.js",
    ]
    subprocess.run(env, check=True)


def main() -> int:
    ap = argparse.ArgumentParser(description="Publish ATAK-Maps from GitHub onto GPTAK")
    ap.add_argument("--tag", help="Pin a GitHub release tag (e.g. v1.8.0)")
    ap.add_argument("--check", action="store_true", help="Show latest GitHub tag without writing")
    ap.add_argument("--force", action="store_true", help="Push even if this tag was already synced")
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    state = load_json(STATE_PATH, {})
    release = fetch_release(args.tag)
    tag = release.get("tag_name") or ""
    asset = pick_asset(release)
    log(f"[atak-maps] GitHub {OWNER}/{REPO} {tag}  asset={asset['name']}  ({asset.get('size')} bytes)")

    if not args.force and not args.tag and state.get("tag") == tag and state.get("asset") == asset["name"]:
        log(f"[atak-maps] already pushed {tag} — skip")
        return 0
    if args.check:
        log(f"[atak-maps] would push {tag} / {asset['name']}")
        return 0

    work = Path(tempfile.mkdtemp(prefix="gptak-atak-maps-"))
    try:
        src = work / ASSET_NAME
        log(f"[atak-maps] downloading {asset['browser_download_url']}")
        download(asset["browser_download_url"], src)
        pkg = work / PKG_FILE
        readme = README_PATH.read_bytes() if README_PATH.exists() else b"GPTAK ATAK-Maps\n"
        stats = wrap_package(src, pkg, tag, readme)
        log(f"[atak-maps] package {stats['maps']} maps + {stats['overlays']} overlays  ({stats['bytes']} bytes)")

        log(f"[atak-maps] copying to {WEB_DIR}/{PKG_FILE}")
        docker_copy_web(pkg)
        log("[atak-maps] uploading public data package + device profiles")
        portal_upload(pkg, state.get("sha256") or "")

        save_json(
            STATE_PATH,
            {
                "tag": tag,
                "asset": asset["name"],
                "package": PKG_FILE,
                "sha256": sha256_file(pkg),
                "maps": stats["maps"],
                "overlays": stats["overlays"],
                "html_url": release.get("html_url"),
            },
        )
        log(f"DONE {tag} -> {WEB_DIR}/{PKG_FILE}")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
