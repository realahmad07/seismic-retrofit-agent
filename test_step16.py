"""Deterministic verification suite for Step 16: City Map Cleanup, ADK ParallelAgent, Episodic Memory & Infeasibility Negotiation."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from fastapi.testclient import TestClient

from app import app

BASE_DIR = Path(__file__).resolve().parent


def _parse_sse_events(raw_text: str) -> list[dict]:
    events: list[dict] = []
    for line in raw_text.splitlines():
        if line.startswith("data: "):
            try:
                events.append(json.loads(line[6:]))
            except Exception:
                pass
    return events


def test_1_city_map_cleanup_and_irregular_tier2_preserved() -> None:
    assert not (BASE_DIR / "static" / "city_map.js").exists()
    assert not (BASE_DIR / "engine" / "city_map.py").exists()

    client = TestClient(app)
    r_idx = client.get("/")
    assert r_idx.status_code == 200
    assert "Building Audit" in r_idx.text
    assert "District Triage" in r_idx.text
    assert "city_map.js" not in r_idx.text
    assert "City Map (Tier 1)" not in r_idx.text


def test_2_parallel_3_specialist_tournament_and_memory() -> None:
    client = TestClient(app)

    # Session 1: Parallel 3-Specialist Tournament
    r_s1 = client.get(
        "/api/agent/stream",
        params={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "E",
        },
    )
    assert r_s1.status_code == 200
    evs1 = _parse_sse_events(r_s1.text)
    ev_types1 = [e.get("event") for e in evs1]
    assert "tournament_start" in ev_types1
    spec_evs = [e for e in evs1 if e.get("event") == "specialist_result"]
    assert len(spec_evs) == 3
    tags = {e.get("specialist_tag") for e in spec_evs}
    assert tags == {"COST_HAWK", "OPEN_BAY", "RESILIENCE"}

    print("\n=== Step 16: 3-Specialist Parallel Tournament ===")
    print(f"{'Specialist':<14} {'Drift (%)':<11} {'Cost ($)':<12} {'Passes'}")
    for e in spec_evs:
        print(
            f"{e['specialist_tag']:<14} {e['max_drift_pct']:<11.3f} "
            f"${e['cost_usd']:<11,.2f} {e['passes_code']}"
        )

    # Assert Session 1 recorded a verified lesson in GET /api/memory
    r_mem = client.get("/api/memory")
    assert r_mem.status_code == 200
    mem_data = r_mem.json()
    assert mem_data["count"] >= 1

    # Session 2: Same structural class should trigger memory_hit with similarity >= 0.70
    r_s2 = client.get(
        "/api/agent/stream",
        params={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "E",
        },
    )
    assert r_s2.status_code == 200
    evs2 = _parse_sse_events(r_s2.text)
    mem_hits = [e for e in evs2 if e.get("event") == "memory_hit"]
    assert len(mem_hits) >= 1
    assert mem_hits[0]["memory_hits"] >= 1
    assert mem_hits[0]["lessons"][0]["similarity_score"] >= 0.70


def test_3_proactive_infeasibility_and_negotiation() -> None:
    client = TestClient(app)
    r_inf = client.get(
        "/api/agent/stream",
        params={
            "source_type": "archetype",
            "source_id_or_path": "lahore_soft_story_3f",
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "E",
            "max_budget_usd": 1800,
            "forbid_story1_braces": True,
            "target_drift_pct": 1.0,
        },
    )
    assert r_inf.status_code == 200
    evs = _parse_sse_events(r_inf.text)
    neg_evs = [e for e in evs if e.get("event") == "infeasibility_negotiation"]
    assert len(neg_evs) == 1
    neg = neg_evs[0]
    assert neg["infeasible"] is True
    assert len(neg["options"]) == 3

    session_id = neg["session_id"]
    opt_open = neg["options"][1]
    r_neg = client.post(
        f"/api/sessions/{session_id}/negotiate",
        json={
            "option_id": opt_open["id"],
            "relaxed_constraints": opt_open["relaxed_constraints"],
            "recommended_run_id": opt_open["recommended_run_id"],
        },
    )
    assert r_neg.status_code == 200, r_neg.text
    neg_res = r_neg.json()
    assert neg_res["status"] == "negotiated"
    assert neg_res["active_run_id"]


def test_4_js_syntax_and_css_guardrails() -> None:
    css = (BASE_DIR / "static" / "styles.css").read_text(encoding="utf-8")
    assert "border-radius: 9999px" not in css
    assert "border-radius:9999px" not in css

    if shutil.which("node"):
        proc = subprocess.run(
            ["node", "--check", str(BASE_DIR / "static" / "app.js")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"node --check app.js failed: {proc.stderr}"
