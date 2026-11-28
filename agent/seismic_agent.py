"""Google ADK Autonomous Seismic Retrofit Agent and async SSE session runner."""

from __future__ import annotations

import os
from typing import Any, AsyncGenerator
from uuid import uuid4

from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from agent.store import run_store
from agent.tools import (
    get_optimization_leaderboard,
    inspect_structure,
    run_baseline_simulation,
    test_retrofit_design,
)

load_dotenv()

SEISMIC_AGENT_INSTRUCTION = """You are SeismicGuard, an autonomous senior structural seismic retrofit engineer specializing in BCP-2021 life-safety compliance for reinforced concrete buildings.

Follow this exact engineering workflow for every task:
1. ALWAYS call `inspect_structure` first to load the building geometry, soft-story vulnerability, valid brace bay/grid_line bounds, and seismic ground motion.
2. ALWAYS call `run_baseline_simulation` second to quantify the unretrofitted baseline drift, critical story, and plastic hinge locations.
3. Design symmetric perimeter bracing layouts (matching opposite `grid_line` frames along the braced axis) to prevent torsional twist. Check `brace_placement_bounds` strictly so every `story`, `bay_index`, and `grid_line` is valid.
4. Execute 2 to 4 purposeful `test_retrofit_design` iterations:
   - First, stabilize the failing critical/soft story (e.g., symmetric Story 1 `X_BRACE` or `DIAGONAL` braces along `axis="X"`).
   - Inspect `story_drifts_pct`, `plastic_hinges_by_story`, and `hinge_migration_warning`. If `hinge_migration_warning` is True or an unbraced upper story exceeds 1.5% drift, extend symmetric bracing continuously up through the affected upper stories (e.g., Stories 1..2 or Stories 1..3) to eliminate whip/hinge migration.
   - Once compliant (`passes_code == True`, `max_drift_pct <= 2.0%`), refine pattern (`DIAGONAL` vs `CHEVRON` vs `X_BRACE`) or reduce `area_cm2` (e.g., 15.0–30.0 cm^2) to find the lightest passing design at minimum `estimated_retrofit_cost_usd`.
5. ALWAYS call `get_optimization_leaderboard` before writing your final engineering report.
6. In your final report, cite ONLY verified metrics returned by the tools: exact winning `run_id`, baseline vs winning `max_drift_pct`, `story_drifts_pct`, drift reduction, `plastic_hinges_total` / `plastic_hinges_by_story`, `retrofit_steel_mass_kg`, and `estimated_retrofit_cost_usd`.
"""


def create_seismic_agent() -> LlmAgent:
    """Create the tool-calling Google ADK LlmAgent without output_schema."""
    load_dotenv()
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    return LlmAgent(
        name="seismic_retrofit_agent",
        model=model_name,
        description=(
            "Autonomous structural seismic retrofit engineering agent that inspects buildings, "
            "runs 3D nonlinear OpenSeesPy simulations, and optimizes steel bracing to meet BCP-2021."
        ),
        instruction=SEISMIC_AGENT_INSTRUCTION,
        tools=[
            inspect_structure,
            run_baseline_simulation,
            test_retrofit_design,
            get_optimization_leaderboard,
        ],
        generate_content_config=types.GenerateContentConfig(temperature=0.2),
    )


async def run_retrofit_session_stream(
    source_type: str,
    source_id_or_path: str,
    ground_motion_id: str,
    session_id: str | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """Run an end-to-end ADK retrofit optimization session and yield SSE-ready event dicts."""
    load_dotenv()
    resolved_session_id = session_id or f"sg_{uuid4().hex[:10]}"
    app_name = "seismic_guard"
    user_id = "structural_engineer"

    session_service = InMemorySessionService()
    await session_service.create_session(
        app_name=app_name,
        user_id=user_id,
        session_id=resolved_session_id,
        state={"session_id": resolved_session_id},
    )

    agent = create_seismic_agent()
    runner = Runner(
        app_name=app_name,
        agent=agent,
        session_service=session_service,
    )

    user_prompt = (
        f"Perform an autonomous seismic vulnerability assessment and cost-optimal BCP-2021 steel "
        f"bracing retrofit design for:\n"
        f"- source_type: {source_type}\n"
        f"- source_id_or_path: {source_id_or_path}\n"
        f"- ground_motion_id: {ground_motion_id}\n\n"
        f"Inspect the structure, run the baseline simulation, run 2 to 4 purposeful retrofit iterations "
        f"(targeting max_drift_pct <= 2.0% at minimum steel cost without upper-story hinge migration), "
        f"consult the optimization leaderboard, and present the verified final engineering report."
    )
    content = types.Content(role="user", parts=[types.Part.from_text(text=user_prompt)])

    final_report_emitted = False
    async for event in runner.run_async(
        user_id=user_id,
        session_id=resolved_session_id,
        new_message=content,
    ):
        for fc in event.get_function_calls():
            yield {
                "type": "tool_call",
                "name": fc.name,
                "args": dict(fc.args or {}),
            }

        for fr in event.get_function_responses():
            resp = fr.response if isinstance(fr.response, dict) else {"value": fr.response}
            yield {
                "type": "tool_result",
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
            if getattr(part, "thought", False) or not is_final:
                yield {"type": "agent_thought", "text": text_val}
            else:
                text_chunks.append(text_val)

        if is_final:
            final_text = "\n".join(text_chunks).strip()
            best = run_store.get_best_passing_run(resolved_session_id)
            runs = run_store.list_session_runs(resolved_session_id)
            runs_summary = [
                {
                    "run_id": r["run_id"],
                    "iteration": r["iteration"],
                    "label": r["label"],
                    "braces": r["braces"],
                    "summary": r["summary"],
                }
                for r in runs
            ]
            final_report_emitted = True
            yield {
                "type": "final_report",
                "text": final_text,
                "best_run_id": best["run_id"] if best else None,
                "session_id": resolved_session_id,
                "runs_summary": runs_summary,
            }

    if not final_report_emitted:
        best = run_store.get_best_passing_run(resolved_session_id)
        runs = run_store.list_session_runs(resolved_session_id)
        yield {
            "type": "final_report",
            "text": "",
            "best_run_id": best["run_id"] if best else None,
            "session_id": resolved_session_id,
            "runs_summary": [
                {
                    "run_id": r["run_id"],
                    "iteration": r["iteration"],
                    "label": r["label"],
                    "braces": r["braces"],
                    "summary": r["summary"],
                }
                for r in runs
            ],
        }
