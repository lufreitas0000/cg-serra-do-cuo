"""Inject live route numbers/colors into SVG maps/topos and emit native TikZ PDF overlays."""
from __future__ import annotations

import argparse
import base64
import copy
import json
import mimetypes
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any
import xml.etree.ElementTree as ET

import cairosvg

from guide_data import ResolvedRoute, load_guide

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

BADGE_ID_RE = re.compile(r"^(?:badge|pin)__([a-z0-9][a-z0-9_-]*)$")
LINE_ID_RE = re.compile(r"^line__([a-z0-9][a-z0-9_-]*)$")
PLACEHOLDER_RE = re.compile(r"\[\[(?:(num|name|grade):)?([a-z0-9][a-z0-9_-]*)\]\]")
UID_HEX_RE = re.compile(r"^[0-9a-f]{8}$")
TRANSLATE_RE = re.compile(r"translate\(\s*([+-]?\d+(?:\.\d+)?)\s*(?:[,\s]\s*([+-]?\d+(?:\.\d+)?))?\s*\)")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _normalize_key(raw: str) -> str:
    return raw.strip().lower().replace("_", "-")


def _lookup_route(
    raw_key: str,
    routes_by_id: dict[str, ResolvedRoute],
    routes_by_uid: dict[str, ResolvedRoute],
) -> ResolvedRoute | None:
    low = raw_key.strip().lower()
    if low in routes_by_uid:
        return routes_by_uid[low]
    # Support Affinity layer names like "pin__4a8f12c9__zb-muro-de-berlim"
    head = low.split("__", 1)[0]
    if head in routes_by_uid:
        return routes_by_uid[head]
    norm = _normalize_key(low)
    return routes_by_id.get(norm)


def _set_style_or_attr(elem: ET.Element, prop: str, value: str) -> None:
    style = elem.attrib.get("style")
    if style:
        parts = [p.strip() for p in style.split(";") if p.strip()]
        updated = False
        new_parts = []
        for part in parts:
            if ":" in part and part.split(":", 1)[0].strip() == prop:
                new_parts.append(f"{prop}:{value}")
                updated = True
            else:
                new_parts.append(part)
        if not updated:
            new_parts.append(f"{prop}:{value}")
        elem.attrib["style"] = ";".join(new_parts)
    elem.attrib[prop] = value


