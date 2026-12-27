"""Build the static PDF companion page and filterable WebP photo gallery."""
from __future__ import annotations

import argparse
from collections import defaultdict
from html import escape
import json
from pathlib import Path
import shutil

from PIL import Image

from guide_data import load_guide, load_manifest

ZONE_LABELS = {
    "global": "Geral",
    "zona_baixa": "Zona Baixa",
    "paraiso": "Paraíso",
    "falesias": "Falésias",
    "catedral": "Catedral",
    "talhado_dos_americanos": "Talhado dos Americanos",
}
KIND_LABELS = {
    "cover": "Capa / Vista",
    "action": "Ação",
    "topo_base": "Topo",
    "map_raster": "Mapa",
    "map_vector": "Mapa SVG",
}


def _save_webp(src: Path, dst: Path, max_dim: int, quality: int) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as img:
        rgb = img.convert("RGB")
        rgb.thumbnail((max_dim, max_dim))
        rgb.save(dst, format="WEBP", quality=quality, method=4)


def _build_gallery(root: Path, build_dir: Path, target_site: Path) -> tuple[str, int]:
    manifest = load_manifest(root)
    cards: list[str] = []
    thumbs_dir = target_site / "gallery" / "thumbs"
    full_dir = target_site / "gallery" / "full"

    # 1. Manifest raster photos
    for item in manifest.get("media") or []:
        if not item.get("publish_site", True):
            continue
        src = root / "fig" / item["file"]
        if not src.is_file():
            continue
        mid = item["id"]
        thumb_rel = f"gallery/thumbs/{mid}.webp"
        full_rel = f"gallery/full/{mid}.webp"
        _save_webp(src, thumbs_dir / f"{mid}.webp", max_dim=480, quality=80)
        _save_webp(src, full_dir / f"{mid}.webp", max_dim=1600, quality=86)
        zone = item.get("zone", "global")
        kind = item.get("kind", "cover")
        title = item.get("title") or mid
        credit = item.get("photographer") or "Comunidade"
        cards.append(
            f'<figure class="gcard" data-zone="{escape(zone)}" data-kind="{escape(kind)}">'
            f'<a href="{escape(full_rel)}" target="_blank" rel="noopener">'
            f'<img src="{escape(thumb_rel)}" alt="{escape(title)}" loading="lazy"></a>'
            f'<figcaption><strong>{escape(title)}</strong>'
            f'<span>{escape(ZONE_LABELS.get(zone, zone))} · {escape(KIND_LABELS.get(kind, kind))} · Foto: {escape(credit)}</span>'
            f"</figcaption></figure>"
        )

    # 2. Rendered SVG maps / topos (PNG previews from build/maps_png/)
    maps_png_dir = build_dir / "maps_png"
    if maps_png_dir.is_dir():
        for png in sorted(maps_png_dir.glob("*.png")):
            mid = f"svg-{png.stem}"
            thumb_rel = f"gallery/thumbs/{mid}.webp"
            full_rel = f"gallery/full/{mid}.webp"
            _save_webp(png, thumbs_dir / f"{mid}.webp", max_dim=480, quality=84)
            _save_webp(png, full_dir / f"{mid}.webp", max_dim=1600, quality=90)
            title = png.stem.replace("_", " ").title()
            cards.append(
                f'<figure class="gcard" data-zone="zona_baixa" data-kind="map_vector">'
                f'<a href="{escape(full_rel)}" target="_blank" rel="noopener">'
                f'<img src="{escape(thumb_rel)}" alt="{escape(title)}" loading="lazy"></a>'
                f'<figcaption><strong>{escape(title)}</strong>'
                f"<span>Zona Baixa · Mapa/Topo SVG automático</span>"
                f"</figcaption></figure>"
            )

    return "".join(cards), len(cards)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    build_dir = args.build if args.build.is_absolute() else root / args.build

    rows = json.loads((build_dir / "export/database.json").read_text(encoding="utf-8"))
    edition = json.loads((build_dir / "edition.json").read_text(encoding="utf-8"))
    pdf = build_dir / "serra_do_cuo.pdf"
    if not rows or not pdf.is_file() or not pdf.stat().st_size:
        raise SystemExit("A compiled PDF and nonempty route export are required.")

    # Cross-check with DRY YAML
    guide = load_guide(root)
    if len(guide["routes"]) != len(rows):
        raise SystemExit(
            f"YAML route count ({len(guide['routes'])}) differs from PDF export ({len(rows)})."
        )

    groups = defaultdict(list)
    for row in rows:
        if not all(
            isinstance(row.get(k), str) and row[k].strip()
            for k in ["zone", "sector", "name", "grade"]
        ):
            raise SystemExit("Incomplete route data: zone, sector, name and grade required.")
        groups[(row["zone"], row["sector"])].append(row)

    sections = []
    for (zone, sector), routes in sorted(groups.items()):
        body = "".join(
            f'<tr><td>#{int(r["id"])}</td><td>{escape(r["name"])}</td><td>{escape(r["grade"])}</td></tr>'
            for r in sorted(routes, key=lambda r: int(r["id"]))
        )
        sections.append(
            f'<section class="sector"><h3>{escape(sector)}</h3>'
            f'<p class="zone">{escape(zone)}</p><table><thead><tr>'
            '<th scope="col">#</th><th scope="col">Via</th><th scope="col">Grau</th></tr></thead>'
            f"<tbody>{body}</tbody></table></section>"
        )

    target = build_dir / "site"
    target.mkdir(parents=True, exist_ok=True)
    gallery_html, gallery_count = _build_gallery(root, build_dir, target)

    stats = {
        "routes": len(rows),
        "sectors": len(groups),
        "zones": len({r["zone"] for r in rows}),
        "photos": gallery_count,
        "edition": edition,
    }
    template = (root / "site/index.html").read_text(encoding="utf-8")
    values = {
        "ROUTES": str(stats["routes"]),
        "SECTORS": str(stats["sectors"]),
        "ZONES": str(stats["zones"]),
        "PHOTOS": str(stats["photos"]),
        "VERSION": escape(edition["version"]),
        "DATE": escape(edition["source_date"]),
        "CATALOGUE": "".join(sections),
        "GALLERY": gallery_html,
        "SOURCE_URL": escape(
            "https://github.com/lufreitas0000/cg-serra-do-cuo/blob/"
            + edition["commit"]
            + "/CONTRIBUTING.md"
        ),
    }
    for key, value in values.items():
        template = template.replace("{{" + key + "}}", value)

    (target / "index.html").write_text(template, encoding="utf-8")
    (target / "stats.json").write_text(
        json.dumps(stats, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # Export structured guide_app_data.json for future interactive Google Web App
    pin_coords_path = build_dir / "maps" / "pin_coords.json"
    pin_coords = json.loads(pin_coords_path.read_text(encoding="utf-8")) if pin_coords_path.is_file() else {}
    app_zones = []
    for z in guide["zones"]:
        app_sectors = []
        for s in z.get("sectors") or []:
            sec_pins = pin_coords.get(s["id"]) or {}
            app_routes = []
            for r in s["_resolved_routes"]:
                uv = list(r.map_pos) if r.map_pos else sec_pins.get(r.uid)
                app_routes.append({
                    "uid": r.uid,
                    "id": r.id,
                    "number": r.number,
                    "name": r.name,
                    "grade": r.grade,
                    "grade_tier": r.grade_tier,
                    "grade_hex": r.grade_hex,
                    "length": r.length,
                    "protection": r.protection,
                    "first_ascent": r.first_ascent,
                    "stars": r.stars,
                    "obs": r.obs,
                    "thecrag_id": r.thecrag_id,
                    "map_pos": uv,
                    "gps": list(r.gps) if r.gps else None,
                })
            app_sectors.append({
                "id": s["id"],
                "name": s["name"],
                "accent_color": s.get("accent_color", "guide_gray"),
                "geo": s.get("geo"),
                "map_svg": s.get("map_svg"),
                "routes": app_routes,
            })
        app_zones.append({
            "id": z["id"],
            "title": z["title"],
            "thecrag_url": z.get("thecrag_url"),
            "sectors": app_sectors,
        })
    (target / "guide_app_data.json").write_text(
        json.dumps({"edition": edition, "zones": app_zones}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (target / ".nojekyll").touch()
    for source in [pdf, build_dir / "edition.json", root / "site/style.css"]:
        shutil.copy2(source, target / source.name)
    print(
        f"Static page: {stats['routes']} routes, {stats['sectors']} sectors, "
        f"{stats['zones']} zones, {stats['photos']} gallery photos."
    )


if __name__ == "__main__":
    main()
