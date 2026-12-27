"""Local interactive photo triage & renaming app for Serra do Cuó (PC / iPad).

Reads photos read-only from a source directory (e.g. Windows Desktop cuo/ folder),
extracts EXIF date/GPS, matches nearest calibrated sector, and serves a fast local
web UI to tag 3D terrain features, write descriptions, and save decisions atomically
to data/photo_triage.yaml.

Run:
    make photo-triage
    # or:
    python3 scripts/photo_triage.py --source "/mnt/c/Users/lucas/Área de Trabalho/Files/cuo"

Apply approved copies/renames (read-only on originals):
    python3 scripts/photo_triage.py --apply
"""
from __future__ import annotations

import argparse
import hashlib
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import shutil
import unicodedata
from typing import Any
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageOps
import yaml

from export_geo import _box_center, haversine_m
from guide_data import load_guide, load_manifest

IMAGE_EXTS = {".jpg", ".jpeg", ".png"}
GPS_IFD_TAG = 34853

PHOTO_KINDS = [
    ("topo_base", "Parede / Topo (chão)"),
    ("acao", "Ação / Escalada"),
    ("capa", "Paisagem / Vista"),
    ("drone_aereo", "Aérea / Drone / Mapa"),
]

TAGS_BY_KIND = {
    "topo_base": [
        ("parede_limpa", "Limpa p/ traçar linhas"),
        ("ja_rabiscada", "Já tem linhas/letras"),
        ("mostra_base", "Mostra base/saída"),
        ("mostra_parada", "Mostra topo/parada"),
        ("negativo_teto", "Negativo / Teto"),
        ("fenda_diedro", "Fenda / Diedro"),
        ("sombra_manha", "Sombra manhã"),
        ("sombra_tarde", "Sombra tarde"),
    ],
    "acao": [
        ("conquista", "Conquista / F.A."),
        ("crux", "Trecho crux"),
        ("movel", "Proteção móvel"),
        ("multipitch", "Multi-pitch"),
        ("boa_capa", "Candidata a capa"),
        ("comunidade", "Comunidade / Galera"),
    ],
    "capa": [
        ("boa_capa", "Candidata a capa"),
        ("visao_geral", "Visão geral da zona"),
        ("acesso_trilha", "Mostra trilha/acesso"),
        ("rampa", "Rampa"),
        ("corredor", "Corredor"),
        ("gruta_teto", "Gruta / Teto"),
        ("passagem_interna", "Passagem interna"),
        ("sombra", "Sombra na base"),
    ],
    "drone_aereo": [
        ("zenital_norte", "Alinhada ao Norte"),
        ("contorno_nitido", "Contorno nítido p/ SVG"),
        ("conecta_setores", "Conecta setores"),
        ("corredor", "Corredor"),
        ("rampa", "Rampa"),
        ("gruta_teto", "Gruta / Teto"),
        ("passagem_interna", "Passagem interna"),
        ("satelite", "Satélite"),
        ("croqui_pronto", "Croqui / Mapa pronto"),
    ],
}

# Preserve compatibility with legacy kinds saved before simplification
LEGACY_KIND_MAP = {
    "detalhe_3d": "topo_base",
    "map_raster": "drone_aereo",
    "acesso": "capa",
}

