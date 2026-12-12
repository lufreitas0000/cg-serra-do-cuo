"""Fetch georeferenced North-up satellite reference crops (+20% margin) for internal Affinity tracing.

Outputs live strictly under build/geo/sat_ref/ (gitignored, internal tracing reference only).
Uses public Esri World Imagery XYZ tiles and automatically selects the highest non-placeholder zoom.
"""
from __future__ import annotations

import argparse
import io
import json
import math
from pathlib import Path
from typing import Any
import urllib.request

from PIL import Image

from export_geo import _load_trails
from guide_data import load_guide

ESRI_TILE_URL = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"


def latlon_to_tile_float(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    lat_rad = math.radians(lat)
    n = 2.0 ** zoom
    x = (lon + 180.0) / 360.0 * n
    y = (1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n
    return (x, y)


def _fetch_tile(z: int, x: int, y: int, cache: dict[tuple[int, int, int], bytes]) -> bytes:
    key = (z, x, y)
    if key in cache:
        return cache[key]
    url = ESRI_TILE_URL.format(z=z, x=x, y=y)
    req = urllib.request.Request(url, headers={"User-Agent": "cg-serra-do-cuo/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = resp.read()
    cache[key] = data
    return data


def _detect_best_zoom(lat: float, lon: float, cache: dict[tuple[int, int, int], bytes]) -> int:
    """Pick the highest zoom (19..16) that returns real imagery rather than a placeholder tile."""
    for z in (19, 18, 17, 16):
        tx, ty = latlon_to_tile_float(lat, lon, z)
        try:
            data = _fetch_tile(z, int(tx), int(ty), cache)
            # Esri "Map data not yet available" tiles are ~2.5 KB; real imagery is > 5 KB
            if len(data) > 5000:
                return z
        except Exception:
            continue
    return 17


def expand_bounds(nw: list[float], se: list[float], margin_frac: float = 0.20) -> dict[str, float]:
    n, w = float(nw[0]), float(nw[1])
    s, e = float(se[0]), float(se[1])
    dlat = max(abs(n - s), 0.00015)
    dlon = max(abs(e - w), 0.00015)
    return {
        "north": n + dlat * margin_frac,
        "south": s - dlat * margin_frac,
        "west": w - dlon * margin_frac,
        "east": e + dlon * margin_frac,
    }


def fetch_crop(
    bounds: dict[str, float],
    zoom: int,
    cache: dict[tuple[int, int, int], bytes],
    min_width: int = 800,
) -> Image.Image:
    x_min_f, y_min_f = latlon_to_tile_float(bounds["north"], bounds["west"], zoom)
    x_max_f, y_max_f = latlon_to_tile_float(bounds["south"], bounds["east"], zoom)

    tx0, tx1 = int(math.floor(x_min_f)), int(math.floor(x_max_f))
    ty0, ty1 = int(math.floor(y_min_f)), int(math.floor(y_max_f))

    mosaic = Image.new("RGB", ((tx1 - tx0 + 1) * 256, (ty1 - ty0 + 1) * 256))
    for tx in range(tx0, tx1 + 1):
        for ty in range(ty0, ty1 + 1):
            raw = _fetch_tile(zoom, tx, ty, cache)
            tile_img = Image.open(io.BytesIO(raw)).convert("RGB")
            mosaic.paste(tile_img, ((tx - tx0) * 256, (ty - ty0) * 256))

    px0 = int(round((x_min_f - tx0) * 256))
    py0 = int(round((y_min_f - ty0) * 256))
    px1 = int(round((x_max_f - tx0) * 256))
    py1 = int(round((y_max_f - ty0) * 256))
    cropped = mosaic.crop((max(0, px0), max(0, py0), max(px0 + 1, px1), max(py0 + 1, py1)))

    if cropped.width < min_width:
        scale = min_width / cropped.width
        cropped = cropped.resize(
            (int(round(cropped.width * scale)), int(round(cropped.height * scale))),
            Image.Resampling.LANCZOS,
        )
    return cropped


def _write_trace_svg(
    out_svg: Path,
    png_name: str,
    width: int,
    height: int,
    sector_name: str,
    sector_bounds: dict[str, list[float]],
    crop_bounds: dict[str, float],
    trails: list[dict[str, Any]],
) -> None:
    n, s, w, e = crop_bounds["north"], crop_bounds["south"], crop_bounds["west"], crop_bounds["east"]

    def proj(lat: float, lon: float) -> tuple[float, float]:
        x = (lon - w) / (e - w) * width
        y = (n - lat) / (n - s) * height
        return (x, y)

    bx1, by1 = proj(*sector_bounds["nw"])
    bx2, by2 = proj(*sector_bounds["se"])

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        f'  <!-- Internal tracing reference for {sector_name} (+20% margin, North-up) -->',
        f'  <!-- Bounds: N={n:.7f}, S={s:.7f}, W={w:.7f}, E={e:.7f} -->',
        f'  <image id="satellite_reference" href="{png_name}" xlink:href="{png_name}" x="0" y="0" width="{width}" height="{height}"/>',
        f'  <rect id="sector_bounds_guide" x="{min(bx1,bx2):.1f}" y="{min(by1,by2):.1f}" width="{abs(bx2-bx1):.1f}" height="{abs(by2-by1):.1f}" fill="none" stroke="#F9DC5C" stroke-width="2" stroke-dasharray="6,4"/>',
        '  <g id="gpx_trails_overlay" fill="none" stroke="#00AEEF" stroke-width="3" stroke-dasharray="8,6">',
    ]
    for tr in trails:
        pts = []
        for lat, lon in tr["points"]:
            if s - 0.0005 <= lat <= n + 0.0005 and w - 0.0005 <= lon <= e + 0.0005:
                x, y = proj(lat, lon)
                pts.append(f"{x:.1f},{y:.1f}")
        if len(pts) >= 2:
            lines.append(f'    <polyline id="trail__{tr["id"]}" points="{" ".join(pts)}"/>')
    lines.append("  </g>")
    lines.append(
        '  <g id="north_arrow" transform="translate(36, 42)"><circle cx="0" cy="0" r="14" fill="#FFFFFF" fill-opacity="0.85" stroke="#231F20" stroke-width="1.5"/>'
        '<path d="M 0,-10 L 5,6 L 0,2 L -5,6 Z" fill="#231F20"/>'
        '<text x="0" y="-17" text-anchor="middle" font-family="Barlow Condensed, sans-serif" font-weight="700" font-size="12" fill="#FFFFFF">N</text></g>'
    )
    lines.append("</svg>")
    out_svg.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("build/geo/sat_ref"))
    parser.add_argument("--margin", type=float, default=0.20, help="Extra fractional margin on each side (default 0.20 = +20%).")
    parser.add_argument("--sector", type=str, default=None, help="Optional single sector id filter.")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    out_dir = args.out if args.out.is_absolute() else root / args.out
    guide = load_guide(root)
    trails = _load_trails(root)
    tile_cache: dict[tuple[int, int, int], bytes] = {}
    zoom: int | None = None
    count = 0

    for zone in guide["zones"]:
        for sec in zone.get("sectors") or []:
            if args.sector and sec["id"] != args.sector:
                continue
            geo = sec.get("geo") or {}
            if not geo.get("bounds"):
                continue
            nw, se = geo["bounds"]["nw"], geo["bounds"]["se"]
            if zoom is None:
                zoom = _detect_best_zoom((nw[0] + se[0]) / 2.0, (nw[1] + se[1]) / 2.0, tile_cache)
            crop_bounds = expand_bounds(nw, se, margin_frac=args.margin)
            img = fetch_crop(crop_bounds, zoom, tile_cache)

            zdir = out_dir / zone["id"]
            zdir.mkdir(parents=True, exist_ok=True)
            png_path = zdir / f"{sec['id']}.png"
            img.save(png_path, format="PNG")
            (zdir / f"{sec['id']}.json").write_text(
                json.dumps(
                    {
                        "sector_id": sec["id"],
                        "sector_name": sec["name"],
                        "zone_id": zone["id"],
                        "source": "Esri World Imagery (internal tracing reference only)",
                        "zoom": zoom,
                        "margin_fraction": args.margin,
                        "sector_bounds": geo["bounds"],
                        "crop_bounds": crop_bounds,
                        "size_px": [img.width, img.height],
                    },
                    ensure_ascii=False,
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            _write_trace_svg(
                zdir / f"{sec['id']}_trace.svg",
                png_path.name,
                img.width,
                img.height,
                sec["name"],
                geo["bounds"],
                crop_bounds,
                trails,
            )
            count += 1

    print(f"Fetched {count} satellite reference crop(s) (+{int(args.margin*100)}% margin, zoom={zoom}) in {out_dir}")


if __name__ == "__main__":
    main()
