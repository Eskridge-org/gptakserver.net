#!/usr/bin/env python3
"""Watch GitHub releases and push matching APKs onto the ATAK plugin update server.

GPTAK serves ATAK Package Management from:
  https://takserver.gptakserver.net:8443/update

This script:
  * checks configured GitHub repos for a new (or requested) release
  * downloads the APK
  * extracts package / version / icon
  * merges a row into product.inf
  * rebuilds product.infz
  * copies the files into /opt/tak/webcontent/update via Docker (no sudo)

Examples:
  sync_github_plugins.py                       # push anything newer than last sync
  sync_github_plugins.py --check                # print latest tags, do not write
  sync_github_plugins.py --source htcommander --tag v0.1.68
  sync_github_plugins.py --source tak-uv-pro --tag v2.0.19

Sources with all_matching publish every APK in the release (one per ATAK
version) instead of the single largest file.
"""

from __future__ import annotations

import argparse
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SOURCES_PATH = HERE / "sources.json"
STATE_PATH = HERE / "state.json"
LOG_DIR = HERE / "logs"
UA = "GPTAK-github-plugin-sync/1.0 (+https://gptakserver.net)"


def log(msg: str) -> None:
    print(msg, flush=True)


def load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def github_get(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=600) as resp, dest.open("wb") as out:
        shutil.copyfileobj(resp, out)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def pick_assets(release: dict, glob_pat: str, all_matching: bool) -> list[dict]:
    assets = release.get("assets") or []
    matches = [a for a in assets if fnmatch.fnmatch(a.get("name") or "", glob_pat)]
    if not matches:
        names = ", ".join(a.get("name", "") for a in assets)
        raise SystemExit(f"No asset matching {glob_pat!r} in {release.get('tag_name')}. Assets: {names}")
    if all_matching:
        # Lowest ATAK target first. ATAK's catalog keeps the first row for a
        # package name when it collapses duplicates, and versionCodes rise with
        # the ATAK target, so a later row must not look like a newer update.
        matches.sort(key=lambda a: (atak_target(a.get("name") or ""), a.get("name") or ""))
        return matches
    matches.sort(key=lambda a: int(a.get("size") or 0), reverse=True)
    return [matches[0]]


def atak_target(name: str) -> str:
    match = re.search(r"--(\d+\.\d+\.\d+)-", name)
    return match.group(1) if match else ""


def short_version(version_name: str, tag: str) -> str:
    token = REDACTED
    if token and token[0][:1].isdigit():
        return token[0]
    return (tag or "").lstrip("v")


def plugin_api_from_apk(apk_path: Path) -> str:
    """ATAK compares this string exactly to its own plugin-api."""
    try:
        from pyaxmlparser import APK  # type: ignore

        buf = io.StringIO()
        old_err = sys.stderr
        sys.stderr = buf
        try:
            apk = APK(str(apk_path))
            axml = apk.get_android_manifest_axml()
            xml = axml.get_xml()
        finally:
            sys.stderr = old_err
        text = xml.decode("utf-8", "replace") if isinstance(xml, bytes) else str(xml)
    except Exception as exc:
        log(f"  plugin-api parse failed ({exc})")
        text = ""
    match = re.search(r'android:name="plugin-api"\s+android:value="([^"]+)"', text)
    if match:
        return match.group(1)
    target = atak_target(apk_path.name)
    if target:
        return f"com.atakmap.app@{target}.CIV"
    return ""


def is_tak_signed(apk_path: Path) -> bool:
    """ATAK only loads plugins signed by a TAK Product Center release key."""
    with zipfile.ZipFile(apk_path) as zf:
        for name in zf.namelist():
            if name.startswith("META-INF/") and name.endswith((".EC", ".RSA", ".DSA")):
                if b"TAK Product Center" in zf.read(name):
                    return True
    return False


def extract_apk_meta(apk_path: Path) -> dict:
    """Return package, versionName, versionCode, min_sdk, label, icon bytes."""
    try:
        from pyaxmlparser import APK  # type: ignore

        # pyaxmlparser prints "res1 is not zero!" to stderr on many APKs.
        buf = io.StringIO()
        old_err = sys.stderr
        sys.stderr = buf
        try:
            apk = APK(str(apk_path))
            icon_bytes = b""
            try:
                icon_bytes = apk.icon_data or b""
            except Exception:
                icon_bytes = b""
        finally:
            sys.stderr = old_err
        if not icon_bytes or len(icon_bytes) < 128:
            icon_bytes = _icon_from_zip(apk_path)
        return {
            "package": apk.package or "",
            "version_name": str(apk.version_name or ""),
            "version_code": str(apk.version_code or "0"),
            "min_sdk": str(getattr(apk, "min_sdk_version", None) or ""),
            "label": (apk.application or "").strip(),
            "icon": icon_bytes,
        }
    except Exception as exc:
        log(f"  pyaxmlparser fallback ({exc})")
        return _meta_from_zip(apk_path)


