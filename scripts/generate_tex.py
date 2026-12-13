"""Generate LuaLaTeX zone files from the DRY YAML single source of truth."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from guide_data import ResolvedRoute, load_guide, load_manifest


def _tex_escape_field(value: str) -> str:
    """Escape bare '#' in simple scalar fields like length ('#m' -> '\\#m')."""
    out = []
    for i, ch in enumerate(value):
        if ch == "#" and (i == 0 or value[i - 1] != "\\"):
            out.append(r"\#")
        else:
            out.append(ch)
    return "".join(out)


def _format_obs(route: ResolvedRoute) -> str | None:
    parts: list[str] = []
    if route.stars > 0:
        parts.append(f"\\CGstar{route.stars}")
    if route.obs:
        parts.append(route.obs.strip())
    if not parts:
        return None
    return " ".join(parts)


def _render_route(route: ResolvedRoute) -> str:
    length = _tex_escape_field(route.length)
    protection = _tex_escape_field(route.protection)
    obs = _format_obs(route)
    base = (
        f"\\CGRoute{{{route.name}}}{{{route.grade}}}"
        f"{{{length}}}{{{protection}}}{{{route.first_ascent}}}"
    )
    if obs is not None:
        return f"{base}[{obs}]"
    return base


def _render_media_item(item: dict[str, Any]) -> str:
    layout = item.get("layout", "overlay")
    image = item.get("image")
    svg_ref = item.get("svg")
    if svg_ref:
        image = f"{Path(svg_ref).stem}.pdf"
    if not image:
        raise ValueError(f"Media item missing image or svg: {item}")
    caption = item.get("caption")
    macro = {
        "overlay": "\\CGOverlayImage",
        "full_width": "\\CGFullWidthImage",
        "topo": "\\CGTopoImage",
        "half_width": "\\CGHalfWidthImage",
    }.get(layout)
    if not macro:
        raise ValueError(f"Unknown media layout: {layout}")
    if caption:
        return f"{macro}[{caption}]{{{image}}}"
    return f"{macro}{{{image}}}"


def _render_sector(sector: dict[str, Any]) -> list[str]:
    lines: list[str] = []
    accent = sector.get("accent_color", "guide_gray")
    name = sector["name"]
    # Wrap sector names containing hyphens/special spacing cleanly as in original TeX
    lines.append(f"\\CGSectorHeader{{{accent}}}{{{name}}}")

    if sector.get("intro_single"):
        lines.append(f"\\CGTextSingleColumn{{}}{{{sector['intro_single']}}}")
    elif sector.get("intro_columns"):
        cols = sector["intro_columns"]
        lines.append(
            f"\\CGDoubleTextSection{{}}{{\n{cols.get('left', '')}\n}}{{}}{{\n{cols.get('right', '')}\n}}%"
        )
    elif sector.get("intro_text"):
        if sector.get("route_image_right"):
            lines.append(f"{sector['intro_text']}%")
        else:
            lines.append(sector["intro_text"])
            lines.append("")

    for item in sector.get("media_before_routes") or []:
        lines.append(_render_media_item(item))

    routes: list[ResolvedRoute] = sector["_resolved_routes"]
    route_lines = [f"    {_render_route(r)}" for r in routes]

    if sector.get("route_image_right"):
        rir = sector["route_image_right"]
        img = f"{Path(rir['svg']).stem}.pdf" if rir.get("svg") else rir["image"]
        cap = rir.get("caption")
        cap_part = f"[{cap}]" if cap else ""
        lines.append(f"\\CGRouteImageRight{cap_part}{{{img}}}{{%")
        lines.append("    \\begin{CGSectorRoutes}")
        lines.extend("    " + rl for rl in route_lines)
        lines.append("    \\end{CGSectorRoutes}")
        lines.append("}")
    elif routes:
        lines.append("\\begin{CGSectorRoutes}")
        lines.extend(route_lines)
        lines.append("\\end{CGSectorRoutes}")

    # Optional vector sector map (Fase 2+: native TikZ badges over clean SVG background)
    if sector.get("map_svg"):
        stem = Path(sector["map_svg"]).stem
        if sector.get("map_layout", "full_width") == "full_width" and routes:
            lines.append(f"\\input{{maps/{stem}_tikz.tex}}")
        else:
            lines.append(_render_media_item({
                "layout": sector.get("map_layout", "full_width"),
                "image": f"{stem}.pdf",
                "caption": sector.get("map_caption"),
            }))

    for item in sector.get("media") or []:
        lines.append(_render_media_item(item))

    if sector.get("clearpage_after"):
        lines.append("\\clearpage")
    lines.append("")
    return lines


def _render_zone(zone: dict[str, Any]) -> str:
    lines: list[str] = [f"% Auto-generated from data/zones/{zone['id']}.yaml — DO NOT EDIT"]
    if zone.get("thecrag_url"):
        label = zone.get("thecrag_label") or f"TheCrag: {zone['title']}"
        lines.append(f"\\CGAddQRCodeToZoneHeader{{{zone['thecrag_url']}}}{{{label}}}")
    if zone.get("subtitle"):
        lines.append(f"\\CGZoneHeader[{zone['subtitle']}]{{{zone['cover_image']}}}{{{zone['title']}}}")
    else:
        lines.append(f"\\CGZoneHeader{{{zone['cover_image']}}}{{{zone['title']}}}")

    if zone.get("intro_columns"):
        cols = zone["intro_columns"]
        lines.append(
            f"\\CGDoubleTextSection{{}}{{\n{cols.get('left', '')}\n}}{{}}{{\n{cols.get('right', '')}\n}}%"
        )

    for item in zone.get("intro_media") or []:
        lines.append(_render_media_item(item))

    if zone.get("clearpage_after_intro"):
        lines.append("\\clearpage")
    lines.append("")

    for sector in zone.get("sectors") or []:
        lines.extend(_render_sector(sector))

    return "\n".join(lines).rstrip() + "\n"


def _render_credits(root: Path) -> str:
    manifest = load_manifest(root)
    photographers: list[str] = []
    seen: set[str] = set()
    for item in manifest.get("media") or []:
        if not item.get("publish_pdf", True):
            continue
        p = str(item.get("photographer") or "").strip()
        if p and p not in seen:
            seen.add(p)
            photographers.append(p)
    if not photographers:
        photographers = ["Acervo Brito", "CuóRockTrip2026", "Thibor", "Lu"]
    return "% Auto-generated from fig/manifest.yaml\n\\newcommand{\\GuidePhotoCredits}{" + ", ".join(photographers) + "}\n"


def generate_all(root: Path, out_dir: Path) -> int:
    guide = load_guide(root)
    zones_dir = out_dir / "zones"
    zones_dir.mkdir(parents=True, exist_ok=True)

    inputs: list[str] = ["% Auto-generated zone index — DO NOT EDIT"]
    for zone in guide["zones"]:
        zfile = zones_dir / f"{zone['id']}.tex"
        zfile.write_text(_render_zone(zone), encoding="utf-8")
        inputs.append(f"\\input{{generated/zones/{zone['id']}.tex}}")

    (out_dir / "zones_input.tex").write_text("\n".join(inputs) + "\n", encoding="utf-8")
    (out_dir / "credits.tex").write_text(_render_credits(root), encoding="utf-8")
    return len(guide["routes"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("build/generated"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    out_dir = args.out if args.out.is_absolute() else root / args.out
    count = generate_all(root, out_dir)
    print(f"Generated LaTeX sources for {count} routes in {out_dir}")


if __name__ == "__main__":
    main()
