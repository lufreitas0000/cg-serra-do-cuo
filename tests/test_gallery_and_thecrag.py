"""Tests for photo gallery manifest coverage and manual TheCrag upload pack."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_thecrag_pack
import guide_data


def test_media_manifest_covers_all_35_fig_images():
    manifest = guide_data.load_manifest(ROOT)
    items = manifest["media"]
    files_in_manifest = {item["file"] for item in items}
    files_on_disk = {
        p.name for p in (ROOT / "fig").iterdir() if p.is_file()
    }
    assert files_in_manifest == files_on_disk
    assert len(items) == 35


def test_thecrag_pack_generates_checklist_and_photos(tmp_path: Path):
    summary = build_thecrag_pack.build_pack(ROOT, tmp_path, zone_filter="zona_baixa")
    assert summary["pending_routes"] == 15
    assert summary["pending_media"] >= 4
    checklist = (tmp_path / "UPLOAD_CHECKLIST.md").read_text(encoding="utf-8")
    assert "ZONA BAIXA" in checklist
    assert "Muro de Berlim" in checklist
    assert "O Cigano" in checklist
    assert any((tmp_path / "photos_to_upload").glob("zona_baixa__*.jpg"))
