#!/usr/bin/env python3
"""Discover and incrementally update fire mission packages near Grants Pass.

Runs year-round. The active year is the newest YYYY_Incidents_Oregon folder
on ftp.wildfire.gov that is not in the future. Older years stay published.

Light every run: WFIGS perimeter/origin, acres, containment, OEM evacs, FIRMS.
Heavy for a new fire, a fire still under 100% contained, or a fire that has
never had an official-maps zip: new NIFC IR/IAP/ops files (skip existing).
After a calendar year ends, the first run zips that year into
/missions/archives/YYYY-mission-packages.zip and leaves the fire pages up.
"""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import re
import shutil
import subprocess
import sys
import urllib.parse
from pathlib import Path
from urllib.parse import urlparse

SEO = Path("/home/dad/gptakserver-seo")
if str(SEO) not in sys.path:
    sys.path.insert(0, str(SEO))

import build_mission_packages as bmp

GP = (42.4390, -123.3284)
MAX_MILES = 60.0
MIN_ACRES_ALWAYS = 100.0
MIN_ACRES_COMPLEX = 10.0
NIFC_PARENT = "https://ftp.wildfire.gov/public/incident_specific_maps/pacific_nw/"
# 2026 packages are already at /missions/<slug>/. Later years go under /missions/<year>/.
FLAT_YEAR = 2026
YEAR = 2026
WEB = Path("/var/www/gptakserver/missions")
WORK = Path("/home/dad/mission-packages-2026")
STAGE = SEO / "missions-sync"
ARCHIVE_DIR = Path("/home/dad/mission-archives")
STATE = SEO / "state" / "known_fires.json"
SITEMAP = Path("/var/www/gptakserver/sitemap.xml")
SITEMAP_SRC = SEO / "sitemap.xml"

KNOWN = {
    "2026-OR711S-000039": {
        "slug": "East_Evans_Creek_Fire",
        "title": "East Evans Creek",
        "nifc_folder": "2026_EastEvansCreek",
        "evac_like": "%Evans%",
    },
    "2026-OR712S-030327": {
        "slug": "Fielder_Mountain",
        "title": "Fielder Mountain",
        "nifc_folder": "2026_FielderMtn",
        "evac_like": "%Fielder%",
    },
    "2026-ORMED-711175": {
        "slug": "Woodrat_Mountain",
        "title": "Woodrat Mountain",
        "nifc_folder": "2026_WoodratMountain",
        "evac_like": "%Woodrat%",
    },
    "2026-OR712S-020327": {
        "slug": "I5_MM_57_NB",
        "title": "I-5 MM 57 NB",
        "nifc_folder": "2026_I5MM57NB",
        "evac_like": "%I5%MM%57%",
    },
    # ODF size is ahead of WFIGS. Keep it listed until IncidentSize clears the cutoff.
    # reported_acres is the Oct 16 ODF morning figure, used only while IncidentSize is blank.
    "2026-OR711S-000365": {
        "slug": "West_Fork_Evans_Creek",
        "title": "West Fork Evans Creek",
        "evac_like": "%Fork Evans%",
        "include_below_cutoff": True,
        "reported_acres": 200,
    },
}

COMPLEX_RE = re.compile(r"Type\s+[123]\b", re.I)


def log(msg: str) -> None:
    print(msg, flush=True)


def slugify(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", name or "Fire").strip("_")
    return s or "Fire"


def compact(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def evac_like_from_name(name: str) -> str:
    token = REDACTED
    token = REDACTED
    return f"%{token}%"


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"fires": {}}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2) + "\n")


def work_root(year: int) -> Path:
    return Path(f"/home/dad/mission-packages-{year}")


def use_year(year: int) -> None:
    global YEAR, WORK
    YEAR = year
    WORK = work_root(year)
    bmp.NIFC_BASE = f"{NIFC_PARENT}{year}_Incidents_Oregon"


def mission_rel(year: int, slug: str) -> str:
    if year == FLAT_YEAR:
        return f"{slug}/"
    return f"{year}/{slug}/"


def stage_dir(slug: str) -> Path:
    return STAGE / mission_rel(YEAR, slug).strip("/")


def discover_nifc_year(saved: int | None) -> int:
    """Newest Oregon incident folder on the NIFC FTP, not past this calendar year."""
    calendar = dt.date.today().year
    fallback = saved if saved is not None and saved <= calendar else calendar
    try:
        raw = bmp.fetch_bytes(NIFC_PARENT, timeout=60).decode("utf-8", "replace")
    except Exception as exc:
        log(f"NIFC year list failed ({exc}) — using {fallback}")
        return fallback
    years = []
    for h in re.findall(r'href="([^"]+)"', raw):
        name = h.rstrip("/").split("/")[-1]
        match = re.fullmatch(r"(\d{4})_Incidents_Oregon", name)
        if not match:
            continue
        year = int(match.group(1))
        if year <= calendar:
            years.append(year)
    if not years:
        log(f"no Oregon incident year folder — using {fallback}")
        return fallback
    year = max(years)
    log(f"NIFC Oregon years {sorted(set(years))} — using {year}")
    return year


def load_year_summary(year: int) -> list[dict]:
    path = work_root(year) / "build_summary.json"
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def archived_sections(active: int) -> dict[int, list[dict]]:
    sections: dict[int, list[dict]] = {}
    for path in sorted(Path("/home/dad").glob("mission-packages-*/build_summary.json")):
        tail = path.parent.name.rsplit("-", 1)[-1]
        if not tail.isdigit():
            continue
        year = int(tail)
        if year == active:
            continue
        rows = load_year_summary(year)
        if rows:
            sections[year] = rows
    return sections


