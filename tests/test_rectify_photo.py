"""Unit tests for perspective keystone rectification."""
from __future__ import annotations

from pathlib import Path
import sys

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import rectify_photo


def test_rectify_keystone_preserves_width_and_crops_top(tmp_path: Path):
    src = tmp_path / "wall.jpg"
    dst = tmp_path / "wall_rect.jpg"
    Image.new("RGB", (400, 600), color=(180, 140, 100)).save(src, format="JPEG")
    w, h = rectify_photo.rectify_keystone(src, dst, keystone=0.17, crop_top=0.14, crop_bottom=0.0)
    assert dst.is_file()
    assert w == 400
    assert h == 516
