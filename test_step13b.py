"""Deterministic verification suite for Step 13B: 4D Construction Phasing & Clause Inspector."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app import app
from engine.archetypes import get_archetype
from engine.phasing import compute_construction_phasing
from engine.schemas import BaseIsolationSpec, BraceSpec, ColumnJacketSpec, DamperSpec, RetrofitPlan

BASE_DIR = Path(__file__).resolve().parent


def test_1_4d_construction_phasing_comparison() -> None:
    building = get_archetype("lahore_soft_story_3f")

    base_phasing = compute_construction_phasing(building, None)
    assert base_phasing["requires_construction"] is False
    assert base_phasing["total_duration_days"] == 0
    assert base_phasing["phases"] == []

    upper_braces = RetrofitPlan(
        braces=[
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=25.0),
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=1, pattern="DIAGONAL", area_cm2=25.0),
        ]
    )
    p_upper = compute_construction_phasing(building, upper_braces)
    assert p_upper["requires_construction"] is True
    assert len(p_upper["phases"]) == 4
    assert p_upper["total_duration_days"] > 0

    s1_jacket_damper = RetrofitPlan(
        jackets=[ColumnJacketSpec(story=1, added_thickness_m=0.12)],
        dampers=[
            DamperSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL"),
            DamperSpec(story=1, axis="X", bay_index=0, grid_line=1, pattern="DIAGONAL"),
        ],
    )
    p_jacket = compute_construction_phasing(building, s1_jacket_damper)
    assert p_jacket["requires_construction"] is True
    assert len(p_jacket["phases"]) == 4
    assert p_jacket["ground_floor_downtime_days"] > p_upper["ground_floor_downtime_days"]

    lrb_plan = RetrofitPlan(base_isolation=BaseIsolationSpec(enabled=True, target_period_s=2.2))
    p_lrb = compute_construction_phasing(building, lrb_plan)
    assert p_lrb["requires_construction"] is True
    assert len(p_lrb["phases"]) == 4
    assert p_lrb["ground_floor_downtime_days"] > p_upper["ground_floor_downtime_days"]

    print("\n=== Step 13B 4D Construction Phasing Comparison ===")
    print(f"{'Strategy':<28} {'Weeks':<8} {'Shop Downtime':<15} {'Tier':<10} {'Est. Loss ($)'}")
    for label, p in [
        ("Baseline (No Retrofit)", base_phasing),
        ("Upper-Story Steel Braces", p_upper),
        ("S1 RC Jacket + Dampers", p_jacket),
        ("Lead-Rubber Base Isolation", p_lrb),
    ]:
        print(
            f"{label:<28} {p['total_duration_weeks']:<8.1f} "
            f"{p['ground_floor_downtime_days']:<15d} {p['disruption_tier']:<10} "
            f"${p['estimated_revenue_loss_usd']:,.2f}"
        )


def test_2_clause_by_clause_api_and_pdf() -> None:
    client = TestClient(app)
    r_sim = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "islamabad_margalla_z3",
            "city_id": "lahore",
            "site_class": "E",
            "risk_category": "III",
            "forbid_story1_braces": True,
        },
    )
    assert r_sim.status_code == 200, r_sim.text
    sim_data = r_sim.json()
    session_id = sim_data["session_id"]
    winning_run_id = sim_data["winning_run_id"]

    r_clauses = client.get(f"/api/runs/{winning_run_id}/audit-clauses")
    assert r_clauses.status_code == 200, r_clauses.text
    data = r_clauses.json()
    clauses = data["clauses"]
    assert len(clauses) >= 7
    refs = {c["code_ref"] for c in clauses}
    assert "BCP-2021 §1613.2" in refs
    assert "ASCE 7 §12.12.1" in refs
    assert "ACI 318 §18.7.3" in refs
    assert "ASCE 7 §12.13" in refs
    assert data["audit_hash"]
    assert len(data["phasing_schedule"]["phases"]) == 4

    print("\n=== Step 13B Clause-by-Clause Verification Matrix ===")
    for c in clauses:
        print(
            f"[{c['status']:<4}] {c['code_ref']:<18} | {c['title']:<34} | "
            f"{c['measured_value']} vs {c['limit_value']}"
        )

    r_pdf = client.get(f"/api/sessions/{session_id}/export-pdf")
    assert r_pdf.status_code == 200, r_pdf.text
    assert r_pdf.headers.get("content-type", "").startswith("application/pdf")
    assert r_pdf.content.startswith(b"%PDF-")
    assert len(r_pdf.content) > 10000


def test_3_frontend_surface_and_js_syntax() -> None:
    client = TestClient(app)
    r_idx = client.get("/")
    r_js = client.get("/static/app.js")
    r_css = client.get("/static/styles.css")
    assert r_idx.status_code == 200
    assert r_js.status_code == 200
    assert r_css.status_code == 200

    assert "4D Build" in r_idx.text
    assert "Inspect Clauses" in r_idx.text
    assert "audit-clauses" in r_js.text
    assert "phasing" in r_js.text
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