def discover_major() -> list[dict]:
    env = urllib.parse.quote("-124.55,41.55,-122.10,43.32")
    url = (
        f"{bmp.WFIGS_LOC}/query?geometry={env}&geometryType=esriGeometryEnvelope"
        "&inSR=4326&spatialRel=esriSpatialRelIntersects&returnGeometry=false"
        "&outSR=4326&outFields=*&f=json&resultRecordCount=2000"
    )
    data = bmp.fetch_json(url, timeout=180)
    found = []
    for feat in data.get("features") or []:
        a = feat.get("attributes") or {}
        if (a.get("IncidentTypeCategory") or "WF") == "RX":
            continue
        lat, lon = a.get("InitialLatitude"), a.get("InitialLongitude")
        if lat is None or lon is None:
            continue
        miles = bmp.haversine(GP[0], GP[1], lat, lon)
        if miles > MAX_MILES:
            continue
        acres = a.get("IncidentSize") or a.get("FinalAcres") or a.get("DiscoveryAcres") or 0
        try:
            acres = float(acres or 0)
        except (TypeError, ValueError):
            acres = 0.0
        complexity = a.get("IncidentComplexityLevel") or a.get("FireMgmtComplexity") or ""
        is_complex = bool(COMPLEX_RE.search(str(complexity)))
        uid = a.get("UniqueFireIdentifier") or ""
        if not uid:
            continue
        below = acres < MIN_ACRES_ALWAYS and not (is_complex and acres >= MIN_ACRES_COMPLEX)
        forced = bool((KNOWN.get(uid) or {}).get("include_below_cutoff"))
        if below and not forced:
            continue
        if below and forced:
            log(f"  include {a.get('IncidentName') or uid} below cutoff ({acres:g} ac)")
        found.append({"attrs": a, "miles": round(miles, 1), "acres": acres})
    found.sort(key=lambda x: (-x["acres"], x["miles"]))
    return found


def list_nifc_folders() -> list[str]:
    url = bmp.NIFC_BASE.rstrip("/") + "/"
    raw = bmp.fetch_bytes(url).decode("utf-8", "replace")
    names = []
    for h in re.findall(r'href="([^"]+)"', raw):
        name = h.rstrip("/").split("/")[-1]
        if name.startswith(f"{YEAR}_"):
            names.append(name)
    return names


def match_nifc_folder(name: str, unique_id: str, folders: list[str]) -> str | None:
    want = compact(name)
    best = None
    best_score = 0
    for folder in folders:
        have = compact(folder.replace(f"{YEAR}_", "", 1))
        if not have:
            continue
        if want == have or want in have or have in want:
            score = min(len(want), len(have))
            if score > best_score:
                best, best_score = folder, score
    if best:
        return best
    tail = (unique_id or "").replace("-", "")
    for folder in folders:
        if tail and tail[-6:] in compact(folder):
            return folder
    return None


def resolve_fire(rec: dict, folders: list[str], state: dict) -> dict:
    a = rec["attrs"]
    uid = a["UniqueFireIdentifier"]
    known = dict(KNOWN.get(uid) or {})
    saved = (state.get("fires") or {}).get(uid) or {}
    name = a.get("IncidentName") or known.get("title") or uid
    slug = known.get("slug") or saved.get("slug") or slugify(name)
    title = known.get("title") or saved.get("title") or name
    if "nifc_folder" in known:
        nifc = known.get("nifc_folder")
    else:
        nifc = saved.get("nifc_folder") or match_nifc_folder(name, uid, folders)
        claimed = {row.get("nifc_folder") for row in KNOWN.values() if row.get("nifc_folder")}
        if nifc in claimed:
            nifc = None
    contained = a.get("PercentContained")
    try:
        contained_n = float(contained) if contained is not None else None
    except (TypeError, ValueError):
        contained_n = None
    return {
        "unique_id": uid,
        "slug": slug,
        "title": title,
        "wfigs_name": name,
        "nifc_folder": nifc,
        "evac_like": known.get("evac_like") or evac_like_from_name(name),
        "county": a.get("POOCounty") or "",
        "near": a.get("IncidentShortDescription") or a.get("POOCity") or "",
        "miles_from_gp": rec["miles"],
        "acres": rec["acres"],
        "reported_acres": known.get("reported_acres"),
        "contained": contained_n,
        "complexity": a.get("IncidentComplexityLevel") or a.get("FireMgmtComplexity") or "",
        "perim_name": known.get("perim_name") or f"{slug}_Perimeter",
        "point_name": known.get("point_name") or f"{slug}_Incident_Point",
        "evac_name": known.get("evac_name") or f"{slug}_Evac",
        "hot_name": known.get("hot_name") or f"{slug}_Hotspots_24h",
        "attrs": a,
    }


def list_ftp_entries(url: str) -> tuple[list[str], list[str]]:
    if not url.endswith("/"):
        url += "/"
    try:
        raw = bmp.fetch_bytes(url).decode("utf-8", "replace")
    except Exception as exc:
        log(f"  FTP list fail {url}: {exc}")
        return [], []
    cur = urlparse(url).path
    if not cur.endswith("/"):
        cur += "/"
    dirs, files = [], []
    for h in re.findall(r'href="([^"]+)"', raw):
        if h.startswith("?") or h.startswith("/icons") or h in ("../", "./"):
            continue
        if h.startswith("/"):
            if not h.startswith(cur) or h.rstrip("/") == cur.rstrip("/"):
                continue
            rest = h[len(cur) :]
            if not rest or "/" in rest.rstrip("/"):
                continue
            name = rest
        else:
            name = h
        if name.endswith("/"):
            dirs.append(name)
        elif name:
            files.append(name)
    return dirs, files


