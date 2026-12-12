"""Tests for GIS exports (GeoJSON, KML, GPX) and metric-scale SVG bases."""
from __future__ import annotations

import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import export_geo


def test_export_geo_outputs_all_formats_and_svg_bases(tmp_path: Path):
    summary = export_geo.export_all_geo(ROOT, tmp_path)
    assert summary["sectors"] == 14  # 1 Zona Baixa + 7 Paraíso + 6 Catedral
    assert summary["landmarks"] == 2
    assert summary["trails"] == 5

    geojson = json.loads((tmp_path / "serra_do_cuo.geojson").read_text(encoding="utf-8"))
    assert geojson["type"] == "FeatureCollection"
    assert len(geojson["features"]) >= 14 * 2 + 5

    for fname in (
        "serra_do_cuo.kml",
        "serra_do_cuo.gpx",
        "base_serra_geral.svg",
        "base_paraiso.svg",
        "base_catedral.svg",
    ):
        assert (tmp_path / fname).stat().st_size > 500
