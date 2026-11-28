"""Step 8 Verification: Open-Ground Quick Compare, IFC4 Export, Stamped BCP-2021 PDF Dossier, and UI Shell."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import app


def main() -> None:
    client = TestClient(app)

    # 1. Verify updated Swiss Daylight CAD HTML controls
    r_html = client.get("/")
    assert r_html.status_code == 200
    html = r_html.text
    for expected in (
        "Split Compare",
        "Hysteresis",
        "Pareto &amp; BOQ",
        "Keep Ground Floor Open",
        "Export IFC4",
        "PDF Dossier",
    ):
        assert expected in html, f"Missing UI control in index.html: {expected}"
    print(
        "[1] Swiss Daylight CAD HTML verified (Split Compare, Hysteresis, Pareto, Constraints, Export IFC4, PDF Dossier)"
    )

    # 2. Run POST /api/simulate/quick with forbid_story1_braces=True
    r_quick = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "forbid_story1_braces": True,
            "target_drift_pct": 2.0,
        },
    )
    assert r_quick.status_code == 200, f"Quick simulate failed: {r_quick.text}"
    qdata = r_quick.json()
    session_id = qdata["session_id"]
    runs = qdata["runs"]
    assert len(runs) >= 3, f"Expected >= 3 runs, got {len(runs)}"
    assert qdata.get("pareto") and qdata["pareto"].get("all_runs_compact")
    rt = qdata.get("red_team_report") or {}
    assert len(rt.get("scenarios", [])) == 4, f"Expected 4 Red-Team scenarios, got {rt}"

    win_id = qdata["best_passing_run_id"]
    assert (
        win_id is not None
    ), "Expected a winning passing run under forbid_story1_braces=True"
    win_run = next(r for r in runs if r["run_id"] == win_id)
    assert all(
        b["story"] != 1 for b in win_run.get("braces", [])
    ), "Story 1 braces must be forbidden"
    assert (
        win_run["summary"].get("jacket_concrete_m3", 0) > 0
        or win_run["summary"].get("damper_count", 0) > 0
    ), "Expected RC jacketing or viscous dampers in open-ground winning run"
    print(
        f"[2] Quick Open-Ground Showcase OK: session={session_id}, winner={win_id}, "
        f"drift={win_run['summary']['max_drift_pct']:.2f}%, "
        f"jacket_m3={win_run['summary']['jacket_concrete_m3']}, dampers={win_run['summary']['damper_count']}"
    )

    # 3. Verify GET /api/runs/{winning_run_id}/export-ifc
    r_ifc = client.get(f"/api/runs/{win_id}/export-ifc")
    assert r_ifc.status_code == 200, f"IFC4 export failed: {r_ifc.text}"
    assert r_ifc.content.startswith(b"ISO-10303-21;"), "Exported IFC lacks STEP header"
    assert len(r_ifc.content) > 2000
    print(
        f"[3] GET /api/runs/{win_id}/export-ifc OK: {len(r_ifc.content)} bytes (ISO-10303-21)"
    )

    # 4. Verify GET /api/sessions/{session_id}/export-pdf
    r_pdf = client.get(f"/api/sessions/{session_id}/export-pdf?run_id={win_id}")
    assert r_pdf.status_code == 200, f"PDF dossier export failed: {r_pdf.text}"
    assert r_pdf.headers.get("content-type", "").startswith("application/pdf")
    assert r_pdf.content.startswith(b"%PDF-"), "Exported PDF lacks %PDF- header"
    assert (
        len(r_pdf.content) > 5120
    ), f"Expected PDF > 5 KB, got {len(r_pdf.content)} bytes"
    print(
        f"[4] GET /api/sessions/{session_id}/export-pdf OK: {len(r_pdf.content)} bytes (application/pdf)"
    )

    print("\nALL STEP 8 PRO WORKBENCH, IFC4 EXPORT & PDF DOSSIER ASSERTIONS PASSED")


def test_step8() -> None:
    main()


if __name__ == "__main__":
    main()
