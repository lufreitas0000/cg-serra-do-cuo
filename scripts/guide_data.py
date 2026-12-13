"""Single-source-of-truth loader and validator for Serra do Cuó guide data."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

import yaml

ROMANS = ("xii", "viii", "vii", "iii", "xi", "ix", "vi", "iv", "ii", "x", "v", "i")
ROMAN_MAP = {
    "xii": 12, "xi": 11, "x": 10, "ix": 9, "viii": 8, "vii": 7,
    "vi": 6, "v": 5, "iv": 4, "iii": 3, "ii": 2, "i": 1,
}
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
UID_RE = re.compile(r"^[0-9a-f]{8}$")


@dataclass(frozen=True)
class ResolvedRoute:
    """A route enriched with immutable UID, continuous numbering, grade color, and geo coords."""

    id: str
    uid: str
    number: int
    zone_id: str
    zone_title: str
    sector_id: str
    sector_name: str
    name: str
    grade: str
    grade_tier: str
    grade_hex: str
    length: str
    protection: str
    first_ascent: str
    stars: int
    obs: str | None
    thecrag_id: str | None
    map_pos: tuple[float, float] | None = None
    gps: tuple[float, float] | None = None


def _get_suffix(suf: str) -> float:
    if suf == "a":
        return 0.1
    if suf == "b":
        return 0.4
    if suf == "c":
        return 0.6
    if suf == "sup":
        return 0.5
    return 0.0


def _parse_grade_token(token: str) -> float:
    for roman in ROMANS:
        if token.startswith(roman):
            suf = token[len(roman):]
            return ROMAN_MAP[roman] + _get_suffix(suf)
    match = re.match(r"^(\d+)(.*)$", token)
    if match:
        return int(match.group(1)) + _get_suffix(match.group(2))
    return 0.0


def _calc_free_grade(text: str) -> float:
    slash = re.search(r"([a-z0-9]+)\s*/\s*([a-z0-9]+)", text)
    if slash:
        v1 = _parse_grade_token(slash.group(1))
        v2 = _parse_grade_token(slash.group(2))
        if v1 > 0 and v2 > 0:
            return (v1 + v2) / 2.0
    max_f = 0.0
    for token in re.findall(r"[a-z0-9]+", text):
        if not re.match(r"^[eda]\d+", token):
            val = _parse_grade_token(token)
            if val > max_f:
                max_f = val
    return max_f


def grade_value(grade: str) -> float:
    """Mirror climbingguide.lua M.get_val(g) for exact Python/Lua parity."""
    g_low = grade.lower()
    if "proj" in g_low or re.match(r"^\s*%?\?\s*$", g_low) or re.match(r"^\?+$", g_low):
        return 999.0
    tmp_plus = re.sub(r"a\d+\+", "", g_low)
    if "+" in tmp_plus:
        raise ValueError(f"Invalid grade format ('+' only allowed in artificial grades): {grade}")
    if re.search(r"\d+[o°]?[ivx]+", g_low):
        raise ValueError(f"Invalid grade format (missing space after general grade): {grade}")
    if re.search(r"[ivx\d]\s+[abc](?![a-z0-9])", g_low) or re.search(r"[ivx\d]\s+sup(?![a-z0-9])", g_low):
        raise ValueError(f"Invalid grade format (space before suffix): {grade}")

    # Strip Brazilian general exposure/grade prefix like "6° " or "3 "
    cleaned = re.sub(r"\d+[°o]?\s+", " ", g_low)
    outside = re.sub(r"\(.*?\)", " ", cleaned)
    val_out = _calc_free_grade(outside)
    if val_out > 0:
        return val_out

    max_art = 0.0
    for num, plus in re.findall(r"a(\d+)(\+?)", cleaned):
        val = 20.0 + int(num) + (0.5 if plus == "+" else 0.0)
        if val > max_art:
            max_art = val
    return max_art


def resolve_grade_tier(grade: str, tokens: dict[str, Any]) -> tuple[str, str]:
    """Return (tier_id, hex_color) from data/style_tokens.yaml."""
    val = grade_value(grade)
    fallback = ("guide_gray", "#3A3A3C")
    for tier in tokens["grade_tiers"]:
        if tier.get("fallback"):
            fallback = (tier["id"], tier["hex"])
            continue
        if val != 999.0 and tier["min_val"] <= val < tier["max_val_exclusive"]:
            return (tier["id"], tier["hex"])
    return fallback


def load_style_tokens(root: Path) -> dict[str, Any]:
    path = root / "data" / "style_tokens.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def load_manifest(root: Path) -> dict[str, Any]:
    path = root / "data" / "media_manifest.yaml"
    if not path.is_file():
        return {"media": []}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return data if "media" in data else {"media": []}


def load_guide(root: Path) -> dict[str, Any]:
    """Load, validate, and enrich all zones, sectors, and routes."""
    tokens = load_style_tokens(root)
    valid_colors = {t["id"] for t in tokens["grade_tiers"]}
    index = yaml.safe_load((root / "data" / "zones" / "index.yaml").read_text(encoding="utf-8"))

    zones: list[dict[str, Any]] = []
    routes: list[ResolvedRoute] = []
    routes_by_id: dict[str, ResolvedRoute] = {}
    routes_by_uid: dict[str, ResolvedRoute] = {}
    seen_zone_ids: set[str] = set()
    seen_sector_ids: set[str] = set()
    route_counter = 0

    for zone_key in index["zones"]:
        zpath = root / "data" / "zones" / f"{zone_key}.yaml"
        zdata = yaml.safe_load(zpath.read_text(encoding="utf-8"))
        zid = zdata["id"]
        if zid in seen_zone_ids:
            raise ValueError(f"Duplicate zone id: {zid}")
        seen_zone_ids.add(zid)

        for sector in zdata.get("sectors") or []:
            sid = sector["id"]
            if sid in seen_sector_ids:
                raise ValueError(f"Duplicate sector id: {sid}")
            seen_sector_ids.add(sid)
            accent = sector.get("accent_color", "guide_gray")
            if accent not in valid_colors:
                raise ValueError(f"Unknown accent_color {accent!r} in sector {sid}")

            sec_bounds = (sector.get("geo") or {}).get("bounds")
            resolved_sector_routes: list[ResolvedRoute] = []
            for r in sector.get("routes") or []:
                rid = str(r["id"]).strip()
                if not SLUG_RE.match(rid):
                    raise ValueError(f"Invalid route slug {rid!r} (expected kebab-case)")
                if rid in routes_by_id:
                    raise ValueError(f"Duplicate route id: {rid}")
                uid = str(r.get("uid") or "").strip().lower()
                if not UID_RE.match(uid):
                    raise ValueError(f"Route {rid} missing/invalid 8-char hex uid: {uid!r}")
                if uid in routes_by_uid:
                    raise ValueError(f"Duplicate route uid: {uid}")
                name = str(r["name"]).strip()
                grade = str(r["grade"]).strip()
                if not name or not grade:
                    raise ValueError(f"Route {rid} missing name or grade")
                route_counter += 1
                tier_id, tier_hex = resolve_grade_tier(grade, tokens)

                raw_pos = r.get("map_pos")
                map_pos = (float(raw_pos[0]), float(raw_pos[1])) if raw_pos else None
                raw_gps = r.get("gps")
                gps = (float(raw_gps[0]), float(raw_gps[1])) if raw_gps else None
                # Bidirectional geo projection when sector bounds are calibrated
                if sec_bounds and map_pos and not gps:
                    n, w = float(sec_bounds["nw"][0]), float(sec_bounds["nw"][1])
                    s, e = float(sec_bounds["se"][0]), float(sec_bounds["se"][1])
                    gps = (round(s + map_pos[1] * (n - s), 7), round(w + map_pos[0] * (e - w), 7))
                elif sec_bounds and gps and not map_pos:
                    n, w = float(sec_bounds["nw"][0]), float(sec_bounds["nw"][1])
                    s, e = float(sec_bounds["se"][0]), float(sec_bounds["se"][1])
                    if abs(e - w) > 1e-12 and abs(n - s) > 1e-12:
                        map_pos = (round((gps[1] - w) / (e - w), 4), round((gps[0] - s) / (n - s), 4))

                resolved = ResolvedRoute(
                    id=rid,
                    uid=uid,
                    number=route_counter,
                    zone_id=zid,
                    zone_title=str(zdata["title"]),
                    sector_id=sid,
                    sector_name=str(sector["name"]),
                    name=name,
                    grade=grade,
                    grade_tier=tier_id,
                    grade_hex=tier_hex,
                    length=str(r.get("length", "#m")),
                    protection=str(r.get("protection", "")),
                    first_ascent=str(r.get("first_ascent", "conquistador(es)?")),
                    stars=int(r.get("stars", 0) or 0),
                    obs=r.get("obs"),
                    thecrag_id=str(r["thecrag_id"]) if r.get("thecrag_id") is not None else None,
                    map_pos=map_pos,
                    gps=gps,
                )
                routes.append(resolved)
                routes_by_id[rid] = resolved
                routes_by_uid[uid] = resolved
                resolved_sector_routes.append(resolved)
            sector["_resolved_routes"] = resolved_sector_routes
        zones.append(zdata)

    return {
        "tokens": tokens,
        "zones": zones,
        "routes": routes,
        "routes_by_id": routes_by_id,
        "routes_by_uid": routes_by_uid,
    }
