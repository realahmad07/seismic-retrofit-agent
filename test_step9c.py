"""
Step 9C Verification:
- Parallel Incremental Dynamic Analysis (IDA)
- FEMA P-58 / HAZUS Fragility S-Curves
- Economic ROI & Resilience Modeling
- SQLite Persistence & Inspection
- Stamped BCP-2021 PDF Dossier
"""

from __future__ import annotations

from typing import Any
from fastapi.testclient import TestClient

from app import app


def test_step9c_end_to_end() -> None:
    client = TestClient(app)

    # 1. Quick simulate to generate a realistic session
    quick_req = {
        "source_type": "archetype",
        "source_id_or_path": "lahore_soft_story_3f",
        "ground_motion_id": "muzaffarabad_2005_z4",
        "site_class": "E",
        "aftershock": True,
    }
    res_quick = client.post("/api/simulate/quick", json=quick_req)
    assert res_quick.status_code == 200, f"Quick simulate failed: {res_quick.text}"
    quick_data = res_quick.json()
    session_id = quick_data.get("session_id")
    assert session_id, "Missing session_id in quick simulate response"

    # 2. POST /api/sessions/{session_id}/fragility
    res_frag = client.post(f"/api/sessions/{session_id}/fragility")
    assert res_frag.status_code == 200, f"Fragility calculation failed: {res_frag.text}"
    frag_data = res_frag.json()

    # Assertions on fragility payload
    ida_curves = frag_data.get("ida_curves", [])
    assert len(ida_curves) == 6, f"Expected len(ida_curves) == 6, got {len(ida_curves)}"

    frag_curves = frag_data.get("fragility_curves", {})
    assert "pga_g" in frag_curves, "Missing 'pga_g' in fragility_curves"
    assert len(frag_curves["pga_g"]) == 16, f"Expected 16 PGA points, got {len(frag_curves['pga_g'])}"

    # Assert monotonic S-curves (all probs between 0 and 100)
    for curve_key in ["baseline_collapse_pct", "retrofit_collapse_pct", "baseline_collapse_prob", "retrofit_collapse_prob"]:
        if curve_key in frag_curves:
            probs = frag_curves[curve_key]
            assert len(probs) == 16, f"Expected 16 points for {curve_key}, got {len(probs)}"
            for i, p in enumerate(probs):
                assert 0.0 <= p <= 100.0, f"Probability {p} at index {i} out of bounds [0, 100] for {curve_key}"
                if i > 0:
                    assert p >= probs[i - 1] - 1e-4, f"Non-monotonic probability in {curve_key}: {probs[i-1]} -> {p}"

    economics = frag_data.get("economics", {})
    assert economics["retrofit_collapse_prob_pct"] < economics["baseline_collapse_prob_pct"], (
        f"Expected retrofit collapse prob ({economics['retrofit_collapse_prob_pct']}%) < "
        f"baseline ({economics['baseline_collapse_prob_pct']}%)"
    )
    assert economics["loss_avoided_usd"] > 0, f"Expected loss_avoided_usd > 0, got {economics['loss_avoided_usd']}"
    assert economics["retrofit_roi_multiple"] > 1.0, (
        f"Expected retrofit_roi_multiple > 1.0, got {economics['retrofit_roi_multiple']}"
    )

    # Format and print summary table of IDA + Economic ROI results
    runtime = frag_data.get("runtime_sec", 0.0)
    print("\n" + "=" * 85)
    print("STEP 9C: INCREMENTAL DYNAMIC ANALYSIS (IDA) & ECONOMIC ROI SUMMARY")
    print("=" * 85)
    print(f"Session ID: {session_id} | Parallel Runtime: {runtime:.2f}s | Workers: {frag_data.get('parallel_workers', 'N/A')}")
    print("-" * 85)
    print(f"{'PGA (g)':<10} | {'Baseline Drift %':<20} | {'Retrofit Drift %':<20} | {'Outcome':<15}")
    print("-" * 85)
    for pt in ida_curves:
        pga = pt.get("pga_g", 0.0)
        base_drift = pt.get("baseline_drift_pct", pt.get("baseline_peak_drift_pct", 0.0))
        ret_drift = pt.get("retrofit_drift_pct", pt.get("retrofit_peak_drift_pct", 0.0))
        status = "REDUCED RISK" if ret_drift < base_drift else "SIMILAR"
        print(f"{pga:<10.2f} | {base_drift:<20.2f} | {ret_drift:<20.2f} | {status:<15}")
    print("-" * 85)
    print("ECONOMIC RESILIENCE & ROI METRICS (FEMA P-58 / HAZUS):")
    print(f"  Building Floor Area:         {economics.get('floor_area_m2', economics.get('building_area_m2', 0)):.1f} m²")
    print(f"  Replacement Value:           ${economics.get('replacement_value_usd', economics.get('replacement_cost_usd', 0)):,.2f}")
    print(f"  Retrofit Investment:         ${economics.get('retrofit_cost_usd', 0):,.2f}")
    print(f"  Baseline Collapse Risk:      {economics.get('baseline_collapse_prob_pct', 0):.1f}%")
    print(f"  Retrofit Collapse Risk:      {economics.get('retrofit_collapse_prob_pct', 0):.1f}%")
    risk_drop = economics.get("baseline_collapse_prob_pct", 0) - economics.get("retrofit_collapse_prob_pct", 0)
    print(f"  Collapse Risk Drop:          {risk_drop:.1f}%")
    print(f"  Expected Loss (Baseline):    ${economics.get('expected_loss_baseline_usd', economics.get('baseline_expected_loss_usd', 0)):,.2f}")
    print(f"  Expected Loss (Retrofit):    ${economics.get('expected_loss_retrofit_usd', economics.get('retrofit_expected_loss_usd', 0)):,.2f}")
    print(f"  Net Loss Avoided:            ${economics.get('loss_avoided_usd', 0):,.2f}")
    print(f"  Retrofit ROI Multiple:       {economics.get('retrofit_roi_multiple', 0):.2f}x")
    print("=" * 85 + "\n")

    # 3. GET /api/sessions/{session_id}/fragility
    res_get_frag = client.get(f"/api/sessions/{session_id}/fragility")
    assert res_get_frag.status_code == 200, f"GET fragility failed: {res_get_frag.text}"
    persisted_frag = res_get_frag.json()
    assert len(persisted_frag.get("ida_curves", [])) == 6
    pga_list = persisted_frag.get("fragility_curves", {}).get("pga_g", [])
    assert len(pga_list) == 16, f"Expected 16 PGA points in persisted record, got {len(pga_list)}"

    # 4. GET /api/sessions/{session_id}/export-pdf
    res_pdf = client.get(f"/api/sessions/{session_id}/export-pdf")
    assert res_pdf.status_code == 200, f"Export PDF failed: {res_pdf.status_code}: {res_pdf.text}"
    assert "application/pdf" in res_pdf.headers.get("content-type", "")
    pdf_bytes = res_pdf.content
    assert pdf_bytes.startswith(b"%PDF-"), "PDF does not start with %PDF- header"
    assert len(pdf_bytes) > 8192, f"PDF file size {len(pdf_bytes)} bytes <= 8 KB"
    print(f"Exported PDF dossier successfully verified: {len(pdf_bytes):,} bytes")


if __name__ == "__main__":
    test_step9c_end_to_end()
    print("ALL STEP 9C VERIFICATIONS PASSED!")
