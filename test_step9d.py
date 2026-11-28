"""
Step 9D Verification Suite:
- Part A: Frontend Surface Integrity
  * GET / contains tab-vision, select-site-class, chk-aftershock, rtab-spectrum, btn-run-fragility
  * GET /static/app.js contains frameBuildingCamera, /api/vision/analyze-photo, /api/vision/sample-photo, /fragility, /api/sessions
  * GET /static/styles.css contains no "border-radius: 9999px"
  * Execute node --check static/app.js returns 0
- Part B: Full End-to-End Pipeline Check
  * POST /api/vision/sample-photo -> valid ifc_path
  * POST /api/simulate/quick with source_type="ifc", source_id_or_path=ifc_path,
    ground_motion_id="muzaffarabad_2005_z4", site_class="E", aftershock=True, forbid_story1_braces=True
  * Assert session_id, winning_run_id, site_class="E", aftershock_enabled=True, non-empty response_spectrum
  * POST /api/sessions/{session_id}/fragility -> HTTP 200, len(ida_curves)==6, S-curves valid, economics.retrofit_roi_multiple > 1.0
  * GET /api/runs/{winning_run_id}/export-ifc -> HTTP 200, starts with "ISO-10303-21;"
  * GET /api/sessions/{session_id}/export-pdf -> HTTP 200, application/pdf, > 8 KB
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from fastapi.testclient import TestClient

from app import app

PROJECT_ROOT = Path(__file__).parent.resolve()


def test_part_a_frontend_surface_integrity() -> None:
    client = TestClient(app)

    # 1. GET /
    res_index = client.get("/")
    assert res_index.status_code == 200, f"GET / failed: {res_index.status_code}"
    html = res_index.text
    for token in ["tab-vision", "select-site-class", "chk-aftershock", "rtab-spectrum", "btn-run-fragility"]:
        assert token in html, f"Missing token '{token}' in index.html"

    # 2. GET /static/app.js
    res_js = client.get("/static/app.js")
    assert res_js.status_code == 200, f"GET /static/app.js failed: {res_js.status_code}"
    js_text = res_js.text
    for token in [
        "frameBuildingCamera",
        "/api/vision/analyze-photo",
        "/api/vision/sample-photo",
        "/fragility",
        "/api/sessions",
    ]:
        assert token in js_text, f"Missing token '{token}' in app.js"

    # 3. GET /static/styles.css
    res_css = client.get("/static/styles.css")
    assert res_css.status_code == 200, f"GET /static/styles.css failed: {res_css.status_code}"
    css_text = res_css.text
    assert "border-radius: 9999px" not in css_text, "Found forbidden 'border-radius: 9999px' in styles.css"

    # 4. Execute `node --check static/app.js`
    js_file = PROJECT_ROOT / "static" / "app.js"
    assert js_file.exists(), f"static/app.js does not exist at {js_file}"
    check_run = subprocess.run(
        ["node", "--check", str(js_file)],
        capture_output=True,
        text=True,
        cwd=str(PROJECT_ROOT),
    )
    assert check_run.returncode == 0, f"node --check failed: {check_run.stderr}"
    print("\n[PASS] Part A: Frontend Surface Integrity verified successfully.")


def test_part_b_full_e2e_pipeline() -> None:
    client = TestClient(app)

    # 1. POST /api/vision/sample-photo
    res_sample = client.post("/api/vision/sample-photo")
    assert res_sample.status_code == 200, f"Sample photo failed: {res_sample.text}"
    sample_data = res_sample.json()
    ifc_path = sample_data.get("ifc_path")
    assert ifc_path and os.path.exists(ifc_path), f"Sample photo returned invalid ifc_path: {ifc_path}"
    print(f"[PASS] Vision sample synthesized IFC at: {ifc_path}")

    # 2. POST /api/simulate/quick
    quick_req = {
        "source_type": "ifc",
        "source_id_or_path": ifc_path,
        "ground_motion_id": "muzaffarabad_2005_z4",
        "site_class": "E",
        "aftershock": True,
        "forbid_story1_braces": True,
    }
    res_quick = client.post("/api/simulate/quick", json=quick_req)
    assert res_quick.status_code == 200, f"Quick simulate failed: {res_quick.text}"
    quick_data = res_quick.json()

    session_id = quick_data.get("session_id")
    winning_run_id = quick_data.get("winning_run_id") or quick_data.get("best_passing_run_id") or quick_data.get("retrofit_run_id")
    assert session_id, "Missing session_id in quick simulate response"
    assert winning_run_id, "Missing winning_run_id in quick simulate response"

    # Check site_class="E", aftershock_enabled=True, non-empty response_spectrum
    assert quick_data.get("site_class") == "E", f"Expected site_class='E', got {quick_data.get('site_class')}"
    assert (
        quick_data.get("aftershock_enabled") is True
        or quick_data.get("runs", [{}])[0].get("summary", {}).get("aftershock_enabled") is True
    ), f"Expected aftershock_enabled=True, got {quick_data.get('aftershock_enabled')}"

    response_spectrum = quick_data.get("response_spectrum") or quick_data.get("runs", [{}])[0].get("summary", {}).get("response_spectrum")
    assert response_spectrum and isinstance(response_spectrum, dict), "Missing response_spectrum dict in quick simulate response"
    periods = response_spectrum.get("periods_s") or response_spectrum.get("periods") or []
    sa = response_spectrum.get("sa_g") or response_spectrum.get("sa") or []
    assert len(periods) > 0 and len(sa) > 0, f"Empty response spectrum: {len(periods)} periods, {len(sa)} sa values"
    print(f"[PASS] Quick simulate session '{session_id}', winning run '{winning_run_id}', spectrum with {len(periods)} points")

    # 3. POST /api/sessions/{session_id}/fragility
    res_frag = client.post(f"/api/sessions/{session_id}/fragility")
    assert res_frag.status_code == 200, f"Fragility calculation failed: {res_frag.text}"
    frag_data = res_frag.json()

    ida_curves = frag_data.get("ida_curves", [])
    assert len(ida_curves) == 6, f"Expected len(ida_curves) == 6, got {len(ida_curves)}"

    frag_curves = frag_data.get("fragility_curves", {})
    pga_points = frag_curves.get("pga_g", [])
    assert len(pga_points) == 16, f"Expected 16 PGA points, got {len(pga_points)}"

    for curve_key in ["baseline_collapse_pct", "retrofit_collapse_pct", "baseline_collapse_prob", "retrofit_collapse_prob"]:
        if curve_key in frag_curves:
            probs = frag_curves[curve_key]
            assert len(probs) == 16, f"Expected 16 points for {curve_key}, got {len(probs)}"
            for i, p in enumerate(probs):
                assert 0.0 <= p <= 100.0, f"Probability {p} at index {i} out of bounds [0, 100] for {curve_key}"
                if i > 0:
                    assert p >= probs[i - 1] - 1e-4, f"Non-monotonic probability in {curve_key}: {probs[i-1]} -> {p}"

    economics = frag_data.get("economics", {})
    roi = economics.get("retrofit_roi_multiple", 0.0)
    assert roi > 1.0, f"Expected retrofit_roi_multiple > 1.0, got {roi}"
    print(f"[PASS] Fragility & Resilience verified: 6 IDA points, 16 S-curve points, ROI multiple = {roi:.2f}x")

    # 4. GET /api/runs/{winning_run_id}/export-ifc
    res_ifc = client.get(f"/api/runs/{winning_run_id}/export-ifc")
    assert res_ifc.status_code == 200, f"Export IFC failed: {res_ifc.status_code}: {res_ifc.text}"
    ifc_content = res_ifc.text
    assert ifc_content.startswith("ISO-10303-21;"), f"Exported IFC does not start with ISO-10303-21; prefix: {ifc_content[:50]}"
    print(f"[PASS] Exported IFC verified: {len(ifc_content):,} characters starting with ISO-10303-21;")

    # 5. GET /api/sessions/{session_id}/export-pdf
    res_pdf = client.get(f"/api/sessions/{session_id}/export-pdf")
    assert res_pdf.status_code == 200, f"Export PDF failed: {res_pdf.status_code}: {res_pdf.text}"
    assert "application/pdf" in res_pdf.headers.get("content-type", "")
    pdf_bytes = res_pdf.content
    assert pdf_bytes.startswith(b"%PDF-"), "Exported file does not start with %PDF- header"
    assert len(pdf_bytes) > 8192, f"PDF file size {len(pdf_bytes)} bytes <= 8 KB"
    print(f"[PASS] Exported PDF verified: {len(pdf_bytes):,} bytes (> 8 KB)")


if __name__ == "__main__":
    test_part_a_frontend_surface_integrity()
    test_part_b_full_e2e_pipeline()
    print("\nALL STEP 9D VERIFICATIONS PASSED!")
