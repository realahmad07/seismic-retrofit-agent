"""Step 5 Verification: FastAPI endpoints, OpenBIM upload, OpenSeesPy quick compare, and SQLite persistence."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from agent.store import RunStore
from app import app


def main() -> None:
    client = TestClient(app)

    # 1. Serve Three.js HTML app and static assets
    r_index = client.get("/")
    assert r_index.status_code == 200, f"GET / failed: {r_index.status_code}"
    assert "SEISMICGUARD" in r_index.text and "three" in r_index.text
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
    print("[1] GET / + static assets OK (HTTP 200)")

    # 2. Health & Catalog endpoints
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    health = r_health.json()
    assert health["status"] == "ok" and health["opensees_ready"] is True
    assert health["db_backend"] in ("sqlite", "firestore")

    r_cat = client.get("/api/catalog")
    assert r_cat.status_code == 200
    cat = r_cat.json()
    assert len(cat["archetypes"]) == 3
    assert len(cat["ground_motions"]) == 3
    assert cat["sample_ifc"]["available"] is True
    print(
        f"[2] Health & Catalog OK: db_backend={health['db_backend']}, "
        f"gemini_configured={health['gemini_configured']}, "
        f"archetypes={[a['id'] for a in cat['archetypes']]}"
    )

    # 3. Upload OpenBIM IFC4 model
    sample_ifc = Path("samples/lahore_plaza_3f.ifc")
    with sample_ifc.open("rb") as fh:
        r_up = client.post(
            "/api/upload-ifc",
            files={"file": ("lahore_plaza_3f.ifc", fh, "application/octet-stream")},
        )
    assert r_up.status_code == 200, f"POST /api/upload-ifc failed: {r_up.text}"
    up = r_up.json()
    assert up["building_spec"]["soft_story_factor"] < 1.0
    assert up["metadata"]["column_count"] == 18
    uploaded_path = Path(up["ifc_path"])
    print(
        f"[3] POST /api/upload-ifc OK: path={up['ifc_path']}, "
        f"soft_story_factor={up['building_spec']['soft_story_factor']}"
    )

    # Reject non-IFC upload cleanly
    r_bad = client.post(
        "/api/upload-ifc",
        files={"file": ("invalid.txt", b"not an ifc", "text/plain")},
    )
    assert r_bad.status_code == 400

    # 4. Deterministic Quick Physics Compare (baseline + retrofit)
    r_quick = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "ifc",
            "source_id_or_path": up["ifc_path"],
            "ground_motion_id": "muzaffarabad_2005_z4",
        },
    )
    assert (
        r_quick.status_code == 200
    ), f"POST /api/simulate/quick failed: {r_quick.text}"
    qdata = r_quick.json()
    base_id = qdata["baseline_run_id"]
    ret_id = qdata["retrofit_run_id"]
    base_summary = qdata["runs"][0]["summary"]
    ret_summary = qdata["runs"][1]["summary"]
    assert base_summary["passes_code"] is False
    assert ret_summary["passes_code"] is True
    assert ret_summary["max_drift_pct"] <= 2.0
    print(
        f"[4] POST /api/simulate/quick OK: session={qdata['session_id']}, "
        f"baseline={base_summary['max_drift_pct']:.2f}% (pass={base_summary['passes_code']}), "
        f"retrofit={ret_summary['max_drift_pct']:.2f}% (pass={ret_summary['passes_code']})"
    )

    # 5. Full 3D telemetry retrieval + explicit brace member verification
    base_run_payload = client.get(f"/api/runs/{base_id}")
    assert base_run_payload.status_code == 200
    base_data = base_run_payload.json()
    assert len(base_data["telemetry"]["frames"]) > 100
    assert (
        sum(1 for m in base_data["telemetry"]["members"] if m["kind"] == "brace") == 0
    )

    ret_run_payload = client.get(f"/api/runs/{ret_id}")
    assert ret_run_payload.status_code == 200
    ret_data = ret_run_payload.json()
    frames = ret_data["telemetry"]["frames"]
    assert len(frames) > 100, f"Expected >100 3D frames for {ret_id}, got {len(frames)}"
    ret_nodes = {n["id"] for n in ret_data["telemetry"]["nodes"]}
    ret_braces = [m for m in ret_data["telemetry"]["members"] if m["kind"] == "brace"]
    brace_count = len(ret_braces)
    assert (
        brace_count > 0
    ), f"Expected kind=='brace' members in retrofitted telemetry, got {brace_count}"
    assert all(b["i"] in ret_nodes and b["j"] in ret_nodes for b in ret_braces)
    print(
        f"[5] GET /api/runs/{ret_id} OK: {len(frames)} Three.js frames, {brace_count} steel braces verified"
    )

    # 6. SQLite session persistence check (API + fresh RunStore reload from disk)
    r_sess = client.get("/api/sessions")
    assert r_sess.status_code == 200
    sess_ids = [s["session_id"] for s in r_sess.json()["sessions"]]
    assert qdata["session_id"] in sess_ids

    r_detail = client.get(f"/api/sessions/{qdata['session_id']}")
    assert r_detail.status_code == 200
    detail_json = r_detail.json()
    assert len(detail_json["runs"]) >= 2
    assert detail_json.get("pareto") and detail_json["pareto"].get("winners")
    assert any(r.get("dampers") or r.get("jackets") for r in detail_json["runs"])

    reloaded_store = RunStore("data/seismicguard.db")
    assert reloaded_store.get_run(base_id) is not None
    assert reloaded_store.get_run(ret_id) is not None
    print(
        f"[6] GET /api/sessions + SQLite persistence OK: "
        f"{len(sess_ids)} session(s) persisted in data/seismicguard.db"
    )

    # Clean up temporary upload created by this test
    uploaded_path.unlink(missing_ok=True)
    print("\nALL STEP 5 FASTAPI, SQLITE, AND 3D TELEMETRY ASSERTIONS PASSED")


def test_api() -> None:
    main()


if __name__ == "__main__":
    main()
