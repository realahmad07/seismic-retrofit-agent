"""Step 4 Verification: Deterministic ADK tool test (Part A) and live Gemini ADK stream test (Part B)."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv

from agent.seismic_agent import create_seismic_agent, run_retrofit_session_stream
from agent.store import run_store
from agent.tools import (
    get_optimization_leaderboard,
    inspect_structure,
    run_baseline_simulation,
    test_retrofit_design as _test_retrofit_design,
)
from engine.ifc_generator import generate_sample_ifc


@dataclass
class _MockSession:
    id: str


@dataclass
class _MockToolContext:
    session: _MockSession
    state: dict[str, Any] = field(default_factory=dict)


def run_part_a_deterministic() -> None:
    """Exercise all 4 ADK tools deterministically with zero API cost and verify RunStore + token guardrail."""
    print("=== PART A: Deterministic ADK Tool & RunStore Verification ===")
    ifc_path = "samples/lahore_plaza_3f.ifc"
    if not Path(ifc_path).is_file():
        generate_sample_ifc(ifc_path)

    session_id = f"part_a_{uuid4().hex[:8]}"
    ctx = _MockToolContext(
        session=_MockSession(id=session_id), state={"session_id": session_id}
    )

    # Verify create_seismic_agent constructs without output_schema
    agent = create_seismic_agent()
    assert (
        agent.output_schema is None
    ), "output_schema must remain None to keep ADK tool calling enabled"

    # 1. inspect_structure
    inspect_res = inspect_structure("ifc", ifc_path, "muzaffarabad_2005_z4", ctx)
    assert "error" not in inspect_res, f"inspect_structure failed: {inspect_res}"
    assert (
        len(json.dumps(inspect_res)) < 2048
    ), "inspect_structure payload exceeded 2 KB token guardrail"
    print(
        f"[1] inspect_structure: bays=({len(inspect_res['x_bays_m'])}x{len(inspect_res['y_bays_m'])}), "
        f"stories={len(inspect_res['story_heights_m'])}, soft_story={inspect_res['soft_story_factor']}"
    )

    # 2. run_baseline_simulation
    base_res = run_baseline_simulation(ctx)
    assert "error" not in base_res, f"run_baseline_simulation failed: {base_res}"
    assert (
        len(json.dumps(base_res)) < 2048
    ), "run_baseline_simulation payload exceeded 2 KB token guardrail"
    assert base_res["converged"] is True and base_res["passes_code"] is False
    print(
        f"[2] run_baseline_simulation ({base_res['run_id']}): "
        f"drift={base_res['max_drift_pct']:.2f}%, hinges={base_res['plastic_hinges_total']}, "
        f"passes={base_res['passes_code']}"
    )

    # 3. Bounds validation test (must return structured error, not raise)
    bad_braces = json.dumps(
        [
            {
                "story": 99,
                "axis": "X",
                "bay_index": 0,
                "grid_line": 0,
                "pattern": "X_BRACE",
                "area_cm2": 30.0,
            }
        ]
    )
    bad_res = _test_retrofit_design(bad_braces, "Invalid story bounds check", ctx)
    assert "error" in bad_res and "valid_bounds" in bad_res

    # 4. Iteration 1: Story 1 symmetric X-braces (area 30 cm^2) -> triggers Story 2 hinge migration
    iter1_braces = json.dumps(
        [
            {
                "story": 1,
                "axis": "X",
                "bay_index": 0,
                "grid_line": 0,
                "pattern": "X_BRACE",
                "area_cm2": 30.0,
            },
            {
                "story": 1,
                "axis": "X",
                "bay_index": 0,
                "grid_line": 1,
                "pattern": "X_BRACE",
                "area_cm2": 30.0,
            },
        ]
    )
    iter1_res = _test_retrofit_design(
        iter1_braces,
        "Symmetric Story 1 X-braces on X-axis perimeter grid lines to eliminate soft story.",
        ctx,
    )
    assert "error" not in iter1_res, f"Iteration 1 failed: {iter1_res}"
    assert (
        len(json.dumps(iter1_res)) < 2048
    ), "test_retrofit_design payload exceeded 2 KB token guardrail"
    assert (
        iter1_res["hinge_migration_warning"] is True
    ), "Expected hinge migration warning on unbraced upper stories"
    print(
        f"[3] test_retrofit_design iter 1 ({iter1_res['run_id']}): "
        f"drift={iter1_res['max_drift_pct']:.2f}%, migration_warning={iter1_res['hinge_migration_warning']}, "
        f"cost=${iter1_res['estimated_retrofit_cost_usd']:,.2f}, passes={iter1_res['passes_code']}"
    )

    # 5. Iteration 2: Multi-story continuous DIAGONAL braces (Stories 1..3, area 25 cm^2)
    iter2_braces = json.dumps(
        [
            {
                "story": s,
                "axis": "X",
                "bay_index": 0,
                "grid_line": g,
                "pattern": "DIAGONAL",
                "area_cm2": 25.0,
            }
            for s in (1, 2, 3)
            for g in (0, 1)
        ]
    )
    iter2_res = _test_retrofit_design(
        iter2_braces,
        "Continuous symmetric DIAGONAL braces across Stories 1-3 (25 cm^2) to resolve upper-story migration.",
        ctx,
    )
    assert "error" not in iter2_res, f"Iteration 2 failed: {iter2_res}"
    assert (
        len(json.dumps(iter2_res)) < 2048
    ), "test_retrofit_design payload exceeded 2 KB token guardrail"
    assert iter2_res["passes_code"] is True and iter2_res["max_drift_pct"] <= 2.0
    print(
        f"[4] test_retrofit_design iter 2 ({iter2_res['run_id']}): "
        f"drift={iter2_res['max_drift_pct']:.2f}%, migration_warning={iter2_res['hinge_migration_warning']}, "
        f"cost=${iter2_res['estimated_retrofit_cost_usd']:,.2f}, passes={iter2_res['passes_code']}"
    )

    # 6. Iteration 3: Cost-optimized multi-story DIAGONAL braces (area 18 cm^2)
    iter3_braces = json.dumps(
        [
            {
                "story": s,
                "axis": "X",
                "bay_index": 0,
                "grid_line": g,
                "pattern": "DIAGONAL",
                "area_cm2": 18.0,
            }
            for s in (1, 2, 3)
            for g in (0, 1)
        ]
    )
    iter3_res = _test_retrofit_design(
        iter3_braces,
        "Reduce continuous DIAGONAL brace section to 18 cm^2 to minimize steel cost while maintaining compliance.",
        ctx,
    )
    assert "error" not in iter3_res, f"Iteration 3 failed: {iter3_res}"
    assert (
        len(json.dumps(iter3_res)) < 2048
    ), "test_retrofit_design payload exceeded 2 KB token guardrail"
    print(
        f"[5] test_retrofit_design iter 3 ({iter3_res['run_id']}): "
        f"drift={iter3_res['max_drift_pct']:.2f}%, migration_warning={iter3_res['hinge_migration_warning']}, "
        f"cost=${iter3_res['estimated_retrofit_cost_usd']:,.2f}, passes={iter3_res['passes_code']}"
    )

    # 7. Leaderboard & RunStore full telemetry retrieval verification
    lb = get_optimization_leaderboard(ctx)
    assert len(json.dumps(lb)) < 4096, "leaderboard payload unexpectedly large"
    assert lb["total_runs"] == 4
    assert lb["best_passing_run_id"] is not None
    print(
        f"[6] get_optimization_leaderboard: total_runs={lb['total_runs']}, "
        f"best_passing_run_id={lb['best_passing_run_id']}, "
        f"best_drift={lb['best_passing_summary']['max_drift_pct']:.2f}%, "
        f"best_cost=${lb['best_passing_summary']['estimated_retrofit_cost_usd']:,.2f}"
    )

    for entry in lb["leaderboard"]:
        stored = run_store.get_run(entry["run_id"])
        assert stored is not None, f"Missing RunStore entry for {entry['run_id']}"
        frames = stored["telemetry"]["frames"]
        assert len(frames) > 100, f"Expected > 100 Three.js frames, got {len(frames)}"

    print(
        "PART A PASSED: All 4 ADK tools, RunStore telemetry (>100 frames), and <2KB token guardrails verified.\n"
    )


async def run_part_b_live() -> None:
    """Run live Google ADK LlmAgent session when GOOGLE_API_KEY or GEMINI_API_KEY is configured."""
    print("=== PART B: Live Google ADK Autonomous Agent Stream ===")
    best_run_id = None
    runs_summary: list[dict[str, Any]] = []

    async for ev in run_retrofit_session_stream(
        source_type="ifc",
        source_id_or_path="samples/lahore_plaza_3f.ifc",
        ground_motion_id="muzaffarabad_2005_z4",
    ):
        etype = ev["type"]
        if etype == "tool_call":
            print(f"[TOOL CALL] {ev['name']}({json.dumps(ev['args'])})")
        elif etype == "tool_result":
            res = ev["result"]
            if "max_drift_pct" in res:
                print(
                    f"[TOOL RESULT] {ev['name']} -> run_id={ev['run_id']} "
                    f"drift={res['max_drift_pct']}% cost=${res.get('estimated_retrofit_cost_usd', 0.0)} "
                    f"passes={res.get('passes_code')}"
                )
            else:
                print(f"[TOOL RESULT] {ev['name']} -> keys={list(res.keys())}")
        elif etype == "agent_thought":
            print(f"[AGENT THOUGHT] {ev['text']}")
        elif etype == "final_report":
            best_run_id = ev["best_run_id"]
            runs_summary = ev["runs_summary"]
            print("\n--- Final Verified Engineering Report ---")
            print(ev["text"])

    assert (
        best_run_id is not None
    ), "Live agent did not discover any passing BCP-2021 retrofit"
    passing_runs = [r for r in runs_summary if r["summary"].get("passes_code") is True]
    assert passing_runs, "Expected at least one passing BCP-2021 run"
    assert any(r["summary"]["max_drift_pct"] <= 2.0 for r in passing_runs)
    print(f"PART B PASSED: Autonomous agent discovered winning run {best_run_id}.")


def main() -> None:
    load_dotenv()
    run_part_a_deterministic()

    api_key = (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    if api_key and api_key != "your_gemini_api_key_here":
        asyncio.run(run_part_b_live())
    else:
        print(
            "=== PART B: Skipped (no GOOGLE_API_KEY or GEMINI_API_KEY set in .env or environment) ==="
        )


if __name__ == "__main__":
    main()
