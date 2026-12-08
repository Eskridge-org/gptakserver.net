#!/usr/bin/env python3
"""Build the ATAK plugin-update-server preference data package."""

from __future__ import annotations

import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "GPTAK_Plugin_Update_Server.zip"
PKG_NAME = "GPTAK_Plugin_Update_Server"
PKG_UID = "c3e9a1d4-7b2f-4e18-9c6a-2f8d41b0e7a5"
PREF_NAME = "plugin-update.pref"


def manifest() -> bytes:
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<MissionPackageManifest version="2">
  <Configuration>
    <Parameter name="uid" value="{PKG_UID}"/>
    <Parameter name="name" value="{PKG_NAME}"/>
    <Parameter name="onReceiveAction" value="import"/>
    <Parameter name="onReceiveDelete" value="false"/>
  </Configuration>
  <Contents>
    <Content ignore="false" zipEntry="prefs/{PREF_NAME}"/>
    <Content ignore="false" zipEntry="certs/{PREF_NAME}"/>
    <Content ignore="false" zipEntry="README.txt"/>
  </Contents>
</MissionPackageManifest>
"""
    return xml.encode("utf-8")


def main() -> None:
    pref = (HERE / PREF_NAME).read_bytes()
    readme = (HERE / "README.txt").read_bytes()
    files = {
        "MANIFEST/manifest.xml": manifest(),
        f"prefs/{PREF_NAME}": pref,
        f"certs/{PREF_NAME}": pref,
        "README.txt": readme,
    }
    if OUT.exists():
        OUT.unlink()
    with zipfile.ZipFile(OUT, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    print(OUT, OUT.stat().st_size)


if __name__ == "__main__":
    main()
