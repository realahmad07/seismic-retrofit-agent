"""Deterministic verification suite for Step 14: Sunlit 3D City Map Digital Twin & Tier 1 -> Tier 2 OpenSeesPy Handoff."""

from __future__ import annotations

import math
import shutil
import subprocess
import time
from pathlib import Path

import ifcopenshell
import ifcopenshell.validate
from fastapi.testclient import TestClient

from app import app

BASE_DIR = Path(__file__).resolve().parent

EXPECTED_PRESET_IDS = {
    "air_uni_kharian",
    "google_pakistan_isb",
    "liberty_lahore",
    "g10_islamabad",
    "upper_adda_mzf",
    "jinnah_rd_quetta",
}


def test_1_presets_and_authentic_pakistan_neighborhoods() -> None:
    client = TestClient(app)

    r_list = client.get("/api/city-map/presets")
    assert r_list.status_code == 200, r_list.text
    list_data = r_list.json()
    presets = list_data.get("presets", [])
    preset_ids = {p["id"] for p in presets}
    assert preset_ids == EXPECTED_PRESET_IDS, f"Unexpected presets: {preset_ids}"

    print("\n=== Step 14 City Map Presets Overview ===")
    print(f"{'Preset ID':<22} {'City':<14} {'Site':<6} {'PGA(g)':<8} {'Buildings':<10} {'Landmark'}")
    for p in presets:
        print(
            f"{p['id']:<22} {p['city_id']:<14} {p['default_site_class']:<6} "
            f"{p['default_pga_g']:<8.2f} {p['building_count']:<10d} {p['landmark_title']}"
        )

    for pid in ("air_uni_kharian", "google_pakistan_isb"):
        r_detail = client.get(f"/api/city-map/preset/{pid}")
        assert r_detail.status_code == 200, r_detail.text
        detail = r_detail.json()
        buildings = detail.get("buildings", [])
        summary = detail.get("summary", {})

        assert len(buildings) >= 30, f"{pid} expected >= 30 buildings, got {len(buildings)}"
        landmarks = [b for b in buildings if b.get("landmark")]
        assert len(landmarks) >= 1, f"{pid} missing landmark buildings"
        non_rect = [b for b in buildings if len(b.get("footprint_m", [])) >= 5]
        assert len(non_rect) >= 1, f"{pid} missing non-rectangular polygons (len >= 5)"

        for b in buildings:
            drift = float(b["est_drift_pct"])
            assert math.isfinite(drift) and drift > 0.0, f"Invalid SDOF drift on {b['id']}: {drift}"
            assert b["status"] in {"safe", "moderate", "critical", "funded"}

        assert int(summary.get("funded_count", 0)) >= 1, f"{pid} expected funded_count >= 1"
        assert len(detail.get("parks_m", [])) >= 1
        assert len(detail.get("roads_m", [])) >= 1


def test_2_fast_live_triage_recalculation() -> None:
    client = TestClient(app)
    r_preset = client.get("/api/city-map/preset/air_uni_kharian")
    assert r_preset.status_code == 200, r_preset.text
    buildings = r_preset.json()["buildings"]

    t0 = time.perf_counter()
    r_low = client.post(
        "/api/city-map/triage",
        json={
            "buildings": buildings,
            "pga_g": 0.20,
            "site_class": "D",
            "budget_usd": 55000.0,
        },
    )
    low_ms = (time.perf_counter() - t0) * 1000.0
    assert r_low.status_code == 200, r_low.text
    low_data = r_low.json()

    t1 = time.perf_counter()
    r_high = client.post(
        "/api/city-map/triage",
        json={
            "buildings": buildings,
            "pga_g": 0.55,
            "site_class": "D",
            "budget_usd": 55000.0,
        },
    )
    high_ms = (time.perf_counter() - t1) * 1000.0
    assert r_high.status_code == 200, r_high.text
    high_data = r_high.json()

    low_crit = int(low_data["summary"]["critical_count"])
    high_crit = int(high_data["summary"]["critical_count"])
    assert high_crit > low_crit, f"Expected critical_count to increase at 0.55g vs 0.20g ({high_crit} <= {low_crit})"

    assert float(low_data["summary"]["compute_ms"]) < 100.0
    assert float(high_data["summary"]["compute_ms"]) < 100.0
    assert low_ms < 100.0, f"0.20g roundtrip exceeded 100 ms: {low_ms:.2f} ms"
    assert high_ms < 100.0, f"0.55g roundtrip exceeded 100 ms: {high_ms:.2f} ms"

    print("\n=== Step 14 Live Triage PGA Sensitivity (<100 ms) ===")
    print(
        f"0.20g: critical={low_crit}, funded={low_data['summary']['funded_count']}, "
        f"compute={low_data['summary']['compute_ms']:.2f} ms (HTTP {low_ms:.2f} ms)"
    )
    print(
        f"0.55g: critical={high_crit}, funded={high_data['summary']['funded_count']}, "
        f"compute={high_data['summary']['compute_ms']:.2f} ms (HTTP {high_ms:.2f} ms)"
    )


