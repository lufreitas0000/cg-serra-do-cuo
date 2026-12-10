"""Generate copy-paste-ready checklists and resized photos for manual TheCrag uploads."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from typing import Any

from PIL import Image
import yaml

from guide_data import ResolvedRoute, load_guide, load_manifest


def route_fingerprint(route: ResolvedRoute) -> str:
    payload = {
        "name": route.name,
        "grade": route.grade,
        "length": route.length,
        "protection": route.protection,
        "first_ascent": route.first_ascent,
        "stars": route.stars,
        "obs": route.obs or "",
        "sector_id": route.sector_id,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def media_fingerprint(item: dict[str, Any]) -> str:
    payload = {
        "file": item["file"],
        "title": item.get("title", ""),
        "photographer": item.get("photographer", ""),
        "routes": item.get("routes") or [],
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:12]


def _load_sync(root: Path) -> dict[str, dict[str, str]]:
    path = root / "data" / "thecrag_sync.yaml"
    if not path.is_file():
        return {"synced_routes": {}, "synced_media": {}}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        "synced_routes": dict(data.get("synced_routes") or {}),
        "synced_media": dict(data.get("synced_media") or {}),
    }


def _save_sync(root: Path, sync: dict[str, dict[str, str]]) -> None:
    path = root / "data" / "thecrag_sync.yaml"
    header = (
        "# Tracks hashes of routes and media already manually uploaded to TheCrag.\n"
        "# Updated via: python3 scripts/build_thecrag_pack.py --mark-synced <zone|slug|all>\n"
    )
    path.write_text(header + yaml.safe_dump(sync, sort_keys=True, allow_unicode=True), encoding="utf-8")


def _export_web_photo(src: Path, dst: Path, max_dim: int = 1800) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src) as img:
        rgb = img.convert("RGB")
        rgb.thumbnail((max_dim, max_dim))
        rgb.save(dst, format="JPEG", quality=88, optimize=True)


def build_pack(root: Path, out_dir: Path, zone_filter: str | None = None) -> dict[str, int]:
    guide = load_guide(root)
    manifest = load_manifest(root)
    sync = _load_sync(root)
    synced_routes = sync["synced_routes"]
    synced_media = sync["synced_media"]

    out_dir.mkdir(parents=True, exist_ok=True)
    photos_dir = out_dir / "photos_to_upload"
    photos_dir.mkdir(parents=True, exist_ok=True)

    lines: list[str] = [
        "# Pacote de Upload Manual — TheCrag (Serra do Cuó)",
        "",
        "Este arquivo reúne apenas vias e fotos **novas ou modificadas** desde a última sincronização registrada em `data/thecrag_sync.yaml`.",
        "",
    ]

    pending_routes = 0
    pending_media = 0

    for zone in guide["zones"]:
        if zone_filter and zone["id"] != zone_filter:
            continue
        zone_blocks: list[str] = []
        for sector in zone.get("sectors") or []:
            sec_routes = []
            for r in sector["_resolved_routes"]:
                fp = route_fingerprint(r)
                if synced_routes.get(r.id) != fp:
                    status = "NOVA" if r.id not in synced_routes else "ATUALIZADA"
                    sec_routes.append((status, r))
                    pending_routes += 1
            if not sec_routes:
                continue
            zone_blocks.append(f"### {sector['name']} (`{sector['id']}`)")
            zone_blocks.append("")
            for status, r in sec_routes:
                zone_blocks.append(f"- [ ] **[{status}] #{r.number} {r.name}** (`{r.id}`)")
                zone_blocks.append(f"  - **Grau:** `{r.grade}` | **Comprimento:** `{r.length}` | **Proteção:** `{r.protection or 'N/A'}`")
                zone_blocks.append(f"  - **Conquistadores:** {r.first_ascent}")
                if r.obs:
                    zone_blocks.append(f"  - **Descrição (copiar/colar):** {r.obs}")
                if r.thecrag_id:
                    zone_blocks.append(f"  - **TheCrag ID:** `{r.thecrag_id}`")
            zone_blocks.append("")

        if zone_blocks:
            url = zone.get("thecrag_url") or "https://www.thecrag.com/en/climbing/brazil/area/14372948250"
            lines.append(f"## {zone['title']} — [Abrir área no TheCrag]({url})")
            lines.append("")
            lines.extend(zone_blocks)

    lines.append("## Fotos e Topos Pendentes de Upload")
    lines.append("")
    for item in manifest.get("media") or []:
        if zone_filter and item.get("zone") != zone_filter:
            continue
        if item.get("thecrag_uploaded"):
            continue
        fp = media_fingerprint(item)
        if synced_media.get(item["id"]) == fp:
            continue
        src = root / "fig" / item["file"]
        if not src.is_file():
            continue
        out_name = f"{item.get('zone', 'global')}__{item['id']}.jpg"
        _export_web_photo(src, photos_dir / out_name)
        pending_media += 1
        lines.append(
            f"- [ ] `{out_name}` — **{item.get('title', item['id'])}** "
            f"(crédito: {item.get('photographer', 'Comunidade')}; tipo: `{item.get('kind')}`)"
        )

    # Also copy rendered PNG maps/topos if available
    rendered_png_dir = root / "build" / "maps_png"
    if rendered_png_dir.is_dir():
        for png in sorted(rendered_png_dir.glob("*.png")):
            target = photos_dir / f"rendered__{png.name}"
            target.write_bytes(png.read_bytes())

    lines.append("")
    lines.append("---")
    lines.append("Após subir no TheCrag, marque como sincronizado com:")
    lines.append("```bash")
    lines.append("python3 scripts/build_thecrag_pack.py --mark-synced all")
    lines.append("```")

    (out_dir / "UPLOAD_CHECKLIST.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    summary = {"pending_routes": pending_routes, "pending_media": pending_media}
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    return summary


def mark_synced(root: Path, target: str) -> int:
    guide = load_guide(root)
    manifest = load_manifest(root)
    sync = _load_sync(root)
    updated = 0
    for r in guide["routes"]:
        if target in ("all", r.zone_id, r.sector_id, r.id):
            sync["synced_routes"][r.id] = route_fingerprint(r)
            updated += 1
    for item in manifest.get("media") or []:
        if target in ("all", item.get("zone"), item.get("sector"), item["id"]):
            sync["synced_media"][item["id"]] = media_fingerprint(item)
            updated += 1
    _save_sync(root, sync)
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("build/thecrag_pack"))
    parser.add_argument("--zone", type=str, default=None)
    parser.add_argument("--mark-synced", type=str, default=None, help="Mark 'all', a zone_id, sector_id, or route/media id as synced.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.mark_synced:
        n = mark_synced(root, args.mark_synced)
        print(f"Marked {n} item(s) as synced in data/thecrag_sync.yaml.")
        return
    out_dir = args.out if args.out.is_absolute() else root / args.out
    summary = build_pack(root, out_dir, zone_filter=args.zone)
    print(f"TheCrag pack ready in {out_dir}: {summary['pending_routes']} routes, {summary['pending_media']} photos.")


if __name__ == "__main__":
    main()
