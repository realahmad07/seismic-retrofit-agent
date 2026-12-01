import os
import shutil
import subprocess
import tempfile

import ezdxf
from fastapi.testclient import TestClient

from app import app


def test_phase_11c_dxf_and_frontend():
    client = TestClient(app)

    # 1. AutoCAD .DXF Integrity
    sim_resp = client.post(
        "/api/simulate/quick",
        json={"forbid_story1_braces": True},
    )
    assert sim_resp.status_code == 200, sim_resp.text
    sim_data = sim_resp.json()
    winning_run_id = sim_data.get("winning_run_id") or sim_data.get("run_id")
    assert winning_run_id, f"Missing winning_run_id in {sim_data.keys()}"

    dxf_resp = client.get(f"/api/runs/{winning_run_id}/export-dxf")
    assert dxf_resp.status_code == 200, dxf_resp.text
    dxf_bytes = dxf_resp.content
    dxf_text = dxf_bytes.decode("utf-8", errors="ignore")
    for token in ("SECTION", "ENTITIES", "S-CONCRETE", "S-TITLEBLOCK"):
        assert token in dxf_text, f"Missing {token} in exported DXF"

    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as tmp:
        tmp.write(dxf_bytes)
        tmp_path = tmp.name

    try:
        doc = ezdxf.readfile(tmp_path)
        auditor = doc.audit()
        assert len(auditor.errors) == 0, f"DXF audit errors: {auditor.errors}"
        entities = list(doc.modelspace())
        assert len(entities) > 30, f"Expected >30 entities, got {len(entities)}"
        print(f"DXF audit passed: {len(entities)} entities, {len(dxf_bytes)} bytes")
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

    # 2. Frontend Integrity & JS Syntax
    html_resp = client.get("/")
    assert html_resp.status_code == 200
    html_text = html_resp.text
    assert "Export DXF" in html_text
    assert "Pushover" in html_text
    assert ("Base Isolation" in html_text) or ("Base Isolate" in html_text)

    js_resp = client.get("/static/app.js")
    assert js_resp.status_code == 200
    js_text = js_resp.text
    assert "/export-dxf" in js_text
    assert "/pushover" in js_text

    css_resp = client.get("/static/styles.css")
    assert css_resp.status_code == 200
    assert "border-radius: 9999px" not in css_resp.text

    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "--check", "static/app.js"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check failed: {proc.stderr}"
