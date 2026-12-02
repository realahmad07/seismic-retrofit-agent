"""Deterministic verification suite for Step 15B: City Map Realism, Zero-Overlap Audit & Shared Facades."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app import app
from engine.city_map import (
    _polygon_clearance_m,
    _polygon_road_violation,
    building_footprint_to_spec,
    get_city_map_preset,
)

BASE_DIR = Path(__file__).resolve().parent

PRESET_IDS = [
    "air_uni_kharian",
    "google_pakistan_isb",
    "liberty_lahore",
    "g10_islamabad",
    "upper_adda_mzf",
    "jinnah_rd_quetta",
]


def test_1_zero_overlap_audit_across_all_6_presets() -> None:
    """Assert 0 building-building overlaps (>= 2.9m separation) and 0 building-road overlaps
    across all 6 Pakistani presets, plus authentic open-campus layout for air_uni_kharian.
    """
    client = TestClient(app)
    for pid in PRESET_IDS:
        preset = get_city_map_preset(pid)
        buildings = preset["buildings"]
        roads = preset["roads_m"]
        assert len(buildings) >= 24, f"{pid} unexpectedly sparse: {len(buildings)} buildings"

        # Verify API endpoint returns matching sanitized preset
        resp = client.get(f"/api/city-map/preset/{pid}")
        assert resp.status_code == 200, f"{pid} API returned {resp.status_code}"
        api_buildings = resp.json()["buildings"]
        assert len(api_buildings) == len(buildings)

        # Pairwise building-building clearance >= 2.9m
        min_clearance = float("inf")
        n = len(buildings)
        for i in range(n):
            poly_i = buildings[i]["footprint_m"]
            for j in range(i + 1, n):
                clearance = _polygon_clearance_m(poly_i, buildings[j]["footprint_m"])
                if clearance < min_clearance:
                    min_clearance = clearance
                assert clearance >= 2.9, (
                    f"{pid}: building overlap/clearance violation between "
                    f"{buildings[i]['id']} and {buildings[j]['id']}: {clearance:.3f}m < 2.9m"
                )

        # Zero building-road overlaps / encroachments
        for b in buildings:
            deficit, _, _ = _polygon_road_violation(b["footprint_m"], roads, setback_m=1.95)
            assert deficit == 0.0, (
                f"{pid}: building {b['id']} ({b['name']}) violates road clearance by {deficit:.3f}m"
            )

        print(f"  [AUDIT] {pid}: {n} buildings, min_clearance={min_clearance:.2f}m, 0 road overlaps")

    # Confirm air_uni_kharian authentic Baharwal Rd campus landmarks & open campus layout
    au = get_city_map_preset("air_uni_kharian")
    au_names = [b["name"] for b in au["buildings"]]
    au_names_lower = " | ".join(au_names).lower()
    assert any("air university main academic block" in n.lower() for n in au_names)
    assert any("nastp kharian block" in n.lower() for n in au_names)
    assert any("au auditorium" in n.lower() for n in au_names)
    for forbidden in ("apartment", "shopping mall", "commercial plaza", "city plaza"):
        assert forbidden not in au_names_lower, f"Unexpected urban filler '{forbidden}' in air_uni_kharian"
    park_names_lower = " | ".join(p.get("name", "").lower() for p in au.get("parks_m", []))
    assert "parking" in park_names_lower
    assert "green" in park_names_lower or "lawn" in park_names_lower


def test_2_tier1_tier2_1to1_identity_check() -> None:
    """Assert 1-to-1 identity between Tier 1 city building fields and Tier 2 BuildingSpec
    for U-Shape (Air University), Stepped (Google Pakistan Hub), and L-Shape (Liberty Lahore).
    """
    au = get_city_map_preset("air_uni_kharian")
    au_u = next(b for b in au["buildings"] if b["id"] == "au_main_academic")

    gpk = get_city_map_preset("google_pakistan_isb")
    gpk_stepped = next(b for b in gpk["buildings"] if b["id"] == "gpk_office_hub")

    lib = get_city_map_preset("liberty_lahore")
    lib_l = next(b for b in lib["buildings"] if b["footprint_shape"] == "L-Shape")

    cases = [
        ("U-Shape", au_u),
        ("Stepped", gpk_stepped),
        ("L-Shape", lib_l),
    ]
    for expected_shape, tier1_bldg in cases:
        assert tier1_bldg["footprint_shape"] == expected_shape
        spec = building_footprint_to_spec(tier1_bldg)
        assert spec.footprint_shape == expected_shape
        assert len(spec.story_heights) == tier1_bldg["stories"]
        assert spec.cell_mask == tier1_bldg["cell_mask"]
        assert spec.facade_style == tier1_bldg["facade_style"]
        assert abs(sum(spec.story_heights) - float(tier1_bldg["height_m"])) <= 0.01
        if "bay_w" in tier1_bldg and "bay_d" in tier1_bldg:
            assert all(abs(w - tier1_bldg["bay_w"]) <= 1e-6 for w in spec.x_bays)
            assert all(abs(d - tier1_bldg["bay_d"]) <= 1e-6 for d in spec.y_bays)
        print(
            f"  [1:1] {tier1_bldg['id']} ({expected_shape}): "
            f"stories={len(spec.story_heights)}, height={sum(spec.story_heights):.2f}m, "
            f"facade={spec.facade_style}"
        )


def test_3_js_syntax_and_surface_check() -> None:
    """Assert JS syntax passes for facade_textures.js, city_map.js, and app.js,
    zero border-radius: 9999px rules in styles.css, and #btn-cm-sync-osm + facade_textures.js present.
    """
    node_exe = shutil.which("node")
    assert node_exe is not None, "node executable not found on PATH"

    for rel_path in ("static/facade_textures.js", "static/city_map.js", "static/app.js"):
        js_file = BASE_DIR / rel_path
        assert js_file.is_file(), f"Missing {rel_path}"
        proc = subprocess.run(
            [node_exe, "--check", str(js_file)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed for {rel_path}:\n{proc.stderr}"

    styles_css = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
    assert not re.search(r"border-radius\s*:\s*9999px", styles_css), (
        "Found forbidden border-radius: 9999px rule in static/styles.css"
    )

    index_html = (BASE_DIR / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="btn-cm-sync-osm"' in index_html, "Missing #btn-cm-sync-osm in static/index.html"
    assert re.search(r'id="btn-cm-sat-ground"[^>]*\bactive\b', index_html), (
        "#btn-cm-sat-ground should have .active by default in static/index.html"
    )

    city_map_js = (BASE_DIR / "static" / "city_map.js").read_text(encoding="utf-8")
    app_js = (BASE_DIR / "static" / "app.js").read_text(encoding="utf-8")
    assert "facade_textures.js" in city_map_js, "static/city_map.js does not import facade_textures.js"
    assert "facade_textures.js" in app_js, "static/app.js does not import facade_textures.js"
