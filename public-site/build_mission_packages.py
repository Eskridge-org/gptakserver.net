#!/usr/bin/env python3
"""Build ATAK/TAK mission packages for major 2026 fires within 60 mi of Grants Pass."""

from __future__ import annotations

import csv
import datetime as dt
import html
import io
import json
import math
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from xml.sax.saxutils import escape

UA = "gptakserver-missions/1.0 (https://gptakserver.net; devin@eskridge.org)"
WFIGS_PERIM = (
    "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
    "WFIGS_Interagency_Perimeters_YearToDate/FeatureServer/0"
)
WFIGS_LOC = (
    "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
    "WFIGS_Incident_Locations_YearToDate/FeatureServer/0"
)
OEM_EVAC = (
    "https://services.arcgis.com/uUvqNMGPm7axC2dD/arcgis/rest/services/"
    "Fire_Evacuation_Areas_Public/FeatureServer/0"
)
FIRMS_CSV = (
    "https://firms.modaps.eosdis.nasa.gov/data/active_fire/noaa-20-viirs-c2/csv/"
    "J1_VIIRS_C2_USA_contiguous_and_Hawaii_24h.csv"
)
NIFC_BASE = (
    "https://ftp.wildfire.gov/public/incident_specific_maps/pacific_nw/"
    "2026_Incidents_Oregon"
)

# Major = 100+ acres or Type 1–3, within 60 mi of Grants Pass.
FIRES = [
    {
        "slug": "Fielder_Mountain",
        "title": "Fielder Mountain",
        "wfigs_name": "Fielder Mtn",
        "unique_id": "2026-OR712S-030327",
        "evac_like": "%Fielder%",
        "nifc_folder": "2026_FielderMtn",
        "county": "Jackson",
        "near": "Rogue River / Grants Pass",
        "miles_from_gp": 6.3,
    },
    {
        "slug": "Woodrat_Mountain",
        "title": "Woodrat Mountain",
        "wfigs_name": "Woodrat Mountain",
        "unique_id": "2026-ORMED-711175",
        "evac_like": "%Woodrat%",
        "nifc_folder": "2026_WoodratMountain",
        "county": "Jackson",
        "near": "Jacksonville",
        "miles_from_gp": 22.4,
    },
    {
        "slug": "I5_MM_57_NB",
        "title": "I-5 MM 57 NB",
        "wfigs_name": "I5 MM 57 NB",
        "unique_id": "2026-OR712S-020327",
        "evac_like": "%I5%MM%57%",
        "nifc_folder": "2026_I5MM57NB",
        "county": "Josephine",
        "near": "Grants Pass",
        "miles_from_gp": 1.7,
    },
]


def log(msg: str) -> None:
    print(msg, flush=True)


def fetch_bytes(url: str, timeout: int = 180) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_json(url: str, timeout: int = 180) -> dict:
    return json.loads(fetch_bytes(url, timeout=timeout).decode("utf-8", "replace"))


def query_geojson(base: str, where: str) -> dict:
    url = (
        f"{base}/query?where={urllib.parse.quote(where)}"
        "&outFields=*&returnGeometry=true&outSR=4326&f=geojson&resultRecordCount=2000"
    )
    return fetch_json(url)


def query_json(base: str, where: str, geometry: bool = False) -> dict:
    url = (
        f"{base}/query?where={urllib.parse.quote(where)}"
        f"&outFields=*&returnGeometry={'true' if geometry else 'false'}"
        "&outSR=4326&f=json&resultRecordCount=2000"
    )
    return fetch_json(url)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2), encoding="utf-8")


