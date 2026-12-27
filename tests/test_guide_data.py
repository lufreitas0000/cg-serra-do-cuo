"""Unit tests for DRY guide data, grade tier parity, and TeX generation."""
from __future__ import annotations

from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import generate_tex
import guide_data


def test_load_guide_has_unique_slugs_and_valid_routes():
    guide = guide_data.load_guide(ROOT)
    assert len(guide["zones"]) == 5
    assert len(guide["routes"]) == 107
    numbers = [r.number for r in guide["routes"]]
    assert numbers == list(range(1, len(guide["routes"]) + 1))


def test_style_tokens_match_cg_theme_hex_colors():
    """Ensure data/style_tokens.yaml never drifts from cg-theme.sty."""
    theme = (ROOT / "infra" / "engine" / "src" / "cg-theme.sty").read_text(encoding="utf-8")
    tex_colors = dict(re.findall(r"\\definecolor\{(guide_[a-z]+)\}\{HTML\}\{([0-9A-Fa-f]{6})\}", theme))
    tokens = guide_data.load_style_tokens(ROOT)
    for tier in tokens["grade_tiers"]:
        assert tier["id"] in tex_colors
        assert tier["hex"].lstrip("#").upper() == tex_colors[tier["id"]].upper()


@pytest.mark.parametrize(
    ("grade", "expected_tier"),
    [
        ("III", "guide_cyan"),
        ("IVsup", "guide_cyan"),
        ("V", "guide_green"),
        ("Vsup", "guide_green"),
        ("VI", "guide_yellow"),
        ("VIsup", "guide_yellow"),
        ("VIIa", "guide_orange"),
        ("6° VIIb E1", "guide_orange"),
        ("VIIIa", "guide_red"),
        ("VIII?", "guide_red"),
        ("IXa", "guide_purple"),
        ("Proj", "guide_gray"),
    ],
)
def test_grade_tier_classification(grade: str, expected_tier: str):
    tokens = guide_data.load_style_tokens(ROOT)
    tier, _ = guide_data.resolve_grade_tier(grade, tokens)
    assert tier == expected_tier


def test_generate_tex_writes_all_zones_and_escapes_hashes(tmp_path: Path):
    count = generate_tex.generate_all(ROOT, tmp_path)
    assert count == 107
    zb = (tmp_path / "zones" / "zona_baixa.tex").read_text(encoding="utf-8")
    assert r"\CGRoute{Muro de Berlim}{IV}{15m}{?+2}{Brito, Geraldo}" in zb
    assert r"\CGRoute{Alemanha Oriental}{IVsup}{\#m}{?+2}{Brito, Geraldo}" in zb
    cat = (tmp_path / "zones" / "catedral.tex").read_text(encoding="utf-8")
    assert r"\CGRoute{Fenda Rupestre}{VIIa}{20m}{0+2}{Yam e Cauí (15/12/2026)}[Móvel]" in cat
    assert r"\CGRoute{Mangueira Caída}{VI}{15m}{6+2}{Lu, Anuska, Cauí (18/12/2026)}[Face Oeste.]" in cat
    assert (tmp_path / "zones_input.tex").is_file()
    assert (tmp_path / "credits.tex").is_file()


def test_intro_text_has_paragraph_break_before_standalone_routes(tmp_path: Path):
    """Regression test: intro_text must end its paragraph before \\begin{CGSectorRoutes}."""
    generate_tex.generate_all(ROOT, tmp_path)
    cat = (tmp_path / "zones" / "catedral.tex").read_text(encoding="utf-8")
    assert "começando.\n\n\\begin{CGSectorRoutes}" in cat
    par = (tmp_path / "zones" / "paraiso.tex").read_text(encoding="utf-8")
    assert "dificuldades.\n\n\\begin{CGSectorRoutes}" in par
