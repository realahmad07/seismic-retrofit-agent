"""Comprehensive verification suite for Platform API, Auth/RBAC, Job Queue, Persistent ADK Sessions, MCP, and Unified Routes."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from google.adk.events import Event
from google.genai import types

from agent.store import RunStore, SQLiteADKSessionService
from app import app
from engine.job_queue import JobQueue
from mcp_server import handle_mcp_request, list_mcp_tools

BASE_DIR = Path(__file__).resolve().parent.parent


def test_1_persistent_sqlite_adk_session_service_across_restarts(tmp_path: Path) -> None:
    """Verify SQLiteADKSessionService persists state and events across fresh store instances."""
    db_file = str(tmp_path / "adk_persist.db")

    async def _run() -> None:
        svc1 = SQLiteADKSessionService(RunStore(db_path=db_file))
        sess = await svc1.create_session(
            app_name="seismicguard_adk",
            user_id="eng_1",
            session_id="persist_sess_01",
            state={"building_id": "lahore_soft_story_3f", "user:preferred_province": "Punjab"},
        )
        assert sess.id == "persist_sess_01"
        assert sess.state["building_id"] == "lahore_soft_story_3f"

        ev = Event(
            author="user",
            content=types.Content(
                role="user",
                parts=[types.Part.from_text(text="Optimize Story 1 soft story retrofit")],
            ),
        )
        await svc1.append_event(sess, ev)

        # Simulate full process restart with brand new RunStore + SessionService
        svc2 = SQLiteADKSessionService(RunStore(db_path=db_file))
        reloaded = await svc2.get_session(
            app_name="seismicguard_adk",
            user_id="eng_1",
            session_id="persist_sess_01",
        )
        assert reloaded is not None
        assert reloaded.state["building_id"] == "lahore_soft_story_3f"
        assert reloaded.state["user:preferred_province"] == "Punjab"
        assert len(reloaded.events) == 1
        assert "Optimize Story 1" in reloaded.events[0].content.parts[0].text

        listing = await svc2.list_sessions(app_name="seismicguard_adk", user_id="eng_1")
        assert any(s.id == "persist_sess_01" for s in listing.sessions)
        assert (await svc2.get_user_state(app_name="seismicguard_adk", user_id="eng_1"))["preferred_province"] == "Punjab"

        await svc2.delete_session(app_name="seismicguard_adk", user_id="eng_1", session_id="persist_sess_01")
        assert await svc2.get_session(app_name="seismicguard_adk", user_id="eng_1", session_id="persist_sess_01") is None

    asyncio.run(_run())


def test_2_sqlite_job_queue_lifecycle_progress_cancel_and_restart(tmp_path: Path) -> None:
    """Verify persistent JobQueue: submit, live progress, completion, cancellation, and reload from SQLite."""
    db_file = str(tmp_path / "jobs.db")
    q1 = JobQueue(RunStore(db_path=db_file), max_workers=2)

    def _fast_handler(payload, store, progress, is_cancelled):
        progress(40.0, "Halfway")
        time.sleep(0.05)
        progress(85.0, "Almost done")
        return {"echo": payload.get("val"), "ok": True}

    def _slow_handler(payload, store, progress, is_cancelled):
        for step in range(30):
            if is_cancelled():
                raise InterruptedError("Cancelled during step")
            progress(float(step * 3), f"Step {step}")
            time.sleep(0.05)
        return {"finished": True}

    q1.register_handler("test_fast", _fast_handler)
    q1.register_handler("test_slow", _slow_handler)

    jid = q1.submit_job("test_fast", {"val": 42}, owner_id="usr_test")
    done = q1.wait_for_job(jid, timeout_s=5.0)
    assert done is not None
    assert done["status"] == "COMPLETED"
    assert done["progress_pct"] == 100.0
    assert done["result"] == {"echo": 42, "ok": True}

    # Verify persistence across restart
    q2 = JobQueue(RunStore(db_path=db_file), max_workers=1)
    reloaded = q2.get_job(jid)
    assert reloaded is not None
    assert reloaded["status"] == "COMPLETED"
    assert reloaded["result"]["echo"] == 42

    # Verify cancellation
    jid_cancel = q1.submit_job("test_slow", {}, owner_id="usr_test")
    time.sleep(0.05)
    cancelled = q1.cancel_job(jid_cancel)
    assert cancelled is not None
    assert cancelled["status"] == "CANCELLED"


def test_3_auth_rbac_versions_diff_and_pec_signoff() -> None:
    """Verify JWT registration/login, RBAC 403 enforcement, version history + diff, and PEC SHA-256 sign-off."""
    client = TestClient(app)
    uid = uuid4().hex[:8]
    eng_email = f"eng_{uid}@seismicguard.pk"
    rev_email = f"rev_{uid}@seismicguard.pk"

    # Register Engineer & Reviewer
    r_eng = client.post(
        "/api/auth/register",
        json={
            "email": eng_email,
            "password": "secret123",
            "full_name": "Engr. Bilal Ahmed",
            "role": "engineer",
            "pec_license": "PEC-CIVIL-90011",
        },
    )
    assert r_eng.status_code == 200, r_eng.text
    eng_tok = r_eng.json()["token"]
    assert r_eng.json()["user"]["role"] == "engineer"

    r_rev = client.post(
        "/api/auth/register",
        json={
            "email": rev_email,
            "password": "secret123",
            "full_name": "Dr. Salman Qureshi, PE",
            "role": "reviewer",
            "pec_license": "PEC-STRUCT-77889",
        },
    )
    assert r_rev.status_code == 200, r_rev.text
    rev_tok = r_rev.json()["token"]

    # Verify login & /api/auth/me
    r_login = client.post("/api/auth/login", json={"email": eng_email, "password": "secret123"})
    assert r_login.status_code == 200
    assert r_login.json()["token_type"] == "bearer"

    r_me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {eng_tok}"})
    assert r_me.status_code == 200
    assert r_me.json()["authenticated"] is True
    assert r_me.json()["user"]["email"] == eng_email

    # Create a quick session so we have baseline + retrofit runs
    sess_id = f"plat_{uid}"
    r_q = client.post(
        "/api/simulate/quick",
        json={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "session_id": sess_id,
        },
    )
    assert r_q.status_code == 200, r_q.text
    qdata = r_q.json()
    base_id = qdata["baseline_run_id"]
    ret_id = qdata["retrofit_run_id"]

    # Create v1 (baseline) and v2 (retrofit) + diff
    r_v1 = client.post(
        f"/api/sessions/{sess_id}/versions",
        json={"run_id": base_id, "label": "v1 Baseline"},
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert r_v1.status_code == 200, r_v1.text
    v1_id = r_v1.json()["version"]["version_id"]

    r_v2 = client.post(
        f"/api/sessions/{sess_id}/versions",
        json={"run_id": ret_id, "label": "v2 Steel Bracing"},
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert r_v2.status_code == 200, r_v2.text
    v2_id = r_v2.json()["version"]["version_id"]

    r_diff = client.get(f"/api/sessions/{sess_id}/versions/diff", params={"v1": v1_id, "v2": v2_id})
    assert r_diff.status_code == 200, r_diff.text
    diff = r_diff.json()
    assert diff["metrics_diff"]["max_drift_pct_delta"] < 0.0
    assert diff["metrics_diff"]["passes_code_changed"] is True

    # Submit for review
    r_sub = client.post(
        f"/api/sessions/{sess_id}/submit-review",
        json={"run_id": ret_id, "version_id": v2_id, "comments": "Ready for PEC review"},
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert r_sub.status_code == 200, r_sub.text
    assert r_sub.json()["status"] == "PENDING_REVIEW"

    # Engineer MUST be forbidden (403) from approving
    r_forbid = client.post(
        f"/api/sessions/{sess_id}/approve",
        json={"run_id": ret_id, "decision": "APPROVED", "pec_license": "PEC-CIVIL-90011"},
        headers={"Authorization": f"Bearer {eng_tok}"},
    )
    assert r_forbid.status_code == 403

    # Reviewer MUST succeed and return cryptographic SHA-256 signature stamp
    r_app = client.post(
        f"/api/sessions/{sess_id}/approve",
        json={"run_id": ret_id, "decision": "APPROVED", "comments": "Compliant with BCP-2021"},
        headers={"Authorization": f"Bearer {rev_tok}"},
    )
    assert r_app.status_code == 200, r_app.text
    app_data = r_app.json()
    assert app_data["status"] == "APPROVED"
    assert app_data["approval"]["pec_license"] == "PEC-STRUCT-77889"
    assert len(app_data["approval"]["signature_sha256"]) == 64

    # Check expanded retrofit & SSI + Urdu copilot on the same session
    r_exp = client.post(
        f"/api/sessions/{sess_id}/simulate-custom",
        json={
            "frp_wraps": [{"story": 1, "layers": 2, "fiber_type": "CFRP"}],
            "footing_enlargements": [{"story": 1}],
            "ssi_enabled": True,
            "shear_checks_enabled": True,
            "label": "CFRP + Footing SSI",
        },
    )
    assert r_exp.status_code == 200, r_exp.text
    exp_sum = r_exp.json()["run"]["summary"]
    assert exp_sum["ssi_enabled"] is True
    assert exp_sum["ssi_period_elongation_ratio"] >= 1.0

    r_ur = client.post(
        f"/api/sessions/{sess_id}/copilot",
        json={
            "message": "Explain current drift status",
            "active_run_id": ret_id,
            "language": "ur",
            "response_instruction": "Respond concisely in Urdu",
        },
    )
    assert r_ur.status_code == 200, r_ur.text
    ur_data = r_ur.json()
    assert ur_data["language"] == "ur"
    assert ur_data["reply"] == ur_data["reply_text"]
    assert ur_data["mode"] == ur_data["copilot_mode"]
    assert "اردو" in ur_data["reply_text"] or len(ur_data["reply_text"]) > 10

    # OOB new retrofit specs (e.g. BRB story=9 on 3F) MUST return HTTP 400, not 500
    r_oob_brb = client.post(
        f"/api/sessions/{sess_id}/simulate-custom",
        json={"brbs": [{"story": 9, "axis": "X", "bay_index": 0, "grid_line": 0}]},
    )
    assert r_oob_brb.status_code == 400, r_oob_brb.text

    r_oob_frp = client.post(
        f"/api/sessions/{sess_id}/simulate-custom",
        json={"frp_wraps": [{"story": 9, "layers": 2, "fiber_type": "CFRP"}]},
    )
    assert r_oob_frp.status_code == 400, r_oob_frp.text


def test_4_mcp_http_and_stdio_protocol() -> None:
    """Verify MCP JSON-RPC 2.0 over HTTP (/api/mcp) and stdio subprocess (mcp_server.py)."""
    client = TestClient(app)

    # HTTP initialize + tools/list
    r_init = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r_init.status_code == 200
    assert r_init.json()["result"]["serverInfo"]["name"] == "seismicguard-mcp"

    r_list = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert r_list.status_code == 200
    tools = r_list.json()["result"]["tools"]
    names = {t["name"] for t in tools}
    expected = {
        "simulate_building",
        "select_ground_motion_suite",
        "run_uncertainty_analysis",
        "optimize_retrofit",
        "query_building_codes",
        "evaluate_fema_p58_losses",
        "generate_pakistani_boq",
        "atc20_safety_tag",
        "calibrate_shm_model",
    }
    assert expected.issubset(names)

    # HTTP tools/call -> real OpenSeesPy simulation + Code RAG
    r_sim = client.post(
        "/api/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "simulate_building",
                "arguments": {
                    "archetype_id": "kashmir_masonry_2f",
                    "ground_motion_id": "muzaffarabad_2005_z4",
                },
            },
        },
    )
    assert r_sim.status_code == 200
    sim_res = r_sim.json()["result"]
    assert sim_res["isError"] is False
    assert sim_res["structuredContent"]["converged"] is True
    assert sim_res["structuredContent"]["max_drift_pct"] > 0.0

    # Stdio JSON-RPC roundtrip
    stdio_in = (
        json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/list", "params": {}})
        + "\n"
        + json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 11,
                "method": "tools/call",
                "params": {"name": "query_building_codes", "arguments": {"query": "soft story 1629.5.3", "top_k": 3}},
            }
        )
        + "\n"
    )
    proc = subprocess.run(
        [sys.executable, str(BASE_DIR / "mcp_server.py")],
        input=stdio_in,
        text=True,
        capture_output=True,
        cwd=str(BASE_DIR),
        timeout=30,
        check=True,
    )
    lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert len(lines) == 2
    assert len(lines[0]["result"]["tools"]) >= 9
    assert lines[1]["result"]["isError"] is False
    assert lines[1]["result"]["structuredContent"]["count"] >= 1


def test_5_unified_advanced_rest_endpoints_and_jobs_api() -> None:
    """Verify all new /api/* endpoints for Hazard Suite, UQ, NSGA-II, Code RAG, Losses, ATC-20, SHM, PK BOQ, and Jobs."""
    client = TestClient(app)

    # Code RAG search
    r_code = client.get("/api/codes/search", params={"q": "story drift limit 1630.10", "top_k": 4})
    assert r_code.status_code == 200, r_code.text
    assert r_code.json()["count"] >= 1

    # Hazard Suite (selection mode for fast check + evaluation mode)
    r_suite = client.post(
        "/api/hazard/suite",
        json={"archetype_id": "kashmir_masonry_2f", "city_id": "islamabad", "n_records": 7, "evaluate": False},
    )
    assert r_suite.status_code == 200, r_suite.text
    assert r_suite.json()["meets_90pct_rule"] is True

    # UQ LHS run with Site Class A normalization + valid n_samples up to 200 schema check
    r_uq = client.post(
        "/api/uq/run",
        json={"archetype_id": "kashmir_masonry_2f", "n_samples": 4, "site_class": "A", "seed": 42},
    )
    assert r_uq.status_code == 200, r_uq.text
    uq = r_uq.json()
    assert uq["p16_drift_pct"] <= uq["p50_drift_pct"] <= uq["p84_drift_pct"]
    assert "percentiles" in uq and "tornado" in uq

    # Verify Site Class A accepted across optimizer, losses, and SHM
    r_loss_a = client.post(
        "/api/losses/fema-p58",
        json={"archetype_id": "kashmir_masonry_2f", "site_class": "A", "occupancy_type": "school"},
    )
    assert r_loss_a.status_code == 200, r_loss_a.text
    r_shm_a = client.post(
        "/api/shm/calibrate",
        json={"archetype_id": "kashmir_masonry_2f", "site_class": "A", "target_T1_s": 0.30},
    )
    assert r_shm_a.status_code == 200, r_shm_a.text

    # Verify UQRunRequest allows n_samples up to 200 (matching #lab-uq-n max=200)
    from api.advanced_routes import UQRunRequest
    assert UQRunRequest(n_samples=200).n_samples == 200

    # NSGA-II Optimizer
    r_opt = client.post(
        "/api/optimize/nsga2",
        json={"archetype_id": "kashmir_masonry_2f", "pop_size": 4, "generations": 1, "seed": 42},
    )
    assert r_opt.status_code == 200, r_opt.text
    assert len(r_opt.json()["pareto_solutions"]) >= 1

    # FEMA P-58 + REDi Losses
    r_loss = client.post(
        "/api/losses/fema-p58",
        json={"archetype_id": "kashmir_masonry_2f", "occupancy_type": "school"},
    )
    assert r_loss.status_code == 200, r_loss.text
    assert r_loss.json()["baseline"]["expected_repair_cost_pkr"] > 0

    # ATC-20 Safety Tag + Prioritize
    r_atc = client.post(
        "/api/post-eq/atc20",
        json={"damage_observations": {"crack_width_mm": 6.5, "rebar_buckling": True, "residual_drift_pct": 2.4}},
    )
    assert r_atc.status_code == 200, r_atc.text
    assert r_atc.json()["tag_color"] == "RED"

    r_prio = client.post("/api/post-eq/prioritize", json={"epicenter_pga_g": 0.4})
    assert r_prio.status_code == 200, r_prio.text
    assert len(r_prio.json()["prioritized_buildings"]) >= 1

    # SHM Sample + Calibrate
    r_shm_s = client.get("/api/shm/sample", params={"true_f1_hz": 2.5, "duration_s": 10.0})
    assert r_shm_s.status_code == 200, r_shm_s.text
    assert "csv_text" in r_shm_s.json()

    r_shm_c = client.post(
        "/api/shm/calibrate",
        json={"archetype_id": "kashmir_masonry_2f", "target_T1_s": 0.30},
    )
    assert r_shm_c.status_code == 200, r_shm_c.text
    assert r_shm_c.json()["converged"] is True

    # Pakistani Provincial CSR BOQ
    r_boq = client.post(
        "/api/boq/pakistani",
        json={
            "archetype_id": "lahore_soft_story_3f",
            "province": "Punjab",
            "retrofit_plan": {
                "frp_wraps": [{"story": 1, "layers": 2, "fiber_type": "CFRP"}],
                "footing_enlargements": [{"story": 1}],
            },
        },
    )
    assert r_boq.status_code == 200, r_boq.text
    assert r_boq.json()["summary"]["grand_total_pkr"] > 0

    # Background Job Queue HTTP endpoints
    r_job = client.post(
        "/api/jobs",
        json={
            "job_type": "record_suite",
            "payload": {"archetype_id": "kashmir_masonry_2f", "city_id": "islamabad", "n_records": 7, "evaluate": False},
        },
    )
    assert r_job.status_code == 200, r_job.text
    job_id = r_job.json()["job_id"]

    # Poll until completed
    deadline = time.monotonic() + 15.0
    final_job = None
    while time.monotonic() < deadline:
        poll = client.get(f"/api/jobs/{job_id}")
        assert poll.status_code == 200
        final_job = poll.json()
        if final_job["status"] in ("COMPLETED", "FAILED"):
            break
        time.sleep(0.1)
    assert final_job is not None and final_job["status"] == "COMPLETED", final_job
    assert final_job["result"]["meets_90pct_rule"] is True

    r_jlist = client.get("/api/jobs")
    assert r_jlist.status_code == 200
    assert any(j["job_id"] == job_id for j in r_jlist.json()["jobs"])

    # CI workflow file sanity check
    ci_path = BASE_DIR / ".github" / "workflows" / "ci.yml"
    assert ci_path.is_file()
    ci_text = ci_path.read_text(encoding="utf-8")
    assert "pytest" in ci_text and "node --check" in ci_text and "mcp_server.py" in ci_text
    assert "python test_engine.py" in ci_text and "python test_ifc.py" in ci_text