def walk_ftp(root_url: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []

    def rec(url: str, rel: str, depth: int = 0) -> None:
        if depth > 6:
            return
        dirs, files = list_ftp_entries(url)
        base = url.rstrip("/") + "/"
        for name in files:
            path = str(Path(rel) / name) if rel else name
            out.append((path, base + name))
        for name in dirs:
            rec(base + name, str(Path(rel) / name.rstrip("/")) if rel else name.rstrip("/"), depth + 1)

    rec(root_url, "")
    return out


def write_layers(pack: Path, fire: dict, loc_gj: dict, perim_gj: dict, evac_gj: dict, hot_gj: dict) -> None:
    title = fire["title"]
    for sub in ("geojson", "kml", "csv", "ATAK_PRIORITY_LOAD"):
        (pack / sub).mkdir(parents=True, exist_ok=True)

    bmp.write_json(pack / "geojson" / f"{fire['perim_name']}.geojson", perim_gj)
    bmp.write_json(pack / "geojson" / f"{fire['point_name']}.geojson", loc_gj)
    bmp.write_json(pack / "geojson" / f"{fire['evac_name']}.geojson", evac_gj)
    bmp.write_json(pack / "geojson" / f"{fire['hot_name']}.geojson", hot_gj)

    layers = [
        (fire["perim_name"], perim_gj, f"{title} Perimeter", "perim", "ff0000ff", "440000ff", None, 2.5),
        (fire["point_name"], loc_gj, f"{title} Origin", "origin", "ff00ffff", "6600ffff", "ff00ffff", 2.0),
        (fire["evac_name"], evac_gj, f"{title} Evacuations", "evac", "ff00a5ff", "4400a5ff", None, 2.0),
        (fire["hot_name"], hot_gj, f"{title} Hotspots 24h", "hot", "ffffff00", "66ffff00", "ffffff00", 2.0),
    ]
    pri = pack / "ATAK_PRIORITY_LOAD"
    for fname, gj, label, sid, line, fill, pt, width in layers:
        kml = bmp.geojson_to_kml(gj, label, sid, line, fill, width=width, point_color=pt)
        kpath = pack / "kml" / f"{fname}.kml"
        kpath.write_text(kml, encoding="utf-8")
        bmp.kmz_write(kpath)
        if kpath.exists() and kpath.stat().st_size > 200:
            shutil.copy2(kpath, pri / kpath.name)
        kmz = kpath.with_suffix(".kmz")
        if kmz.exists():
            shutil.copy2(kmz, pri / kmz.name)

    evac_by_level = {1: [], 2: [], 3: []}
    for feat in evac_gj.get("features") or []:
        lvl = (feat.get("properties") or {}).get("Fire_Evacuation_Level")
        if lvl in evac_by_level:
            evac_by_level[lvl].append(feat)
    colors = {1: ("ff00ff00", "3300ff00"), 2: ("ff007fff", "33007fff"), 3: ("ff0000ff", "440000ff")}
    for lvl, feats in evac_by_level.items():
        if not feats:
            continue
        gj = {"type": "FeatureCollection", "features": feats}
        kml = bmp.geojson_to_kml(gj, f"{title} Evac Level {lvl}", f"evac{lvl}", colors[lvl][0], colors[lvl][1])
        path = pack / "kml" / f"{fire['slug']}_Evac_Level_{lvl}.kml"
        path.write_text(kml, encoding="utf-8")
        bmp.kmz_write(path)
        shutil.copy2(path.with_suffix(".kmz"), pri / path.with_suffix(".kmz").name)


def firms_in_bbox(perim_gj: dict, loc_attrs: dict, firms_rows: list[dict]) -> dict:
    bb = bmp.bbox_of(perim_gj)
    lat0, lon0 = loc_attrs.get("InitialLatitude"), loc_attrs.get("InitialLongitude")
    if bb:
        pad = 0.08
        west, south, east, north = bb[0] - pad, bb[1] - pad, bb[2] + pad, bb[3] + pad
    elif lat0 and lon0:
        west, south, east, north = lon0 - 0.12, lat0 - 0.12, lon0 + 0.12, lat0 + 0.12
    else:
        return {"type": "FeatureCollection", "features": []}
    feats = []
    for row in firms_rows:
        try:
            lat = float(row["latitude"])
            lon = float(row["longitude"])
        except Exception:
            continue
        if south <= lat <= north and west <= lon <= east:
            feats.append(
                {
                    "type": "Feature",
                    "properties": {
                        "acq_date": row.get("acq_date"),
                        "acq_time": row.get("acq_time"),
                        "bright_ti4": row.get("bright_ti4"),
                        "confidence": row.get("confidence"),
                        "satellite": row.get("satellite"),
                    },
                    "geometry": {"type": "Point", "coordinates": [lon, lat]},
                }
            )
    return {"type": "FeatureCollection", "features": feats}


def light_update(fire: dict, firms_rows: list[dict]) -> dict:
    pack = WORK / fire["slug"]
    pack.mkdir(parents=True, exist_ok=True)
    uid = fire["unique_id"]
    loc_gj = bmp.query_geojson(bmp.WFIGS_LOC, f"UniqueFireIdentifier='{uid}'")
    perim_gj = bmp.query_geojson(bmp.WFIGS_PERIM, f"attr_UniqueFireIdentifier='{uid}'")
    if not perim_gj.get("features"):
        perim_gj = bmp.query_geojson(bmp.WFIGS_PERIM, f"poly_IncidentName='{fire['wfigs_name']}'")
    evac_gj = bmp.query_geojson(bmp.OEM_EVAC, f"Fire_Name LIKE '{fire['evac_like']}'")
    loc_attrs = fire["attrs"]
    if loc_gj.get("features"):
        loc_attrs = (loc_gj["features"][0].get("properties") or loc_attrs)
    hot_gj = firms_in_bbox(perim_gj, loc_attrs, firms_rows)
    write_layers(pack, fire, loc_gj, perim_gj, evac_gj, hot_gj)

    acres = loc_attrs.get("IncidentSize") or fire.get("reported_acres") or fire["acres"]
    contained = loc_attrs.get("PercentContained")
    complexity = loc_attrs.get("IncidentComplexityLevel") or fire["complexity"]
    gis_acres = None
    if perim_gj.get("features"):
        gis_acres = (perim_gj["features"][0].get("properties") or {}).get("poly_GISAcres")
    irwin = (loc_attrs.get("IrwinID") or "").strip("{}")
    discovered = bmp.ts_ms(loc_attrs.get("FireDiscoveryDateTime"))

    (pack / "CAPTURE_TIMESTAMP_UTC.txt").write_text(
        dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") + "\n",
        encoding="utf-8",
    )

    return {
        "pack": pack,
        "loc_gj": loc_gj,
        "perim_gj": perim_gj,
        "evac_gj": evac_gj,
        "hot_gj": hot_gj,
        "loc_attrs": loc_attrs,
        "acres": acres,
        "contained": contained,
        "complexity": complexity,
        "gis_acres": gis_acres,
        "irwin": irwin,
        "discovered": discovered,
        "n_hot": len(hot_gj.get("features") or []),
        "n_evac": len(evac_gj.get("features") or []),
    }


def heavy_nifc(fire: dict, pack: Path) -> tuple[int, int]:
    if not fire.get("nifc_folder"):
        log("  no NIFC folder — skip heavy")
        return 0, 0
    dest_root = pack / "official_maps"
    dest_root.mkdir(parents=True, exist_ok=True)
    nifc_url = f"{bmp.NIFC_BASE}/{fire['nifc_folder']}/"
    log(f"  listing NIFC {nifc_url}")
    remote = walk_ftp(nifc_url)
    keep = {".pdf", ".kmz", ".kml", ".zip", ".jpg", ".jpeg", ".png"}
    to_get = []
    skipped = 0
    for rel, url in remote:
        ext = Path(rel).suffix.lower()
        if ext not in keep or rel.lower().endswith(".gdb.zip"):
            continue
        dest = dest_root / rel
        if dest.exists() and dest.stat().st_size > 0:
            skipped += 1
            continue
        to_get.append((url, dest))
    log(f"  NIFC new={len(to_get)} already={skipped}")
    ok = 0
    failed = 0
    for i, (url, dest) in enumerate(to_get, 1):
        if bmp.download_file(url, dest):
            ok += 1
        else:
            failed += 1
        if i % 25 == 0 or i == len(to_get):
            log(f"  NIFC progress {i}/{len(to_get)} ok={ok} failed={failed}")
    return ok, failed


def refresh_briefing_and_ir(pack: Path, slug: str) -> tuple[list[tuple[str, str]], Path | None]:
    pri = pack / "ATAK_PRIORITY_LOAD"
    pri.mkdir(parents=True, exist_ok=True)
    ir_kmzs = sorted((pack / "official_maps").rglob("*.kmz")) if (pack / "official_maps").exists() else []
    latest_ir = ir_kmzs[-1] if ir_kmzs else None
    if latest_ir:
        dest = pri / f"IR_Latest_{latest_ir.name}"
        shutil.copy2(latest_ir, dest)
    briefing = []
    products = pack / "official_maps" / "Products"
    brief_dir = pack / "official_maps" / "TODAY_BRIEFING"
    if products.exists():
        # Date folders only. Names like Final or 20260821_Transition sort after
        # the real last ops day and often have no ops/brief/iap map.
        dated = sorted(
            p for p in products.iterdir() if p.is_dir() and re.fullmatch(r"\d{8}", p.name)
        )
        if dated:
            latest = dated[-1]
            brief_dir.mkdir(parents=True, exist_ok=True)
            for prefix, short in (
                ("ops_", "00_OPS_MAP.pdf"),
                ("brief_", "01_BRIEF_MAP.pdf"),
                ("iap_", "02_IAP.pdf"),
                ("evac_", "03_EVAC_MAP.pdf"),
            ):
                cands = sorted(latest.glob(f"{prefix}*.pdf"))
                if cands:
                    shutil.copy2(cands[0], brief_dir / short)
                    briefing.append((short, f"browse/official_maps/TODAY_BRIEFING/{short}"))
    return briefing, latest_ir


def rebuild_priority_zip(pack: Path, slug: str) -> Path:
    pri = pack / "ATAK_PRIORITY_LOAD"
    zpath = pack / f"{slug}_ATAK_PRIORITY.zip"
    bmp.zip_dir(pri, zpath)
    return zpath


def rebuild_heavy_zips(pack: Path, slug: str) -> None:
    maps = pack / "official_maps"
    maps_zip = pack / f"{slug}_OFFICIAL_MAPS.zip"
    map_files = [p for p in maps.rglob("*") if p.is_file()] if maps.exists() else []
    if map_files:
        bmp.zip_dir(maps, maps_zip)
    else:
        if maps_zip.exists():
            maps_zip.unlink()
        if maps.exists():
            shutil.rmtree(maps)
    bmp.zip_dir(
        pack,
        pack / f"{slug}_ATAK_FULL.zip",
        predicate=lambda p: p.suffix.lower() != ".zip" or "official_maps" in p.parts,
    )


def write_generated_page(fire: dict, meta: dict, briefing: list, latest_ir: Path | None) -> None:
    pack = meta["pack"]
    slug = fire["slug"]
    title = fire["title"]
    pri_zip = pack / f"{slug}_ATAK_PRIORITY.zip"
    maps_zip = pack / f"{slug}_OFFICIAL_MAPS.zip"
    full_zip = pack / f"{slug}_ATAK_FULL.zip"
    pri_sz = pri_zip.stat().st_size if pri_zip.exists() else 0
    maps_sz = maps_zip.stat().st_size if maps_zip.exists() else 0
    full_sz = full_zip.stat().st_size if full_zip.exists() else 0
    evac_gj = meta["evac_gj"]
    if evac_gj.get("features"):
        evac_html = "<tr><th>Level</th><th>Zone</th><th>Pop</th><th>Structures</th></tr>" + "".join(
            f"<tr><td>{html.escape(str((f.get('properties') or {}).get('Fire_Evacuation_Level')))}</td>"
            f"<td>{html.escape(str((f.get('properties') or {}).get('Evac_Area_Name')))}</td>"
            f"<td>{html.escape(str((f.get('properties') or {}).get('PopulationWithin')))}</td>"
            f"<td>{html.escape(str((f.get('properties') or {}).get('StructuresWithin')))}</td></tr>"
            for f in evac_gj.get("features") or []
        )
    else:
        evac_html = "<tr><td colspan='4'>No active OEM evacuation polygons published for this fire at capture.</td></tr>"
    brief_html = "".join(
        f'<li><a href="{href}">{html.escape(label.replace("_", " ").replace(".pdf", ""))}</a></li>'
        for label, href in briefing
    ) or "<li>No IAP/ops PDFs in the NIFC products folder at capture.</li>"
    ir_note = (
        f'<li><a href="browse/ATAK_PRIORITY_LOAD/{html.escape("IR_Latest_" + latest_ir.name)}">Latest IR KMZ</a></li>'
        if latest_ir
        else ""
    )
    maps_btn = (
        f'<a class="btn secondary" href="{slug}_OFFICIAL_MAPS.zip">Official NIFC maps ({bmp.human_size(maps_sz)})</a>'
        if maps_sz
        else ""
    )
    full_btn = (
        f'<a class="btn secondary" href="{slug}_ATAK_FULL.zip">Full mission package ({bmp.human_size(full_sz)})</a>'
        if full_sz
        else ""
    )
    nifc_url = f"{bmp.NIFC_BASE}/{fire['nifc_folder']}/" if fire.get("nifc_folder") else bmp.NIFC_BASE + "/"
    captured = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    loc_attrs = meta["loc_attrs"]
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} Fire — ATAK / TAK Data</title>
  <meta name="description" content="{html.escape(title)} {YEAR} wildfire ATAK/TAK mission package for {html.escape(fire['county'])} County, Oregon. Perimeter, evacuations, hotspots, and official NIFC maps.">
  <link rel="canonical" href="https://gptakserver.net/missions/{mission_rel(YEAR, slug)}">
  <link rel="icon" href="/favicon.ico" sizes="any">
  <style>{bmp.PAGE_CSS}</style>
