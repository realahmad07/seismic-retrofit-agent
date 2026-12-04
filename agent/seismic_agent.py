"""Google ADK 4-Stage Orchestration Triad: SequentialAgent + ParallelAgent + LoopAgent."""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ProcessPoolExecutor
from typing import Any, AsyncGenerator
from uuid import uuid4

from dotenv import load_dotenv
from google.adk.agents import LlmAgent, LoopAgent, ParallelAgent, SequentialAgent
from google.adk.runners import Runner
from google.genai import types

from agent.memory import record_engineering_lesson, retrieve_engineering_memory
from agent.negotiator import analyze_infeasibility
from agent.store import SQLiteADKSessionService, adk_session_service, run_store
from agent.tools import (
    compute_pareto_frontier,
    get_pareto_frontier,
    ground_run_code_clauses_tool,
    inspect_structure,
    record_engineering_lesson_tool,
    retrieve_engineering_memory_tool,
    run_baseline_simulation,
    run_nsga2_optimizer_tool,
    run_red_team_stress_test,
    search_building_code_clauses_tool,
    submit_red_team_verdict,
    test_multi_tech_retrofit,
)
from engine.archetypes import get_archetype, get_ground_motion
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.schemas import (
    BaseIsolationSpec,
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    RetrofitConstraints,
    RetrofitPlan,
)
from engine.solver import resolve_active_topology, run_simulation


def _specialist_worker(payload: dict[str, Any]) -> dict[str, Any]:
    """Top-level picklable worker for ProcessPoolExecutor parallel specialist OpenSeesPy runs."""
    building = BuildingSpec.model_validate(payload["building_spec"])
    gm = get_ground_motion(payload["ground_motion_id"])
    plan = RetrofitPlan(
        braces=[BraceSpec.model_validate(b) for b in payload.get("braces", [])],
        dampers=[DamperSpec.model_validate(d) for d in payload.get("dampers", [])],
        jackets=[ColumnJacketSpec.model_validate(j) for j in payload.get("jackets", [])],
        base_isolation=(
            BaseIsolationSpec.model_validate(payload["base_isolation"])
            if payload.get("base_isolation")
            else None
        ),
    )
    res = run_simulation(
        building,
        gm,
        retrofit_plan=plan,
        bidirectional=True,
        site_class=payload.get("site_class", "D"),
        aftershock=bool(payload.get("aftershock", False)),
        city_id=payload.get("city_id"),
        risk_category=payload.get("risk_category", "II"),
        masonry_infill=bool(payload.get("masonry_infill", False)),
        record_telemetry=True,
    )
    return {
        "specialist_tag": payload["specialist_tag"],
        "label": payload["label"],
        "rationale": payload["rationale"],
        "plan": plan.model_dump(),
        "result": res.model_dump(),
    }


