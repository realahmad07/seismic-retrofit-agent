"""Deterministic verification suite for Step 10A: Seismograph Upload, 3D Eigenmodes & Stress Heatmap."""

from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import app
from engine.archetypes import (
    CUSTOM_GROUND_MOTIONS,
    get_archetype,
    get_ground_motion_spec,
)
from engine.schemas import BraceSpec, RetrofitPlan
from engine.solver import run_simulation

BASE_DIR = Path(__file__).resolve().parent


@pytest.fixture(autouse=True)
def _clean_custom_ground_motions():
    yield
    CUSTOM_GROUND_MOTIONS.clear()


def test_seismograph_endpoints_and_validation() -> None:
    client = TestClient(app)

    # 1. Sample PEER .AT2
    at2_path = BASE_DIR / "samples" / "kashmir_2005_nearfault.at2"
    assert at2_path.is_file(), "Expected samples/kashmir_2005_nearfault.at2 to exist"

    r_sample = client.post("/api/ground-motions/sample-at2")
    assert r_sample.status_code == 200, r_sample.text
    d_sample = r_sample.json()
    assert d_sample["format"] == "PEER_AT2"
    assert d_sample["pga_g"] > 0.30
    assert d_sample["dt"] == 0.02
    assert d_sample["points_count"] >= 100

    # 2. Valid synthetic 2-column CSV upload
    csv_lines = ["time_s,acc_g"]
    for i in range(150):
        t = i * 0.02
        acc = 0.42 * math.sin(2.0 * math.pi * 2.0 * t) * math.exp(-0.35 * t)
        csv_lines.append(f"{t:.4f},{acc:.6f}")
    csv_bytes = ("\n".join(csv_lines) + "\n").encode("utf-8")

    r_csv = client.post(
        "/api/ground-motions/upload",
        files={"file": ("synthetic_quake.csv", csv_bytes, "text/csv")},
    )
    assert r_csv.status_code == 200, r_csv.text
    d_csv = r_csv.json()
    assert d_csv["format"] == "CSV"
    assert d_csv["pga_g"] > 0.10

    # 3. Invalid garbage upload -> HTTP 400
    r_bad = client.post(
        "/api/ground-motions/upload",
        files={"file": ("broken.at2", b"not a valid seismograph at all!!!", "text/plain")},
    )
    assert r_bad.status_code == 400


def test_eigenmodes_and_stress_heatmap_physics() -> None:
    client = TestClient(app)
    r_sample = client.post("/api/ground-motions/sample-at2")
    assert r_sample.status_code == 200
    gm_id = r_sample.json()["id"]

    building = get_archetype("lahore_soft_story_3f")
    gm = get_ground_motion_spec(gm_id)

    base = run_simulation(building, gm, record_telemetry=True)
    assert base.converged
    assert base.runtime_sec < 10.0, f"Baseline runtime {base.runtime_sec}s exceeded 10.0s"
    assert len(base.modal_periods_s) == 3
    assert base.modal_periods_s[0] >= base.modal_periods_s[1] >= base.modal_periods_s[2] > 0.0

    modes = base.telemetry.get("modes", [])
    assert len(modes) == 3
    for m in modes:
        assert 0.0 <= m["mass_x_pct"] <= 100.0
        assert 0.0 <= m["mass_y_pct"] <= 100.0
        max_val = max(
            max(abs(v[0]), abs(v[1])) for v in m["shapes"].values()
        )
        assert max_val <= 1.001

    members = base.telemetry["members"]
    frames = base.telemetry["frames"]
    assert len(frames) > 10
    for fr in frames:
        assert "stress" in fr
        assert len(fr["stress"]) == len(members)

    col_indices = [i for i, m in enumerate(members) if m["kind"] == "column"]
    base_peak_col_dcr = max(
        fr["stress"][idx] for fr in frames for idx in col_indices
    )
    assert base_peak_col_dcr >= 1.0, f"Expected baseline peak column DCR >= 1.0, got {base_peak_col_dcr}"

    # Retrofitted run (braced Story 1 & Story 2 perimeter bays)
    plan = RetrofitPlan(
        braces=[
            BraceSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=30.0),
            BraceSpec(story=1, axis="X", bay_index=0, grid_line=1, pattern="X_BRACE", area_cm2=30.0),
            BraceSpec(story=1, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=30.0),
            BraceSpec(story=1, axis="Y", bay_index=0, grid_line=2, pattern="X_BRACE", area_cm2=30.0),
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=25.0),
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=1, pattern="DIAGONAL", area_cm2=25.0),
            BraceSpec(story=2, axis="Y", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=25.0),
            BraceSpec(story=2, axis="Y", bay_index=0, grid_line=2, pattern="DIAGONAL", area_cm2=25.0),
        ]
    )
    retro = run_simulation(building, gm, retrofit_plan=plan, record_telemetry=True)
    assert retro.converged
    assert retro.runtime_sec < 2.5, f"Retrofit runtime {retro.runtime_sec}s exceeded 2.5s"

    retro_col_indices = [i for i, m in enumerate(retro.telemetry["members"]) if m["kind"] == "column"]
    retro_peak_col_dcr = max(
        fr["stress"][idx] for fr in retro.telemetry["frames"] for idx in retro_col_indices
    )
    assert retro_peak_col_dcr < base_peak_col_dcr

    print("\n=== Step 10A Modal Analysis (Lahore Soft-Story 3F) ===")
    print(f"{'Mode':<6} {'Period (s)':<12} {'Freq (Hz)':<11} {'Mx %':<8} {'My %':<8} {'Classification'}")
    for m in base.modal_summary:
        print(
            f"{m['mode']:<6} {m['period_s']:<12.4f} {m['freq_hz']:<11.3f} "
            f"{m['mass_x_pct']:<8.1f} {m['mass_y_pct']:<8.1f} {m['mode_type']}"
        )
    print(f"Peak Column DCR: Baseline={base_peak_col_dcr:.2f} -> Retrofit={retro_peak_col_dcr:.2f}")


def test_quick_simulate_with_custom_at2() -> None:
    client = TestClient(app)
    r_sample = client.post("/api/ground-motions/sample-at2")
    assert r_sample.status_code == 200
    gm_id = r_sample.json()["id"]

    r_sim = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": gm_id,
            "site_class": "D",
            "aftershock": False,
        },
    )
    assert r_sim.status_code == 200, r_sim.text
    data = r_sim.json()
    run_id = data["baseline_run_id"]
    r_run = client.get(f"/api/runs/{run_id}")
    assert r_run.status_code == 200
    run_payload = r_run.json()
    tel = run_payload["telemetry"]
    assert len(tel.get("modes", [])) == 3
    assert len(tel.get("frames", [])) > 0
    assert "stress" in tel["frames"][0]


def test_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)
    r_idx = client.get("/")
    r_js = client.get("/static/app.js")
    r_css = client.get("/static/styles.css")

    assert r_idx.status_code == 200
    assert r_js.status_code == 200
    assert r_css.status_code == 200

    assert "Modal Shapes" in r_idx.text
    assert "Stress Heatmap" in r_idx.text
    assert "/api/ground-motions/upload" in r_js.text
    assert "border-radius: 9999px" not in r_css.text
    assert "border-radius:9999px" not in r_css.text

    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "--check", str(BASE_DIR / "static" / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed: {proc.stderr}"
