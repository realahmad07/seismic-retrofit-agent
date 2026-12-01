"""Deterministic verification suite for Phase 10B: Interactive 3D Bay Sandbox & Structural Copilot."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from agent.store import run_store
from app import app

BASE_DIR = Path(__file__).resolve().parent


def test_phase10b_custom_sim_and_copilot_flow() -> None:
    client = TestClient(app)
    session_id = f"test10b_{uuid4().hex[:8]}"

    # 1. Quick simulate baseline + candidates
    r_quick = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "session_id": session_id,
        },
    )
    assert r_quick.status_code == 200, r_quick.text
    d_quick = r_quick.json()
    assert d_quick["session_id"] == session_id
    assert len(d_quick.get("runs", [])) >= 3

    # 2a. Out-of-bounds custom edit (story=99) -> HTTP 400
    r_oob = client.post(
        f"/api/sessions/{session_id}/simulate-custom",
        json={
            "braces": [
                {
                    "story": 99,
                    "axis": "X",
                    "bay_index": 0,
                    "grid_line": 0,
                    "pattern": "X_BRACE",
                    "area_cm2": 25.0,
                }
            ],
            "dampers": [],
            "jackets": [],
            "label": "Invalid OOB Edit",
            "run_red_team": False,
        },
    )
    assert r_oob.status_code == 400, r_oob.text

    # 2b. Valid hybrid Story 1 Jacket + Story 1/2 Damper edit with run_red_team=True
    r_custom = client.post(
        f"/api/sessions/{session_id}/simulate-custom",
        json={
            "braces": [],
            "dampers": [
                {
                    "story": 1,
                    "axis": "X",
                    "bay_index": 0,
                    "grid_line": 0,
                    "c_kn_s_per_m": 1500.0,
                    "k_kn_per_m": 25000.0,
                },
                {
                    "story": 1,
                    "axis": "X",
                    "bay_index": 0,
                    "grid_line": 1,
                    "c_kn_s_per_m": 1500.0,
                    "k_kn_per_m": 25000.0,
                },
                {
                    "story": 2,
                    "axis": "Y",
                    "bay_index": 0,
                    "grid_line": 0,
                    "c_kn_s_per_m": 1500.0,
                    "k_kn_per_m": 25000.0,
                },
                {
                    "story": 2,
                    "axis": "Y",
                    "bay_index": 0,
                    "grid_line": 2,
                    "c_kn_s_per_m": 1500.0,
                    "k_kn_per_m": 25000.0,
                },
            ],
            "jackets": [
                {"story": 1, "added_thickness_m": 0.12},
            ],
            "label": "Hybrid S1 Jacket + S1/S2 Dampers",
            "run_red_team": True,
        },
    )
    assert r_custom.status_code == 200, r_custom.text
    d_custom = r_custom.json()
    custom_run = d_custom["run"]
    custom_run_id = custom_run["run_id"]

    # Persisted in SQLite
    persisted = run_store.get_run(custom_run_id)
    assert persisted is not None
    assert persisted["session_id"] == session_id

    # 3 eigenmodes & stress array populated
    telemetry = custom_run["telemetry"]
    modes = telemetry.get("modes", [])
    assert len(modes) == 3, f"Expected 3 eigenmodes, got {len(modes)}"
    frames = telemetry.get("frames", [])
    assert len(frames) > 0
    assert "stress" in frames[0] and len(frames[0]["stress"]) > 0

    # 4 Red-Team scenarios
    rt_report = d_custom["red_team_report"]
    assert rt_report is not None
    assert len(rt_report.get("scenarios", [])) == 4

    # Updated Pareto
    pareto = d_custom["pareto"]
    assert isinstance(pareto, dict)
    pareto_runs = pareto.get("all_runs_compact", [])
    assert any(r.get("run_id") == custom_run_id for r in pareto_runs)

    # 3. Copilot Turn 1: open ground floor + S1 jacket + S2 chevron dampers
    r_cop1 = client.post(
        f"/api/sessions/{session_id}/copilot",
        json={
            "message": (
                "Keep the ground floor open by removing Story 1 braces, "
                "jacket Story 1 columns, and add Story 2 chevron dampers"
            ),
            "active_run_id": custom_run_id,
        },
    )
    assert r_cop1.status_code == 200, r_cop1.text
    d_cop1 = r_cop1.json()
    cop_run = d_cop1.get("created_run")
    assert cop_run is not None, f"Expected created_run in copilot response: {d_cop1}"
    cop_run_id = cop_run["run_id"]

    assert run_store.get_run(cop_run_id) is not None
    s1_braces = [b for b in (cop_run.get("braces") or []) if int(b["story"]) == 1]
    assert len(s1_braces) == 0, f"Expected 0 Story 1 braces, got {s1_braces}"
    cop_sum = cop_run.get("summary") or {}
    assert float(cop_sum.get("jacket_concrete_m3", 0.0)) > 0.0
    assert int(cop_sum.get("damper_count", 0)) > 0

    # 3b. Copilot Turn 2: red team stress test
    r_cop2 = client.post(
        f"/api/sessions/{session_id}/copilot",
        json={
            "message": "Run a red team stress test on this design",
            "active_run_id": cop_run_id,
        },
    )
    assert r_cop2.status_code == 200, r_cop2.text
    d_cop2 = r_cop2.json()
    cop_rt = d_cop2.get("red_team_report")
    assert cop_rt is not None, f"Expected red_team_report in copilot Turn 2: {d_cop2}"
    assert len(cop_rt.get("scenarios", [])) == 4


def test_phase10b_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)

    r_index = client.get("/")
    assert r_index.status_code == 200
    assert "Bay Editor" in r_index.text
    assert "Symmetry Mirror" in r_index.text

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    assert "/simulate-custom" in r_js.text
    assert "/copilot" in r_js.text

    r_css = client.get("/static/styles.css")
    assert r_css.status_code == 200
    assert "border-radius: 9999px" not in r_css.text

    node_bin = shutil.which("node")
    if node_bin:
        proc = subprocess.run(
            [node_bin, "--check", str(BASE_DIR / "static" / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed: {proc.stderr or proc.stdout}"
