"""Unit tests for the local photo triage scanner, EXIF GPS math, and YAML persistence."""
from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import photo_triage


def test_dms_to_deg_south_west():
    lat = photo_triage._dms_to_deg((5, 54, 9.0), "S")
    lon = photo_triage._dms_to_deg((37, 16, 15.6), "W")
    assert lat is not None and abs(lat - (-5.9025)) < 1e-4
    assert lon is not None and abs(lon - (-37.2710)) < 1e-4


def test_suggest_filename_and_folder_guess():
    z, s, k = photo_triage.guess_from_folder("4 - Catedral - Drone/Blocoes da Catedral.JPG", 8064)
    assert z == "catedral"
    assert k == "drone_aereo"
    name = photo_triage.suggest_filename("catedral", "bat-caverna", "drone_aereo", "Blocões da Catedral 2", ".JPG")
    assert name == "catedral__bat-caverna__drone-aereo__blocoes-da-catedral-2.jpg"


def test_atomic_triage_save_and_reload(tmp_path: Path):
    db_path = tmp_path / "photo_triage.yaml"
    sample = {
        "abc123def456": {
            "decision": "map_ref",
            "zone": "catedral",
            "sector": "rupestres",
            "terrain_tags": ["rampa", "corredor"],
            "notes": "Rampa ligando Rupestres à Mansão Wayne",
        }
    }
    photo_triage.save_triage_db(db_path, sample)
    loaded = photo_triage.load_triage_db(db_path)
    assert loaded == sample
