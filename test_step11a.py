from pathlib import Path
import tempfile

import ifcopenshell
import ifcopenshell.validate
from fastapi.testclient import TestClient

from app import app
from engine.archetypes import ARCHETYPES, muzaffarabad_2005_z4
from engine.ifc_exporter import export_retrofitted_ifc
from engine.schemas import BaseIsolationSpec, BraceSpec, RetrofitPlan
from engine.solver import run_simulation


def test_phase11a_base_isolation_physics_and_comparison():
    building = ARCHETYPES["lahore_soft_story_3f"]
    gm = muzaffarabad_2005_z4

    # (a) Unretrofitted Fixed-Base
    unretrofitted = run_simulation(
        building,
        gm,
        retrofit_plan=RetrofitPlan(),
    )

    # (b) Story 1+2 X-Braced Fixed-Base
    braced = run_simulation(
        building,
        gm,
        retrofit_plan=RetrofitPlan(
            braces=[
                BraceSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE"),
                BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE"),
            ]
        ),
    )

    # (c) Lead-Rubber Base-Isolated (target_period_s=2.2)
    isolated = run_simulation(
        building,
        gm,
        retrofit_plan=RetrofitPlan(
            base_isolation=BaseIsolationSpec(
                enabled=True,
                target_period_s=2.2,
            )
        ),
    )

    # Print crisp 3-column physics comparison table
    print("\n" + "=" * 86)
    print(f"{'Metric':<26} | {'Unretrofitted':>16} | {'Story 1+2 Braced':>17} | {'Base-Isolated':>16}")
    print("-" * 86)
    rows = [
        ("T1 (s)", f"{unretrofitted.T1_sec:.3f}", f"{braced.T1_sec:.3f}", f"{isolated.T1_sec:.3f}"),
        ("Max Drift (%)", f"{unretrofitted.max_drift_pct:.3f}", f"{braced.max_drift_pct:.3f}", f"{isolated.max_drift_pct:.3f}"),
        ("Peak Base Shear (kN)", f"{unretrofitted.peak_base_shear_kn:.1f}", f"{braced.peak_base_shear_kn:.1f}", f"{isolated.peak_base_shear_kn:.1f}"),
        ("Peak Isolator Disp (mm)", f"{unretrofitted.peak_isolator_disp_mm:.2f}", f"{braced.peak_isolator_disp_mm:.2f}", f"{isolated.peak_isolator_disp_mm:.2f}"),
        ("Cost ($)", f"${unretrofitted.boq['total_cost_usd']:,.0f}", f"${braced.boq['total_cost_usd']:,.0f}", f"${isolated.boq['total_cost_usd']:,.0f}"),
        ("Passes BCP-2021", str(unretrofitted.passes_code), str(braced.passes_code), str(isolated.passes_code)),
        ("Runtime (s)", f"{unretrofitted.runtime_sec:.3f}", f"{braced.runtime_sec:.3f}", f"{isolated.runtime_sec:.3f}"),
    ]
    for label, v1, v2, v3 in rows:
        print(f"{label:<26} | {v1:>16} | {v2:>17} | {v3:>16}")
    print("=" * 86)

    assert isolated.converged is True
    assert isolated.T1_sec >= 1.5
    assert isolated.passes_code is True
    assert isolated.max_drift_pct <= 1.5
    assert isolated.peak_base_shear_kn < braced.peak_base_shear_kn
    assert isolated.peak_isolator_disp_mm > 15.0
    assert isolated.isolator_count == 6
    assert isolated.runtime_sec < 3.0


def test_phase11a_ifc4_base_isolation_validation():
    building = ARCHETYPES["lahore_soft_story_3f"]
    plan = RetrofitPlan(
        base_isolation=BaseIsolationSpec(
            enabled=True,
            target_period_s=2.2,
        )
    )
    sim_result = run_simulation(building, muzaffarabad_2005_z4, retrofit_plan=plan)

    with tempfile.TemporaryDirectory() as tmpdir:
        out_path = Path(tmpdir) / "lahore_base_isolated.ifc"
        export_retrofitted_ifc(building, plan, sim_result, str(out_path))
        assert out_path.exists()

        ifc_file = ifcopenshell.open(str(out_path))
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(ifc_file, logger)
        errors = [m for m in logger.statements if m.get("level") == "error"]
        assert len(errors) == 0, f"IFC4 validation errors: {errors}"

        isolators = ifc_file.by_type("IfcVibrationIsolator")
        assert len(isolators) == 6


def test_phase11a_copilot_base_isolation_end_to_end():
    client = TestClient(app)

    # Create a baseline session via /api/simulate/quick
    quick_resp = client.post(
        "/api/simulate/quick",
        json={
            "building_id": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "forbid_story1_braces": True,
        },
    )
    assert quick_resp.status_code == 200, quick_resp.text
    session_id = quick_resp.json()["session_id"]

    # Ask Copilot to add lead-rubber base isolation and keep ground floor open
    copilot_resp = client.post(
        f"/api/sessions/{session_id}/copilot",
        json={"message": "Add lead-rubber base isolation and keep the ground floor open"},
    )
    assert copilot_resp.status_code == 200, copilot_resp.text
    payload = copilot_resp.json()
    created_run = payload.get("created_run") or {}
    new_run_id = created_run.get("run_id") or payload.get("new_run_id") or payload.get("run_id")
    assert new_run_id, f"Expected created_run.run_id in copilot response: {list(payload.keys())}"

    assert created_run.get("base_isolation", {}).get("enabled") is True

    # Verify the run is persisted in the session
    sess_resp = client.get(f"/api/sessions/{session_id}")
    assert sess_resp.status_code == 200, sess_resp.text
    runs = sess_resp.json().get("runs", [])
    matched = [r for r in runs if r.get("run_id") == new_run_id]
    assert matched, f"Persisted run {new_run_id} not found in session {session_id}"