def test_3_tier1_to_tier2_openseespy_handoff() -> None:
    client = TestClient(app)

    targets = [
        ("air_uni_kharian", "Air University Kharian"),
        ("google_pakistan_isb", "Google Pakistan Office Hub"),
    ]
    rows: list[dict[str, object]] = []

    for preset_id, label in targets:
        r_preset = client.get(f"/api/city-map/preset/{preset_id}")
        assert r_preset.status_code == 200, r_preset.text
        scene = r_preset.json()
        buildings = scene["buildings"]
        landmark = next((b for b in buildings if b.get("landmark")), buildings[0])

        r_t2 = client.post(
            "/api/city-map/enter-tier2",
            json={
                "building": landmark,
                "site_class": scene["default_site_class"],
                "city_id": scene["city_id"],
                "masonry_infill": True,
            },
        )
        assert r_t2.status_code == 200, r_t2.text
        t2 = r_t2.json()

        assert t2.get("session_id"), f"{label}: missing session_id"
        ifc_rel = t2.get("ifc_path")
        assert ifc_rel, f"{label}: missing ifc_path"
        ifc_abs = BASE_DIR / ifc_rel
        assert ifc_abs.exists(), f"{label}: IFC file missing at {ifc_abs}"

        ifc_file = ifcopenshell.open(str(ifc_abs))
        logger = ifcopenshell.validate.json_logger()
        ifcopenshell.validate.validate(ifc_file, logger)
        ifc_errors = [m for m in logger.statements if m.get("level") == "error"]
        assert len(ifc_errors) == 0, f"{label}: IFC4 validation errors: {ifc_errors}"

        runs = t2.get("runs", [])
        assert len(runs) >= 2, f"{label}: expected >= 2 OpenSeesPy runs, got {len(runs)}"

        winning_run_id = t2.get("winning_run_id")
        winning_run = next((r for r in runs if r["run_id"] == winning_run_id), runs[-1])
        baseline_run = runs[0]

        win_summary = winning_run.get("summary", {})
        code_audit = win_summary.get("code_audit") or {}
        clauses = code_audit.get("clauses") or []
        assert len(clauses) >= 5, f"{label}: expected code_audit clauses, got {len(clauses)}"

        phasing_schedule = win_summary.get("phasing_schedule") or {}
        assert len(phasing_schedule.get("phases", [])) == 4, f"{label}: expected 4 phasing stages"
        assert int(phasing_schedule.get("total_duration_days", 0)) > 0

        rows.append(
            {
                "label": label,
                "building_name": landmark["name"],
                "session_id": t2["session_id"],
                "stories": len(t2["building_spec"]["story_heights"]),
                "base_drift": float(baseline_run["summary"]["max_drift_pct"]),
                "win_drift": float(win_summary["max_drift_pct"]),
                "win_label": winning_run["label"],
                "ifc_errors": len(ifc_errors),
                "clauses": len(clauses),
                "days": int(phasing_schedule["total_duration_days"]),
                "cost_usd": float(win_summary["estimated_retrofit_cost_usd"]),
            }
        )

    print("\n=== Step 14 Tier 1 -> Tier 2 OpenSeesPy Handoff Comparison ===")
    print(
        f"{'Site':<27} {'Stories':<8} {'BaseDrift%':<11} {'WinDrift%':<10} "
        f"{'IFC Err':<8} {'Clauses':<8} {'Days':<6} {'Cost ($)':<10} {'Session ID'}"
    )
    for row in rows:
        print(
            f"{row['label']:<27} {row['stories']:<8d} {row['base_drift']:<11.3f} "
            f"{row['win_drift']:<10.3f} {row['ifc_errors']:<8d} {row['clauses']:<8d} "
            f"{row['days']:<6d} ${row['cost_usd']:<9,.0f} {row['session_id']}"
        )


def test_4_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)

    r_idx = client.get("/")
    r_cm = client.get("/static/city_map.js")
    r_app = client.get("/static/app.js")
    r_css = client.get("/static/styles.css")

    assert r_idx.status_code == 200
    assert r_cm.status_code == 200
    assert r_app.status_code == 200
    assert r_css.status_code == 200

    combined = "\n".join([r_idx.text, r_cm.text, r_app.text, r_css.text])
    assert "air_uni_kharian" in combined
    assert "google_pakistan_isb" in combined
    assert "City Map" in combined
    assert "/api/city-map/enter-tier2" in r_cm.text

    assert "border-radius: 9999px" not in r_css.text
    assert "border-radius:9999px" not in r_css.text
    assert "border-radius: 9999px" not in r_idx.text

    if shutil.which("node"):
        for js_name in ("city_map.js", "app.js"):
            proc = subprocess.run(
                ["node", "--check", str(BASE_DIR / "static" / js_name)],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, f"node --check {js_name} failed: {proc.stderr}"
