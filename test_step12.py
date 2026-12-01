import os
import shutil
import subprocess
import tempfile

import ezdxf
from fastapi.testclient import TestClient

from app import app


def test_step12_vv_benchmark_and_code_audit():
    client = TestClient(app)

    # 1. V&V Benchmark endpoint
    vv_resp = client.get("/api/vv-benchmark")
    assert vv_resp.status_code == 200, vv_resp.text
    vv_data = vv_resp.json()
    assert vv_data.get("verified") is True, f"Expected verified=True, got {vv_data}"
    assert vv_data.get("max_error_pct", 999.0) < 1.0, (
        f"Expected max_error_pct < 1.0, got {vv_data.get('max_error_pct')}"
    )

    # 2. code_audit on braced vs base-isolated runs
    braced_resp = client.post(
        "/api/simulate/quick",
        json={"forbid_story1_braces": False},
    )
    assert braced_resp.status_code == 200, braced_resp.text
    braced_data = braced_resp.json()
    braced_run_id = braced_data.get("winning_run_id") or braced_data.get("run_id")
    assert braced_run_id, f"Missing braced run_id in {braced_data.keys()}"

    braced_audit = braced_data.get("code_audit") or braced_data.get("result", {}).get("code_audit")
    if braced_audit is None:
        braced_run_resp = client.get(f"/api/runs/{braced_run_id}")
        assert braced_run_resp.status_code == 200, braced_run_resp.text
        braced_run_json = braced_run_resp.json()
        braced_audit = braced_run_json.get("code_audit") or braced_run_json.get("summary", {}).get("code_audit")

    assert braced_audit, "Missing code_audit on braced simulation"
    assert braced_audit.get("audit_hash"), "Missing audit_hash"
    for key in ("scwb", "axial", "shear"):
        assert any(key in k.lower() for k in braced_audit.keys()), (
            f"Missing {key} check in code_audit: {list(braced_audit.keys())}"
        )
    assert any("aisc" in k.lower() or "profile" in k.lower() for k in braced_audit.keys()) or (
        "W" in str(braced_audit)
    ), f"Missing AISC profile info in code_audit: {braced_audit}"

    session_id = braced_data["session_id"]
    iso_resp = client.post(
        f"/api/sessions/{session_id}/simulate-custom",
        json={"base_isolation": {}},
    )
    assert iso_resp.status_code == 200, iso_resp.text
    iso_data = iso_resp.json()
    iso_run_id = (
        iso_data.get("run_id")
        or iso_data.get("winning_run_id")
        or iso_data.get("run", {}).get("run_id")
    )
    assert iso_run_id, f"Missing run_id on base-isolated custom run: {iso_data.keys()}"
    iso_run_resp = client.get(f"/api/runs/{iso_run_id}")
    assert iso_run_resp.status_code == 200, iso_run_resp.text
    iso_run_json = iso_run_resp.json()
    iso_audit = iso_run_json.get("code_audit") or iso_run_json.get("summary", {}).get("code_audit")

    assert iso_audit, "Missing code_audit on base-isolated simulation"
    assert iso_audit["peak_footing_uplift_kn"] < braced_audit["peak_footing_uplift_kn"], (
        f"Expected base-isolated uplift ({iso_audit['peak_footing_uplift_kn']}) "
        f"< braced uplift ({braced_audit['peak_footing_uplift_kn']})"
    )

    # 3. PDF and DXF exports include audit / preliminary-review stamp & 0 DXF errors
    pdf_resp = client.get(f"/api/sessions/{session_id}/export-pdf")
    assert pdf_resp.status_code == 200, pdf_resp.text
    assert pdf_resp.content.startswith(b"%PDF"), "Exported file is not a valid PDF"
    assert len(pdf_resp.content) > 1000, "Exported PDF unexpectedly small"

    dxf_resp = client.get(f"/api/runs/{braced_run_id}/export-dxf")
    assert dxf_resp.status_code == 200, dxf_resp.text
    dxf_bytes = dxf_resp.content
    dxf_text = dxf_bytes.decode("utf-8", errors="ignore").upper()
    assert ("PRELIMINARY" in dxf_text) or ("AUDIT" in dxf_text), (
        "Missing audit/preliminary-review stamp in DXF"
    )

    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as tmp:
        tmp.write(dxf_bytes)
        tmp_path = tmp.name

    try:
        doc = ezdxf.readfile(tmp_path)
        auditor = doc.audit()
        assert len(auditor.errors) == 0, f"DXF audit errors: {auditor.errors}"
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    # 4. Static checks
    html_resp = client.get("/")
    assert html_resp.status_code == 200
    assert "V&amp;V" in html_resp.text or "V&V" in html_resp.text

    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert "9999px" not in css_resp.text, "Found forbidden 9999px pill in style.css"

    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    assert "code_audit" in js_resp.text

    node_bin = shutil.which("node")
    assert node_bin is not None, "node executable not found for syntax check"
    check = subprocess.run(
        [node_bin, "--check", "static/app.js"],
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, f"node --check static/app.js failed: {check.stderr}"
