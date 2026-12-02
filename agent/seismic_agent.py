"""Google ADK 4-Agent Adversarial Seismic Retrofit Pipeline (SequentialAgent + LoopAgent)."""

from __future__ import annotations

import os
from typing import Any, AsyncGenerator
from uuid import uuid4

from dotenv import load_dotenv
from google.adk.agents import LlmAgent, LoopAgent, SequentialAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agent.store import run_store
from agent.tools import (
    compute_pareto_frontier,
    get_optimization_leaderboard,
    get_pareto_frontier,
    inspect_structure,
    run_baseline_simulation,
    run_red_team_stress_test,
    submit_red_team_verdict,
    test_multi_tech_retrofit,
    test_retrofit_design,
)
from engine.schemas import RetrofitConstraints

load_dotenv()

SEISMIC_AGENT_INSTRUCTION = """You are SeismicGuard, an autonomous senior structural seismic retrofit engineer specializing in BCP-2021 life-safety compliance for reinforced concrete buildings.

Follow this exact engineering workflow for every task:
1. ALWAYS call `inspect_structure` first to load the building geometry, soft-story vulnerability, valid brace bay/grid_line bounds, and seismic ground motion.
2. ALWAYS call `run_baseline_simulation` second to quantify the unretrofitted baseline drift, critical story, and plastic hinge locations.
3. Design symmetric perimeter bracing layouts (matching opposite `grid_line` frames along the braced axis) to prevent torsional twist. Check `brace_placement_bounds` strictly so every `story`, `bay_index`, and `grid_line` is valid.
4. Execute 2 to 4 purposeful `test_retrofit_design` iterations, then call `get_optimization_leaderboard` before writing your final engineering report.
"""


def create_seismic_agent() -> LlmAgent:
    """Create the single tool-calling Google ADK LlmAgent without output_schema."""
    load_dotenv()
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    return LlmAgent(
        name="seismic_retrofit_agent",
        model=model_name,
        description="Autonomous structural seismic retrofit engineering agent powered by OpenSeesPy and OpenBIM.",
        instruction=SEISMIC_AGENT_INSTRUCTION,
        tools=[
            inspect_structure,
            run_baseline_simulation,
            test_retrofit_design,
            get_optimization_leaderboard,
        ],
        generate_content_config=types.GenerateContentConfig(temperature=0.2),
    )


def create_adversarial_pipeline() -> SequentialAgent:
    """Create the 4-agent Adversarial ADK pipeline (Diagnostician -> [Architect <-> Red-Team] -> Pareto)."""
    load_dotenv()
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    cfg = types.GenerateContentConfig(temperature=0.2)

    diagnostician_agent = LlmAgent(
        name="diagnostician_agent",
        model=model_name,
        description="Inspects building geometry/IFC, active constraints, and runs the bi-directional baseline simulation.",
        instruction=(
            "You are the Structural Diagnostician. Call `inspect_structure` with the requested source_type, "
            "source_id_or_path, ground_motion_id, constraints_json, site_class, and aftershock, then call `run_baseline_simulation`. "
            "Summarize the structural grid bounds, soft_story_factor, site_class, aftershock status, X/Y interstory drifts, peak_base_shear_kn, "
            "max_torsion_ratio, critical plastic hinge stories, and active constraints cleanly for the Retrofit Architect."
        ),
        tools=[inspect_structure, run_baseline_simulation],
        generate_content_config=cfg,
    )

    architect_agent = LlmAgent(
        name="architect_agent",
        model=model_name,
        description="Designs and evaluates multi-technology retrofits (Braces, Viscous Dampers, RC Column Jackets, Base Isolation).",
        instruction=(
            "You are the Retrofit Architect. Inspect the Diagnostician's grid bounds, constraints, and any prior "
            "Red-Team feedback (state['red_team_feedback'] = {red_team_feedback?}). "
            "Call `test_multi_tech_retrofit` (1 to 2 purposeful candidates this turn): "
            "1) Respect `forbid_story1_braces`: NEVER place Story 1 braces when forbidden; use Story 1 RC Column Jacketing "
            "(`jackets_json`), Viscous Dampers (`dampers_json`), upper-story braces, or Lead-Rubber Base Isolation (`base_isolation_json`). "
            "2) Base Isolation (`base_isolation_json='{\"enabled\": true, \"target_period_s\": 2.2}'`) is your 4th technology: "
            "ideal when `max_base_shear_ratio` is tight, `target_drift_pct <= 1.0%`, or the open-ground-floor must remain unobstructed. "
            "3) Ensure BOTH X and Y lateral stiffness/damping are balanced across opposite perimeter grid lines so 90-degree "
            "shaking and torsion <= 1.25 pass Red-Team attack. "
            "4) Address any Red-Team failure reasons directly (e.g., add perpendicular Y-axis braces/dampers if 90deg failed). "
            "Report your candidate `run_id` and key metrics clearly for the Red-Team Engineer."
        ),
        tools=[test_multi_tech_retrofit],
        generate_content_config=cfg,
    )

    red_team_agent = LlmAgent(
        name="red_team_agent",
        model=model_name,
        description="Adversarial Red-Team Engineer attacking the latest candidate across 4 seismic scenarios.",
        instruction=(
            "You are the Adversarial Red-Team Engineer. Take the latest candidate `run_id` "
            "(state['latest_candidate_run_id'] = {latest_candidate_run_id?}), call `run_red_team_stress_test(run_id)`, "
            "and inspect all 4 stress scenarios (0deg Muzaffarabad, 90deg Muzaffarabad, Quetta 0.50g, Islamabad 0.32g) "
            "plus active budget/base-shear constraints. "
            "Then ALWAYS call `submit_red_team_verdict(approved, feedback)`: pass `approved=True` ONLY if "
            "`red_team_passed` is True and all constraints hold; otherwise pass `approved=False` with concrete "
            "structural remediation instructions (such as which axis/story failed)."
        ),
        tools=[run_red_team_stress_test, submit_red_team_verdict],
        generate_content_config=cfg,
    )

    adversarial_loop = LoopAgent(
        name="adversarial_refinement_loop",
        description="Iterative design-vs-attack refinement loop between Architect and Red-Team.",
        sub_agents=[architect_agent, red_team_agent],
        max_iterations=3,
    )

    pareto_agent = LlmAgent(
        name="pareto_optimizer_agent",
        model=model_name,
        description="Ranks all verified retrofit runs on Cost, Embodied Carbon, and Drift Pareto frontier.",
        instruction=(
            "You are the Pareto Optimizer & Chief Reviewer. Call `get_pareto_frontier` and write a concise, "
            "verified executive engineering report citing exact `run_id`s, Cost ($), Embodied Carbon (kg CO2e), "
            "Peak Drift (%), Peak Base Shear (kN), Torsion Ratio, Red-Team 4-scenario matrix status, and trade-offs."
        ),
        tools=[get_pareto_frontier],
        generate_content_config=cfg,
    )

    return SequentialAgent(
        name="seismicguard_adversarial_pipeline",
        description="4-agent adversarial structural retrofit pipeline.",
        sub_agents=[diagnostician_agent, adversarial_loop, pareto_agent],
    )