def _icon_from_zip(apk_path: Path) -> bytes:
    with zipfile.ZipFile(apk_path) as z:
        pngs = [n for n in z.namelist() if n.lower().endswith(".png")]
        if not pngs:
            return b""
        named = [
            n
            for n in pngs
            if any(tok in n.lower() for tok in ("ic_launcher", "icon", "mipmap", "logo"))
        ]
        pool = named or pngs
        rank = ("xxxhdpi", "xxhdpi", "xhdpi", "hdpi", "mdpi", "anydpi")

        def score(n: str) -> tuple:
            low = n.lower()
            dens = next((i for i, d in enumerate(rank) if d in low), 99)
            launcher = 0 if "launcher" in low else 1
            return (launcher, dens, -z.getinfo(n).file_size)

        best = sorted(pool, key=score)[0]
        return z.read(best)


def _meta_from_zip(apk_path: Path) -> dict:
    # Last-resort: filename-based metadata plus a PNG from the zip.
    return {
        "package": apk_path.stem,
        "version_name": "",
        "version_code": "0",
        "min_sdk": "",
        "label": apk_path.stem,
        "icon": _icon_from_zip(apk_path),
    }


def parse_inf(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        lines.append(raw.rstrip("\n"))
    return lines


def inf_fields(line: str) -> list[str]:
    return line.split(",")


def row_matches(row: str, needles: list[str]) -> bool:
    fields = inf_fields(row)
    apk = fields[6] if len(fields) > 6 else ""
    label = fields[3] if len(fields) > 3 else ""
    hay = f"{apk} {label}".lower()
    return any(n.lower() in hay for n in needles)


def replace_rows(rows: list[str], needles: list[str], new_rows: list[str]) -> list[str]:
    kept = [row for row in rows if not row_matches(row, needles)]
    kept.extend(new_rows)
    return kept


def make_row(
    kind: str,
    package: str,
    label: str,
    version: str,
    revision: str,
    apk_name: str,
    png_name: str,
    description: str,
    sha: str,
    min_sdk: str,
    prereq: str,
    size: int,
) -> str:
    desc = (description or "").replace(",", ".")
    return ",".join(
        [
            "Android",
            kind,
            package,
            label,
            version,
            revision or "0",
            apk_name,
            png_name,
            desc,
            sha,
            min_sdk,
            prereq,
            str(size),
        ]
    )


def write_infz(staging: Path, inf_text: str, pngs: list[Path]) -> Path:
    inf_path = staging / "product.inf"
    inf_path.write_text(inf_text, encoding="utf-8")
    infz = staging / "product.infz"
    with zipfile.ZipFile(infz, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.write(inf_path, arcname="product.inf")
        for png in pngs:
            z.write(png, arcname=png.name)
    return infz


def docker_deploy(staging: Path, dest: str, uid: int, gid: int, remove: list[str]) -> None:
    """Copy staged files into dest as the tak user, then delete replaced APKs/PNGs.

    New containers often never leave 'Created' while the root disk is busy, so
    this runs as a root systemd oneshot instead of docker run.
    """
    from host_exec import run_on_host

    stamp = f"{os.getpid()}-{int(__import__('time').time())}"
    script_path = Path(tempfile.gettempdir()) / f"gptak-copy-{stamp}.sh"
    marker = script_path.with_suffix(".ok")
    remove_lines = "\n".join(f"rm -f -- {sh_quote(dest + '/' + name)}" for name in remove if name)
    body = f"""#!/bin/sh
set -eu
STAGE={sh_quote(str(staging))}
DEST={sh_quote(dest)}
for f in "$STAGE"/*; do
  [ -e "$f" ] || continue
  base=$(basename "$f")
  cp -f "$f" "$DEST/$base"
  chown {int(uid)}:{int(gid)} "$DEST/$base"
  chmod 644 "$DEST/$base"
done
{remove_lines}
echo OK > {sh_quote(str(marker))}
"""
    script_path.write_text(body, encoding="utf-8")
    script_path.chmod(0o755)
    try:
        run_on_host(script_path, timeout=600)
    finally:
        script_path.unlink(missing_ok=True)


def sh_quote(text: str) -> str:
    return "'" + text.replace("'", "'\"'\"'") + "'"


def fetch_release(owner: str, repo: str, tag: str | None) -> dict:
    if tag:
        url = f"https://api.github.com/repos/{owner}/{repo}/releases/tags/{tag}"
    else:
        url = f"https://api.github.com/repos/{owner}/{repo}/releases/latest"
    try:
        return github_get(url)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")[:300]
        raise SystemExit(f"GitHub {e.code} for {url}: {body}") from e


def previous_asset_names(prev: dict) -> list[str]:
    recorded = prev.get("assets")
    if isinstance(recorded, list) and recorded and isinstance(recorded[0], dict):
        return [str(item.get("name") or "") for item in recorded]
    if prev.get("asset"):
        return [str(prev["asset"])]
    return []


def catalog_has_assets(dest: Path, names: list[str]) -> bool:
    """True when product.inf still lists every APK. A portal rewrite can drop rows
    while the files and state.json tag stay behind."""
    inf = dest / "product.inf"
    if not inf.is_file():
        return False
    text = inf.read_text(encoding="utf-8", errors="replace")
    return all(name in text for name in names)


def sync_source(
    src: dict,
    cfg: dict,
    state: dict,
    tag: str | None,
    check_only: bool,
    force: bool,
) -> dict | None:
    sid = src["id"]
    owner, repo = src["owner"], src["repo"]
    release = fetch_release(owner, repo, tag)
    rel_tag = release.get("tag_name") or ""
    all_matching = bool(src.get("all_matching"))
    chosen = pick_assets(release, src["asset_glob"], all_matching)
    names = [a["name"] for a in chosen]
    prev = (state.get("sources") or {}).get(sid) or {}
    shown = ", ".join(f"{a['name']} ({a.get('size')} bytes)" for a in chosen)
    log(f"[{sid}] GitHub {owner}/{repo} {rel_tag}  assets={shown}")
    in_catalog = catalog_has_assets(Path(cfg["update_dir"]), names)
    same_release = prev.get("tag") == rel_tag and previous_asset_names(prev) == names
    if not force and not tag and same_release and in_catalog:
        log(f"[{sid}] already pushed {rel_tag} — skip")
        return None
    if same_release and not in_catalog and not check_only:
        log(f"[{sid}] {rel_tag} is missing from product.inf — republishing")
    if check_only:
        log(f"[{sid}] would push {rel_tag} / {', '.join(names)}")
        return {"id": sid, "tag": rel_tag, "asset": names[0], "assets": names, "action": "would-push"}

    work = Path(tempfile.mkdtemp(prefix=f"gptak-{sid}-"))
    try:
        built: list[dict] = []
        for asset in chosen:
            asset_name = asset["name"]
            apk_path = work / asset_name
            log(f"[{sid}] downloading {asset['browser_download_url']}")
            download(asset["browser_download_url"], apk_path)
            if src.get("require_tak_signature") and not is_tak_signed(apk_path):
                log(f"[{sid}] skipping {asset_name}: not signed by TAK Product Center")
                apk_path.unlink(missing_ok=True)
                continue
            meta = extract_apk_meta(apk_path)
            version = short_version(meta["version_name"], rel_tag) or rel_tag.lstrip("v")
            target = atak_target(asset_name)
            base_label = src.get("label") or meta["label"] or sid
            if all_matching and target:
                label = f"{base_label} {version} for ATAK {target}"
            else:
                label = base_label
                if version and version not in label:
                    label = f"{label} {version}"
            tak_req = plugin_api_from_apk(apk_path) if all_matching else ""
            png_name = Path(asset_name).stem + ".png"
            png_path = work / png_name
            if meta["icon"]:
                png_path.write_bytes(meta["icon"])
            else:
                png_path.write_bytes(_placeholder_png())
            sha = sha256_file(apk_path)
            size = apk_path.stat().st_size
            description = src.get("description") or meta["label"] or ""
            if target:
                description = f"{description} Built for ATAK-CIV {target}."
            row = make_row(
                kind=src.get("type") or "plugin",
                package=meta["package"] or sid,
                label=label,
                version=version,
                revision=meta["version_code"] or "0",
                apk_name=asset_name,
                png_name=png_name,
                description=description,
                sha=sha,
                min_sdk=meta["min_sdk"],
                prereq=tak_req,
                size=size,
            )
            log(f"[{sid}] {row}")
            built.append(
                {
                    "row": row,
                    "apk_name": asset_name,
                    "png_name": png_name,
                    "apk_path": apk_path,
                    "png_path": png_path,
                    "package": meta["package"],
                    "version": version,
                    "sha256": sha,
                    "tak": tak_req,
                }
            )

        if not built:
            log(f"[{sid}] nothing publishable in {rel_tag}")
            return None

        dest = Path(cfg["update_dir"])
        inf_text = (dest / "product.inf").read_text(encoding="utf-8")
        rows = parse_inf(inf_text)
        needles = list(src.get("replace_if_apk_contains") or [item["apk_name"] for item in built])
        new_rows = replace_rows(rows, needles, [item["row"] for item in built])
        keep_names = {item["apk_name"] for item in built}

        removed: list[str] = []
        for old in rows:
            if not row_matches(old, needles):
                continue
            fields = inf_fields(old)
            apk = fields[6] if len(fields) > 6 else ""
            png = fields[7] if len(fields) > 7 else ""
            if apk and apk not in keep_names:
                removed.append(apk)
                if png:
                    removed.append(png)

        staging = work / "stage"
        staging.mkdir()
        staged_pngs: list[Path] = []
        staged_names: list[str] = []
        for item in built:
            shutil.copy2(item["apk_path"], staging / item["apk_name"])
            shutil.copy2(item["png_path"], staging / item["png_name"])
            staged_pngs.append(staging / item["png_name"])
            staged_names.extend([item["apk_name"], item["png_name"]])

        pngs_for_zip: list[Path] = []
        staged_png_names = {p.name for p in staged_pngs}
        for png in dest.glob("*.png"):
            if png.name in removed or png.name in staged_png_names:
                continue
            pngs_for_zip.append(png)
        pngs_for_zip.extend(staged_pngs)
        inf_out = "\n".join(new_rows) + "\n"
        write_infz(staging, inf_out, pngs_for_zip)

        managed_path = dest / "tak-portal-managed.json"
        managed = load_json(managed_path, {"files": [], "pluginCount": 0})
        files = [f for f in managed.get("files") or [] if f not in removed]
        for name in (*staged_names, "product.inf", "product.infz", "tak-portal-managed.json"):
            if name not in files:
                files.append(name)
        managed["files"] = files
        managed["pluginCount"] = sum(1 for f in files if f.lower().endswith(".apk") or f.lower().endswith(".zip"))
        from datetime import datetime, timezone

        managed["updatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        (staging / "tak-portal-managed.json").write_text(json.dumps(managed, indent=2) + "\n", encoding="utf-8")

        log(f"[{sid}] deploying {len(built)} apk(s) to {dest} (remove {removed or 'none'})")
        docker_deploy(staging, str(dest), int(cfg["tak_uid"]), int(cfg["tak_gid"]), removed)
        return {
            "id": sid,
            "tag": rel_tag,
            "asset": built[0]["apk_name"],
            "assets": [
                {
                    "name": item["apk_name"],
                    "sha256": item["sha256"],
                    "package": item["package"],
                    "version": item["version"],
                    "tak": item["tak"],
                }
                for item in built
            ],
            "package": built[0]["package"],
            "version": built[0]["version"],
            "sha256": built[0]["sha256"],
            "removed": removed,
        }
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _placeholder_png() -> bytes:
    # 1x1 transparent PNG so product.infz always has an icon file.
    return bytes.fromhex(
        "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
        "890000000a49444154789c63000100000500010d0a2d0b0000000049454e44ae426082"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Push GitHub APK releases onto the ATAK plugin update server")
    ap.add_argument("--source", action="append", help="Source id to sync (repeatable). Default: all enabled")
    ap.add_argument("--tag", help="Pin a specific GitHub release tag (e.g. v0.1.68)")
    ap.add_argument("--check", action="store_true", help="Show latest GitHub tags without writing")
    ap.add_argument("--force", action="store_true", help="Push even if this tag was already synced")
    args = ap.parse_args()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_json(SOURCES_PATH, None)
    if not cfg:
        raise SystemExit(f"Missing {SOURCES_PATH}")
    state = load_json(STATE_PATH, {"sources": {}})
    wanted = set(args.source or [])
    results = []
    for src in cfg.get("sources") or []:
        if not src.get("enabled", True) and not wanted:
            continue
        if wanted and src["id"] not in wanted:
            continue
        info = sync_source(src, cfg, state, args.tag, args.check, args.force)
        if info:
            results.append(info)
            if not args.check:
                entry = {
                    "tag": info["tag"],
                    "asset": info.get("asset"),
                    "package": info.get("package"),
                    "version": info.get("version"),
                    "sha256": info.get("sha256"),
                }
                if info.get("assets"):
                    entry["assets"] = info["assets"]
                state.setdefault("sources", {})[src["id"]] = entry
                save_json(STATE_PATH, state)

    if not results:
        log("Nothing to push.")
        return 0
    log("DONE " + json.dumps(results))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