def _build_specialist_plans(
    building: BuildingSpec,
    forbid_story1_braces: bool,
) -> list[dict[str, Any]]:
    """Build 3 distinct specialist RetrofitPlans (COST_HAWK, OPEN_BAY, RESILIENCE)."""
    topo = resolve_active_topology(building)
    perim_x = [k for k, is_p in topo["active_x_bays"].items() if is_p] or list(topo["active_x_bays"].keys())
    perim_y = [k for k, is_p in topo["active_y_bays"].items() if is_p] or list(topo["active_y_bays"].keys())
    n_stories = len(building.story_heights)

    # 1. COST_HAWK: lowest-cost AISC steel bracing
    ch_stories = [2] if (forbid_story1_braces and n_stories >= 2) else ([1, 2] if n_stories >= 2 else [1])
    ch_braces = []
    for s in ch_stories:
        for iy, ix in perim_x[:2]:
            ch_braces.append(BraceSpec(story=s, axis="X", bay_index=ix, grid_line=iy, pattern="DIAGONAL", area_cm2=22.0).model_dump())
        for ix, iy in perim_y[:2]:
            ch_braces.append(BraceSpec(story=s, axis="Y", bay_index=iy, grid_line=ix, pattern="DIAGONAL", area_cm2=22.0).model_dump())

    # 2. OPEN_BAY: Story 1 RC Column Jacketing + Hydraulic Viscous Dampers
    ob_jackets = [ColumnJacketSpec(story=1, added_thickness_m=0.12, concrete_fc_kpa=32000.0, rebar_ratio_boost=1.6).model_dump()]
    ob_dampers = []
    for s in ([1, 2] if n_stories >= 2 else [1]):
        for iy, ix in perim_x[:2]:
            ob_dampers.append(DamperSpec(story=s, axis="X", bay_index=ix, grid_line=iy, pattern="DIAGONAL", damping_coeff_kns_m=750.0).model_dump())
        for ix, iy in perim_y[:2]:
            ob_dampers.append(DamperSpec(story=s, axis="Y", bay_index=iy, grid_line=ix, pattern="DIAGONAL", damping_coeff_kns_m=750.0).model_dump())

    # 3. RESILIENCE: Lead-Rubber Base Isolation (T=2.2s)
    res_iso = BaseIsolationSpec(enabled=True, bearing_type="LEAD_RUBBER", target_period_s=2.2).model_dump()

    return [
        {
            "specialist_tag": "COST_HAWK",
            "label": "Specialist: Cost Hawk (AISC Steel Bracing)",
            "rationale": "Lowest-cost AISC diagonal steel bracing on perimeter bays.",
            "braces": ch_braces,
            "dampers": [],
            "jackets": [],
            "base_isolation": None,
        },
        {
            "specialist_tag": "OPEN_BAY",
            "label": "Specialist: Open Bay (S1 RC Jacket + Dampers)",
            "rationale": "Open ground-floor Story 1 RC column jacketing + viscous fluid dampers.",
            "braces": [],
            "dampers": ob_dampers,
            "jackets": ob_jackets,
            "base_isolation": None,
        },
        {
            "specialist_tag": "RESILIENCE",
            "label": "Specialist: Resilience (Lead-Rubber Base Isolation)",
            "rationale": "Lead-Rubber Base Isolation (T=2.2s) for Immediate Occupancy & low uplift.",
            "braces": [],
            "dampers": [],
            "jackets": [],
            "base_isolation": res_iso,
        },
    ]


def create_seismic_agent() -> LlmAgent:
    """Create the standalone Diagnostician LlmAgent."""
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    return LlmAgent(
        name="diagnostician_agent",
        model=model_name,
        description="Inspects structure, retrieves episodic memory, and runs baseline simulation.",
        instruction=(
            "Call `inspect_structure`, `retrieve_engineering_memory_tool`, and `run_baseline_simulation`. "
            "Report exact baseline drift, T1, torsion, and any recalled prior engineering lessons."
        ),
        tools=[inspect_structure, retrieve_engineering_memory_tool, run_baseline_simulation],
        generate_content_config=types.GenerateContentConfig(temperature=0.2),
    )