</head>
<body>
  <p class="muted"><a href="/missions/">← All mission packages</a> · <a href="/missions/faq.html">About these packages</a> · {YEAR} Fires</p>
  <h1>{html.escape(title)} Fire — ATAK / TAK package</h1>
  <p class="muted">{html.escape(fire['county'])} County, OR · ~{fire['miles_from_gp']} mi from Grants Pass · {html.escape(str(loc_attrs.get('IncidentShortDescription') or fire['near']))}</p>

  <div class="warn">
    <strong>Life safety:</strong> Use Genasys / county sheriff / ODF for evacuation decisions.
    This package is situational awareness for ATAK/TAK users and may lag live conditions.
    Last updated {html.escape(captured)}.
  </div>

  <div class="card">
    <table>
      <tr><th>Size</th><td>{html.escape(format_gis_acres(meta['acres']))} acres</td></tr>
      <tr><th>GIS acres</th><td>{html.escape(format_gis_acres(meta['gis_acres']))}</td></tr>
      <tr><th>Contained</th><td>{html.escape(format_contained(meta['contained']))}</td></tr>
      <tr><th>Complexity</th><td>{html.escape(meta['complexity'] or "—")}</td></tr>
      <tr><th>Started</th><td>{html.escape(meta['discovered'])}</td></tr>
      <tr><th>Unique ID</th><td><code>{html.escape(fire['unique_id'])}</code></td></tr>
    </table>
  </div>

  <h2>Quick downloads</h2>
  <div class="card">
    <a class="btn" href="{slug}_ATAK_PRIORITY.zip">ATAK Priority load ({bmp.human_size(pri_sz)})</a>
    {full_btn}
    {maps_btn}
  </div>
  <p class="muted">Priority = KMZ layers for ATAK Import. Full = data tree + official maps. Official maps = IAP/ops/brief/IR from ftp.wildfire.gov.</p>

  <h2>Latest briefing maps (PDF)</h2>
  <div class="card"><ul>{brief_html}</ul></div>

  <h2>ATAK import — priority KMZ/KML</h2>
  <div class="card">
    <p>On device: <strong>Import Manager</strong> → pick files (or download zip and extract).</p>
    <table>
      <tr><th>Layer</th><th>File</th></tr>
      <tr><td>Fire perimeter (WFIGS)</td><td><a href="browse/ATAK_PRIORITY_LOAD/{html.escape(fire['perim_name'])}.kmz">Perimeter.kmz</a></td></tr>
      <tr><td>Incident origin</td><td><a href="browse/ATAK_PRIORITY_LOAD/{html.escape(fire['point_name'])}.kmz">Point.kmz</a></td></tr>
      <tr><td>Evac zones</td><td><a href="browse/ATAK_PRIORITY_LOAD/{html.escape(fire['evac_name'])}.kmz">Evac.kmz</a></td></tr>
      <tr><td>Hotspots (VIIRS 24h)</td><td><a href="browse/ATAK_PRIORITY_LOAD/{html.escape(fire['hot_name'])}.kmz">Hotspots.kmz</a> ({meta['n_hot']} points)</td></tr>
      {ir_note}
    </table>
  </div>

  <h2>Evacuation zones at capture</h2>
  <div class="card"><table>{evac_html}</table></div>

  <h2>Browse entire package</h2>
  <div class="card">
    <ul>
      <li><a href="browse/">browse/</a> — full tree (kml, geojson, official_maps, README)</li>
    </ul>
  </div>

  <h2>Related live systems</h2>
  <div class="card">
    <ul>
      <li><a href="https://map.gptakserver.net/">CloudTAK map</a></li>
      <li><a href="https://protect.genasys.com/hazards/{html.escape((meta['irwin'] or '').lower())}">Genasys Protect (IRWIN id)</a></li>
      <li><a href="{html.escape(nifc_url)}">NIFC official map FTP</a></li>
      <li><a href="https://firms.modaps.eosdis.nasa.gov/map/">NASA FIRMS</a></li>
    </ul>
  </div>

  <p class="muted">NIFC product source: {html.escape(fire['unique_id'])} · Not for life-safety sole source. Updated {html.escape(captured)}.</p>
