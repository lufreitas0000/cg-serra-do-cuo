"""Export open GIS formats (GeoJSON, KML, GPX) and metric-scale North-up SVG base maps."""
from __future__ import annotations

import argparse
from html import escape
import json
import math
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

import yaml

from guide_data import load_guide

EARTH_R = 6_371_000.0


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(math.sqrt(a))


def parse_gpx_tracks(gpx_path: Path) -> list[tuple[float, float]]:
    """Return list of (lat, lon) points from a GPX file."""
    tree = ET.parse(gpx_path)
    root = tree.getroot()
    pts: list[tuple[float, float]] = []
    for elem in root.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        if tag == "trkpt":
            lat = float(elem.attrib["lat"])
            lon = float(elem.attrib["lon"])
            pts.append((lat, lon))
    return pts


def _box_polygon(nw: list[float], se: list[float]) -> list[list[float]]:
    n, w = float(nw[0]), float(nw[1])
    s, e = float(se[0]), float(se[1])
    return [[w, n], [e, n], [e, s], [w, s], [w, n]]


def _box_center(nw: list[float], se: list[float]) -> tuple[float, float]:
    return ((float(nw[0]) + float(se[0])) / 2.0, (float(nw[1]) + float(se[1])) / 2.0)


def _load_landmarks(root: Path) -> list[dict[str, Any]]:
    path = root / "data" / "geo" / "landmarks.yaml"
    if not path.is_file():
        return []
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("landmarks") or []


def _load_trails(root: Path) -> list[dict[str, Any]]:
    trails_dir = root / "data" / "geo" / "trails"
    if not trails_dir.is_dir():
        return []
    trails = []
    for gpx in sorted(trails_dir.glob("*.gpx")):
        pts = parse_gpx_tracks(gpx)
        length = sum(
            haversine_m(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1])
            for i in range(len(pts) - 1)
        )
        trails.append({
            "id": gpx.stem,
            "file": gpx.name,
            "points": pts,
            "length_m": round(length, 1),
        })
    return trails


def _write_geojson(
    out_path: Path,
    sectors: list[dict[str, Any]],
    landmarks: list[dict[str, Any]],
    trails: list[dict[str, Any]],
) -> None:
    features: list[dict[str, Any]] = []
    for sec in sectors:
        nw, se = sec["bounds"]["nw"], sec["bounds"]["se"]
        clat, clon = _box_center(nw, se)
        features.append({
            "type": "Feature",
            "properties": {
                "kind": "sector_bounds",
                "id": sec["id"],
                "name": sec["name"],
                "zone": sec["zone_id"],
                "routes": sec["route_count"],
                "color": sec["hex"],
            },
            "geometry": {"type": "Polygon", "coordinates": [_box_polygon(nw, se)]},
        })
        features.append({
            "type": "Feature",
            "properties": {
                "kind": "sector_center",
                "id": sec["id"],
                "name": sec["name"],
                "zone": sec["zone_id"],
                "routes": sec["route_count"],
            },
            "geometry": {"type": "Point", "coordinates": [clon, clat]},
        })
    for lm in landmarks:
        if lm.get("bounds"):
            nw, se = lm["bounds"]["nw"], lm["bounds"]["se"]
            features.append({
                "type": "Feature",
                "properties": {"kind": lm.get("kind", "landmark"), "id": lm["id"], "name": lm["name"]},
                "geometry": {"type": "Polygon", "coordinates": [_box_polygon(nw, se)]},
            })
        if lm.get("point"):
            lat, lon = lm["point"]
            features.append({
                "type": "Feature",
                "properties": {"kind": lm.get("kind", "landmark"), "id": lm["id"], "name": lm["name"]},
                "geometry": {"type": "Point", "coordinates": [lon, lat]},
            })
    for tr in trails:
        features.append({
            "type": "Feature",
            "properties": {"kind": "trail", "id": tr["id"], "length_m": tr["length_m"]},
            "geometry": {
                "type": "LineString",
                "coordinates": [[lon, lat] for lat, lon in tr["points"]],
            },
        })
    out_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_kml(
    out_path: Path,
    sectors: list[dict[str, Any]],
    landmarks: list[dict[str, Any]],
    trails: list[dict[str, Any]],
) -> None:
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<kml xmlns="http://www.opengis.net/kml/2.2">',
        "<Document><name>Serra do Cuó — Setores e Trilhas</name>",
        "<Folder><name>Setores</name>",
    ]
    for sec in sectors:
        nw, se = sec["bounds"]["nw"], sec["bounds"]["se"]
        ring = " ".join(f"{lon},{lat},0" for lon, lat in _box_polygon(nw, se))
        clat, clon = _box_center(nw, se)
        parts.append(
            f"<Placemark><name>{escape(sec['name'])}</name>"
            f"<description>Zona: {escape(sec['zone_id'])} | Vias: {sec['route_count']}</description>"
            f"<MultiGeometry><Point><coordinates>{clon},{clat},0</coordinates></Point>"
            f"<Polygon><outerBoundaryIs><LinearRing><coordinates>{ring}</coordinates></LinearRing></outerBoundaryIs></Polygon>"
            f"</MultiGeometry></Placemark>"
        )
    parts.append("</Folder><Folder><name>Marcos</name>")
    for lm in landmarks:
        if lm.get("point"):
            lat, lon = lm["point"]
            parts.append(f"<Placemark><name>{escape(lm['name'])}</name><Point><coordinates>{lon},{lat},0</coordinates></Point></Placemark>")
    parts.append("</Folder><Folder><name>Trilhas GPX</name>")
    for tr in trails:
        coords = " ".join(f"{lon},{lat},0" for lat, lon in tr["points"])
        parts.append(
            f"<Placemark><name>{escape(tr['id'])} ({tr['length_m']} m)</name>"
            f"<LineString><tessellate>1</tessellate><coordinates>{coords}</coordinates></LineString></Placemark>"
        )
    parts.append("</Folder></Document></kml>")
    out_path.write_text("\n".join(parts) + "\n", encoding="utf-8")


