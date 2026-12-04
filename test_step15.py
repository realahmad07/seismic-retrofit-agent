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
from engine.ifc_generator import generate_ifc_from_spec
from engine.schemas import BaseIsolationSpec, BuildingSpec, RetrofitPlan
from engine.solver import run_simulation

BASE_DIR = Path(__file__).resolve().parent


def _validate_ifc_errors(ifc_path: str) -> int:
    logger = ifcopenshell.validate.json_logger()
    model = ifcopenshell.open(ifc_path)
    ifcopenshell.validate.validate(model, logger)
    return sum(1 for m in getattr(logger, "statements", []) if m.get("level") == "error")


def test_1_irregular_nonbox_openseespy_and_ifc4(tmp_path: Path) -> None:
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

    # 1b. U-Shape (3x3 courtyard mask) -> IFC4 + OpenSeesPy
    u_spec = BuildingSpec(
        id="test_u_shape_3f",
        name="U-Shape Academic Block (3F)",
        description="3-story U-shape courtyard building",
        x_bays=[5.0, 5.0, 5.0],
        y_bays=[5.0, 5.0, 5.0],
        story_heights=[3.8, 3.2, 3.2],
        col_size_m=0.42,
        beam_w_m=0.30,
        beam_h_m=0.48,
        soft_story_factor=0.75,
        floor_mass_per_node_t=12.5,
        concrete_fc_kpa=24000.0,
        rebar_fy_kpa=415000.0,
        cell_mask=[
            [1, 1, 1],
            [1, 0, 1],
            [1, 0, 1],
        ],
        footprint_shape="U-Shape",
        facade_style="university_campus",
    )
    u_ifc = str(tmp_path / "u_shape.ifc")
    generate_ifc_from_spec(u_spec, u_ifc)
    assert _validate_ifc_errors(u_ifc) == 0
    u_res = run_simulation(u_spec, gm, record_telemetry=True)
    assert u_res.converged is True
    assert u_res.telemetry["footprint_shape"] == "U-Shape"

    # 1c. Stepped (3x3 mask) -> IFC4 + Base Isolation + Pushover via API
    s_spec = BuildingSpec(
        id="test_stepped_4f",
        name="Stepped Tech Hub (4F)",
        description="4-story stepped modern glass frame",
        x_bays=[5.0, 5.0, 5.0],
        y_bays=[5.0, 5.0, 5.0],
        story_heights=[4.0, 3.5, 3.5, 3.5],
        col_size_m=0.45,
        beam_w_m=0.32,
        beam_h_m=0.50,
        soft_story_factor=0.80,
        floor_mass_per_node_t=13.0,
        concrete_fc_kpa=28000.0,
        rebar_fy_kpa=415000.0,
        cell_mask=[
            [1, 1, 0],
            [1, 1, 1],
            [0, 1, 1],
        ],
        footprint_shape="Stepped",
        facade_style="modern_glass",
    )
    s_ifc = str(tmp_path / "stepped.ifc")
    generate_ifc_from_spec(s_spec, s_ifc)
    assert _validate_ifc_errors(s_ifc) == 0
    s_iso = run_simulation(
        s_spec,
        gm,
        retrofit_plan=RetrofitPlan(base_isolation=BaseIsolationSpec(enabled=True, target_period_s=2.2)),
        record_telemetry=True,
    )
    assert s_iso.converged is True
    assert s_iso.base_isolated is True

    client = TestClient(app)
    r_quick = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "ifc",
            "source_id_or_path": s_ifc,
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "C",
        },
    )
    assert r_quick.status_code == 200, r_quick.text


def test_2_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)
    r_idx = client.get("/")
    r_js = client.get("/static/app.js")
    r_css = client.get("/static/styles.css")
    assert r_idx.status_code == 200
    assert r_js.status_code == 200
    assert r_css.status_code == 200

    assert "xray" in r_idx.text.lower()
    assert "active_cells" in r_js.text
    assert "PCFSoftShadowMap" in r_js.text
    assert "border-radius: 9999px" not in r_css.text
    assert "border-radius:9999px" not in r_css.text

    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "--check", str(BASE_DIR / "static" / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check app.js failed: {proc.stderr}"
