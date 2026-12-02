"""Deterministic verification suite for Step 15: Irregular-Polygon OpenSeesPy Twin & Facade X-Ray Shell."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import ifcopenshell
import ifcopenshell.validate
from fastapi.testclient import TestClient

from app import app
from engine.archetypes import get_ground_motion_spec
from engine.schemas import BaseIsolationSpec, BuildingSpec, RetrofitPlan
from engine.solver import run_simulation

BASE_DIR = Path(__file__).resolve().parent


def _validate_ifc_errors(ifc_path: str) -> int:
    logger = ifcopenshell.validate.json_logger()
    model = ifcopenshell.open(ifc_path)
    ifcopenshell.validate.validate(model, logger)
    return sum(1 for m in getattr(logger, "statements", []) if m.get("level") == "error")


def test_1_irregular_nonbox_openseespy_and_city_handoff() -> None:
    gm = get_ground_motion_spec("muzaffarabad_2005_z4")

    # 1a. L-Shape direct OpenSeesPy test (3x3 mask -> 5 cells per floor, 12 cols per floor < 16)
    l_spec = BuildingSpec(
        id="test_l_shape_3f",
        name="L-Shape Test Plaza (3F)",
        description="3-story L-shape asymmetric RC frame",
        x_bays=[4.5, 4.5, 4.5],
        y_bays=[4.5, 4.5, 4.5],
        story_heights=[3.8, 3.2, 3.2],
        col_size_m=0.40,
        beam_w_m=0.30,
        beam_h_m=0.45,
        soft_story_factor=0.65,
        floor_mass_per_node_t=12.0,
        concrete_fc_kpa=22000.0,
        rebar_fy_kpa=415000.0,
        cell_mask=[
            [1, 0, 0],
            [1, 0, 0],
            [1, 1, 1],
        ],
        footprint_shape="L-Shape",
        facade_style="soft_story_plaza",
    )
    l_res = run_simulation(l_spec, gm, record_telemetry=True)
    assert l_res.converged is True
    assert l_res.runtime_sec < 6.0, f"L-Shape runtime {l_res.runtime_sec}s exceeded 6.0s"
    cols_s1 = [m for m in l_res.telemetry["members"] if m["kind"] == "column" and m["story"] == 1]
    assert len(cols_s1) < 16, f"Expected < 16 columns/floor for L-Shape, got {len(cols_s1)}"
    active_cells_s1 = [c for c in l_res.telemetry.get("active_cells", []) if c["story"] == 1]
    assert len(active_cells_s1) == 5, f"Expected 5 active cells on floor 1, got {len(active_cells_s1)}"
    assert l_res.max_torsion_ratio >= 1.0

    # 1b. Air University Kharian Main Academic Block (U-Shape) via /api/city-map/enter-tier2
    client = TestClient(app)
    r_au = client.get("/api/city-map/preset/air_uni_kharian")
    assert r_au.status_code == 200
    au_buildings = r_au.json()["buildings"]
    au_hero = next(
        (b for b in au_buildings if "main academic" in b["name"].lower() or b.get("landmark")),
        au_buildings[0],
    )
    r_au_t2 = client.post(
        "/api/city-map/enter-tier2",
        json={"building": au_hero, "site_class": "D", "city_id": "gujrat", "masonry_infill": False},
    )
    assert r_au_t2.status_code == 200, r_au_t2.text
    au_data = r_au_t2.json()
    au_spec = au_data["building_spec"]
    assert au_spec["footprint_shape"] == "U-Shape"
    assert any(0 in row for row in au_spec["cell_mask"])
    au_ifc_err = _validate_ifc_errors(au_data["ifc_path"])
    assert au_ifc_err == 0
    au_runs = au_data["runs"]
    assert len(au_runs) >= 2
    assert all(r["summary"]["converged"] for r in au_runs)

    # 1c. Google Pakistan Office Hub (Stepped) via /api/city-map/enter-tier2 + Base Isolation + Pushover
    r_gpk = client.get("/api/city-map/preset/google_pakistan_isb")
    assert r_gpk.status_code == 200
    gpk_buildings = r_gpk.json()["buildings"]
    gpk_hero = next(
        (b for b in gpk_buildings if "google pakistan" in b["name"].lower() or b.get("landmark")),
        gpk_buildings[0],
    )
    r_gpk_t2 = client.post(
        "/api/city-map/enter-tier2",
        json={"building": gpk_hero, "site_class": "C", "city_id": "islamabad", "masonry_infill": False},
    )
    assert r_gpk_t2.status_code == 200, r_gpk_t2.text
    gpk_data = r_gpk_t2.json()
    gpk_spec = gpk_data["building_spec"]
    assert gpk_spec["facade_style"] == "modern_glass"
    gpk_ifc_err = _validate_ifc_errors(gpk_data["ifc_path"])
    assert gpk_ifc_err == 0

    # Base Isolation on Stepped Google Pakistan Hub
    gpk_session_id = gpk_data["session_id"]
    r_iso = client.post(
        f"/api/sessions/{gpk_session_id}/simulate-custom",
        json={
            "braces": [],
            "dampers": [],
            "jackets": [],
            "base_isolation": {"enabled": True, "target_period_s": 2.2},
            "label": "Stepped Base Isolation",
        },
    )
    assert r_iso.status_code == 200, r_iso.text
    assert r_iso.json()["run"]["summary"]["base_isolated"] is True

    # ASCE 41 Pushover on Stepped Google Pakistan Hub
    r_po = client.post(f"/api/sessions/{gpk_session_id}/pushover?direction=X")
    assert r_po.status_code == 200, r_po.text
    assert len(r_po.json()["baseline"]["curve"]) >= 15

    # Print comparison table
    au_base = au_runs[0]["summary"]
    au_win = au_runs[-1]["summary"]
    gpk_base = gpk_data["runs"][0]["summary"]
    gpk_win = r_iso.json()["run"]["summary"]
    rows = [
        (
            "L-Shape Direct Frame",
            l_spec.footprint_shape,
            len(cols_s1),
            len(active_cells_s1),
            l_res.max_drift_pct,
            l_res.max_drift_pct,
            l_res.max_torsion_ratio,
            0,
            l_res.runtime_sec,
        ),
        (
            "Air Uni Main Block",
            au_spec["footprint_shape"],
            len([c for c in au_spec["cell_mask"][0]]) + 4,
            sum(sum(r) for r in au_spec["cell_mask"]),
            au_base["max_drift_pct"],
            au_win["max_drift_pct"],
            au_base["max_torsion_ratio"],
            au_ifc_err,
            au_base["runtime_sec"],
        ),
        (
            "Google Pakistan Hub",
            gpk_spec["footprint_shape"],
            "-",
            sum(sum(r) for r in gpk_spec["cell_mask"]),
            gpk_base["max_drift_pct"],
            gpk_win["max_drift_pct"],
            gpk_base["max_torsion_ratio"],
            gpk_ifc_err,
            gpk_base["runtime_sec"],
        ),
    ]
    print("\n=== Step 15 Irregular Topology Physics Table ===")
    print(
        f"{'Building':<22} {'Shape':<10} {'Cols/Flr':<9} {'Cells':<7} "
        f"{'Base%':<8} {'Ret%':<8} {'Torsion':<8} {'IFC Err':<8} {'Run(s)'}"
    )
    for r in rows:
        print(
            f"{str(r[0]):<22} {str(r[1]):<10} {str(r[2]):<9} {str(r[3]):<7} "
            f"{r[4]:<8.3f} {r[5]:<8.3f} {r[6]:<8.3f} {r[7]:<8d} {r[8]:.3f}"
        )


def test_2_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)
    r_idx = client.get("/")
    r_js = client.get("/static/app.js")
    r_cm = client.get("/static/city_map.js")
    r_css = client.get("/static/styles.css")
    assert r_idx.status_code == 200
    assert r_js.status_code == 200
    assert r_cm.status_code == 200
    assert r_css.status_code == 200

    assert "Verify & Sync" in r_idx.text or "Verify &amp; Sync" in r_idx.text
    assert "xray" in r_idx.text.lower()
    assert "active_cells" in r_js.text
    assert "PCFSoftShadowMap" in r_js.text
    assert "markCityBuildingVerified" in r_cm.text
    assert "border-radius: 9999px" not in r_css.text
    assert "border-radius:9999px" not in r_css.text

    if shutil.which("node"):
        for fname in ("app.js", "city_map.js"):
            proc = subprocess.run(
                ["node", "--check", str(BASE_DIR / "static" / fname)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"node --check {fname} failed: {proc.stderr}"
