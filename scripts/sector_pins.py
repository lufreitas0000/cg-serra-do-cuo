"""Generate an Affinity-ready starter SVG with immutable UID pin stickers for a sector.

Usage:
    make sector-pins SECTOR=bat-caverna
    python3 scripts/sector_pins.py --sector bat-caverna
"""
from __future__ import annotations

import argparse
from html import escape
from pathlib import Path

from guide_data import load_guide


def generate_sector_pins_svg(root: Path, sector_id: str, out_dir: Path) -> Path:
    guide = load_guide(root)
    target_sector = None
    target_zone = None
    for zone in guide["zones"]:
        for sec in zone.get("sectors") or []:
            if sec["id"] == sector_id:
                target_sector = sec
                target_zone = zone
                break
        if target_sector:
            break
    if target_sector is None or target_zone is None:
        available = [s["id"] for z in guide["zones"] for s in (z.get("sectors") or [])]
        raise SystemExit(f"Unknown sector {sector_id!r}. Available: {', '.join(available)}")

    routes = target_sector["_resolved_routes"]
    height = max(440, 100 + len(routes) * 32)
    width = 860

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        f'  <!-- Starter Affinity SVG for {escape(target_sector["name"])} ({target_zone["id"]}) -->',
        '  <!-- Drag each gray UID box onto the exact route position on the rock contour. -->',
        '  <!-- Delete the sticker_guide_labels group before final export. -->',
        f'  <rect width="{width}" height="{height}" fill="#FFFFFF"/>',
        f'  <rect id="drawing_area" x="16" y="16" width="560" height="{height - 32}" fill="#FAF9F5" stroke="#D8DBCE" stroke-width="1.5" stroke-dasharray="6,4"/>',
        '  <g id="north_arrow" transform="translate(52, 56)"><circle cx="0" cy="0" r="16" fill="none" stroke="#231F20" stroke-width="1.5"/><path d="M 0,-11 L 5,6 L 0,2 L -5,6 Z" fill="#231F20"/><text x="0" y="-20" text-anchor="middle" font-family="Barlow Condensed, sans-serif" font-weight="700" font-size="13" fill="#231F20">N</text></g>',
        f'  <text x="296" y="42" text-anchor="middle" font-family="Barlow Condensed, sans-serif" font-size="18" font-weight="700" fill="#231F20">{escape(target_sector["name"].upper())}</text>',
        '  <g id="route_pins" font-family="monospace" font-size="6.5" text-anchor="middle" dominant-baseline="central">',
    ]

    for idx, r in enumerate(routes):
        cy = 68 + idx * 30
        lines.append(
            f'    <g id="pin__{r.uid}__{r.id}" transform="translate(612, {cy})">'
            f'<rect x="-15" y="-11" width="30" height="22" fill="#888888"/>'
            f'<text x="0" y="0.5" fill="#FFFFFF">{r.uid}</text>'
            "</g>"
        )
    lines.append("  </g>")

    lines.append('  <g id="sticker_guide_labels" font-family="Barlow Condensed, sans-serif" font-size="13" fill="#333333">')
    lines.append('    <text x="596" y="38" font-weight="700">CARTELA DE PINOS (arrastar p/ rocha)</text>')
    for idx, r in enumerate(routes):
        cy = 72 + idx * 30
        lines.append(f'    <text x="636" y="{cy}">#{r.number} {escape(r.name)} ({escape(r.grade)})</text>')
    lines.append("  </g>")
    lines.append("</svg>")

    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{sector_id}_pins.svg"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sector", required=True, help="Sector slug (e.g. bat-caverna, bloco-muro-de-pedra).")
    parser.add_argument("--out", type=Path, default=Path("build/geo/sector_pins"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out_dir = args.out if args.out.is_absolute() else root / args.out
    out_path = generate_sector_pins_svg(root, args.sector, out_dir)
    print(f"Generated Affinity pin sheet: {out_path}")


if __name__ == "__main__":
    main()