def _write_gpx(
    out_path: Path,
    sectors: list[dict[str, Any]],
    landmarks: list[dict[str, Any]],
    trails: list[dict[str, Any]],
) -> None:
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<gpx version="1.1" creator="cg-serra-do-cuo" xmlns="http://www.topografix.com/GPX/1/1">',
    ]
    for lm in landmarks:
        if lm.get("point"):
            lat, lon = lm["point"]
            parts.append(f'  <wpt lat="{lat}" lon="{lon}"><name>{escape(lm["name"])}</name></wpt>')
    for sec in sectors:
        clat, clon = _box_center(sec["bounds"]["nw"], sec["bounds"]["se"])
        parts.append(f'  <wpt lat="{clat:.7f}" lon="{clon:.7f}"><name>{escape(sec["name"])}</name></wpt>')
    for tr in trails:
        parts.append(f"  <trk><name>{escape(tr['id'])}</name><trkseg>")
        for lat, lon in tr["points"]:
            parts.append(f'    <trkpt lat="{lat}" lon="{lon}"/>')
        parts.append("  </trkseg></trk>")
    parts.append("</gpx>")
    out_path.write_text("\n".join(parts) + "\n", encoding="utf-8")


def _render_metric_svg(
    out_path: Path,
    title: str,
    sectors: list[dict[str, Any]],
    landmarks: list[dict[str, Any]],
    trails: list[dict[str, Any]],
    width: int = 800,
    height: int = 620,
    pad: int = 56,
) -> None:
    """Generate a true metric-scale North-up SVG base template for Affinity tracing."""
    lats: list[float] = []
    lons: list[float] = []
    for sec in sectors:
        nw, se = sec["bounds"]["nw"], sec["bounds"]["se"]
        lats.extend([nw[0], se[0]])
        lons.extend([nw[1], se[1]])
    for lm in landmarks:
        if lm.get("bounds"):
            nw, se = lm["bounds"]["nw"], lm["bounds"]["se"]
            lats.extend([nw[0], se[0]])
            lons.extend([nw[1], se[1]])
    if not lats:
        return

    lat0 = (min(lats) + max(lats)) / 2.0
    m_per_deg_lat = 111_132.0
    m_per_deg_lon = 111_320.0 * math.cos(math.radians(lat0))

    # Add 15% geographic margin around sectors
    lat_span = max(max(lats) - min(lats), 0.0004)
    lon_span = max(max(lons) - min(lons), 0.0004)
    north = max(lats) + 0.15 * lat_span
    south = min(lats) - 0.15 * lat_span
    west = min(lons) - 0.15 * lon_span
    east = max(lons) + 0.15 * lon_span

    span_x_m = (east - west) * m_per_deg_lon
    span_y_m = (north - south) * m_per_deg_lat
    scale = min((width - 2 * pad) / span_x_m, (height - 2 * pad - 30) / span_y_m)

    ox = (width - span_x_m * scale) / 2.0
    oy = (height - 30 - span_y_m * scale) / 2.0 + 24.0

    def proj(lat: float, lon: float) -> tuple[float, float]:
        x = ox + (lon - west) * m_per_deg_lon * scale
        y = oy + (north - lat) * m_per_deg_lat * scale
        return (x, y)

    svg: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">',
        f'  <rect width="{width}" height="{height}" fill="#FFFFFF"/>',
        f'  <text x="24" y="30" font-family="Barlow Condensed, sans-serif" font-size="18" font-weight="700" fill="#231F20">{escape(title)}</text>',
        f'  <text x="24" y="46" font-family="Barlow Condensed, sans-serif" font-size="11" fill="#666666">Escala métrica real (Norte para cima) · Bounds GPS: N={north:.6f}, S={south:.6f}, W={west:.6f}, E={east:.6f}</text>',
        '  <g id="north_arrow" transform="translate(756, 46)"><circle cx="0" cy="0" r="15" fill="none" stroke="#231F20" stroke-width="1.5"/><path d="M 0,-11 L 5,6 L 0,2 L -5,6 Z" fill="#231F20"/><text x="0" y="-19" text-anchor="middle" font-family="Barlow Condensed, sans-serif" font-weight="700" font-size="12" fill="#231F20">N</text></g>',
    ]

    # Landmarks (underneath)
    svg.append('  <g id="landmarks">')
    for lm in landmarks:
        if lm.get("bounds"):
            x1, y1 = proj(*lm["bounds"]["nw"])
            x2, y2 = proj(*lm["bounds"]["se"])
            svg.append(
                f'    <rect x="{min(x1,x2):.1f}" y="{min(y1,y2):.1f}" width="{abs(x2-x1):.1f}" height="{abs(y2-y1):.1f}" '
                f'fill="#EFECE6" stroke="#7A7A7A" stroke-width="1.5" stroke-dasharray="4,4"/>'
            )
            svg.append(
                f'    <text x="{(x1+x2)/2:.1f}" y="{min(y1,y2)-5:.1f}" text-anchor="middle" font-family="Barlow Condensed, sans-serif" font-size="11" fill="#555555">{escape(lm["name"])}</text>'
            )
    svg.append("  </g>")

    # Calibrated sector boxes
    svg.append('  <g id="sectors">')
    for sec in sectors:
        x1, y1 = proj(*sec["bounds"]["nw"])
        x2, y2 = proj(*sec["bounds"]["se"])
        w = max(abs(x2 - x1), 8.0)
        h = max(abs(y2 - y1), 8.0)
        rx, ry = min(x1, x2), min(y1, y2)
        svg.append(
            f'    <rect id="box__{escape(sec["id"])}" x="{rx:.1f}" y="{ry:.1f}" width="{w:.1f}" height="{h:.1f}" '
            f'fill="{sec["hex"]}" fill-opacity="0.22" stroke="#231F20" stroke-width="2"/>'
        )
        svg.append(
            f'    <text x="{rx + w/2:.1f}" y="{ry - 5:.1f}" text-anchor="middle" font-family="Barlow Condensed, sans-serif" font-size="12" font-weight="700" fill="#231F20">{escape(sec["name"])} ({sec["route_count"]})</text>'
        )
    svg.append("  </g>")

    # Trails overlaid on top of landmarks and sector boxes
    svg.append('  <g id="gpx_trails" fill="none" stroke="#00AEEF" stroke-width="2.2" stroke-dasharray="6,5" opacity="0.95">')
    for tr in trails:
        seg: list[str] = []
        for lat, lon in tr["points"]:
            if south - 0.001 <= lat <= north + 0.001 and west - 0.001 <= lon <= east + 0.001:
                x, y = proj(lat, lon)
                seg.append(f"{x:.1f},{y:.1f}")
        if len(seg) >= 2:
            svg.append(f'    <polyline id="trail__{escape(tr["id"])}" points="{" ".join(seg)}"/>')
    svg.append("  </g>")

    # Metric scale bar
    bar_m = 20 if span_x_m < 180 else (50 if span_x_m < 450 else 100)
    bar_px = bar_m * scale
    svg.append(
        f'  <g id="scale_bar" transform="translate(24, {height - 22})">'
        f'<line x1="0" y1="0" x2="{bar_px:.1f}" y2="0" stroke="#231F20" stroke-width="3"/>'
        f'<line x1="0" y1="-4" x2="0" y2="4" stroke="#231F20" stroke-width="1.5"/>'
        f'<line x1="{bar_px:.1f}" y1="-4" x2="{bar_px:.1f}" y2="4" stroke="#231F20" stroke-width="1.5"/>'
        f'<text x="{bar_px + 8:.1f}" y="4" font-family="Barlow Condensed, sans-serif" font-size="12" fill="#231F20">{bar_m} m</text>'
        "</g>"
    )
    svg.append("</svg>")
    out_path.write_text("\n".join(svg) + "\n", encoding="utf-8")


