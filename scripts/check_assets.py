"""Reject missing source images, orphan SVG anchors, and placeholders in the compiled guide."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess

from guide_data import load_guide, load_manifest


def _image_exists(root: Path, build_dir: Path, name: str) -> bool:
    return (
        (root / "fig" / name).is_file()
        or (build_dir / "maps" / name).is_file()
        or (root / name).is_file()
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path)
    parser.add_argument("--build", type=Path, default=Path("build"))
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    build_dir = args.build if args.build.is_absolute() else root / args.build

    images: set[str] = set()
    tex_roots = [root / "src"]
    if (build_dir / "generated").is_dir():
        tex_roots.append(build_dir / "generated")
    for base in tex_roots:
        for source in base.rglob("*.tex"):
            text = re.sub(r"(?<!\\)%[^\n]*", "", source.read_text(encoding="utf-8"))
            images.update(re.findall(r"\{([^{}\n]+\.(?:jpg|jpeg|png|pdf))\}", text, re.I))

    missing = sorted(name for name in images if not _image_exists(root, build_dir, name))
    if missing:
        raise SystemExit("Missing guide images: " + ", ".join(missing))
    print(f"All {len(images)} referenced images are present.")

    # Validate data/media_manifest.yaml entries exist in fig/
    manifest = load_manifest(root)
    manifest_missing = [
        item["file"]
        for item in manifest.get("media") or []
        if not (root / "fig" / item["file"]).is_file()
    ]
    if manifest_missing:
        raise SystemExit("Missing files listed in data/media_manifest.yaml: " + ", ".join(manifest_missing))

    # Validate route references in data/media_manifest.yaml
    guide = load_guide(root)
    routes_by_id = guide["routes_by_id"]
    bad_refs = [
        f"{item['id']}:{rid}"
        for item in manifest.get("media") or []
        for rid in (item.get("routes") or [])
        if rid not in routes_by_id
    ]
    if bad_refs:
        raise SystemExit("Unknown route IDs in data/media_manifest.yaml: " + ", ".join(bad_refs))
    print(f"Validated {len(manifest.get('media') or [])} entries in data/media_manifest.yaml.")

    # Validate SVG coverage report for orphan anchors
    coverage_path = build_dir / "maps" / "coverage_report.json"
    if coverage_path.is_file():
        report = json.loads(coverage_path.read_text(encoding="utf-8"))
        if report.get("orphan_anchors"):
            raise SystemExit(f"Orphan SVG anchors detected: {report['orphan_anchors']}")
        print(f"Validated {len(report.get('rendered') or [])} rendered SVG map/topo asset(s) with 0 orphan anchors.")

    if args.pdf:
        text = subprocess.run(
            ["pdftotext", str(args.pdf), "-"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        if "imagem não encontrada" in text.lower():
            raise SystemExit("PDF contains missing-image placeholders.")
        print("PDF contains no missing-image placeholders.")


if __name__ == "__main__":
    main()
