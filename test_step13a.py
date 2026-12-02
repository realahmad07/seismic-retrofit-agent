import os
import sys
import subprocess
import time
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import app
from engine import compute_bcp2021_hazard
from engine.archetypes import get_archetype, get_ground_motion, list_all_ground_motions
from engine.solver import run_simulation

client = TestClient(app)


def test_1_bcp2021_hazard_api_and_math():
    resp = client.get("/api/catalog")
    assert resp.status_code == 200
    catalog = resp.json()
    assert len(catalog["cities"]) == 20
    assert len(catalog["risk_categories"]) == 3

    muz = compute_bcp2021_hazard(city_id="muzaffarabad", site_class="D", risk_category="II")
    lhr = compute_bcp2021_hazard(city_id="lahore", site_class="D", risk_category="II")
    mul = compute_bcp2021_hazard(city_id="multan", site_class="D", risk_category="II")

    assert muz["sds_g"] > lhr["sds_g"] > mul["sds_g"]
    assert len(muz["design_spectrum"]["periods_s"]) == 35

    h_resp = client.get("/api/bcp-hazard?city_id=lahore&site_class=E&risk_category=II")
    assert h_resp.status_code == 200
    h_data = h_resp.json()
    assert h_data["city_id"] == "lahore"
    assert len(h_data["design_spectrum"]["periods_s"]) == 35


def test_2_brick_masonry_infill_physics():
    gm_id = list_all_ground_motions()[0]["id"]
    gm = get_ground_motion(gm_id)

    cfg = get_archetype("lahore_soft_story_3f")
    cfg.soft_story_factor = 1.0

    res_bare = run_simulation(cfg, gm, site_class="D", city_id="islamabad", masonry_infill=False)
    t0 = time.perf_counter()
    res_infill = run_simulation(cfg, gm, site_class="D", city_id="islamabad", masonry_infill=True)
    elapsed = time.perf_counter() - t0

    assert res_infill.masonry_infill_enabled is True
    assert res_infill.infill_panel_count > 0
    assert res_infill.T1_sec < res_bare.T1_sec
    assert elapsed < 2.5

    mesh_elems = res_infill.telemetry["members"]
    infill_members = [m for m in mesh_elems if m["kind"] == "infill"]
    assert len(infill_members) > 0
    for m in infill_members:
        assert m.get("i") is not None and m.get("j") is not None and m.get("k") is not None and m.get("l") is not None

    print(
        f"\n[Infill Comparison] bare T1={res_bare.T1_sec:.4f}s, "
        f"infill T1={res_infill.T1_sec:.4f}s, "
        f"panels={res_infill.infill_panel_count}, "
        f"runtime={elapsed:.3f}s"
    )


def test_3_e2e_quick_compare_and_pdf():
    payload = {
        "preset_id": "lahore_soft_story_3f",
        "city_id": "lahore",
        "site_class": "E",
        "risk_category": "III",
        "masonry_infill": True,
    }
    resp = client.post("/api/simulate/quick", json=payload)
    assert resp.status_code == 200
    data = resp.json()
    runs = data.get("runs", [])
    assert len(runs) > 0
    first_run = runs[0]
    bcp_hazard = data.get("bcp_hazard") or first_run.get("bcp_hazard")
    assert bcp_hazard is not None
    assert "bcp_design_sa_g" in first_run or "bcp_design_sa_g" in data

    run_id = data.get("session_id") or data.get("run_id")
    pdf_resp = client.get(f"/api/sessions/{run_id}/export-pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.content.startswith(b"%PDF-")
    assert len(pdf_resp.content) > 8192


def test_4_frontend_surface_and_js_syntax():
    r_index = client.get("/")
    assert r_index.status_code == 200

    r_js = client.get("/static/app.js")
    assert r_js.status_code == 200
    js_text = r_js.text
    assert "/api/bcp-hazard" in js_text
    assert "masonry_infill" in js_text
    assert "bcp_design_sa_g" in js_text

    r_css = client.get("/static/styles.css")
    assert r_css.status_code == 200
    assert "border-radius: 9999px" not in r_css.text

    proc = subprocess.run(["node", "--check", "static/app.js"], capture_output=True, text=True)
    assert proc.returncode == 0, f"node --check failed: {proc.stderr}"
