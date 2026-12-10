"""Inject live route numbers and grade colors into SVG maps/topos and render PDF/PNG."""
from __future__ import annotations

import argparse
import base64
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

BADGE_ID_RE = re.compile(r"^badge__([a-z0-9][a-z0-9_-]*)$")
LINE_ID_RE = re.compile(r"^line__([a-z0-9][a-z0-9_-]*)$")
PLACEHOLDER_RE = re.compile(r"\[\[(?:(num|name|grade):)?([a-z0-9][a-z0-9_-]*)\]\]")


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _normalize_slug(raw: str) -> str:
    """Allow underscores in Affinity layer names while matching kebab-case route IDs."""
    return raw.strip().lower().replace("_", "-")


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
    # Search by basename under fig/
    basename = Path(href).name
    for match in (root / "fig").rglob(basename):
        if match.is_file():
            return match.resolve()
    return None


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
                # Update first tspan if present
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
) -> tuple[bytes, set[str], list[str]]:
    """Return (resolved_svg_bytes, matched_route_ids, orphan_slugs)."""
    tree = ET.parse(svg_path)
    svg_root = tree.getroot()
    matched: set[str] = set()
    orphans: list[str] = []
    badge_tokens = tokens.get("badge") or {}

    # 1. Resolve <image> hrefs as embedded data URIs so cairosvg & rsvg-convert render them reliably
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

    # 2. Match groups with id="badge__<slug>" or containing [[<slug>]]
    for elem in svg_root.iter():
        eid = elem.attrib.get("id", "")
        m_badge = BADGE_ID_RE.match(eid)
        if m_badge:
            slug = _normalize_slug(m_badge.group(1))
            route = routes_by_id.get(slug)
            if route is None:
                orphans.append(slug)
            else:
                _resolve_badge_group(elem, route, badge_tokens)
                matched.add(slug)
            continue

        m_line = LINE_ID_RE.match(eid)
        if m_line:
            slug = _normalize_slug(m_line.group(1))
            route = routes_by_id.get(slug)
            if route is None:
                orphans.append(slug)
            else:
                _set_style_or_attr(elem, "stroke", route.grade_hex)
                matched.add(slug)
            continue

        # Support [[slug]] inside <g> with <rect> + <text> (when Affinity drops layer id)
        if _local_tag(elem.tag) == "g":
            texts = [c for c in elem if _local_tag(c.tag) == "text"]
            rects = [c for c in elem if _local_tag(c.tag) in {"rect", "circle"}]
            if texts and rects:
                raw_text = "".join(texts[0].itertext()).strip()
                pm = re.fullmatch(r"\[\[([a-z0-9][a-z0-9_-]*)\]\]", raw_text)
                if pm:
                    slug = _normalize_slug(pm.group(1))
                    route = routes_by_id.get(slug)
                    if route is None:
                        orphans.append(slug)
                    else:
                        _resolve_badge_group(elem, route, badge_tokens)
                        matched.add(slug)

    # 3. Replace inline placeholders [[num:slug]], [[name:slug]], [[grade:slug]] in any text/tspan
    for elem in svg_root.iter():
        if _local_tag(elem.tag) in {"text", "tspan"} and elem.text and "[[" in elem.text:
            def _sub(match: re.Match[str]) -> str:
                kind = match.group(1) or "num"
                slug = _normalize_slug(match.group(2))
                route = routes_by_id.get(slug)
                if route is None:
                    orphans.append(slug)
                    return match.group(0)
                matched.add(slug)
                if kind == "name":
                    return route.name
                if kind == "grade":
                    return route.grade
                return str(route.number)

            elem.text = PLACEHOLDER_RE.sub(_sub, elem.text)

    out_bytes = ET.tostring(svg_root, encoding="utf-8", xml_declaration=True)
    return out_bytes, matched, sorted(set(orphans))


def convert_svg(svg_bytes: bytes, pdf_out: Path, png_out: Path) -> str:
    """Convert SVG bytes to vector PDF and high-res PNG using rsvg-convert or cairosvg."""
    pdf_out.parent.mkdir(parents=True, exist_ok=True)
    png_out.parent.mkdir(parents=True, exist_ok=True)
    rsvg = shutil.which("rsvg-convert")
    if rsvg:
        subprocess.run([rsvg, "-f", "pdf", "-o", str(pdf_out)], input=svg_bytes, check=True)
        subprocess.run([rsvg, "-f", "png", "-d", "180", "-p", "180", "-o", str(png_out)], input=svg_bytes, check=True)
        return "rsvg-convert"
    cairosvg.svg2pdf(bytestring=svg_bytes, write_to=str(pdf_out))
    cairosvg.svg2png(bytestring=svg_bytes, write_to=str(png_out), scale=2.0)
    return "cairosvg"


def render_all_maps(root: Path, build_dir: Path) -> dict[str, Any]:
    guide = load_guide(root)
    routes_by_id = guide["routes_by_id"]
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

    seen_svgs: set[Path] = set()

    def _process(svg_rel: str, sector_id: str | None, expected_route_ids: list[str] | None) -> None:
        svg_path = root / svg_rel
        if not svg_path.is_file():
            raise FileNotFoundError(f"Referenced SVG not found: {svg_rel}")
        if svg_path in seen_svgs:
            return
        seen_svgs.add(svg_path)
        svg_bytes, matched, orphans = inject_svg(svg_path, root, routes_by_id, tokens)
        stem = svg_path.stem
        (svg_out_dir / f"{stem}.svg").write_bytes(svg_bytes)
        backend = convert_svg(svg_bytes, pdf_out_dir / f"{stem}.pdf", png_out_dir / f"{stem}.png")
        report["renderer"] = backend
        report["rendered"].append({
            "source": svg_rel,
            "pdf": f"maps/{stem}.pdf",
            "png": f"maps_png/{stem}.png",
            "matched_routes": sorted(matched),
        })
        if orphans:
            report["orphan_anchors"].append({"source": svg_rel, "slugs": orphans})
        if expected_route_ids is not None:
            missing = [rid for rid in expected_route_ids if rid not in matched]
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
            expected = [r.id for r in sector["_resolved_routes"]]
            if sector.get("map_svg"):
                _process(sector["map_svg"], sector["id"], expected)
            rir = sector.get("route_image_right")
            if rir and rir.get("svg"):
                _process(rir["svg"], None, None)
            for key in ("media_before_routes", "media"):
                for item in sector.get(key) or []:
                    if item.get("svg"):
                        _process(item["svg"], None, None)

    report_path = pdf_out_dir / "coverage_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