</body>
</html>
"""
    (pack / "index.html").write_text(page, encoding="utf-8")


def _sort_key(row: dict) -> tuple[float, float]:
    try:
        acres = float(row.get("acres") or 0)
    except (TypeError, ValueError):
        acres = 0.0
    try:
        miles = float(row.get("miles") or 0)
    except (TypeError, ValueError):
        miles = 0.0
    return (-acres, miles)


def package_years_on_disk() -> list[int]:
    years = []
    for path in Path("/home/dad").glob("mission-packages-*"):
        tail = path.name.rsplit("-", 1)[-1]
        if path.is_dir() and tail.isdigit():
            years.append(int(tail))
    return sorted(set(years))


def ensure_year_archives(today: dt.date) -> list[Path]:
    """Zip each finished calendar year once. Skip the generated per-fire zips."""
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    saved = []
    for year in package_years_on_disk():
        if year >= today.year:
            continue
        src = work_root(year)
        if not src.is_dir() or not any(src.iterdir()):
            continue
        dest = ARCHIVE_DIR / f"{year}-mission-packages.zip"
        if dest.exists() and dest.stat().st_size > 0:
            log(f"year archive {year} already saved ({bmp.human_size(dest.stat().st_size)})")
            saved.append(dest)
            continue
        partial = dest.with_name(dest.name + ".partial")
        if partial.exists():
            partial.unlink()
        log(f"archiving {year} from {src}")
        excludes: list[str] = []
        for suffix in ("_ATAK_PRIORITY.zip", "_ATAK_FULL.zip", "_OFFICIAL_MAPS.zip"):
            excludes.extend(["-x", f"{src.name}/*/*{suffix}"])
        subprocess.run(
            ["zip", "-r", "-q", str(partial), src.name, *excludes],
            cwd=src.parent,
            check=True,
        )
        partial.rename(dest)
        log(f"archived {year} ({bmp.human_size(dest.stat().st_size)})")
        saved.append(dest)
    return saved


def publish_archives(paths: list[Path]) -> None:
    missing = []
    for path in paths:
        web = WEB / "archives" / path.name
        try:
            same = web.is_file() and web.stat().st_size == path.stat().st_size
        except OSError:
            same = False
        if not same:
            missing.append(path)
    if not missing:
        return
    log(f"publishing {len(missing)} year archive(s)")
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-v",
            f"{ARCHIVE_DIR}:/src:ro",
            "-v",
            "/var/www/gptakserver:/site",
            "alpine:latest",
            "sh",
            "-c",
            "mkdir -p /site/missions/archives && cp -a /src/*.zip /site/missions/archives/ && chmod -R a+rX /site/missions/archives",
        ],
        check=True,
    )


def write_missions_index(sections: dict[int, list[dict]], archives: list[tuple[int, int]] | None = None) -> str:
    now = dt.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    blocks = []
    for year in sorted(sections, reverse=True):
        lis = []
        for s in sorted(sections[year], key=_sort_key):
            contained = s.get("contained")
            ctxt = f"{contained}% contained" if contained is not None else "containment n/a"
            blurb = (
                f"{s.get('county') or 'OR'} County · ~{s.get('miles')} mi · "
                f"{format_gis_acres(s.get('acres'))} acres · {s.get('complexity') or '—'} · {ctxt}"
            )
            href = mission_rel(year, s["slug"])
            lis.append(
                f'      <li><a href="{html.escape(href)}">{html.escape(s["title"])} Fire</a> — {html.escape(blurb)}</li>'
            )
        note = f"Updated {html.escape(now)}." if year == YEAR else "Kept from that season."
        blocks.append(
            f"  <h2>{year} Fires</h2>\n"
            f"  <p class=\"muted\">Major wildfires within 60 miles of Grants Pass (100+ acres or Type 1–3). {note}</p>\n"
            f"  <ul>\n{chr(10).join(lis)}\n  </ul>"
        )
    body = "\n\n".join(blocks) or '  <p class="muted">No mission packages published yet.</p>'
    archive_html = ""
    if archives:
        items = []
        for year, size in sorted(archives, reverse=True):
            items.append(
                f'      <li><a href="archives/{year}-mission-packages.zip">{year} mission packages</a>'
                f" — {html.escape(bmp.human_size(size))}</li>"
            )
        archive_html = (
            "  <h2>Yearly archives</h2>\n"
            "  <p class=\"muted\">One zip of each finished calendar year. The fire pages stay up.</p>\n"
            "  <ul>\n" + "\n".join(items) + "\n  </ul>\n"
        )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TAK Mission Packages — gptakserver.net</title>
  <meta name="description" content="ATAK / TAK mission packages for wildfires within 60 miles of Grants Pass, Oregon.">
  <link rel="canonical" href="https://gptakserver.net/missions/">
  <link rel="icon" href="/favicon.ico" sizes="any">
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 760px; margin: 2rem auto; padding: 0 1rem; background: #0f1419; color: #e7ecf1; }}
    a {{ color: #6cb6ff; }}
    h1 {{ font-size: 1.6rem; }}
    h2 {{ font-size: 1.15rem; margin-top: 2rem; border-bottom: 1px solid #2a3540; padding-bottom: .35rem; }}
    .muted {{ color: #9aa7b5; }}
    li {{ margin: .55rem 0; }}
  </style>
</head>
<body>
  <p class="muted"><a href="/">← Grants Pass TAK Server</a></p>
  <h1>TAK / ATAK Mission Packages</h1>
  <p class="muted">Public situational-awareness packages. Not a substitute for Genasys / sheriff / ODF orders.</p>
  <p class="muted"><a href="faq.html">What these packages are and how to use them</a></p>
  <p class="muted">Active NIFC year: {YEAR}. When a newer Oregon incident folder is published, new fires are added here and older years stay listed.</p>

{body}

{archive_html}
</body>
</html>
"""


