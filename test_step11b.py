import time
from fastapi.testclient import TestClient

from app import app


def test_phase_11b_pushover_and_pdf():
    client = TestClient(app)

    # 1. Run POST /api/simulate/quick on lahore_soft_story_3f
    sim_resp = client.post(
        "/api/simulate/quick",
        json={"preset": "lahore_soft_story_3f"},
    )
    assert sim_resp.status_code == 200, f"simulate/quick failed: {sim_resp.text}"
    sim_data = sim_resp.json()
    session_id = sim_data.get("session_id")
    assert session_id, f"Missing session_id in simulate/quick response: {sim_data}"

    # Call POST /api/sessions/{session_id}/pushover?direction=X
    t0 = time.perf_counter()
    po_resp = client.post(f"/api/sessions/{session_id}/pushover?direction=X")
    elapsed = time.perf_counter() - t0
    assert po_resp.status_code == 200, f"pushover POST failed: {po_resp.text}"
    po_data = po_resp.json()

    baseline = po_data["baseline"]
    retrofit = po_data["retrofit"]
    runtime_sec = po_data.get("runtime_sec", elapsed)

    # 2. Assertions on pushover results
    assert len(baseline["curve"]) >= 25, f"baseline curve too short: {len(baseline['curve'])}"
    assert len(retrofit["curve"]) >= 25, f"retrofit curve too short: {len(retrofit['curve'])}"

    b_bilin = baseline["bilinear"]
    r_bilin = retrofit["bilinear"]
    assert r_bilin["v_max_kn"] > b_bilin["v_max_kn"], (
        f"Expected retrofit v_max_kn ({r_bilin['v_max_kn']}) > baseline ({b_bilin['v_max_kn']})"
    )
    assert b_bilin["ductility_mu"] >= 1.0, (
        f"Expected baseline ductility_mu >= 1.0, got {b_bilin['ductility_mu']}"
    )

    for label, res in [("baseline", baseline), ("retrofit", retrofit)]:
        perf = res["performance_levels"]
        for marker in ("io", "ls", "cp"):
            assert perf.get(marker) is not None, f"Missing {marker} marker in {label}"

    assert runtime_sec < 5.0, f"Pushover runtime_sec too slow: {runtime_sec:.3f}s"

    # 3. Assert GET /api/sessions/{session_id}/pushover retrieves persisted data from SQLite
    get_po_resp = client.get(f"/api/sessions/{session_id}/pushover")
    assert get_po_resp.status_code == 200, f"pushover GET failed: {get_po_resp.text}"
    get_po_data = get_po_resp.json()
    assert get_po_data["baseline"]["bilinear"]["v_max_kn"] == b_bilin["v_max_kn"]
    assert get_po_data["retrofit"]["bilinear"]["v_max_kn"] == r_bilin["v_max_kn"]
    assert len(get_po_data["baseline"]["curve"]) == len(baseline["curve"])
    assert len(get_po_data["retrofit"]["curve"]) == len(retrofit["curve"])

    # 4. Assert GET /api/sessions/{session_id}/export-pdf returns HTTP 200 (%PDF-, > 8 KB)
    pdf_resp = client.get(f"/api/sessions/{session_id}/export-pdf")
    assert pdf_resp.status_code == 200, f"export-pdf failed: {pdf_resp.text}"
    pdf_bytes = pdf_resp.content
    assert pdf_bytes.startswith(b"%PDF-"), "Response is not a valid PDF"
    assert len(pdf_bytes) > 8192, f"PDF too small: {len(pdf_bytes)} bytes"

    # 5. Print clean Baseline vs. Retrofit Pushover Summary Table
    b_perf = baseline["performance_levels"]
    r_perf = retrofit["performance_levels"]
    print("\n=== Baseline vs. Retrofit Pushover Summary (Direction X) ===")
    print(f"{'Metric':<24} | {'Baseline':>14} | {'Retrofit':>14}")
    print("-" * 58)
    print(f"{'Curve Points':<24} | {len(baseline['curve']):>14} | {len(retrofit['curve']):>14}")
    print(f"{'V_max (kN)':<24} | {b_bilin['v_max_kn']:>14.2f} | {r_bilin['v_max_kn']:>14.2f}")
    print(f"{'Ductility (mu)':<24} | {b_bilin['ductility_mu']:>14.2f} | {r_bilin['ductility_mu']:>14.2f}")
    print(f"{'IO Shear (kN)':<24} | {b_perf['io']['base_shear_kn']:>14.2f} | {r_perf['io']['base_shear_kn']:>14.2f}")
    print(f"{'LS Shear (kN)':<24} | {b_perf['ls']['base_shear_kn']:>14.2f} | {r_perf['ls']['base_shear_kn']:>14.2f}")
    print(f"{'CP Shear (kN)':<24} | {b_perf['cp']['base_shear_kn']:>14.2f} | {r_perf['cp']['base_shear_kn']:>14.2f}")
    print(f"{'Runtime (s)':<24} | {runtime_sec:>14.3f} | {'-':>14}")
    print(f"{'PDF Size (bytes)':<24} | {len(pdf_bytes):>14} | {'-':>14}")
