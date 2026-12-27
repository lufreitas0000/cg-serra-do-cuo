"""Tests for SVG badge injection, UID lookup, native TikZ overlay, and sector-pins."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import guide_data
import render_maps
import sector_pins


def test_pilot_map_and_topo_render_cleanly_with_tikz(tmp_path: Path):
    report = render_maps.render_all_maps(ROOT, tmp_path)
    assert len(report["rendered"]) == 3
    assert report["orphan_anchors"] == []
    assert report["missing_pins"] == []
    assert (tmp_path / "maps" / "bloco_muro_de_pedra.pdf").stat().st_size > 500
    assert (tmp_path / "maps" / "bloco_muro_de_pedra_bg.pdf").stat().st_size > 500
    assert (tmp_path / "maps_png" / "bloco_muro_de_pedra.png").stat().st_size > 500
    assert (tmp_path / "maps" / "muro_de_pedra_topo.pdf").stat().st_size > 1000
    assert (tmp_path / "maps" / "caminho_das_arvores.pdf").stat().st_size > 500
    assert (tmp_path / "maps" / "caminho_das_arvores_bg.pdf").stat().st_size > 500

    # Native TikZ overlay exists and uses cg-engine grade colors + all 15 badges
    tikz = (tmp_path / "maps" / "bloco_muro_de_pedra_tikz.tex").read_text(encoding="utf-8")
    assert "bloco_muro_de_pedra_bg.pdf" in tikz
    assert "fill=guide_cyan" in tikz
    assert "fill=guide_orange" in tikz
    assert tikz.count("\\node[fill=") == 15

    # Caminho das Árvores TikZ overlay has 5 native badges with yellow, green, gray
    tikz_ca = (tmp_path / "maps" / "caminho_das_arvores_tikz.tex").read_text(encoding="utf-8")
    assert "caminho_das_arvores_bg.pdf" in tikz_ca
    assert "fill=guide_yellow" in tikz_ca
    assert "fill=guide_green" in tikz_ca
    assert "fill=guide_gray" in tikz_ca
    assert tikz_ca.count("\\node[fill=") == 5

    # Exported normalized pin_coords.json has all 15 + 5 routes by immutable uid
    coords = json.loads((tmp_path / "maps" / "pin_coords.json").read_text(encoding="utf-8"))
    assert len(coords["bloco-muro-de-pedra"]) == 15
    assert len(coords["caminho-das-arvores"]) == 5

    # Verify injected numbers and colors inside resolved SVG
    svg_text = (tmp_path / "maps_svg" / "bloco_muro_de_pedra.svg").read_text(encoding="utf-8")
    root_el = ET.fromstring(svg_text)
    badges = {
        el.attrib["id"]: el
        for el in root_el.iter()
        if el.attrib.get("id", "").startswith("badge__")
    }
    b1 = badges["badge__zb-muro-de-berlim"]
    rect1 = next(c for c in b1 if c.tag.endswith("rect"))
    text1 = next(c for c in b1 if c.tag.endswith("text"))
    assert rect1.attrib["fill"] == "#00AEEF"
    assert text1.text == "1"


def test_bare_uid_text_and_renumbering_propagate_to_svg_and_pins(tmp_path: Path):
    tokens = guide_data.load_style_tokens(ROOT)
    svg_file = tmp_path / "sample.svg"
    svg_file.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 100" width="200" height="100">'
        '<g transform="translate(100, 25)"><rect x="-10" y="-10" width="20" height="20" fill="#888"/><text>a1b2c3d4</text></g>'
        '<text>VIA [[num:a1b2c3d4]]: [[name:a1b2c3d4]] ([[grade:a1b2c3d4]])</text>'
        "</svg>",
        encoding="utf-8",
    )
    route = guide_data.ResolvedRoute(
        id="via-teste", uid="a1b2c3d4", number=42, zone_id="z", zone_title="Z",
        sector_id="s", sector_name="S", name="Via Teste", grade="VIIIa",
        grade_tier="guide_red", grade_hex="#BE1E2D",
        length="15m", protection="6+2", first_ascent="X", stars=0, obs=None, thecrag_id=None,
    )
    out_bytes, matched, orphans, pins_uv, bg_bytes = render_maps.inject_svg(
        svg_file, ROOT, {"via-teste": route}, tokens, {"a1b2c3d4": route}
    )
    assert matched == {"via-teste"}
    assert orphans == []
    assert pins_uv["a1b2c3d4"] == (0.5, 0.75)
    text = out_bytes.decode("utf-8")
    assert "#BE1E2D" in text
    assert ">42<" in text
    assert "VIA 42: Via Teste (VIIIa)" in text
    # Clean background stripped the badge placeholder group
    assert b">42<" not in bg_bytes


def test_orphan_anchor_is_detected(tmp_path: Path):
    tokens = guide_data.load_style_tokens(ROOT)
    svg_file = tmp_path / "orphan.svg"
    svg_file.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg">'
        '<g id="badge__slug-inexistente"><rect width="20" height="20"/><text>?</text></g>'
        "</svg>",
        encoding="utf-8",
    )
    _, matched, orphans, _, _ = render_maps.inject_svg(svg_file, ROOT, {}, tokens, {})
    assert matched == set()
    assert orphans == ["slug-inexistente"]


def test_sector_pins_generates_affinity_sticker_sheet(tmp_path: Path):
    out = sector_pins.generate_sector_pins_svg(ROOT, "bat-caverna", tmp_path)
    content = out.read_text(encoding="utf-8")
    assert "BAT CAVERNA" in content
    assert content.count('id="pin__') == 13