def current_sitemap_locs() -> set[str]:
    text = ""
    if SITEMAP.exists():
        text = SITEMAP.read_text(encoding="utf-8", errors="replace")
    elif SITEMAP_SRC.exists():
        text = SITEMAP_SRC.read_text(encoding="utf-8", errors="replace")
    return set(re.findall(r"<loc>([^<]+)</loc>", text))


def path_lastmod(path: Path, fallback: str) -> str:
    try:
        return dt.datetime.fromtimestamp(path.stat().st_mtime).date().isoformat()
    except OSError:
        return fallback


def format_contained(value) -> str:
    if value is None or value == "":
        return "not reported"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if number == int(number):
        return f"{int(number)}%"
    return f"{number:g}%"


def format_gis_acres(value) -> str:
    """One decimal at most. WFIGS sends a long float next to the rounded size."""
    if value is None or value == "":
        return "—"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    rounded = round(number, 1)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.1f}"


def write_sitemap(rels: list[str]) -> str:
    today = dt.date.today().isoformat()
    urls = [
        ("https://gptakserver.net/", path_lastmod(SEO / "index.html", today), "weekly", "1.0"),
        ("https://gptakserver.net/missions/", today, "weekly", "0.8"),
        ("https://gptakserver.net/missions/faq.html", path_lastmod(SEO / "missions-faq.html", "2026-10-08"), "monthly", "0.5"),
        ("https://gptakserver.net/credits.html", path_lastmod(SEO / "credits.html", "2026-10-08"), "yearly", "0.3"),
        ("https://gptakserver.net/uv-pro/", path_lastmod(SEO / "uv-pro" / "index.html", "2026-10-10"), "monthly", "0.6"),
        ("https://gptakserver.net/getting-started/", path_lastmod(SEO / "getting-started" / "index.html", "2026-11-12"), "monthly", "0.7"),
        ("https://gptakserver.net/services/", path_lastmod(SEO / "services" / "index.html", "2026-11-12"), "monthly", "0.6"),
    ]
    for rel in rels:
        urls.append((f"https://gptakserver.net/missions/{rel}", today, "weekly", "0.6"))
    body = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for loc, lastmod, freq, pri in urls:
        body += [
            "  <url>",
            f"    <loc>{loc}</loc>",
            f"    <lastmod>{lastmod}</lastmod>",
            f"    <changefreq>{freq}</changefreq>",
            f"    <priority>{pri}</priority>",
            "  </url>",
        ]
    body.append("</urlset>")
    return "\n".join(body) + "\n"


FOLDER_BLURBS = {
    "kml": "KML overlays",
    "geojson": "GeoJSON layers",
    "csv": "CSV tables",
    "ATAK_PRIORITY_LOAD": "KMZ files to import first in ATAK",
    "official_maps": "Official incident maps, IR products, and briefing PDFs",
}

BROWSE_PAGE_NOTE = (
    "Each folder is a file list. KML, GeoJSON, and CSV are the map layers. "
    "ATAK_PRIORITY_LOAD holds the KMZ files to import first. "
    "official_maps holds the incident PDFs and IR products when those were published."
)


