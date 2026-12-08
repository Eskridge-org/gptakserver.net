#!/usr/bin/env python3
"""Assemble hosted mission folders + index/sitemap from built packages."""

from __future__ import annotations

import html
import json
import shutil
from pathlib import Path

SRC = Path("/home/dad/mission-packages-2026")
STAGE = Path("/home/dad/gptakserver-seo/missions-stage")

INDEX_CSS = """
    body { font-family: system-ui, sans-serif; max-width: 760px; margin: 2rem auto; padding: 0 1rem; background: #0f1419; color: #e7ecf1; }
    a { color: #6cb6ff; }
    h1 { font-size: 1.6rem; }
    h2 { font-size: 1.15rem; margin-top: 2rem; border-bottom: 1px solid #2a3540; padding-bottom: .35rem; }
    .muted { color: #9aa7b5; }
    li { margin: .55rem 0; }
"""


def copy_fire(src: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    browse = dest / "browse"
    browse.mkdir()
    for item in src.iterdir():
        if item.suffix.lower() == ".zip":
            shutil.copy2(item, dest / item.name)
            continue
        if item.name == "index.html":
            shutil.copy2(item, dest / "index.html")
            continue
        target = browse / item.name
        if item.is_dir():
            shutil.copytree(item, target)
        else:
            shutil.copy2(item, target)
    # browse listing
    entries = []
    for p in sorted(browse.iterdir(), key=lambda x: (x.is_file(), x.name.lower())):
        label = p.name + ("/" if p.is_dir() else "")
        entries.append(f'<li><a href="{html.escape(p.name)}{"/" if p.is_dir() else ""}">{html.escape(label)}</a></li>')
    (browse / "index.html").write_text(
        f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Browse {html.escape(src.name)}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:760px;margin:2rem auto;padding:0 1rem;background:#0f1419;color:#e7ecf1}}a{{color:#6cb6ff}}</style>
</head><body>
<p><a href="../">← {html.escape(src.name.replace("_", " "))}</a></p>
<h1>Browse {html.escape(src.name.replace("_", " "))}</h1>
<ul>
{''.join(entries)}
</ul>
<p>Each folder is a file list. KML, GeoJSON, and CSV are the map layers. ATAK_PRIORITY_LOAD holds the KMZ files to import first. official_maps holds the incident PDFs and IR products when those were published.</p>
</body></html>
""",
        encoding="utf-8",
    )
    from update_missions import write_browse_folder_indexes

    write_browse_folder_indexes(
        browse,
        src.name.replace("_", " "),
        f"https://gptakserver.net/missions/{src.name}/browse",
    )


def write_missions_index(dest: Path) -> None:
    summary = json.loads((SRC / "build_summary.json").read_text())
    items = []
    for b in summary:
        items.append(
            (
                f"{b['slug']}/",
                f"{b['title']} Fire",
                f"{b['county']} County · ~{b['miles']} mi · {b['acres']} acres · {b.get('complexity') or '—'} · {b['contained']}% contained at capture",
            )
        )
    lis = "\n".join(
        f'      <li><a href="{html.escape(href)}">{html.escape(title)}</a> — {html.escape(blurb)}</li>'
        for href, title, blurb in items
    )
    dest.write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>TAK Mission Packages — gptakserver.net</title>
  <meta name="description" content="ATAK / TAK mission packages for 2026 wildfires within 60 miles of Grants Pass, Oregon.">
  <link rel="canonical" href="https://gptakserver.net/missions/">
  <style>{INDEX_CSS}</style>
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
""",
        encoding="utf-8",
    )


def write_sitemap() -> None:
    """Use the live generator so this one-shot cannot drop pages or freeze dates."""
    import update_missions

    rels = [
        "East_Evans_Creek_Fire/",
        "Fielder_Mountain/",
        "Woodrat_Mountain/",
        "I5_MM_57_NB/",
    ]
    Path("/home/dad/gptakserver-seo/sitemap.xml").write_text(
        update_missions.write_sitemap(rels),
        encoding="utf-8",
    )


def main() -> None:
    if STAGE.exists():
        shutil.rmtree(STAGE)
    STAGE.mkdir(parents=True)
    write_missions_index(STAGE / "index.html")
    for fire_dir in sorted(p for p in SRC.iterdir() if p.is_dir()):
        print("staging", fire_dir.name, flush=True)
        copy_fire(fire_dir, STAGE / fire_dir.name)
    write_sitemap()
    print("staged", STAGE)
    for p in sorted(STAGE.rglob("*")):
        if p.is_file() and p.suffix.lower() in {".html", ".zip"} and p.parent in {STAGE, *STAGE.iterdir()}:
            print(f"  {p.relative_to(STAGE)} {p.stat().st_size}")


if __name__ == "__main__":
    main()