def _find_image_path(root: Path, svg_path: Path, href: str) -> Path | None:
    if href.startswith(("http://", "https://", "data:", "file://")):
        return None
    candidates = [
        (svg_path.parent / href).resolve(),
        (root / "fig" / href).resolve(),
        (root / "fig" / "photos" / href).resolve(),
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    basename = Path(href).name
    for match in (root / "fig").rglob(basename):
        if match.is_file():
            return match.resolve()
    return None


def _parse_viewbox(svg_root: ET.Element) -> tuple[float, float, float, float]:
    vb = svg_root.attrib.get("viewBox")
    if vb:
        parts = [float(x) for x in re.split(r"[\s,]+", vb.strip()) if x]
        if len(parts) == 4:
            return (parts[0], parts[1], parts[2], parts[3])
    w = float(re.sub(r"[^0-9.]", "", svg_root.attrib.get("width", "600")) or 600)
    h = float(re.sub(r"[^0-9.]", "", svg_root.attrib.get("height", "400")) or 400)
    return (0.0, 0.0, w, h)


def _extract_group_center(group: ET.Element) -> tuple[float, float] | None:
    """Extract (cx, cy) in SVG user coordinates from translate(...) and/or child rect/circle."""
    tx, ty = 0.0, 0.0
    m = TRANSLATE_RE.search(group.attrib.get("transform", ""))
    if m:
        tx = float(m.group(1))
        ty = float(m.group(2)) if m.group(2) is not None else 0.0
    for child in group:
        tag = _local_tag(child.tag)
        if tag == "rect":
            x = float(child.attrib.get("x", 0.0))
            y = float(child.attrib.get("y", 0.0))
            w = float(child.attrib.get("width", 0.0))
            h = float(child.attrib.get("height", 0.0))
            return (tx + x + w / 2.0, ty + y + h / 2.0)
        if tag == "circle":
            cx = float(child.attrib.get("cx", 0.0))
            cy = float(child.attrib.get("cy", 0.0))
            return (tx + cx, ty + cy)
    return (tx, ty) if m else None


def _resolve_badge_group(
    group: ET.Element,
    route: ResolvedRoute,
    badge_tokens: dict[str, Any],
) -> None:
    text_color = badge_tokens.get("text_color", "#FFFFFF")
    for child in group.iter():
        tag = _local_tag(child.tag)
        if tag in {"rect", "circle", "ellipse", "polygon"}:
            _set_style_or_attr(child, "fill", route.grade_hex)
        elif tag == "text":
            _set_style_or_attr(child, "fill", text_color)
            if list(child):
                for sub in child:
                    if _local_tag(sub.tag) == "tspan":
                        sub.text = str(route.number)
                        break
            else:
                child.text = str(route.number)


def inject_svg(
    svg_path: Path,
    root: Path,
    routes_by_id: dict[str, ResolvedRoute],
    tokens: dict[str, Any],
    routes_by_uid: dict[str, ResolvedRoute] | None = None,
) -> tuple[bytes, set[str], list[str], dict[str, tuple[float, float]], bytes]:
    """Return (resolved_svg_bytes, matched_route_ids, orphan_keys, normalized_pins_by_uid, clean_bg_svg_bytes)."""
    routes_by_uid = routes_by_uid or {r.uid: r for r in routes_by_id.values()}
    tree = ET.parse(svg_path)
    svg_root = tree.getroot()
    vx, vy, vw, vh = _parse_viewbox(svg_root)
    matched: set[str] = set()
    orphans: list[str] = []
    pins_uv: dict[str, tuple[float, float]] = {}
    badge_tokens = tokens.get("badge") or {}

    # 1. Embed local <image> hrefs as data URIs
    for elem in svg_root.iter():
        if _local_tag(elem.tag) == "image":
            val = elem.attrib.get("href") or elem.attrib.get(f"{{{XLINK_NS}}}href")
            if val:
                resolved = _find_image_path(root, svg_path, val)
                if resolved is not None:
                    mime, _ = mimetypes.guess_type(resolved.name)
                    mime = mime or "image/jpeg"
                    b64 = base64.b64encode(resolved.read_bytes()).decode("ascii")
                    uri = f"data:{mime};base64,{b64}"
                    elem.attrib["href"] = uri
                    elem.attrib[f"{{{XLINK_NS}}}href"] = uri

    # Keep a parent map so we can strip badge groups for clean TikZ background PDF
    parent_map = {child: parent for parent in svg_root.iter() for child in parent}
    badge_elems_to_strip: list[ET.Element] = []

    # 2. Match badge__<slug|uid>, pin__<uid>, or <g> containing [[slug]] or bare 8-char hex uid
    for elem in list(svg_root.iter()):
        eid = elem.attrib.get("id", "")
        m_badge = BADGE_ID_RE.match(eid)
        if m_badge:
            raw_key = m_badge.group(1)
            route = _lookup_route(raw_key, routes_by_id, routes_by_uid)
            if route is None:
                orphans.append(_normalize_key(raw_key))
            else:
                _resolve_badge_group(elem, route, badge_tokens)
                matched.add(route.id)
                center = _extract_group_center(elem)
                if center and vw > 0 and vh > 0:
                    u = round((center[0] - vx) / vw, 4)
                    v = round(1.0 - (center[1] - vy) / vh, 4)
                    pins_uv[route.uid] = (u, v)
                badge_elems_to_strip.append(elem)
            continue

        m_line = LINE_ID_RE.match(eid)
        if m_line:
            raw_key = m_line.group(1)
            route = _lookup_route(raw_key, routes_by_id, routes_by_uid)
            if route is None:
                orphans.append(_normalize_key(raw_key))
            else:
                _set_style_or_attr(elem, "stroke", route.grade_hex)
                matched.add(route.id)
            continue

        if _local_tag(elem.tag) == "g":
            texts = [c for c in elem if _local_tag(c.tag) == "text"]
            rects = [c for c in elem if _local_tag(c.tag) in {"rect", "circle"}]
            if texts and rects:
                raw_text = "".join(texts[0].itertext()).strip()
                pm = re.fullmatch(r"\[\[([a-z0-9][a-z0-9_-]*)\]\]", raw_text)
                key = pm.group(1) if pm else (raw_text.lower() if UID_HEX_RE.match(raw_text.lower()) else None)
                if key:
                    route = _lookup_route(key, routes_by_id, routes_by_uid)
                    if route is None:
                        orphans.append(_normalize_key(key))
                    else:
                        _resolve_badge_group(elem, route, badge_tokens)
                        matched.add(route.id)
                        center = _extract_group_center(elem)
                        if center and vw > 0 and vh > 0:
                            u = round((center[0] - vx) / vw, 4)
                            v = round(1.0 - (center[1] - vy) / vh, 4)
                            pins_uv[route.uid] = (u, v)
                        badge_elems_to_strip.append(elem)

    # 3. Replace inline placeholders [[num:slug]], [[name:slug]], [[grade:slug]]
    for elem in svg_root.iter():
        if _local_tag(elem.tag) in {"text", "tspan"} and elem.text and "[[" in elem.text:
            def _sub(match: re.Match[str]) -> str:
                kind = match.group(1) or "num"
                key = match.group(2)
                route = _lookup_route(key, routes_by_id, routes_by_uid)
                if route is None:
                    orphans.append(_normalize_key(key))
                    return match.group(0)
                matched.add(route.id)
                if kind == "name":
                    return route.name
                if kind == "grade":
                    return route.grade
                return str(route.number)

            elem.text = PLACEHOLDER_RE.sub(_sub, elem.text)

    resolved_bytes = ET.tostring(svg_root, encoding="utf-8", xml_declaration=True)

    # 4. Build clean background SVG (with badge placeholders removed for native TikZ overlay)
    bg_root = copy.deepcopy(svg_root)
    strip_ids = {id(e) for e in badge_elems_to_strip}
    orig_to_bg = list(zip(svg_root.iter(), bg_root.iter()))
    bg_parent_map = {child: parent for parent in bg_root.iter() for child in parent}
    for orig_el, bg_el in orig_to_bg:
        if id(orig_el) in strip_ids and bg_el in bg_parent_map:
            bg_parent_map[bg_el].remove(bg_el)
    clean_bg_bytes = ET.tostring(bg_root, encoding="utf-8", xml_declaration=True)

    return resolved_bytes, matched, sorted(set(orphans)), pins_uv, clean_bg_bytes


def write_tikz_overlay(
    out_tex: Path,
    bg_pdf_name: str,
    pins_uv: dict[str, tuple[float, float]],
    routes_by_uid: dict[str, ResolvedRoute],
    caption: str | None = None,
) -> None:
    """Emit a native TikZ block placing cg-engine-styled badges at exact (u, v) coords."""
    lines = [
        "% Auto-generated native TikZ overlay over clean SVG background — DO NOT EDIT",
        "\\CGCloseCols\\vspace{2mm}\\noindent",
        "\\begin{tikzpicture}",
        f"  \\node[anchor=south west, inner sep=0pt] (cgmap) at (0,0) {{\\includegraphics[width=\\textwidth]{{{bg_pdf_name}}}}};",
        "  \\begin{scope}[x={(cgmap.south east)}, y={(cgmap.north west)}]",
    ]
    ordered = sorted(
        ((routes_by_uid[uid], uv) for uid, uv in pins_uv.items() if uid in routes_by_uid),
        key=lambda item: item[0].number,
    )
    for route, (u, v) in ordered:
        lines.append(
            f"    \\node[fill={route.grade_tier}, text=white, inner sep=0pt, minimum width=5.2mm, minimum height=4.6mm, "
            f"font=\\CGTitleFont\\bfseries\\fontsize{{10}}{{10}}\\selectfont] at ({u:.4f}, {v:.4f}) {{{route.number}}};"
        )
    lines.append("  \\end{scope}")
    lines.append("\\end{tikzpicture}")
    if caption:
        lines.append("\\par\\vspace{2pt}\\noindent\\stepcounter{cgfigure}%")
        lines.append(f"{{\\CGItalicFont\\textcolor{{brand_color}}{{\\textbf{{Figura \\thecgfigure:}}}} {caption}}}")
    lines.append("\\par\\vspace{\\CGVerticalSpacingDefault}")
    out_tex.write_text("\n".join(lines) + "\n", encoding="utf-8")


def convert_svg(svg_bytes: bytes, pdf_out: Path, png_out: Path | None = None) -> str:
    """Convert SVG bytes to vector PDF (and optional PNG) via rsvg-convert or cairosvg."""
    pdf_out.parent.mkdir(parents=True, exist_ok=True)
    if png_out is not None:
        png_out.parent.mkdir(parents=True, exist_ok=True)
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        subprocess.run([rsvg, "-f", "pdf", "-o", str(pdf_out)], input=svg_bytes, check=True)
        if png_out is not None:
            subprocess.run([rsvg, "-f", "png", "-d", "180", "-p", "180", "-o", str(png_out)], input=svg_bytes, check=True)
        return "rsvg-convert"
    cairosvg.svg2pdf(bytestring=svg_bytes, write_to=str(pdf_out))
    if png_out is not None:
        cairosvg.svg2png(bytestring=svg_bytes, write_to=str(png_out), scale=2.0)
    return "cairosvg"


def render_all_maps(root: Path, build_dir: Path) -> dict[str, Any]:
    guide = load_guide(root)
    routes_by_id = guide["routes_by_id"]
    routes_by_uid = guide["routes_by_uid"]
    tokens = guide["tokens"]

    svg_out_dir = build_dir / "maps_svg"
    pdf_out_dir = build_dir / "maps"
    png_out_dir = build_dir / "maps_png"
    svg_out_dir.mkdir(parents=True, exist_ok=True)
    pdf_out_dir.mkdir(parents=True, exist_ok=True)
    png_out_dir.mkdir(parents=True, exist_ok=True)

    report: dict[str, Any] = {
        "renderer": None,
        "rendered": [],
        "missing_pins": [],
        "orphan_anchors": [],
    }
    all_pin_coords: dict[str, dict[str, list[float]]] = {}
    seen_svgs: set[Path] = set()

    def _process(
        svg_rel: str,
        sector_id: str | None,
        expected_routes: list[ResolvedRoute] | None,
        emit_tikz: bool = False,
        caption: str | None = None,
    ) -> None:
        svg_path = root / svg_rel
        if not svg_path.is_file():
            raise FileNotFoundError(f"Referenced SVG not found: {svg_rel}")
        if svg_path in seen_svgs:
            return
        seen_svgs.add(svg_path)
        svg_bytes, matched, orphans, pins_uv, clean_bg_bytes = inject_svg(
            svg_path, root, routes_by_id, tokens, routes_by_uid
        )

        # Merge any explicit YAML map_pos for routes in this sector
        if expected_routes:
            for r in expected_routes:
                if r.map_pos and r.uid not in pins_uv:
                    pins_uv[r.uid] = r.map_pos
                    matched.add(r.id)

        stem = svg_path.stem
        (svg_out_dir / f"{stem}.svg").write_bytes(svg_bytes)
        backend = convert_svg(svg_bytes, pdf_out_dir / f"{stem}.pdf", png_out_dir / f"{stem}.png")
        report["renderer"] = backend

        if emit_tikz and pins_uv:
            bg_pdf_name = f"{stem}_bg.pdf"
            convert_svg(clean_bg_bytes, pdf_out_dir / bg_pdf_name, png_out=None)
            write_tikz_overlay(
                pdf_out_dir / f"{stem}_tikz.tex",
                bg_pdf_name,
                pins_uv,
                routes_by_uid,
                caption=caption,
            )

        if sector_id and pins_uv:
            all_pin_coords[sector_id] = {uid: [uv[0], uv[1]] for uid, uv in pins_uv.items()}

        report["rendered"].append({
            "source": svg_rel,
            "pdf": f"maps/{stem}.pdf",
            "png": f"maps_png/{stem}.png",
            "tikz": f"maps/{stem}_tikz.tex" if (emit_tikz and pins_uv) else None,
            "matched_routes": sorted(matched),
        })
        if orphans:
            report["orphan_anchors"].append({"source": svg_rel, "slugs": orphans})
        if expected_routes is not None:
            missing = [r.id for r in expected_routes if r.id not in matched]
            if missing:
                report["missing_pins"].append({
                    "sector_id": sector_id,
                    "source": svg_rel,
                    "missing_route_ids": missing,
                })

    for zone in guide["zones"]:
        for item in zone.get("intro_media") or []:
            if item.get("svg"):
                _process(item["svg"], None, None)
        for sector in zone.get("sectors") or []:
            expected = sector["_resolved_routes"]
            if sector.get("map_svg"):
                _process(
                    sector["map_svg"],
                    sector["id"],
                    expected,
                    emit_tikz=True,
                    caption=sector.get("map_caption"),
                )
            rir = sector.get("route_image_right")
            if rir and rir.get("svg"):
                _process(rir["svg"], None, None)
            for key in ("media_before_routes", "media"):
                for item in sector.get(key) or []:
                    if item.get("svg"):
                        _process(item["svg"], None, None)

    (pdf_out_dir / "coverage_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    (pdf_out_dir / "pin_coords.json").write_text(
        json.dumps(all_pin_coords, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, default=Path("build"))
    parser.add_argument("--strict", action="store_true", help="Exit nonzero on orphan SVG anchors.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    build_dir = args.build if args.build.is_absolute() else root / args.build
    report = render_all_maps(root, build_dir)
    print(f"Rendered {len(report['rendered'])} SVG map/topo asset(s) via {report['renderer'] or 'none'}.")
    if report["missing_pins"]:
        for entry in report["missing_pins"]:
            print(f"WARNING: {entry['source']} missing pins for {len(entry['missing_route_ids'])} route(s): {', '.join(entry['missing_route_ids'])}")
    if report["orphan_anchors"]:
        for entry in report["orphan_anchors"]:
            print(f"ERROR: {entry['source']} has orphan anchor(s): {', '.join(entry['slugs'])}")
        if args.strict:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