def kmz_write(kml_path: Path) -> Path:
    kmz_path = kml_path.with_suffix(".kmz")
    with zipfile.ZipFile(kmz_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(kml_path, arcname=kml_path.name)
    return kmz_path


def coords_kml(coords, altitude=None) -> str:
    if not coords:
        return ""
    if isinstance(coords[0], (int, float)):
        lon, lat = coords[0], coords[1]
        return f"{lon},{lat},0"
    return " ".join(coords_kml(c) for c in coords)


def geom_to_kml(geom: dict) -> str:
    if not geom:
        return ""
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    if gtype == "Point":
        return f"<Point><coordinates>{coords_kml(coords)}</coordinates></Point>"
    if gtype == "LineString":
        return f"<LineString><tessellate>1</tessellate><coordinates>{coords_kml(coords)}</coordinates></LineString>"
    if gtype == "Polygon":
        rings = coords or []
        if not rings:
            return ""
        outer = rings[0]
        parts = [
            "<Polygon><extrude>0</extrude><altitudeMode>clampToGround</altitudeMode>"
            f"<outerBoundaryIs><LinearRing><coordinates>{coords_kml(outer)}</coordinates></LinearRing></outerBoundaryIs>"
        ]
        for hole in rings[1:]:
            parts.append(
                f"<innerBoundaryIs><LinearRing><coordinates>{coords_kml(hole)}</coordinates></LinearRing></innerBoundaryIs>"
            )
        parts.append("</Polygon>")
        return "".join(parts)
    if gtype in ("MultiPolygon", "MultiLineString", "MultiPoint", "GeometryCollection"):
        geoms = geom.get("geometries")
        if gtype == "MultiPolygon":
            inner = "".join(geom_to_kml({"type": "Polygon", "coordinates": p}) for p in coords or [])
        elif gtype == "MultiLineString":
            inner = "".join(geom_to_kml({"type": "LineString", "coordinates": p}) for p in coords or [])
        elif gtype == "MultiPoint":
            inner = "".join(geom_to_kml({"type": "Point", "coordinates": p}) for p in coords or [])
        else:
            inner = "".join(geom_to_kml(g) for g in geoms or [])
        return f"<MultiGeometry>{inner}</MultiGeometry>"
    return ""


def feature_name(props: dict, fallback: str) -> str:
    for key in (
        "poly_IncidentName",
        "attr_IncidentName",
        "IncidentName",
        "Fire_Name",
        "Evac_Area_Name",
        "name",
        "Name",
    ):
        val = props.get(key)
        if val:
            return str(val)
    return fallback


def geojson_to_kml(
    gj: dict,
    name: str,
    style_id: str,
    line: str,
    fill: str,
    width: float = 2.0,
    point_color: str | None = None,
) -> str:
    features = gj.get("features") or []
    placemarks = []
    for i, feat in enumerate(features, 1):
        props = feat.get("properties") or {}
        geom = feat.get("geometry") or {}
        title = escape(feature_name(props, f"{name} {i}"))
        desc_bits = []
        for k, v in props.items():
            if v in (None, "", []):
                continue
            if str(k).startswith(("Shape__", "poly_Source", "attr_Source", "GlobalID")):
                continue
            desc_bits.append(f"<b>{escape(str(k))}</b>: {escape(str(v))}")
        desc = "<br/>".join(desc_bits[:40])
        gxml = geom_to_kml(geom)
        if not gxml:
            continue
        placemarks.append(
            f"<Placemark><name>{title}</name><styleUrl>#{style_id}</styleUrl>"
            f"<description><![CDATA[{desc}]]></description>{gxml}</Placemark>"
        )
    icon = ""
    if point_color:
        icon = (
            f"<IconStyle><color>{point_color}</color><scale>1.1</scale>"
            "<Icon><href>http://maps.google.com/mapfiles/kml/paddle/wht-blank.png</href></Icon></IconStyle>"
        )
    kml = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
<Document>
  <name>{escape(name)}</name>
  <Style id="{style_id}">
    <LineStyle><color>{line}</color><width>{width}</width></LineStyle>
    <PolyStyle><color>{fill}</color><fill>1</fill><outline>1</outline></PolyStyle>
    {icon}
  </Style>
  {''.join(placemarks)}
</Document>
</kml>
"""
    return kml


def bbox_of(gj: dict) -> tuple[float, float, float, float] | None:
    xs, ys = [], []

    def walk(c):
        if not c:
            return
        if isinstance(c[0], (int, float)):
            xs.append(float(c[0]))
            ys.append(float(c[1]))
        else:
            for item in c:
                walk(item)

    for feat in gj.get("features") or []:
        geom = feat.get("geometry") or {}
        walk(geom.get("coordinates"))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def haversine(lat1, lon1, lat2, lon2) -> float:
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlamb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dlamb / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def ts_ms(ms) -> str:
    if not ms:
        return ""
    return dt.datetime.fromtimestamp(ms / 1000, tz=dt.timezone.utc).strftime("%Y-%m-%d")


def list_ftp(url: str) -> list[str]:
    if not url.endswith("/"):
        url += "/"
    try:
        raw = fetch_bytes(url).decode("utf-8", "replace")
    except Exception as exc:
        log(f"  FTP list fail {url}: {exc}")
        return []
    hrefs = re.findall(r'href="([^"]+)"', raw)
    out = []
    for h in hrefs:
        if h.startswith("?") or h.startswith("/icons") or h in ("../", "./"):
            continue
        if h.startswith("/public/") and not h[len("/public/incident_specific_maps/pacific_nw/2026_Incidents_Oregon/") :].strip("/"):
            continue
        name = h.split("/")[-2] + "/" if h.endswith("/") else h.split("/")[-1]
        if name in ("",):
            continue
        # skip the parent directory absolute link
        if h.startswith("/public/incident_specific_maps/") and h.endswith("/") and h.count("/") <= 6:
            continue
        if h.startswith("/public/"):
            name = h.rstrip("/").split("/")[-1]
            if h.endswith("/"):
                name += "/"
        out.append(name)
    # unique preserve order
    seen = set()
    uniq = []
    for n in out:
        if n not in seen:
            seen.add(n)
            uniq.append(n)
    return uniq


def walk_ftp(root_url: str) -> list[tuple[str, str]]:
    """Return list of (relative_path, absolute_url) files."""
    files = []

    def rec(url: str, rel: str, depth: int = 0) -> None:
        if depth > 6:
            return
        entries = list_ftp(url)
        for ent in entries:
            if ent.endswith("/"):
                rec(url.rstrip("/") + "/" + ent, str(Path(rel) / ent.rstrip("/")), depth + 1)
            else:
                files.append((str(Path(rel) / ent), url.rstrip("/") + "/" + ent))

    rec(root_url, "")
    return files


def download_file(url: str, dest: Path) -> bool:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        data = fetch_bytes(url, timeout=300)
    except Exception as exc:
        log(f"    download fail {url}: {exc}")
        return False
    dest.write_bytes(data)
    return True


PAGE_CSS = """
    :root { color-scheme: dark; }
    body { font-family: system-ui, sans-serif; max-width: 920px; margin: 2rem auto; padding: 0 1rem; background: #0f1419; color: #e7ecf1; line-height: 1.5; }
    h1 { font-size: 1.5rem; margin-bottom: .25rem; }
    h2 { font-size: 1.15rem; margin-top: 1.75rem; border-bottom: 1px solid #2a3540; padding-bottom: .35rem; }
    .muted { color: #9aa7b5; font-size: .95rem; }
    a { color: #6cb6ff; }
    .card { background: #171e26; border: 1px solid #2a3540; border-radius: 10px; padding: 1rem 1.1rem; margin: .75rem 0; }
    .btn { display: inline-block; background: #1f6feb; color: #fff; text-decoration: none; padding: .55rem 0.9rem; border-radius: 8px; margin: .25rem .35rem .25rem 0; font-weight: 600; }
    .btn.secondary { background: #30363d; }
    ul { padding-left: 1.2rem; }
    code { background: #222a33; padding: .1rem .35rem; border-radius: 4px; font-size: .9em; }
    .warn { background: #3d2a12; border: 1px solid #9a6700; color: #ffd18a; padding: .75rem 1rem; border-radius: 8px; margin: 1rem 0; }
    table { width: 100%; border-collapse: collapse; font-size: .95rem; }
    td, th { text-align: left; padding: .4rem .5rem; border-bottom: 1px solid #2a3540; vertical-align: top; }
"""


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            if unit in ("B", "KB"):
                return f"{n:.0f} {unit}" if unit == "B" else f"{n:.0f} {unit}"
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def zip_dir(src: Path, dest: Path, predicate=None) -> int:
    dest.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in src.rglob("*"):
            if not path.is_file():
                continue
            if predicate and not predicate(path):
                continue
            zf.write(path, arcname=str(path.relative_to(src)))
            count += 1
    return count


def build_fire(fire: dict, root: Path, firms_rows: list[dict]) -> dict:
    slug = fire["slug"]
    title = fire["title"]
    pack = root / slug
    if pack.exists():
        shutil.rmtree(pack)
    for sub in (
        "geojson",
        "kml",
        "csv",
        "ATAK_PRIORITY_LOAD",
        "official_maps",
        "official_maps/TODAY_BRIEFING",
    ):
        (pack / sub).mkdir(parents=True, exist_ok=True)

    loc = query_json(WFIGS_LOC, f"UniqueFireIdentifier='{fire['unique_id']}'")
    loc_attrs = (loc.get("features") or [{}])[0].get("attributes") or {}
    loc_gj = query_geojson(WFIGS_LOC, f"UniqueFireIdentifier='{fire['unique_id']}'")
    perim_gj = query_geojson(
        WFIGS_PERIM, f"attr_UniqueFireIdentifier='{fire['unique_id']}'"
    )
    if not perim_gj.get("features"):
        perim_gj = query_geojson(
            WFIGS_PERIM, f"poly_IncidentName='{fire['wfigs_name']}'"
        )
    evac_gj = query_geojson(OEM_EVAC, f"Fire_Name LIKE '{fire['evac_like']}'")

    write_json(pack / "geojson" / f"{slug}_Incident_Point.geojson", loc_gj)
    write_json(pack / "geojson" / f"{slug}_Perimeter.geojson", perim_gj)
    write_json(pack / "geojson" / f"{slug}_Evac.geojson", evac_gj)

    # styles: KML AABBGGRR
    perim_kml = geojson_to_kml(
        perim_gj, f"{title} Perimeter", "perim", "ff0000ff", "440000ff", width=2.5
    )
    point_kml = geojson_to_kml(
        loc_gj, f"{title} Origin", "origin", "ff00ffff", "6600ffff", point_color="ff00ffff"
    )
    evac_kml = geojson_to_kml(
        evac_gj, f"{title} Evacuations", "evac", "ff00a5ff", "4400a5ff", width=2.0
    )
    (pack / "kml" / f"{slug}_Perimeter.kml").write_text(perim_kml, encoding="utf-8")
    (pack / "kml" / f"{slug}_Incident_Point.kml").write_text(point_kml, encoding="utf-8")
    (pack / "kml" / f"{slug}_Evac.kml").write_text(evac_kml, encoding="utf-8")
    kmz_write(pack / "kml" / f"{slug}_Perimeter.kml")
    kmz_write(pack / "kml" / f"{slug}_Incident_Point.kml")
    kmz_write(pack / "kml" / f"{slug}_Evac.kml")

    # split evacs by level if present
    evac_by_level = {1: [], 2: [], 3: []}
    for feat in evac_gj.get("features") or []:
        lvl = (feat.get("properties") or {}).get("Fire_Evacuation_Level")
        if lvl in evac_by_level:
            evac_by_level[lvl].append(feat)
    for lvl, feats in evac_by_level.items():
        if not feats:
            continue
        gj = {"type": "FeatureCollection", "features": feats}
        color = {1: ("ff00ff00", "3300ff00"), 2: ("ff007fff", "33007fff"), 3: ("ff0000ff", "440000ff")}[lvl]
        kml = geojson_to_kml(gj, f"{title} Evac Level {lvl}", f"evac{lvl}", color[0], color[1])
        path = pack / "kml" / f"{slug}_Evac_Level_{lvl}.kml"
        path.write_text(kml, encoding="utf-8")
        kmz_write(path)

    # FIRMS filter
    bb = bbox_of(perim_gj)
    lat0 = loc_attrs.get("InitialLatitude")
    lon0 = loc_attrs.get("InitialLongitude")
    if bb:
        pad = 0.08
        west, south, east, north = bb[0] - pad, bb[1] - pad, bb[2] + pad, bb[3] + pad
    elif lat0 and lon0:
        west, south, east, north = lon0 - 0.12, lat0 - 0.12, lon0 + 0.12, lat0 + 0.12
    else:
        west = south = east = north = None

    hot_feats = []
    if west is not None:
        for row in firms_rows:
            try:
                lat = float(row["latitude"])
                lon = float(row["longitude"])
            except Exception:
                continue
            if south <= lat <= north and west <= lon <= east:
                hot_feats.append(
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
    hot_gj = {"type": "FeatureCollection", "features": hot_feats}
    write_json(pack / "geojson" / f"{slug}_Hotspots_24h.geojson", hot_gj)
    if west is not None:
        with (pack / "csv" / f"{slug}_Hotspots_24h.csv").open("w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=["latitude", "longitude", "acq_date", "acq_time", "bright_ti4", "confidence", "satellite"])
            w.writeheader()
            for feat in hot_feats:
                p = feat["properties"]
                lon, lat = feat["geometry"]["coordinates"]
                w.writerow({"latitude": lat, "longitude": lon, **p})
    hot_kml = geojson_to_kml(
        hot_gj, f"{title} Hotspots 24h", "hot", "ffffff00", "66ffff00", point_color="ffffff00"
    )
    (pack / "kml" / f"{slug}_Hotspots_24h.kml").write_text(hot_kml, encoding="utf-8")
    kmz_write(pack / "kml" / f"{slug}_Hotspots_24h.kml")

    # NIFC official maps
    nifc_url = f"{NIFC_BASE}/{fire['nifc_folder']}/"
    log(f"  listing NIFC {nifc_url}")
    remote_files = walk_ftp(nifc_url)
    keep_ext = {".pdf", ".kmz", ".kml", ".zip", ".jpg", ".jpeg", ".png"}
    to_get = []
    for rel, url in remote_files:
        ext = Path(rel).suffix.lower()
        if ext not in keep_ext:
            continue
        # skip huge file geodatabases; keep shapefile zips and kmz
        if rel.lower().endswith(".gdb.zip"):
            continue
        dest = pack / "official_maps" / rel
        to_get.append((url, dest))
    log(f"  downloading {len(to_get)} NIFC files")
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(download_file, url, dest) for url, dest in to_get]
        ok = sum(1 for f in as_completed(futs) if f.result())
    log(f"  downloaded {ok}/{len(to_get)}")

    # latest IR kmz into priority
    ir_kmzs = sorted((pack / "official_maps").rglob("*.kmz"))
    latest_ir = ir_kmzs[-1] if ir_kmzs else None

    # TODAY_BRIEFING copies from newest Products date
    products = pack / "official_maps" / "Products"
    briefing_links = []
    if products.exists():
        dates = sorted([p for p in products.iterdir() if p.is_dir()])
        if dates:
            latest = dates[-1]
            mapping = [
                ("ops_", "00_OPS_MAP.pdf"),
                ("brief_", "01_BRIEF_MAP.pdf"),
                ("iap_", "02_IAP.pdf"),
                ("evac_", "03_EVAC_MAP.pdf"),
            ]
            used = set()
            for prefix, short in mapping:
                cands = sorted(latest.glob(f"{prefix}*.pdf"))
                if cands:
                    dest = pack / "official_maps" / "TODAY_BRIEFING" / short
                    shutil.copy2(cands[0], dest)
                    briefing_links.append((short, f"browse/official_maps/TODAY_BRIEFING/{short}"))
                    used.add(cands[0].name)

    # Priority load
    pri = pack / "ATAK_PRIORITY_LOAD"
    for name in (f"{slug}_Perimeter", f"{slug}_Incident_Point", f"{slug}_Evac", f"{slug}_Hotspots_24h"):
        for ext in (".kml", ".kmz"):
            src = pack / "kml" / f"{name}{ext}"
            if src.exists() and src.stat().st_size > 200:
                shutil.copy2(src, pri / src.name)
        for lvl in (1, 2, 3):
            src = pack / "kml" / f"{slug}_Evac_Level_{lvl}.kmz"
            if src.exists():
                shutil.copy2(src, pri / src.name)
    if latest_ir:
        shutil.copy2(latest_ir, pri / f"IR_Latest_{latest_ir.name}")

    # README + live links
    acres = loc_attrs.get("IncidentSize")
    contained = loc_attrs.get("PercentContained")
    irwin = (loc_attrs.get("IrwinID") or "").strip("{}")
    discovered = ts_ms(loc_attrs.get("FireDiscoveryDateTime"))
    complexity = loc_attrs.get("IncidentComplexityLevel") or ""
    city = loc_attrs.get("POOCity") or fire["near"]
    lat = loc_attrs.get("InitialLatitude")
    lon = loc_attrs.get("InitialLongitude")
    gis_acres = None
    if perim_gj.get("features"):
        gis_acres = (perim_gj["features"][0].get("properties") or {}).get("poly_GISAcres")

    evac_rows = []
    for feat in evac_gj.get("features") or []:
        p = feat.get("properties") or {}
        evac_rows.append(
            f"| {p.get('Fire_Evacuation_Level')} | {p.get('Evac_Area_Name')} | {p.get('PopulationWithin')} | {p.get('StructuresWithin')} |"
        )

    readme = f"""# {title} — ATAK Mission Data Package

**Fire name:** {loc_attrs.get('IncidentName') or fire['wfigs_name']}  
**Location:** {fire['county']} County, Oregon — {loc_attrs.get('IncidentShortDescription') or fire['near']}  
**Origin (approx):** {lat}°N, {lon}°W  
**IRWIN ID:** `{{{irwin}}}`  
**Unique Fire ID:** `{fire['unique_id']}`  
**Started:** {discovered}  
**Distance from Grants Pass:** ~{fire['miles_from_gp']} miles  

### Snapshot at capture (check live sources for current numbers)
| Field | Value |
|--------|--------|
| Official incident size | **{acres} acres** |
| GIS perimeter acres (WFIGS) | **{gis_acres}** |
| Containment | **{contained}%** |
| Complexity | {complexity} |

---

## Hosted on TAK server (gptakserver.net)

**Landing page:** https://gptakserver.net/missions/{slug}/

CloudTAK: https://map.gptakserver.net/

---

## Active evacuation zones (captured)

| Level | Zone | Pop | Structures |
|-------|------|-----|------------|
{chr(10).join(evac_rows) if evac_rows else "| — | none published in Oregon OEM feed at capture | — | — |"}

Always verify on Genasys / county sheriff / ODF before acting.

---

## Legal / operational disclaimer

Data is aggregated from public agency feeds (NIFC WFIGS, Oregon OEM, NASA FIRMS, ftp.wildfire.gov).  
Perimeters and evacuation levels change rapidly. **Use official Genasys / Sheriff / ODF channels for life-safety decisions.** This package is a situational awareness aid for ATAK, not a substitute for official orders.
"""
    (pack / "README_MISSION.md").write_text(readme, encoding="utf-8")

    links = f"""# Live GIS / REST endpoints — {title}

**Unique Fire ID:** `{fire['unique_id']}`  
**IRWIN:** `{irwin}`

## Perimeter
`{WFIGS_PERIM}/query?where=attr_UniqueFireIdentifier='{fire['unique_id']}'&outFields=*&returnGeometry=true&outSR=4326&f=geojson`

## Origin
`{WFIGS_LOC}/query?where=UniqueFireIdentifier='{fire['unique_id']}'&outFields=*&returnGeometry=true&outSR=4326&f=geojson`

## Evacuations
`{OEM_EVAC}/query?where=Fire_Name LIKE '{fire['evac_like']}'&outFields=*&returnGeometry=true&outSR=4326&f=geojson`

## NIFC official maps
{nifc_url}

## FIRMS
https://firms.modaps.eosdis.nasa.gov/map/
"""
    (pack / "GIS_LIVE_LINKS.md").write_text(links, encoding="utf-8")
    (pack / "CAPTURE_TIMESTAMP_UTC.txt").write_text(
        dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") + "\n",
        encoding="utf-8",
    )

    # zips
    pri_zip = pack / f"{slug}_ATAK_PRIORITY.zip"
    maps_zip = pack / f"{slug}_OFFICIAL_MAPS.zip"
    full_zip = pack / f"{slug}_ATAK_FULL.zip"
    zip_dir(pri, pri_zip)
    if (pack / "official_maps").exists() and any((pack / "official_maps").rglob("*")):
        zip_dir(pack / "official_maps", maps_zip)
    zip_dir(
        pack,
        full_zip,
        predicate=lambda p: p.suffix.lower() != ".zip" or "official_maps" in p.parts,
    )

    pri_sz = pri_zip.stat().st_size if pri_zip.exists() else 0
    maps_sz = maps_zip.stat().st_size if maps_zip.exists() else 0
    full_sz = full_zip.stat().st_size if full_zip.exists() else 0

    # fire page
    evac_html = ""
    if evac_rows:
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
        for label, href in briefing_links
    ) or "<li>No IAP/ops PDFs in the NIFC products folder at capture.</li>"

    ir_note = (
        f'<li><a href="browse/ATAK_PRIORITY_LOAD/{html.escape("IR_Latest_" + latest_ir.name)}">Latest IR KMZ</a></li>'
        if latest_ir
        else ""
    )

    maps_btn = (
        f'<a class="btn secondary" href="{slug}_OFFICIAL_MAPS.zip">Official NIFC maps ({human_size(maps_sz)})</a>'
        if maps_sz
        else ""
    )

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(title)} Fire — ATAK / TAK Data</title>
  <meta name="description" content="{html.escape(title)} 2026 wildfire ATAK/TAK mission package for {html.escape(fire['county'])} County, Oregon. Perimeter, evacuations, hotspots, and official NIFC maps.">
  <link rel="canonical" href="https://gptakserver.net/missions/{slug}/">
  <style>{PAGE_CSS}</style>
</head>
<body>
  <p class="muted"><a href="/missions/">← All mission packages</a> · 2026 Fires</p>
  <h1>{html.escape(title)} Fire — ATAK / TAK package</h1>
  <p class="muted">{html.escape(fire['county'])} County, OR · ~{fire['miles_from_gp']} mi from Grants Pass · {html.escape(str(loc_attrs.get('IncidentShortDescription') or fire['near']))}</p>

  <div class="warn">
    <strong>Life safety:</strong> Use Genasys / county sheriff / ODF for evacuation decisions.
    This package is situational awareness for ATAK/TAK users and may lag live conditions.
  </div>

  <div class="card">
    <table>
      <tr><th>Size</th><td>{html.escape(str(acres))} acres</td></tr>
      <tr><th>GIS acres</th><td>{html.escape(str(gis_acres))}</td></tr>
      <tr><th>Contained</th><td>{html.escape(str(contained))}%</td></tr>
      <tr><th>Complexity</th><td>{html.escape(complexity or "—")}</td></tr>
      <tr><th>Started</th><td>{html.escape(discovered)}</td></tr>
      <tr><th>Unique ID</th><td><code>{html.escape(fire['unique_id'])}</code></td></tr>
    </table>
  </div>

  <h2>Quick downloads</h2>
  <div class="card">
    <a class="btn" href="{slug}_ATAK_PRIORITY.zip">ATAK Priority load ({human_size(pri_sz)})</a>
    <a class="btn secondary" href="{slug}_ATAK_FULL.zip">Full mission package ({human_size(full_sz)})</a>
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
      <tr><td>Fire perimeter (WFIGS)</td><td><a href="browse/ATAK_PRIORITY_LOAD/{slug}_Perimeter.kmz">Perimeter.kmz</a></td></tr>
      <tr><td>Incident origin</td><td><a href="browse/ATAK_PRIORITY_LOAD/{slug}_Incident_Point.kmz">Point.kmz</a></td></tr>
      <tr><td>Evac zones</td><td><a href="browse/ATAK_PRIORITY_LOAD/{slug}_Evac.kmz">Evac.kmz</a></td></tr>
      <tr><td>Hotspots (VIIRS 24h)</td><td><a href="browse/ATAK_PRIORITY_LOAD/{slug}_Hotspots_24h.kmz">Hotspots.kmz</a> ({len(hot_feats)} points)</td></tr>
      {ir_note}
    </table>
  </div>

  <h2>Evacuation zones at capture</h2>
  <div class="card"><table>{evac_html}</table></div>

  <h2>Browse entire package</h2>
  <div class="card">
    <ul>
      <li><a href="browse/">browse/</a> — full tree (kml, geojson, official_maps, README)</li>
      <li><a href="browse/README_MISSION.md">README_MISSION.md</a></li>
      <li><a href="browse/GIS_LIVE_LINKS.md">GIS_LIVE_LINKS.md</a></li>
    </ul>
  </div>

  <h2>Related live systems</h2>
  <div class="card">
    <ul>
      <li><a href="https://map.gptakserver.net/">CloudTAK map</a></li>
      <li><a href="https://protect.genasys.com/hazards/{html.escape(irwin.lower())}">Genasys Protect (IRWIN id)</a></li>
      <li><a href="{html.escape(nifc_url)}">NIFC official map FTP</a></li>
      <li><a href="https://firms.modaps.eosdis.nasa.gov/map/">NASA FIRMS</a></li>
    </ul>
  </div>

  <p class="muted">NIFC product source: {html.escape(fire['unique_id'])} · Not for life-safety sole source. Captured {dt.date.today().isoformat()}.</p>
</body>
</html>
"""
    (pack / "index.html").write_text(page, encoding="utf-8")

    return {
        "slug": slug,
        "title": title,
        "acres": acres,
        "contained": contained,
        "county": fire["county"],
        "miles": fire["miles_from_gp"],
        "complexity": complexity,
        "pri_sz": pri_sz,
        "n_hot": len(hot_feats),
        "n_evac": len(evac_gj.get("features") or []),
        "n_nifc": ok,
    }


def write_missions_index(web_missions: Path, built: list[dict]) -> None:
    # Keep existing Evans Creek entry and add new ones under 2026 Fires.
    items = [
        {
            "href": "East_Evans_Creek_Fire/",
            "title": "East Evans Creek Fire",
            "blurb": "Jackson County · ~20 mi · 15,580 acres · Type 1 · perimeters, IR heat, evacuations, official ops/IAP maps",
        }
    ]
    for b in built:
        items.append(
            {
                "href": f"{b['slug']}/",
                "title": f"{b['title']} Fire",
                "blurb": f"{b['county']} County · ~{b['miles']} mi · {b['acres']} acres · {b['complexity'] or '—'} · {b['contained']}% contained at capture",
            }
        )
    lis = "\n".join(
        f'      <li><a href="{html.escape(i["href"])}">{html.escape(i["title"])}</a> — {html.escape(i["blurb"])}</li>'
        for i in items
    )
    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TAK Mission Packages — gptakserver.net</title>
  <meta name="description" content="ATAK / TAK mission packages for 2026 wildfires within 60 miles of Grants Pass, Oregon.">
  <link rel="canonical" href="https://gptakserver.net/missions/">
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

  <h2>2026 Fires</h2>
  <p class="muted">Major 2026 wildfires within 60 miles of Grants Pass (100+ acres or Type 1–3 complexity).</p>
  <ul>
{lis}
  </ul>
</body>
</html>
"""
    web_missions.mkdir(parents=True, exist_ok=True)
    (web_missions / "index.html").write_text(page, encoding="utf-8")


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "/home/dad/mission-packages-2026")
    out.mkdir(parents=True, exist_ok=True)
    log(f"workspace {out}")

    log("downloading FIRMS VIIRS NOAA-20 24h CSV")
    firms_rows = []
    try:
        raw = fetch_bytes(FIRMS_CSV, timeout=180).decode("utf-8", "replace")
        firms_rows = list(csv.DictReader(io.StringIO(raw)))
        log(f"  FIRMS rows {len(firms_rows)}")
    except Exception as exc:
        log(f"  FIRMS failed ({exc}) — continuing without hotspots")

    built = []
    for fire in FIRES:
        log(f"=== {fire['title']} ===")
        try:
            info = build_fire(fire, out, firms_rows)
            built.append(info)
            log(f"  done {info}")
        except Exception as exc:
            log(f"  FAILED {fire['slug']}: {exc}")
            raise
    write_json(out / "build_summary.json", built)
    log("build summary written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