def create_adversarial_pipeline() -> SequentialAgent:
    """Create the full Google ADK Triad: SequentialAgent + ParallelAgent + LoopAgent."""
    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    cfg = types.GenerateContentConfig(temperature=0.2)

    diagnostician_agent = create_seismic_agent()

    cost_hawk_specialist = LlmAgent(
        name="cost_hawk_specialist",
        model=model_name,
        description="Lowest-cost AISC steel bracing specialist.",
        instruction=(
            "Propose and simulate the lowest-cost AISC steel bracing layout using "
            "`test_multi_tech_retrofit(..., specialist_tag='COST_HAWK')`."
        ),
        tools=[test_multi_tech_retrofit],
        output_key="cost_hawk_summary",
        generate_content_config=cfg,
    )

    open_bay_specialist = LlmAgent(
        name="open_bay_specialist",
        model=model_name,
        description="Open-ground-floor Story 1 RC Jacket + Viscous Damper specialist.",
        instruction=(
            "Propose and simulate a Story 1 RC Column Jacketing + Viscous Damper hybrid using "
            "`test_multi_tech_retrofit(..., specialist_tag='OPEN_BAY')`."
        ),
        tools=[test_multi_tech_retrofit],
        output_key="open_bay_summary",
        generate_content_config=cfg,
    )

    resilience_specialist = LlmAgent(
        name="resilience_specialist",
        model=model_name,
        description="Lead-Rubber Base Isolation specialist targeting <= 1.0% drift.",
        instruction=(
            "Propose and simulate Lead-Rubber Base Isolation (T=2.2s) using "
            "`test_multi_tech_retrofit(..., specialist_tag='RESILIENCE')`."
        ),
        tools=[test_multi_tech_retrofit],
        output_key="resilience_summary",
        generate_content_config=cfg,
    )

    specialist_tournament = ParallelAgent(
        name="specialist_tournament",
        description="3-specialist parallel tournament competing simultaneously on OpenSeesPy physics.",
        sub_agents=[cost_hawk_specialist, open_bay_specialist, resilience_specialist],
    )

    refinement_architect = LlmAgent(
        name="refinement_architect",
        model=model_name,
        description="Refines candidate if Red-Team rejects it.",
        instruction=(
            "If Red-Team rejected the latest candidate, adjust braces/dampers/jackets via "
            "`test_multi_tech_retrofit` to fix the reported failure."
        ),
        tools=[test_multi_tech_retrofit],
        generate_content_config=cfg,
    )

    red_team_critic = LlmAgent(
        name="red_team_critic",
        model=model_name,
        description="Stress-tests the best specialist finalist across 4 earthquake scenarios.",
        instruction=(
            "Call `run_red_team_stress_test` on `state['latest_candidate_run_id']`. "
            "Then call `submit_red_team_verdict(approved=True/False, feedback=...)`."
        ),
        tools=[run_red_team_stress_test, submit_red_team_verdict],
        generate_content_config=cfg,
    )

    red_team_refinement_loop = LoopAgent(
        name="red_team_refinement_loop",
        description="Red-Team verification and targeted refinement loop.",
        sub_agents=[red_team_critic, refinement_architect],
        max_iterations=2,
    )

    pareto_reflector_agent = LlmAgent(
        name="pareto_reflector_agent",
        model=model_name,
        description="Computes Pareto frontier, grounds findings in BCP-2021/ACI 318 clauses, and records verified episodic engineering lesson.",
        instruction=(
            "Call `get_pareto_frontier` and `ground_run_code_clauses_tool` on the winning run. "
            "If a certified winner exists, call `record_engineering_lesson_tool(winning_run_id)` and summarize the grounded final report."
        ),
        tools=[
            get_pareto_frontier,
            ground_run_code_clauses_tool,
            search_building_code_clauses_tool,
            run_nsga2_optimizer_tool,
            record_engineering_lesson_tool,
        ],
        generate_content_config=cfg,
    )

    return SequentialAgent(
        name="seismicguard_adversarial_pipeline",
        description="Full Google ADK Triad: Diagnostician -> Parallel 3-Specialist Tournament -> Red-Team Loop -> Pareto & Reflector.",
        sub_agents=[
            diagnostician_agent,
            specialist_tournament,
            red_team_refinement_loop,
            pareto_reflector_agent,
        ],
    )


