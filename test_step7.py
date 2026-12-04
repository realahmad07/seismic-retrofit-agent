"""Step 7 Verification: 4-Agent Adversarial ADK Pipeline, Constraints, Red-Team Stress Test, and Pareto Frontier."""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from dotenv import load_dotenv
from google.adk.agents import LlmAgent, LoopAgent, SequentialAgent

from agent.seismic_agent import create_adversarial_pipeline, run_retrofit_session_stream
from agent.store import run_store
from agent.tools import (
    get_pareto_frontier,
    inspect_structure,
    run_baseline_simulation,
    run_red_team_stress_test,
    submit_red_team_verdict,
    test_multi_tech_retrofit as tool_test_multi_tech_retrofit,
)
from engine.schemas import RetrofitConstraints


@dataclass
class _MockActions:
    escalate: bool = False


@dataclass
class _MockSession:
    id: str


@dataclass
class _MockToolContext:
    session: _MockSession
    state: dict[str, Any] = field(default_factory=dict)
    actions: _MockActions = field(default_factory=_MockActions)


def run_part_a_deterministic() -> None:
    """Deterministically verify constraints, multi-tech tools, Red-Team 90-deg catch, escalate, Pareto, and pipeline."""
    print("=== PART A: Deterministic Adversarial Multi-Agent Tooling Verification ===")
    session_id = f"step7_part_a_{uuid4().hex[:8]}"
    ctx = _MockToolContext(
        session=_MockSession(id=session_id), state={"session_id": session_id}
    )

    # 1. Inspect structure with open-ground-floor architectural constraint
    constraints = RetrofitConstraints(forbid_story1_braces=True, target_drift_pct=2.0)
    insp = inspect_structure(
        source_type="archetype",
        source_id_or_path="lahore_soft_story_3f",
        ground_motion_id="muzaffarabad_2005_z4",
        constraints_json=constraints.model_dump_json(),
        tool_context=ctx,
    )
    assert insp.get("status") == "loaded"
    assert insp["constraints"]["forbid_story1_braces"] is True
    print(
        f"[1] inspect_structure OK: {insp['building_id']}, constraints={insp['constraints']}"
    )

    # 2. Bi-directional baseline
    base = run_baseline_simulation(ctx)
    assert base["converged"] is True and base["passes_code"] is False
    print(
        f"[2] run_baseline_simulation ({base['run_id']}): drift={base['max_drift_pct']:.2f}%, "
        f"shear={base['peak_base_shear_kn']:.1f} kN, torsion={base['max_torsion_ratio']:.3f}"
    )

    # 3. Constraint guard: forbid_story1_braces=True MUST reject Story 1 braces
    s1_brace_attempt = json.dumps(
        [
            {
                "story": 1,
                "axis": "X",
                "bay_index": 0,
                "grid_line": 0,
                "pattern": "X_BRACE",
                "area_cm2": 30.0,
            }
        ]
    )
    viol = tool_test_multi_tech_retrofit(
        s1_brace_attempt, "[]", "[]", "Attempt Story 1 brace", ctx
    )
    assert (
        viol["status"] == "constraint_violation"
    ), f"Expected constraint_violation, got {viol}"
    print(f"[3] Constraint guard OK: {viol['status']} -> {viol['error']}")

    # 4. Run 1-axis-only braced design (X-axis braces only -> weak Y-axis) to verify Red-Team CATCHES 90-deg weakness
    ctx.state["constraints"] = RetrofitConstraints(
        forbid_story1_braces=False, target_drift_pct=2.0
    ).model_dump()
    x_only_braces = json.dumps(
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
    cand_x_only = tool_test_multi_tech_retrofit(
        x_only_braces, "[]", "[]", "X-axis-only diagonal braces (no Y bracing)", ctx
    )
    assert cand_x_only["passes_code"] is True
    rt_weak = run_red_team_stress_test(cand_x_only["run_id"], ctx)
    assert (
        rt_weak["red_team_passed"] is False
    ), f"Expected Red-Team to catch 90deg Y-axis weakness, got {rt_weak}"
    print(
        f"[4] Red-Team caught 1-axis weakness ({cand_x_only['run_id']}): "
        f"red_team_passed={rt_weak['red_team_passed']}, worst={rt_weak['worst_case_scenario']}, "
        f"reasons={rt_weak['failure_reasons']}"
    )

    # 5. Verify verdict rejection keeps escalate == False
    verdict_no = submit_red_team_verdict(
        False, "Add Y-axis damping/bracing to pass 90deg shaking.", ctx
    )
    assert verdict_no["escalated"] is False and ctx.actions.escalate is False

    # 6. Re-enable forbid_story1_braces=True and certify symmetric X+Y Open-Ground-Floor Jacket + Dampers + Upper Y Braces
    ctx.state["constraints"] = constraints.model_dump()
    s1_jacket = json.dumps([{"story": 1, "added_thickness_m": 0.12}])
    xy_dampers = json.dumps(
        [
            {
                "story": s,
                "axis": "X",
                "bay_index": 0,
                "grid_line": g,
                "pattern": "DIAGONAL",
                "damping_coeff_kns_m": 650.0,
            }
            for s in (1, 2)
            for g in (0, 1)
        ]
        + [
            {
                "story": 1,
                "axis": "Y",
                "bay_index": 0,
                "grid_line": g,
                "pattern": "DIAGONAL",
                "damping_coeff_kns_m": 650.0,
            }
            for g in (0, 2)
        ]
    )
    upper_y_braces = json.dumps(
        [
            {
                "story": 2,
                "axis": "Y",
                "bay_index": 0,
                "grid_line": g,
                "pattern": "DIAGONAL",
                "area_cm2": 25.0,
            }
            for g in (0, 2)
        ]
    )
    cand_xy = tool_test_multi_tech_retrofit(
        upper_y_braces,
        xy_dampers,
        s1_jacket,
        "Symmetric X+Y Open-Ground Jacket + Dampers + S2 Y-Braces",
        ctx,
    )
    assert cand_xy["passes_code"] is True
    assert cand_xy["jacket_concrete_m3"] > 0.0 and cand_xy["damper_count"] == 6

    rt_pass = run_red_team_stress_test(cand_xy["run_id"], ctx)
    assert (
        rt_pass["red_team_passed"] is True
    ), f"Expected Red-Team PASS on symmetric X+Y design, got {rt_pass}"
    verdict_yes = submit_red_team_verdict(
        True, "Certified across all 4 bi-directional Red-Team scenarios.", ctx
    )
    assert verdict_yes["escalated"] is True and ctx.actions.escalate is True
    print(
        f"[5] Red-Team CERTIFIED ({cand_xy['run_id']}): scenarios={len(rt_pass['scenarios'])}, "
        f"escalate={ctx.actions.escalate}, cost=${cand_xy['total_cost_usd']:,.2f}"
    )

    # 7. Also evaluate an unconstrained X+Y Steel Brace run in a separate constraint-free check on Pareto frontier
    ctx.state["constraints"] = RetrofitConstraints(
        forbid_story1_braces=False
    ).model_dump()
    xy_braces = json.dumps(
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
        + [
            {
                "story": s,
                "axis": "Y",
                "bay_index": 0,
                "grid_line": g,
                "pattern": "DIAGONAL",
                "area_cm2": 25.0,
            }
            for s in (1, 2, 3)
            for g in (0, 2)
        ]
    )
    cand_brace = tool_test_multi_tech_retrofit(
        xy_braces, "[]", "[]", "Symmetric X+Y Steel Braces (S1-S3)", ctx
    )
    assert cand_brace["passes_code"] is True
    assert run_store.get_run(cand_brace["run_id"]) is not None

    pareto = get_pareto_frontier(ctx)
    winners = pareto["winners"]
    assert winners["lowest_cost_run_id"] is not None
    assert winners["red_team_certified_run_id"] == cand_xy["run_id"]
    pareto_optimal_ids = [
        r["run_id"] for r in pareto["all_runs_compact"] if r["pareto_optimal"]
    ]
    assert len(pareto_optimal_ids) >= 1
    print(
        f"[6] Pareto Frontier OK: optimal_ids={pareto_optimal_ids}, winners={winners}"
    )

    # 8. Verify SequentialAgent + LoopAgent + 4 LlmAgent hierarchy
    pipeline = create_adversarial_pipeline()
    assert isinstance(pipeline, SequentialAgent)
    assert len(pipeline.sub_agents) == 4
    diag_ag, par_ag, loop_ag, pareto_ag = pipeline.sub_agents
    assert isinstance(diag_ag, LlmAgent) and diag_ag.name == "diagnostician_agent"
    assert (
        isinstance(loop_ag, LoopAgent) and loop_ag.name in ("adversarial_refinement_loop", "red_team_refinement_loop")
    )
    assert (
        isinstance(pareto_ag, LlmAgent) and pareto_ag.name in ("pareto_optimizer_agent", "pareto_reflector_agent")
    )
    assert len(loop_ag.sub_agents) == 2
    assert loop_ag.sub_agents[0].name in ("architect_agent", "red_team_critic")
    assert loop_ag.sub_agents[1].name in ("red_team_agent", "refinement_architect")
    print(f"[7] ADK Pipeline Topology OK: {[a.name for a in pipeline.sub_agents]}")

    print(
        "PART A PASSED: Multi-tech tools, constraints, 4-scenario Red-Team, escalate, Pareto, and ADK pipeline verified.\n"
    )


async def run_part_b_live() -> None:
    """Run live 4-agent adversarial pipeline when GOOGLE_API_KEY is present."""
    print("=== PART B: Live 4-Agent Adversarial ADK Stream ===")
    constraints = RetrofitConstraints(forbid_story1_braces=True, target_drift_pct=2.0)
    agents_seen: set[str] = set()
    pareto_payload: dict[str, Any] = {}
    runs_summary: list[dict[str, Any]] = []

    async for ev in run_retrofit_session_stream(
        source_type="archetype",
        source_id_or_path="lahore_soft_story_3f",
        ground_motion_id="muzaffarabad_2005_z4",
        constraints=constraints,
    ):
        agent_name = ev.get("agent", "pipeline")
        agents_seen.add(agent_name)
        etype = ev["type"]
        if etype == "tool_call":
            print(f"[{agent_name} CALL] {ev['name']}({json.dumps(ev['args'])})")
        elif etype == "tool_result":
            print(f"[{agent_name} RESULT] {ev['name']} -> run_id={ev.get('run_id')}")
        elif etype == "agent_thought":
            print(f"[{agent_name} THOUGHT] {ev['text'][:220]}")
        elif etype == "final_report":
            pareto_payload = ev.get("pareto") or {}
            runs_summary = ev.get("runs_summary") or []
            print("\n--- Final Pareto Report ---")
            print(ev["text"])

    cert_id = (pareto_payload.get("winners") or {}).get("red_team_certified_run_id")
    assert cert_id is not None, "Expected a Red-Team certified run"
    cert_run = next(r for r in runs_summary if r["run_id"] == cert_id)
    assert all(
        b["story"] != 1 for b in cert_run.get("braces", [])
    ), "Story 1 braces must be absent"
    print(
        f"PART B PASSED: Live 4-agent pipeline certified {cert_id} (agents={sorted(agents_seen)})."
    )


def test_step7() -> None:
    load_dotenv()
    run_part_a_deterministic()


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
