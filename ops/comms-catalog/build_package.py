#!/usr/bin/env python3
"""Build a manual-import data package that points Comms at the house catalog."""

from __future__ import annotations

import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "GPTAK_Comms_Catalog.zip"
PKG_NAME = "GPTAK_Comms_Catalog"
PKG_UID = "a7c1e0b2-4d55-4f1a-9c3e-6b8d2f0a91c4"
PREF_NAME = "comms-catalog.pref"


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