def write_browse_folder_indexes(
    browse: Path,
    title: str,
    public_browse: str,
    output: Path | None = None,
) -> int:
    """Write index.html in each folder under browse.

    Caddy does not list directories, so a link to csv/ or kml/ is a 404
    until that folder has its own page. File links are to the files themselves.
    """
    out_root = output if output is not None else browse
    folders = sorted((p for p in browse.iterdir() if p.is_dir()), key=lambda p: p.name.lower())
    written = 0
    for folder in folders:
        files = [
            p
            for p in folder.rglob("*")
            if p.is_file() and p.name != "index.html"
        ]
        files.sort(key=lambda p: p.relative_to(folder).as_posix().lower())
        groups: dict[str, list[Path]] = {}
        for path in files:
            rel = path.relative_to(folder)
            key = rel.parts[0] if len(rel.parts) > 1 else ""
            groups.setdefault(key, []).append(rel)
        sections = []
        for key in sorted(groups, key=lambda item: (item == "", item.lower())):
            rows = []
            for rel in groups[key]:
                href = "/".join(urllib.parse.quote(part) for part in rel.parts)
                rows.append(
                    f'<li><a href="{href}">{html.escape(rel.as_posix())}</a></li>'
                )
            heading = "Files" if key == "" else key
            sections.append(
                f"<h2>{html.escape(heading)}</h2>\n<ul>\n{''.join(rows)}\n</ul>"
            )
        if sections:
            body = "\n".join(sections)
        else:
            body = f"<p>No files were published in this folder for {html.escape(title)}.</p>"
        others = []
        for sibling in folders:
            if sibling.name == folder.name:
                continue
            others.append(
                f'<li><a href="../{html.escape(sibling.name)}/">{html.escape(sibling.name)}/</a></li>'
            )
        sibling_html = ""
        if others:
            sibling_html = f"<h2>Other folders</h2>\n<ul>{''.join(others)}</ul>"
        blurb = f"{FOLDER_BLURBS.get(folder.name, 'Files published')} for {title}."
        canonical = f"{public_browse.rstrip('/')}/{urllib.parse.quote(folder.name)}/"
        page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(folder.name)} — {html.escape(title)}</title>
<meta name="description" content="{html.escape(blurb)}">
<link rel="canonical" href="{html.escape(canonical)}">
<style>body{{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;background:#0f1419;color:#e7ecf1}}a{{color:#6cb6ff}} h1,h2{{font-weight:600}} li{{margin:.35rem 0}}</style>
</head><body>
<p><a href="../">← Browse {html.escape(title)}</a> · <a href="../../">{html.escape(title)}</a></p>
<h1>{html.escape(folder.name)}</h1>
<p>{html.escape(blurb)}</p>
{body}
{sibling_html}
</body></html>
"""
        dest = out_root / folder.name
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "index.html").write_text(page, encoding="utf-8")
        written += 1
    return written


def stage_generated(fire: dict, heavy: bool) -> None:
    pack = WORK / fire["slug"]
    dest = stage_dir(fire["slug"])
    browse = dest / "browse"
    browse.mkdir(parents=True, exist_ok=True)
    if (pack / "index.html").exists():
        shutil.copy2(pack / "index.html", dest / "index.html")
    pri = pack / f"{fire['slug']}_ATAK_PRIORITY.zip"
    if pri.exists():
        shutil.copy2(pri, dest / pri.name)
    if heavy:
        for name in (f"{fire['slug']}_OFFICIAL_MAPS.zip", f"{fire['slug']}_ATAK_FULL.zip"):
            src = pack / name
            if src.exists() and src.stat().st_size > 22:
                shutil.copy2(src, dest / name)
    light_folders = ("kml", "geojson", "csv", "ATAK_PRIORITY_LOAD")
    maps = pack / "official_maps"
    has_maps = maps.exists() and any(p.is_file() for p in maps.rglob("*"))
    folders = light_folders + (("official_maps",) if heavy and has_maps else ())
    for folder in folders:
        src = pack / folder
        if src.exists():
            target = browse / folder
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(src, target)
    for extra in ("README_MISSION.md", "GIS_LIVE_LINKS.md", "CAPTURE_TIMESTAMP_UTC.txt"):
        src = pack / extra
        if src.exists():
            shutil.copy2(src, browse / extra)
    entries = []
    for p in sorted(browse.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        if p.name == "index.html":
            continue
        label = p.name + ("/" if p.is_dir() else "")
        entries.append(f'<li><a href="{html.escape(p.name)}{"/" if p.is_dir() else ""}">{html.escape(label)}</a></li>')
    (browse / "index.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Browse {html.escape(fire['title'])}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;background:#0f1419;color:#e7ecf1}}a{{color:#6cb6ff}}</style>
</head><body>
<p><a href="../">← {html.escape(fire['title'])}</a></p>
<h1>Browse {html.escape(fire['title'])}</h1>
<ul>{''.join(entries)}</ul>
<p>{html.escape(BROWSE_PAGE_NOTE)}</p>
</body></html>
""",
        encoding="utf-8",
    )
    rel = mission_rel(YEAR, fire["slug"]).strip("/")
    write_browse_folder_indexes(
        browse,
        fire["title"],
        f"https://gptakserver.net/missions/{rel}/browse",
    )


def docker_publish() -> None:
    if not any(STAGE.iterdir()):
        log("nothing staged")
        return
    cmd = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{STAGE}:/src:ro",
        "-v",
        "/var/www/gptakserver:/site",
        "alpine:latest",
        "sh",
        "-c",
        r"""
set -eu
cp /src/index.html /site/missions/index.html
if [ -f /src/faq.html ]; then
  cp /src/faq.html /site/missions/faq.html
fi
if [ -f /src/sitemap.xml ]; then
  cp /src/sitemap.xml /site/sitemap.xml
fi
publish_one() {
  src="$1"
  dest="$2"
  # A heavy stage carries official_maps. Replace that fire so older hand-built
  # files do not linger beside the generated package.
  if [ -d "$src/browse/official_maps" ]; then
    rm -rf "$dest"
  fi
  mkdir -p "$dest"
  if [ -f "$src/index.html" ]; then
    cp "$src/index.html" "$dest/index.html"
  fi
  for z in "$src"/*.zip; do
    [ -f "$z" ] || continue
    cp "$z" "$dest/"
  done
  if [ -d "$src/browse" ]; then
    mkdir -p "$dest/browse"
    cp -a "$src/browse/." "$dest/browse/"
  fi
}
for d in /src/*; do
  [ -d "$d" ] || continue
  name=$(basename "$d")
  # Later years are staged as /src/<year>/<slug>. 2026 stays flat.
  if echo "$name" | grep -Eq '^[0-9]{4}$'; then
    mkdir -p "/site/missions/$name"
    for fire in "$d"/*; do
      [ -d "$fire" ] || continue
      publish_one "$fire" "/site/missions/$name/$(basename "$fire")"
    done
  else
    publish_one "$d" "/site/missions/$name"
  fi
done
chmod -R a+rX /site/missions
""",
    ]
    log("publishing via docker")
    subprocess.run(cmd, check=True)