def create_persistent_adk_runner(
    *,
    app_name: str = "seismicguard_adk",
    session_service: SQLiteADKSessionService | None = None,
) -> Runner:
    """Create a Google ADK Runner backed by the persistent SQLiteADKSessionService."""
    return Runner(
        app_name=app_name,
        agent=create_adversarial_pipeline(),
        session_service=session_service or adk_session_service,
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
    """Run the 4-stage ADK / Parallel Tournament pipeline and yield SSE-ready events."""
    load_dotenv()
    resolved_session_id = session_id or f"sg_{uuid4().hex[:10]}"
    resolved_constraints = constraints or RetrofitConstraints()
    resolved_site_class = (site_class or "D").strip().upper()
    resolved_aftershock = bool(aftershock)

    if source_type == "ifc":
        building, _ = parse_ifc_to_building_spec(source_id_or_path)
    else:
        building = get_archetype(source_id_or_path)
    gm = get_ground_motion(ground_motion_id)

    yield {
        "event": "session_start",
        "session_id": resolved_session_id,
        "agent": "system",
        "message": f"Started ADK Parallel Tournament for {building.name} @ {gm.name} (Site {resolved_site_class})",
    }

    # Persist ADK session state in SQLite so session metadata survives restarts (#14)
    try:
        existing_adk = await adk_session_service.get_session(
            app_name="seismicguard_adk",
            user_id="structural_engineer",
            session_id=resolved_session_id,
        )
        if existing_adk is None:
            await adk_session_service.create_session(
                app_name="seismicguard_adk",
                user_id="structural_engineer",
                session_id=resolved_session_id,
                state={
                    "session_id": resolved_session_id,
                    "building_id": building.id or building.name,
                    "ground_motion_id": gm.id,
                    "site_class": resolved_site_class,
                    "city_id": city_id,
                    "risk_category": risk_category,
                    "constraints": resolved_constraints.model_dump(),
                },
            )
    except Exception:
        pass

    # Stage 1: Diagnostician + Episodic Memory Retrieval
    mem = retrieve_engineering_memory(
        building_spec=building,
        site_class=resolved_site_class,
        city_id=city_id,
        forbid_story1_braces=resolved_constraints.forbid_story1_braces,
        top_k=3,
    )
    if mem.get("memory_hits", 0) > 0:
        yield {
            "event": "memory_hit",
            "session_id": resolved_session_id,
            "agent": "diagnostician_agent",
            "memory_hits": mem["memory_hits"],
            "backend": mem["backend"],
            "lessons": mem["lessons"],
        }

    base_res = await asyncio.to_thread(
        run_simulation,
        building,
        gm,
        bidirectional=True,
        site_class=resolved_site_class,
        aftershock=resolved_aftershock,
        city_id=city_id,
        risk_category=risk_category,
        masonry_infill=masonry_infill,
        record_telemetry=True,
    )
    base_summary = {
        "iteration": 0,
        "label": "Baseline (Unretrofitted)",
        "converged": base_res.converged,
        "T1_sec": base_res.T1_sec,
        "site_class": base_res.site_class,
        "max_drift_pct": base_res.max_drift_pct,
        "code_limit_drift_pct": base_res.code_limit_drift_pct,
        "passes_code": base_res.passes_code,
        "story_drifts_pct": base_res.story_drifts_pct,
        "peak_base_shear_kn": base_res.peak_base_shear_kn,
        "max_torsion_ratio": base_res.max_torsion_ratio,
        "estimated_retrofit_cost_usd": 0.0,
        "total_cost_usd": 0.0,
        "embodied_carbon_kg_co2e": 0.0,
        "boq": base_res.boq,
        "code_audit": base_res.code_audit,
        "phasing_schedule": base_res.phasing_schedule,
        "runtime_sec": base_res.runtime_sec,
    }
    base_run_id = run_store.save_run(
        session_id=resolved_session_id,
        iteration=0,
        label="Baseline (Unretrofitted)",
        building_spec=building.model_dump(),
        ground_motion_id=gm.id,
        braces=[],
        source_ifc_path=source_id_or_path if source_type == "ifc" else None,
        boq=base_res.boq,
        summary=base_summary,
        telemetry=base_res.telemetry,
    )
    yield {
        "event": "agent_message",
        "session_id": resolved_session_id,
        "agent": "diagnostician_agent",
        "run_id": base_run_id,
        "message": f"Baseline: T1={base_res.T1_sec}s, Drift={base_res.max_drift_pct}%, Shear={base_res.peak_base_shear_kn} kN.",
    }

    # Stage 2: Parallel 3-Specialist Tournament (ProcessPoolExecutor for OpenSeesPy C++ isolation)
    yield {
        "event": "tournament_start",
        "session_id": resolved_session_id,
        "agent": "specialist_tournament",
        "specialists": ["COST_HAWK", "OPEN_BAY", "RESILIENCE"],
    }

    specialist_specs = _build_specialist_plans(building, resolved_constraints.forbid_story1_braces)
    payloads = [
        {
            **sp,
            "building_spec": building.model_dump(),
            "ground_motion_id": gm.id,
            "site_class": resolved_site_class,
            "aftershock": resolved_aftershock,
            "city_id": city_id,
            "risk_category": risk_category,
            "masonry_infill": masonry_infill,
        }
        for sp in specialist_specs
    ]

    max_workers = 2 if os.getenv("K_SERVICE") else 3
    loop = asyncio.get_running_loop()

    def _run_pool() -> list[dict[str, Any]]:
        with ProcessPoolExecutor(max_workers=max_workers) as pool:
            return list(pool.map(_specialist_worker, payloads))

    specialist_outputs = await loop.run_in_executor(None, _run_pool)

    saved_runs: list[dict[str, Any]] = []
    for idx, out in enumerate(specialist_outputs, start=1):
        res_dict = out["result"]
        plan_dict = out["plan"]
        tag = out["specialist_tag"]
        cost = float(res_dict.get("estimated_retrofit_cost_usd") or 0.0)
        summary = {
            "iteration": idx,
            "label": out["label"],
            "specialist_tag": tag,
            "rationale": out["rationale"],
            "converged": res_dict["converged"],
            "T1_sec": res_dict["T1_sec"],
            "site_class": res_dict["site_class"],
            "max_drift_pct": res_dict["max_drift_pct"],
            "code_limit_drift_pct": res_dict["code_limit_drift_pct"],
            "passes_code": res_dict["passes_code"],
            "story_drifts_pct": res_dict["story_drifts_pct"],
            "peak_base_shear_kn": res_dict["peak_base_shear_kn"],
            "max_torsion_ratio": res_dict["max_torsion_ratio"],
            "estimated_retrofit_cost_usd": cost,
            "total_cost_usd": cost,
            "embodied_carbon_kg_co2e": res_dict["embodied_carbon_kg_co2e"],
            "boq": res_dict["boq"],
            "code_audit": res_dict["code_audit"],
            "phasing_schedule": res_dict["phasing_schedule"],
            "base_isolated": res_dict.get("base_isolated", False),
            "isolator_count": res_dict.get("isolator_count", 0),
            "peak_isolator_disp_mm": res_dict.get("peak_isolator_disp_mm", 0.0),
            "runtime_sec": res_dict["runtime_sec"],
        }
        rid = run_store.save_run(
            session_id=resolved_session_id,
            iteration=idx,
            label=out["label"],
            building_spec=building.model_dump(),
            ground_motion_id=gm.id,
            braces=plan_dict.get("braces", []),
            dampers=plan_dict.get("dampers", []),
            jackets=plan_dict.get("jackets", []),
            base_isolation=plan_dict.get("base_isolation"),
            source_ifc_path=source_id_or_path if source_type == "ifc" else None,
            boq=res_dict["boq"],
            summary=summary,
            telemetry=res_dict["telemetry"],
        )
        saved_runs.append({"run_id": rid, "summary": summary, "plan": plan_dict})
        yield {
            "event": "specialist_result",
            "session_id": resolved_session_id,
            "agent": f"{tag.lower()}_specialist",
            "specialist_tag": tag,
            "run_id": rid,
            "max_drift_pct": res_dict["max_drift_pct"],
            "cost_usd": cost,
            "passes_code": res_dict["passes_code"],
            "base_isolated": res_dict.get("base_isolated", False),
        }

    # Stage 3 & 4: Pareto, Infeasibility Negotiation & Episodic Memory Reflection
    all_runs = run_store.list_session_runs(resolved_session_id)
    pareto = compute_pareto_frontier(resolved_session_id)
    infeasibility = analyze_infeasibility(
        all_runs, resolved_constraints.model_dump(), building
    )
    if infeasibility.get("infeasible"):
        run_store.save_session_negotiation(resolved_session_id, infeasibility)
        yield {
            "event": "infeasibility_negotiation",
            "session_id": resolved_session_id,
            "agent": "pareto_reflector_agent",
            **infeasibility,
        }
    else:
        passing = [r for r in saved_runs if (r.get("summary") or {}).get("passes_code")]
        if passing:
            winner = min(passing, key=lambda r: float((r["summary"] or {}).get("estimated_retrofit_cost_usd") or 0.0))
            rejected = [r for r in saved_runs if not (r.get("summary") or {}).get("passes_code")]
            mem_res = record_engineering_lesson(
                session_id=resolved_session_id,
                building_spec=building,
                winning_run=winner,
                rejected_runs=rejected,
                site_class=resolved_site_class,
                city_id=city_id,
                constraints=resolved_constraints.model_dump(),
            )
            if mem_res.get("saved"):
                yield {
                    "event": "memory_saved",
                    "session_id": resolved_session_id,
                    "agent": "pareto_reflector_agent",
                    **mem_res,
                }

    yield {
        "event": "session_complete",
        "session_id": resolved_session_id,
        "agent": "pareto_reflector_agent",
        "pareto": pareto,
        "infeasible": bool(infeasibility.get("infeasible")),
    }