DIRECTIONS = ["", "Zenital", "N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def slugify(text: str) -> str:
    norm = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", norm.lower()).strip("-")
    return slug or "foto"


def _dms_to_deg(dms: Any, ref: str) -> float | None:
    try:
        vals = [float(x) for x in dms]
        deg = vals[0] + vals[1] / 60.0 + vals[2] / 3600.0
        if ref in ("S", "W"):
            deg = -deg
        return round(deg, 7)
    except Exception:
        return None


def extract_exif_meta(path: Path) -> dict[str, Any]:
    meta: dict[str, Any] = {"width": 0, "height": 0, "date": None, "gps": None}
    try:
        with Image.open(path) as im:
            meta["width"], meta["height"] = im.size
            exif = im.getexif()
            if exif:
                dt = exif.get(36867) or exif.get(306)
                if dt:
                    meta["date"] = str(dt)
                try:
                    gps_ifd = exif.get_ifd(GPS_IFD_TAG)
                except Exception:
                    gps_ifd = None
                if isinstance(gps_ifd, dict) and 2 in gps_ifd and 4 in gps_ifd:
                    lat = _dms_to_deg(gps_ifd[2], str(gps_ifd.get(1, "S")))
                    lon = _dms_to_deg(gps_ifd[4], str(gps_ifd.get(3, "W")))
                    if lat is not None and lon is not None:
                        meta["gps"] = [lat, lon]
    except Exception:
        pass
    return meta


def guess_from_folder(rel_path: str, width: int) -> tuple[str, str, str]:
    low = rel_path.lower()
    zone, sector, kind = "global", "", "capa"
    if "muro" in low:
        zone, sector = "zona_baixa", "bloco-muro-de-pedra"
    elif "paraiso" in low or "paraíso" in low:
        zone = "paraiso"
    elif "rupestre" in low:
        zone, sector = "catedral", "rupestres"
    elif "catedral" in low:
        zone = "catedral"
    elif "talhado" in low or "americano" in low:
        zone = "talhado_dos_americanos"

    if "drone" in low or width >= 3840:
        kind = "drone_aereo"
    elif "topo" in low:
        kind = "topo_base"
    return zone, sector, kind


def nearest_sector(gps: list[float] | None, sector_centers: list[dict[str, Any]]) -> tuple[str, str, float] | None:
    if not gps or not sector_centers:
        return None
    best = None
    for sc in sector_centers:
        d = haversine_m(gps[0], gps[1], sc["lat"], sc["lon"])
        if best is None or d < best[2]:
            best = (sc["zone_id"], sc["sector_id"], round(d, 1))
    return best


def suggest_filename(zone: str, sector: str, kind: str, stem: str, ext: str) -> str:
    z = slugify(zone or "geral")
    s = slugify(sector) if sector else "geral"
    k = slugify(kind or "foto")
    base = slugify(stem)[:40]
    ext_clean = ".jpg" if ext.lower() in (".jpg", ".jpeg") else ".png"
    return f"{z}__{s}__{k}__{base}{ext_clean}"


def load_triage_db(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return dict(data.get("items") or {})


def save_triage_db(path: Path, items: dict[str, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".yaml.tmp")
    header = (
        "# Semi-automated photo triage & 3D terrain annotations (generated by scripts/photo_triage.py).\n"
        "# Source files on disk are never modified; run --apply to copy approved photos.\n"
    )
    tmp.write_text(
        header + yaml.safe_dump({"items": items}, sort_keys=True, allow_unicode=True),
        encoding="utf-8",
    )
    os.replace(tmp, path)


def scan_source_photos(
    source_dir: Path,
    sector_centers: list[dict[str, Any]],
    cache_path: Path | None = None,
) -> list[dict[str, Any]]:
    exif_cache: dict[str, dict[str, Any]] = {}
    if cache_path and cache_path.is_file():
        try:
            exif_cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            exif_cache = {}
    cache_dirty = False

    photos: list[dict[str, Any]] = []
    for p in sorted(source_dir.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS:
            continue
        if any(part.startswith(".") for part in p.relative_to(source_dir).parts):
            continue
        rel = p.relative_to(source_dir).as_posix()
        pid = hashlib.sha1(rel.encode("utf-8")).hexdigest()[:12]
        st = p.stat()
        sig = f"{int(st.st_mtime)}:{st.st_size}"
        cached = exif_cache.get(rel)
        if cached and cached.get("sig") == sig:
            meta = cached["meta"]
        else:
            meta = extract_exif_meta(p)
            exif_cache[rel] = {"sig": sig, "meta": meta}
            cache_dirty = True

        zone, sector, kind = guess_from_folder(rel, meta["width"])
        near = nearest_sector(meta["gps"], sector_centers)
        near_info = None
        if near and near[2] <= 250.0:
            zone, sector = near[0], near[1]
            near_info = {"zone": near[0], "sector": near[1], "dist_m": near[2]}
        photos.append({
            "id": pid,
            "rel_path": rel,
            "abs_path": str(p),
            "folder": p.relative_to(source_dir).parts[0] if len(p.relative_to(source_dir).parts) > 1 else "(raiz)",
            "filename": p.name,
            "ext": p.suffix.lower(),
            "width": meta["width"],
            "height": meta["height"],
            "date": meta["date"],
            "gps": meta["gps"],
            "nearest_sector": near_info,
            "suggested_zone": zone,
            "suggested_sector": sector,
            "suggested_kind": kind,
            "suggested_name": suggest_filename(zone, sector, kind, p.stem, p.suffix),
        })

    if cache_path and cache_dirty:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(exif_cache, ensure_ascii=False), encoding="utf-8")
    return photos


def apply_triage(
    root: Path,
    triage_path: Path,
    source_dir: Path,
    only: str | None = None,
) -> dict[str, int]:
    """Copy approved/map_ref photos with canonical names without touching originals."""
    items = load_triage_db(triage_path)
    manifest_path = root / "data" / "media_manifest.yaml"
    manifest = load_manifest(root)
    existing_files = {m["file"] for m in manifest.get("media") or []}

    copied_publish = 0
    copied_ref = 0
    for pid, rec in items.items():
        decision = rec.get("decision")
        if only and decision != only:
            continue
        rel = rec.get("rel_path")
        src = (source_dir / rel) if rel else Path(rec.get("abs_path", ""))
        if not src.is_file():
            continue
        target_name = rec.get("target_name") or src.name
        if decision == "publish":
            dst = root / "fig" / target_name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.is_file():
                shutil.copy2(src, dst)
                copied_publish += 1
            if target_name not in existing_files:
                manifest.setdefault("media", []).append({
                    "id": slugify(Path(target_name).stem),
                    "file": target_name,
                    "kind": rec.get("kind", "capa"),
                    "zone": rec.get("zone", "global"),
                    "sector": rec.get("sector") or None,
                    "title": rec.get("notes") or Path(target_name).stem.replace("-", " "),
                    "routes": [],
                    "terrain_tags": rec.get("terrain_tags") or [],
                    "camera_dir": rec.get("camera_dir") or None,
                    "gps": rec.get("gps"),
                    "photographer": rec.get("photographer") or "Lu",
                    "year": 2026,
                    "permission": "community_guide",
                    "publish_pdf": True,
                    "publish_site": True,
                    "thecrag_uploaded": False,
                })
                existing_files.add(target_name)
        elif decision == "map_ref":
            zone = rec.get("zone") or "global"
            sector = rec.get("sector") or "geral"
            dst = root / "build" / "geo" / "map_refs" / zone / sector / target_name
            dst.parent.mkdir(parents=True, exist_ok=True)
            if not dst.is_file():
                shutil.copy2(src, dst)
                copied_ref += 1

    if copied_publish > 0:
        tmp = manifest_path.with_suffix(".yaml.tmp")
        tmp.write_text(yaml.safe_dump(manifest, sort_keys=False, allow_unicode=True), encoding="utf-8")
        os.replace(tmp, manifest_path)
    return {"publish_copied": copied_publish, "map_ref_copied": copied_ref}


HTML_PAGE = """<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Triagem de Fotos · Serra do Cuó</title>
<style>
  :root{--bg:#161917;--panel:#202522;--ink:#eef1ed;--muted:#9aa69e;--line:#313934;--accent:#00aeef;--green:#009640;--orange:#f05a28;--red:#be1e2d}
  *{box-sizing:border-box} body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 system-ui,sans-serif;height:100vh;display:flex;flex-direction:column}
  header{display:flex;gap:12px;align-items:center;padding:10px 16px;background:var(--panel);border-bottom:1px solid var(--line);flex-wrap:wrap}
  header strong{font-size:15px} header select{background:#121513;color:var(--ink);border:1px solid var(--line);padding:5px 8px;border-radius:4px}
  .stats{margin-left:auto;color:var(--muted);font-size:13px}
  .wrap{flex:1;display:grid;grid-template-columns:1fr 390px;min-height:0}
  .viewer{display:flex;flex-direction:column;align-items:center;justify-content:center;padding:12px;overflow:hidden;position:relative;background:#0e100f}
  .viewer img{max-width:100%;max-height:calc(100vh - 130px);object-fit:contain;border-radius:4px;cursor:zoom-in}
  .viewer img.zoomed{max-width:none;max-height:none;cursor:zoom-out}
  .meta-bar{width:100%;display:flex;justify-content:space-between;gap:10px;padding:8px 4px 0;font-size:12px;color:var(--muted);flex-wrap:wrap}
  .form{background:var(--panel);border-left:1px solid var(--line);padding:14px 16px;overflow-y:auto;display:flex;flex-direction:column;gap:11px}
  .row{display:grid;grid-template-columns:1fr 1fr;gap:8px}
  label{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)}
  input,select,textarea{background:#121513;color:var(--ink);border:1px solid var(--line);border-radius:4px;padding:7px 8px;font:13px system-ui,sans-serif}
  textarea{resize:vertical;min-height:66px}
  .decisions{display:grid;grid-template-columns:1fr 1fr;gap:6px}
  .dec-btn{padding:8px 6px;border:1px solid var(--line);border-radius:5px;background:#161a18;color:var(--ink);cursor:pointer;font-weight:600;font-size:12px}
  .dec-btn.active[data-v="publish"]{background:var(--green);border-color:var(--green);color:#fff}
  .dec-btn.active[data-v="map_ref"]{background:var(--accent);border-color:var(--accent);color:#000}
  .dec-btn.active[data-v="discard"]{background:var(--red);border-color:var(--red);color:#fff}
  .dec-btn.active[data-v="skip"]{background:#555;border-color:#777;color:#fff}
  .tags{display:flex;flex-wrap:wrap;gap:6px}
  .tag{padding:4px 9px;border-radius:14px;border:1px solid var(--line);background:#151816;color:var(--ink);font-size:12px;cursor:pointer;user-select:none}
  .tag.on{background:var(--orange);border-color:var(--orange);color:#fff}
  .nav-btns{display:flex;gap:8px;margin-top:4px}
  .btn{flex:1;padding:10px;border:none;border-radius:5px;font-weight:700;cursor:pointer;font-size:13px}
  .btn-save{background:var(--green);color:#fff} .btn-sec{background:#2d3530;color:var(--ink)}
  .hint{font-size:11px;color:var(--muted)}
  @media(max-width:900px){.wrap{grid-template-columns:1fr;grid-template-rows:46vh 1fr}.viewer img{max-height:40vh}}
</style>
</head>
<body>
<header>
  <strong>Triagem de Fotos · Serra do Cuó</strong>
  <select id="f-folder"><option value="all">Todas as pastas</option></select>
  <select id="f-status">
    <option value="pending">Pendentes</option>
    <option value="all">Todas</option>
    <option value="publish">Publicar</option>
    <option value="map_ref">Ref. 3D (Mapa)</option>
    <option value="skip">Puladas</option>
    <option value="discard">Descartadas</option>
  </select>
  <span class="stats" id="stats">Carregando...</span>
</header>
<div class="wrap">
  <div class="viewer">
    <img id="photo" alt="Foto atual" onclick="this.classList.toggle('zoomed')">
    <div class="meta-bar">
      <span id="meta-file"></span>
      <span id="meta-exif"></span>
    </div>
  </div>
  <div class="form">
    <div>
      <label style="margin-bottom:5px">Destino (teclas 1–4)</label>
      <div class="decisions" id="decisions">
        <button class="dec-btn" data-v="publish">1 · Publicar (Guia/Site)</button>
        <button class="dec-btn" data-v="map_ref">2 · Só Ref. 3D (Mapa)</button>
        <button class="dec-btn" data-v="discard">3 · Descartar / Dup.</button>
        <button class="dec-btn" data-v="skip">4 · Pular</button>
      </div>
    </div>
    <div class="row">
      <label>Zona<select id="in-zone"></select></label>
      <label>Setor<select id="in-sector"></select></label>
    </div>
    <div class="row">
      <label>Tipo<select id="in-kind"></select></label>
      <label>Visada câmera<select id="in-dir"></select></label>
    </div>
    <div>
      <label style="margin-bottom:5px">Tags contextuais (mudam conforme o Tipo)</label>
      <div class="tags" id="tags"></div>
    </div>
    <label>Descrição / Anotações 3D (rampa, corredor, vias visíveis...)
      <textarea id="in-notes" placeholder="Ex.: Rampa à esquerda ligando Rupestres à Mansão Wayne; sombra à tarde."></textarea>
    </label>
    <div class="row">
      <label>Fotógrafo / Crédito<input id="in-photo-credit" value="Lu"></label>
      <label>Nome padronizado<input id="in-target-name"></label>
    </div>
    <div class="nav-btns">
      <button class="btn btn-sec" id="btn-prev">← Anterior</button>
      <button class="btn btn-save" id="btn-save">Salvar & Próxima (Ctrl+Enter)</button>
    </div>
    <div class="hint">Originais no Windows nunca são alterados. Decisões salvas em <code>data/photo_triage.yaml</code>.</div>
  </div>
</div>
<script>
let STATE = {photos:[], saved:{}, zones:[], kinds:[], tags_by_kind:{}, legacy_kind_map:{}, dirs:[]};
let PHOTOS_BY_ID = {};
let FILTERED = [];
let HISTORY = [];
let IDX = 0;
let CURRENT_DEC = "map_ref";
let LAST_CREDIT = "Lu";

async function boot(){
  const res = await fetch("/api/state");
  STATE = await res.json();
  PHOTOS_BY_ID = Object.fromEntries(STATE.photos.map(p => [p.id, p]));
  // Populate folders
  const fSel = document.getElementById("f-folder");
  const folders = [...new Set(STATE.photos.map(p => p.folder))].sort();
  folders.forEach(f => { const o = document.createElement("option"); o.value=f; o.textContent=f; fSel.appendChild(o); });
  // Populate zones
  const zSel = document.getElementById("in-zone");
  const zAll = [{id:"global", title:"Geral"}].concat(STATE.zones);
  zAll.forEach(z => { const o = document.createElement("option"); o.value=z.id; o.textContent=z.title; zSel.appendChild(o); });
  // Populate kinds & dirs
  const kSel = document.getElementById("in-kind");
  STATE.kinds.forEach(([v,lbl]) => { const o = document.createElement("option"); o.value=v; o.textContent=lbl; kSel.appendChild(o); });
  const dSel = document.getElementById("in-dir");
  STATE.dirs.forEach(d => { const o = document.createElement("option"); o.value=d; o.textContent=d || "(não informada)"; dSel.appendChild(o); });
  // Decision buttons
  document.querySelectorAll(".dec-btn").forEach(b => b.onclick = () => setDecision(b.dataset.v));
  zSel.onchange = () => { populateSectors(zSel.value, ""); updateTargetName(); };
  document.getElementById("in-sector").onchange = updateTargetName;
  kSel.onchange = () => { renderTagsForKind(kSel.value, getSelectedTags()); updateTargetName(); };
  fSel.onchange = applyFilter;
  document.getElementById("f-status").onchange = applyFilter;
  document.getElementById("btn-prev").onclick = goPrev;
  document.getElementById("btn-save").onclick = saveAndNext;
  document.addEventListener("keydown", e => {
    if(e.ctrlKey && e.key === "Enter"){ e.preventDefault(); saveAndNext(); return; }
    if(["INPUT","TEXTAREA","SELECT"].includes(document.activeElement.tagName)) return;
    if(e.key==="1") setDecision("publish");
    if(e.key==="2") setDecision("map_ref");
    if(e.key==="3") setDecision("discard");
    if(e.key==="4") setDecision("skip");
    if(e.key==="ArrowRight") { if(IDX<FILTERED.length-1){IDX++; render();} }
    if(e.key==="ArrowLeft") { goPrev(); }
  });
  applyFilter();
}

function getSelectedTags(){
  return [...document.querySelectorAll("#tags .tag.on")].map(t => t.dataset.v);
}

function renderTagsForKind(kind, selectedList){
  const tWrap = document.getElementById("tags");
  tWrap.innerHTML = "";
  const active = new Set(selectedList || []);
  const defs = STATE.tags_by_kind[kind] || STATE.tags_by_kind["capa"] || [];
  defs.forEach(([v,lbl]) => {
    const b = document.createElement("span");
    b.className = "tag" + (active.has(v) ? " on" : "");
    b.dataset.v = v;
    b.textContent = lbl;
    b.onclick = () => b.classList.toggle("on");
    tWrap.appendChild(b);
  });
}

function goPrev(){
  if(IDX > 0){
    IDX--;
    render();
    return;
  }
  while(HISTORY.length > 0){
    const prevId = HISTORY.pop();
    const prevPhoto = PHOTOS_BY_ID[prevId];
    if(!prevPhoto) continue;
    const existingIdx = FILTERED.findIndex(x => x.id === prevId);
    if(existingIdx >= 0){
      IDX = existingIdx;
    } else {
      FILTERED.unshift(prevPhoto);
      IDX = 0;
    }
    render();
    return;
  }
}

function setDecision(v){
  CURRENT_DEC = v;
  document.querySelectorAll(".dec-btn").forEach(b => b.classList.toggle("active", b.dataset.v === v));
}

function populateSectors(zoneId, selected){
  const sSel = document.getElementById("in-sector");
  sSel.innerHTML = '<option value="">(Geral / Toda a zona)</option>';
  const z = STATE.zones.find(x => x.id === zoneId);
  if(z) z.sectors.forEach(s => { const o = document.createElement("option"); o.value=s.id; o.textContent=s.name; sSel.appendChild(o); });
  sSel.value = selected || "";
}

function slug(s){ return (s||"").normalize("NFD").replace(/[\\u0300-\\u036f]/g,"").toLowerCase().replace(/[^a-z0-9]+/g,"-").replace(/^-|-$/g,""); }

function updateTargetName(){
  const p = FILTERED[IDX]; if(!p) return;
  const z = slug(document.getElementById("in-zone").value || "geral");
  const s = slug(document.getElementById("in-sector").value) || "geral";
  const k = slug(document.getElementById("in-kind").value || "foto");
  const stem = slug(p.filename.replace(/\\.[^.]+$/, "")).slice(0, 40) || "foto";
  const ext = p.ext === ".png" ? ".png" : ".jpg";
  document.getElementById("in-target-name").value = `${z}__${s}__${k}__${stem}${ext}`;
}

function applyFilter(){
  const f = document.getElementById("f-folder").value;
  const st = document.getElementById("f-status").value;
  FILTERED = STATE.photos.filter(p => {
    if(f !== "all" && p.folder !== f) return false;
    const rec = STATE.saved[p.id];
    if(st === "pending") return !rec;
    if(st === "all") return true;
    return rec && rec.decision === st;
  });
  IDX = 0;
  render();
}

function render(){
  const done = Object.keys(STATE.saved).length;
  document.getElementById("stats").textContent = `${done}/${STATE.photos.length} catalogadas · mostrando ${FILTERED.length ? IDX+1 : 0}/${FILTERED.length}`;
  if(!FILTERED.length){
    document.getElementById("photo").src = "";
    document.getElementById("meta-file").textContent = "Nenhuma foto neste filtro!";
    document.getElementById("meta-exif").textContent = "";
    return;
  }
  const p = FILTERED[IDX];
  const rec = STATE.saved[p.id];
  const img = document.getElementById("photo");
  img.classList.remove("zoomed");
  img.src = `/api/preview?id=${p.id}`;
  document.getElementById("meta-file").textContent = `${p.rel_path} (${p.width}×${p.height})`;
  let ex = p.date ? `Data: ${p.date}` : "Sem data EXIF";
  if(p.gps) ex += ` · GPS: ${p.gps[0].toFixed(6)}, ${p.gps[1].toFixed(6)}`;
  if(p.nearest_sector) ex += ` (~${p.nearest_sector.dist_m}m de ${p.nearest_sector.sector})`;
  document.getElementById("meta-exif").textContent = ex;

  const zone = rec ? rec.zone : p.suggested_zone;
  const sector = rec ? rec.sector : p.suggested_sector;
  const rawKind = rec ? rec.kind : p.suggested_kind;
  const kind = STATE.legacy_kind_map[rawKind] || rawKind;
  document.getElementById("in-zone").value = zone;
  populateSectors(zone, sector);
  document.getElementById("in-kind").value = kind;
  document.getElementById("in-dir").value = rec ? (rec.camera_dir || "") : (kind === "drone_aereo" ? "Zenital" : "");
  document.getElementById("in-notes").value = rec ? (rec.notes || "") : "";
  document.getElementById("in-photo-credit").value = rec ? (rec.photographer || LAST_CREDIT) : LAST_CREDIT;
  document.getElementById("in-target-name").value = rec ? rec.target_name : p.suggested_name;
  renderTagsForKind(kind, rec ? (rec.terrain_tags || []) : []);
  setDecision(rec ? rec.decision : (kind === "drone_aereo" ? "map_ref" : "publish"));
}

async function saveAndNext(){
  const p = FILTERED[IDX]; if(!p) return;
  const credit = document.getElementById("in-photo-credit").value.trim() || "Lu";
  LAST_CREDIT = credit;
  const tags = getSelectedTags();
  const payload = {
    id: p.id,
    rel_path: p.rel_path,
    gps: p.gps,
    date: p.date,
    decision: CURRENT_DEC,
    zone: document.getElementById("in-zone").value,
    sector: document.getElementById("in-sector").value,
    kind: document.getElementById("in-kind").value,
    camera_dir: document.getElementById("in-dir").value,
    terrain_tags: tags,
    notes: document.getElementById("in-notes").value.trim(),
    photographer: credit,
    target_name: document.getElementById("in-target-name").value.trim() || p.suggested_name,
  };
  await fetch("/api/save", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(payload)});
  STATE.saved[p.id] = payload;
  if(HISTORY[HISTORY.length - 1] !== p.id) HISTORY.push(p.id);
  if(document.getElementById("f-status").value === "pending"){
    FILTERED.splice(IDX, 1);
    if(IDX >= FILTERED.length) IDX = Math.max(0, FILTERED.length - 1);
  } else if(IDX < FILTERED.length - 1) {
    IDX++;
  }
  render();
}
boot();
</script>
</body>
</html>
"""


def run_server(root: Path, source_dir: Path, host: str, port: int) -> None:
    guide = load_guide(root)
    triage_path = root / "data" / "photo_triage.yaml"
    cache_dir = root / "build" / "triage_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    zones_meta = []
    sector_centers = []
    for z in guide["zones"]:
        secs = []
        for s in z.get("sectors") or []:
            secs.append({"id": s["id"], "name": s["name"]})
            geo = s.get("geo") or {}
            if geo.get("bounds"):
                lat, lon = _box_center(geo["bounds"]["nw"], geo["bounds"]["se"])
                sector_centers.append({"zone_id": z["id"], "sector_id": s["id"], "lat": lat, "lon": lon})
        zones_meta.append({"id": z["id"], "title": z["title"], "sectors": secs})

    print(f"Scanning {source_dir} ...")
    photos = scan_source_photos(source_dir, sector_centers, cache_path=cache_dir / "scan_index.json")
    photos_by_id = {p["id"]: p for p in photos}
    saved = load_triage_db(triage_path)
    print(f"Found {len(photos)} photos ({len(saved)} already triaged). Serving at http://{host}:{port}")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: Any) -> None:
            body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/":
                body = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if parsed.path == "/api/state":
                self._send_json({
                    "photos": photos,
                    "saved": saved,
                    "zones": zones_meta,
                    "kinds": PHOTO_KINDS,
                    "tags_by_kind": TAGS_BY_KIND,
                    "legacy_kind_map": LEGACY_KIND_MAP,
                    "dirs": DIRECTIONS,
                })
                return
            if parsed.path == "/api/preview":
                pid = (parse_qs(parsed.query).get("id") or [""])[0]
                info = photos_by_id.get(pid)
                if not info:
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                cached = cache_dir / f"{pid}.jpg"
                if not cached.is_file():
                    with Image.open(info["abs_path"]) as im:
                        im = ImageOps.exif_transpose(im).convert("RGB")
                        im.thumbnail((1400, 1400))
                        im.save(cached, format="JPEG", quality=82, optimize=True)
                body = cached.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if self.path == "/api/save":
                length = int(self.headers.get("Content-Length", "0"))
                rec = json.loads(self.rfile.read(length).decode("utf-8"))
                saved[rec["id"]] = rec
                save_triage_db(triage_path, saved)
                self._send_json({"ok": True, "count": len(saved)})
                return
            self.send_error(HTTPStatus.NOT_FOUND)

    server = ThreadingHTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nTriage server stopped.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source",
        type=Path,
        default=Path("/mnt/c/Users/lucas/Área de Trabalho/Files/cuo"),
        help="Read-only source directory containing photos/drone images.",
    )
    parser.add_argument("--host", type=str, default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--apply", action="store_true", help="Copy approved/map_ref photos into repo/build without modifying originals.")
    parser.add_argument("--only", choices=["publish", "map_ref"], default=None, help="Limit --apply to only publish or map_ref.")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    triage_path = root / "data" / "photo_triage.yaml"

    if args.apply:
        res = apply_triage(root, triage_path, args.source, only=args.only)
        print(f"Applied triage: {res['publish_copied']} published to fig/, {res['map_ref_copied']} copied to build/geo/map_refs/.")
        return

    if not args.source.is_dir():
        raise SystemExit(f"Source directory not found: {args.source}")
    run_server(root, args.source, args.host, args.port)


if __name__ == "__main__":
    main()