def export_all_geo(root: Path, out_dir: Path) -> dict[str, int]:
    guide = load_guide(root)
    color_map = {t["id"]: t["hex"] for t in guide["tokens"]["grade_tiers"]}
    landmarks = _load_landmarks(root)
    trails = _load_trails(root)

    sectors: list[dict[str, Any]] = []
    for zone in guide["zones"]:
        for sec in zone.get("sectors") or []:
            geo = sec.get("geo") or {}
            if geo.get("bounds"):
                sectors.append({
                    "id": sec["id"],
                    "name": sec["name"],
                    "zone_id": zone["id"],
                    "route_count": len(sec["_resolved_routes"]),
                    "hex": color_map.get(sec.get("accent_color", "guide_gray"), "#3A3A3C"),
                    "bounds": geo["bounds"],
                })

    out_dir.mkdir(parents=True, exist_ok=True)
    _write_geojson(out_dir / "serra_do_cuo.geojson", sectors, landmarks, trails)
    _write_kml(out_dir / "serra_do_cuo.kml", sectors, landmarks, trails)
    _write_gpx(out_dir / "serra_do_cuo.gpx", sectors, landmarks, trails)

    # Render calibrated metric SVG base maps for Affinity
    _render_metric_svg(out_dir / "base_serra_geral.svg", "Serra do Cuó — Visão Geral Calibrada (GPS + GPX)", sectors, landmarks, trails)
    paraiso_secs = [s for s in sectors if s["zone_id"] == "paraiso"]
    _render_metric_svg(out_dir / "base_paraiso.svg", "Zona do Paraíso — Blocos e Trilha em Escala Real", paraiso_secs, [], trails)
    catedral_secs = [s for s in sectors if s["zone_id"] == "catedral"]
    catedral_lms = [l for l in landmarks if l.get("zone") == "catedral"]
    _render_metric_svg(out_dir / "base_catedral.svg", "Zona da Catedral — Setores e Trilhas em Escala Real", catedral_secs, catedral_lms, trails)

    return {"sectors": len(sectors), "landmarks": len(landmarks), "trails": len(trails)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("build/geo"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out_dir = args.out if args.out.is_absolute() else root / args.out
    summary = export_all_geo(root, out_dir)
    print(
        f"Geo export ready in {out_dir}: {summary['sectors']} calibrated sectors, "
        f"{summary['landmarks']} landmarks, {summary['trails']} GPX trails."
    )


if __name__ == "__main__":
    main()