async def run_retrofit_session_stream(
    source_type: str,
    source_id_or_path: str,
    ground_motion_id: str,
    session_id: str | None = None,
    constraints: RetrofitConstraints | None = None,
    site_class: str = "D",
    aftershock: bool = False,
    city_id: str | None = None,
    risk_category: str = "II",
    masonry_infill: bool = False,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run the 4-agent adversarial ADK pipeline and yield SSE-ready event dicts tagged by agent."""
    load_dotenv()
    resolved_session_id = session_id or f"sg_{uuid4().hex[:10]}"
    resolved_constraints = constraints or RetrofitConstraints()
    resolved_site_class = (site_class or "D").strip().upper()
    resolved_aftershock = bool(aftershock)
    app_name = "seismic_guard"
    user_id = "structural_engineer"

    session_service = InMemorySessionService()
    await session_service.create_session(
        app_name=app_name,
        user_id=user_id,
        session_id=resolved_session_id,
        state={
            "session_id": resolved_session_id,
            "constraints": resolved_constraints.model_dump(),
            "site_class": resolved_site_class,
            "aftershock": resolved_aftershock,
            "city_id": city_id.strip() if isinstance(city_id, str) and city_id.strip() else None,
            "risk_category": (risk_category or "II").strip().upper(),
            "masonry_infill": bool(masonry_infill),
            "red_team_feedback": "",
            "latest_candidate_run_id": "",
        },
    )

    pipeline = create_adversarial_pipeline()
    runner = Runner(
        app_name=app_name,
        agent=pipeline,
        session_service=session_service,
    )

    user_prompt = (
        f"Execute the full adversarial seismic retrofit optimization pipeline for:\n"
        f"- source_type: {source_type}\n"
        f"- source_id_or_path: {source_id_or_path}\n"
        f"- ground_motion_id: {ground_motion_id}\n"
        f"- site_class: {resolved_site_class}\n"
        f"- aftershock: {resolved_aftershock}\n"
        f"- constraints_json: {resolved_constraints.model_dump_json()}\n"
    )
    content = types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)])

    final_report_text = ""
    async for event in runner.run_async(
        user_id=user_id,
        session_id=resolved_session_id,
        new_message=content,
    ):
        agent_author = getattr(event, "author", None) or "pipeline"

        for fc in event.get_function_calls():
            yield {
                "type": "tool_call",
                "agent": agent_author,
                "name": fc.name,
                "args": dict(fc.args or {}),
            }

        for fr in event.get_function_responses():
            resp = (
                fr.response if isinstance(fr.response, dict) else {"value": fr.response}
            )
            yield {
                "type": "tool_result",
                "agent": agent_author,
                "name": fr.name,
                "result": resp,
                "run_id": resp.get("run_id"),
            }

        parts = getattr(getattr(event, "content", None), "parts", None) or []
        is_final = event.is_final_response()

        text_chunks: list[str] = []
        for part in parts:
            text_val = getattr(part, "text", None)
            if not text_val:
                continue
            if getattr(part, "thought", False) or not (
                is_final and agent_author == "pareto_optimizer_agent"
            ):
                yield {"type": "agent_thought", "agent": agent_author, "text": text_val}
            else:
                text_chunks.append(text_val)

        if is_final and agent_author == "pareto_optimizer_agent" and text_chunks:
            final_report_text = "\n".join(text_chunks).strip()

    pareto = compute_pareto_frontier(resolved_session_id)
    best = run_store.get_best_passing_run(resolved_session_id)
    runs = run_store.list_session_runs(resolved_session_id)
    runs_summary = [
        {
            "run_id": r["run_id"],
            "iteration": r["iteration"],
            "label": r["label"],
            "braces": r["braces"],
            "dampers": r.get("dampers", []),
            "jackets": r.get("jackets", []),
            "boq": r.get("boq", {}),
            "red_team_report": r.get("red_team_report"),
            "summary": r["summary"],
        }
        for r in runs
    ]
    best_run_id = pareto["winners"].get("red_team_certified_run_id") or (
        best["run_id"] if best else None
    )
    yield {
        "type": "final_report",
        "agent": "pareto_optimizer_agent",
        "text": final_report_text,
        "best_run_id": best_run_id,
        "session_id": resolved_session_id,
        "runs_summary": runs_summary,
        "pareto": pareto,
    }