def already_hosted(slug: str) -> bool:
    return (WEB / mission_rel(YEAR, slug).strip("/")).is_dir()


def main() -> int:
    state = load_state()
    saved = state.get("active_year")
    try:
        saved_year = int(saved) if saved is not None else None
    except (TypeError, ValueError):
        saved_year = None
    use_year(discover_nifc_year(saved_year))
    state["active_year"] = YEAR
    log(f"active year {YEAR}")

    WORK.mkdir(parents=True, exist_ok=True)
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)

    log(f"discovering major {YEAR} fires within 60 mi")
    raw = discover_major()
    log(f"  discovered {len(raw)}")
    folders = []
    try:
        folders = list_nifc_folders()
        log(f"  NIFC Oregon folders {len(folders)}")
    except Exception as exc:
        log(f"  NIFC folder list failed: {exc}")

    fires = [resolve_fire(r, folders, state) for r in raw]
    fires = [f for f in fires if str(f["unique_id"]).startswith(f"{YEAR}-")]
    for f in fires:
        log(
            f"  {f['title']} {f['unique_id']} {f['acres']}ac {f['contained']}% "
            f"{f['miles_from_gp']}mi slug={f['slug']} nifc={f['nifc_folder']}"
        )
    if not fires:
        log(f"no {YEAR} fires to update — keeping existing packages")

    log("downloading FIRMS VIIRS NOAA-20 24h")
    firms_rows = []
    try:
        raw_csv = bmp.fetch_bytes(bmp.FIRMS_CSV, timeout=180).decode("utf-8", "replace")
        firms_rows = list(csv.DictReader(io.StringIO(raw_csv)))
        log(f"  FIRMS rows {len(firms_rows)}")
    except Exception as exc:
        log(f"  FIRMS failed ({exc})")

    summaries = []
    sitemap_changed = False
    old_locs = current_sitemap_locs()

    for fire in fires:
        hosted = already_hosted(fire["slug"])
        is_new = not hosted and not (WORK / fire["slug"]).exists()
        is_open = fire["contained"] is None or fire["contained"] < 100
        maps_zip = WORK / fire["slug"] / f"{fire['slug']}_OFFICIAL_MAPS.zip"
        needs_maps = not maps_zip.exists()
        do_heavy = bool(is_new or is_open or needs_maps)
        log(
            f"=== {fire['title']} light{' + heavy' if do_heavy else ''} "
            f"new={is_new} open={is_open} needs_maps={needs_maps} ==="
        )
        try:
            meta = light_update(fire, firms_rows)
            briefing: list[tuple[str, str]] = []
            latest_ir = None
            new_files = 0
            nifc_failed = 0
            if do_heavy:
                new_files, nifc_failed = heavy_nifc(fire, meta["pack"])
            briefing, latest_ir = refresh_briefing_and_ir(meta["pack"], fire["slug"])
            rebuild_priority_zip(meta["pack"], fire["slug"])
            # A failed NIFC file stays missing and is retried next heavy run.
            # Do not publish a partial official-maps tree over the live package.
            publish_maps = do_heavy and nifc_failed == 0
            if publish_maps:
                rebuild_heavy_zips(meta["pack"], fire["slug"])
            write_generated_page(fire, meta, briefing, latest_ir)
            stage_generated(fire, heavy=publish_maps)
            summaries.append(
                {
                    "slug": fire["slug"],
                    "title": fire["title"],
                    "county": fire["county"],
                    "miles": fire["miles_from_gp"],
                    "acres": meta["acres"],
                    "contained": meta["contained"],
                    "complexity": meta["complexity"],
                    "n_hot": meta["n_hot"],
                    "n_evac": meta["n_evac"],
                    "heavy_new": new_files,
                }
            )
            state.setdefault("fires", {})[fire["unique_id"]] = {
                "slug": fire["slug"],
                "title": fire["title"],
                "nifc_folder": fire["nifc_folder"],
                "last_run": dt.datetime.now(dt.timezone.utc).isoformat(),
                "last_heavy": do_heavy,
            }
        except Exception as exc:
            log(f"  FAILED {fire['slug']}: {exc}")
            raise

    if fires:
        bmp.write_json(WORK / "build_summary.json", summaries)
        sections = archived_sections(YEAR)
        sections[YEAR] = summaries
    else:
        sections = archived_sections(YEAR)
        kept = load_year_summary(YEAR)
        if kept:
            sections[YEAR] = kept
        summaries = kept

    archives = ensure_year_archives(dt.date.today())
    publish_archives(archives)
    archive_meta = [(int(path.name.split("-", 1)[0]), path.stat().st_size) for path in archives]
    (STAGE / "index.html").write_text(write_missions_index(sections, archive_meta), encoding="utf-8")

    rels = [mission_rel(year, row["slug"]) for year, rows in sections.items() for row in rows]
    rels.extend(f"archives/{year}-mission-packages.zip" for year, _size in archive_meta)
    wanted = {f"https://gptakserver.net/missions/{rel}" for rel in rels}
    wanted.add("https://gptakserver.net/missions/")
    wanted.add("https://gptakserver.net/missions/faq.html")
    shutil.copy2(SEO / "missions-faq.html", STAGE / "faq.html")
    sitemap_xml = write_sitemap(rels)
    (STAGE / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")
    SITEMAP_SRC.write_text(sitemap_xml, encoding="utf-8")
    sitemap_changed = not wanted.issubset(old_locs)
    log("sitemap updated (new fire page)" if sitemap_changed else "sitemap refreshed")

    save_state(state)
    docker_publish()
    log(f"done fires={len(summaries)} sitemap_changed={sitemap_changed}")
    for s in summaries:
        log(f"  {s['slug']}: {s['acres']}ac {s['contained']}% evac={s['n_evac']} hot={s['n_hot']} nifc_new={s['heavy_new']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
