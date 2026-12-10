"""Tests for SVG badge injection, renumbering, color updates, and orphan checks."""
from __future__ import annotations

from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import guide_data
import render_maps


def test_pilot_map_and_topo_render_cleanly(tmp_path: Path):
    report = render_maps.render_all_maps(ROOT, tmp_path)
    assert len(report["rendered"]) == 2
    assert report["orphan_anchors"] == []
    assert report["missing_pins"] == []
    assert (tmp_path / "maps" / "bloco_muro_de_pedra.pdf").stat().st_size > 500
    assert (tmp_path / "maps_png" / "bloco_muro_de_pedra.png").stat().st_size > 500
    assert (tmp_path / "maps" / "muro_de_pedra_topo.pdf").stat().st_size > 1000

    # Verify injected numbers and colors inside resolved SVG
    svg_text = (tmp_path / "maps_svg" / "bloco_muro_de_pedra.svg").read_text(encoding="utf-8")
    root_el = ET.fromstring(svg_text)
    badges = {
        el.attrib["id"]: el
        for el in root_el.iter()
        if el.attrib.get("id", "").startswith("badge__")
    }
    # Muro de Berlim is #1, grade IV -> guide_cyan (#00AEEF)
    b1 = badges["badge__zb-muro-de-berlim"]
    rect1 = next(c for c in b1 if c.tag.endswith("rect"))
    text1 = next(c for c in b1 if c.tag.endswith("text"))
    assert rect1.attrib["fill"] == "#00AEEF"
    assert text1.text == "1"

    # O Cigano is #8, grade VIIa -> guide_orange (#F05A28)
    b8 = badges["badge__zb-o-cigano"]
    rect8 = next(c for c in b8 if c.tag.endswith("rect"))
    text8 = next(c for c in b8 if c.tag.endswith("text"))
    assert rect8.attrib["fill"] == "#F05A28"
    assert text8.text == "8"


def test_grade_change_and_renumbering_propagate_to_svg(tmp_path: Path):
    tokens = guide_data.load_style_tokens(ROOT)
    svg_file = tmp_path / "sample.svg"
    svg_file.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50">'
        '<g id="badge__via-teste"><rect width="20" height="20" fill="#888"/><text>?</text></g>'
        '<text>VIA [[num:via-teste]]: [[name:via-teste]] ([[grade:via-teste]])</text>'
        "</svg>",
        encoding="utf-8",
    )
    route = guide_data.ResolvedRoute(
        id="via-teste", number=42, zone_id="z", zone_title="Z",
        sector_id="s", sector_name="S", name="Via Teste", grade="VIIIa",
        grade_tier="guide_red", grade_hex="#BE1E2D",
        length="15m", protection="6+2", first_ascent="X", stars=0, obs=None, thecrag_id=None,
    )
    out_bytes, matched, orphans = render_maps.inject_svg(svg_file, ROOT, {"via-teste": route}, tokens)
    assert matched == {"via-teste"}
    assert orphans == []
    text = out_bytes.decode("utf-8")
    assert "#BE1E2D" in text
    assert ">42<" in text
    assert "VIA 42: Via Teste (VIIIa)" in text


def test_orphan_anchor_is_detected(tmp_path: Path):
    tokens = guide_data.load_style_tokens(ROOT)
    svg_file = tmp_path / "orphan.svg"
    svg_file.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<g id="badge__slug-inexistente"><rect width="20" height="20"/><text>?</text></g>'
        "</svg>",
        encoding="utf-8",
    )
    _, matched, orphans = render_maps.inject_svg(svg_file, ROOT, {}, tokens)
    assert matched == set()
    assert orphans == ["slug-inexistente"]
