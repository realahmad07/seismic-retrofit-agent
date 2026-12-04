"""FastAPI router for Advanced Engineering, Hazard/UQ, NSGA-II, Code RAG, Eval, Losses, ATC-20, SHM, and Pakistani BOQ."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field

from agent.store import run_store
from engine.archetypes import get_archetype, get_ground_motion
from engine.schemas import BuildingSpec, RetrofitConstraints, RetrofitPlan, SimulationResult
from engine.solver import run_simulation

router = APIRouter(tags=["advanced-engineering"])


def _normalize_footings(raw_list: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(raw_list, list):
        return out
    for item in raw_list:
        if isinstance(item, dict):
            cleaned = {
                k: v
                for k, v in item.items()
                if k in ("footing_width_m", "footing_depth_m", "micro_piles")
            }
            out.append(cleaned)
    return out


def _coerce_plan(raw_plan: dict[str, Any] | RetrofitPlan | None) -> RetrofitPlan | None:
    if raw_plan is None:
        return None
    if isinstance(raw_plan, RetrofitPlan):
        return raw_plan
    data = dict(raw_plan)
    if "footing_enlargements" in data:
        data["footing_enlargements"] = _normalize_footings(data["footing_enlargements"])
    return RetrofitPlan.model_validate(data)


def _normalize_sim_site_class(site_class: str | None) -> str:
    """Map Site Class 'A' (hard rock) -> 'B' for solvers that support B/C/D/E."""
    sc = (site_class or "D").strip().upper()
    return "B" if sc == "A" else sc


def _resolve_gm(gm_id: str | None):
    key = (gm_id or "muzaffarabad_2005_z4").strip()
    aliases = {
        "muzaffarabad_2005": "muzaffarabad_2005_z4",
        "islamabad_margalla": "islamabad_margalla_z3",
        "quetta_chaman": "quetta_chaman_z4",
    }
    try:
        return get_ground_motion(key)
    except KeyError:
        return get_ground_motion(aliases.get(key, "muzaffarabad_2005_z4"))


def _resolve_context(
    *,
    session_id: str | None = None,
    run_id: str | None = None,
    archetype_id: str | None = None,
    building_spec: dict[str, Any] | None = None,
    retrofit_plan: dict[str, Any] | None = None,
) -> tuple[BuildingSpec, RetrofitPlan | None, dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve (building, plan, active_run, baseline_run) from session/run OR explicit spec/archetype."""
    active_run: dict[str, Any] | None = None
    baseline_run: dict[str, Any] | None = None

    if run_id:
        active_run = run_store.get_run(run_id)
        if active_run is not None:
            runs = run_store.list_session_runs(active_run["session_id"])
            baseline_run = next((r for r in runs if int(r.get("iteration", -1)) == 0), runs[0] if runs else None)
    elif session_id:
        runs = run_store.list_session_runs(session_id)
        if runs:
            baseline_run = next((r for r in runs if int(r.get("iteration", -1)) == 0), runs[0])
            active_run = run_store.get_best_passing_run(session_id) or runs[-1]

    if building_spec:
        building = BuildingSpec.model_validate(building_spec)
    elif active_run is not None:
        building = BuildingSpec.model_validate(active_run["building_spec"])
    elif baseline_run is not None:
        building = BuildingSpec.model_validate(baseline_run["building_spec"])
    else:
        building = get_archetype((archetype_id or "lahore_soft_story_3f").strip())

    plan: RetrofitPlan | None = None
    if retrofit_plan is not None:
        plan = _coerce_plan(retrofit_plan)
    elif active_run is not None and int(active_run.get("iteration", 0)) > 0:
        plan_src = active_run.get("plan") or {
            "braces": active_run.get("braces") or [],
            "dampers": active_run.get("dampers") or [],
            "jackets": active_run.get("jackets") or [],
            "base_isolation": active_run.get("base_isolation"),
        }
        plan = _coerce_plan(plan_src)

    return building, plan, active_run, baseline_run


def _run_record_to_sim_dict(run: dict[str, Any]) -> dict[str, Any]:
    s = dict(run.get("summary") or {})
    s.setdefault("archetype_id", (run.get("building_spec") or {}).get("id") or "custom")
    s.setdefault("ground_motion_id", run.get("ground_motion_id") or "muzaffarabad_2005_z4")
    return s


# ---------------------------------------------------------------------------
# Request Models
# ---------------------------------------------------------------------------
class HazardSuiteRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = "lahore_soft_story_3f"
    building_spec: dict[str, Any] | None = None
    retrofit_plan: dict[str, Any] | None = None
    city_id: str = "islamabad"
    site_class: str = "D"
    risk_category: str = "II"
    n_records: int = Field(default=7, ge=7, le=11)
    evaluate: bool = True
    parallel: bool = False


class UQRunRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = "lahore_soft_story_3f"
    building_spec: dict[str, Any] | None = None
    retrofit_plan: dict[str, Any] | None = None
    ground_motion_id: str | None = "muzaffarabad_2005_z4"
    n_samples: int = Field(default=12, ge=4, le=200)
    site_class: str = "D"
    city_id: str | None = None
    seed: int = 42
    parallel: bool = False


class NSGA2OptimizeRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = "lahore_soft_story_3f"
    building_spec: dict[str, Any] | None = None
    ground_motion_id: str | None = "muzaffarabad_2005_z4"
    site_class: str = "D"
    city_id: str | None = None
    forbid_story1_braces: bool = False
    target_drift_pct: float = Field(default=2.0, gt=0.0)
    max_budget_usd: float | None = Field(default=None, gt=0.0)
    max_base_shear_ratio: float | None = Field(default=None, gt=0.0)
    pop_size: int = Field(default=6, ge=4, le=32)
    generations: int = Field(default=2, ge=1, le=10)
    seed: int = 42


class EvalRequest(BaseModel):
    pop_size: int = Field(default=4, ge=4, le=16)
    generations: int = Field(default=1, ge=1, le=5)
    seed: int = 42


class FemaP58Request(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = "lahore_soft_story_3f"
    building_spec: dict[str, Any] | None = None
    retrofit_plan: dict[str, Any] | None = None
    ground_motion_id: str | None = "muzaffarabad_2005_z4"
    site_class: str = "D"
    occupancy_type: str = "commercial"
    pkr_rate: float = Field(default=278.5, gt=0.0)
    time_of_day: str = "peak"


class Atc20Request(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = None
    building_spec: dict[str, Any] | None = None
    damage_observations: dict[str, Any] = Field(default_factory=dict)
    aftershock_pga_g: float = Field(default=0.25, gt=0.0)


class PostEqPrioritizeRequest(BaseModel):
    buildings: list[dict[str, Any]] | None = None
    epicenter_pga_g: float = Field(default=0.35, gt=0.0)
    available_teams: int = Field(default=3, ge=1, le=50)
    inspection_hours_per_bldg: float = Field(default=1.5, gt=0.1)


class ShmCalibrateRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = "lahore_soft_story_3f"
    building_spec: dict[str, Any] | None = None
    target_T1_s: float | None = Field(default=None, gt=0.02, le=10.0)
    csv_text: str | None = None
    signal_data: dict[str, Any] | list[dict[str, Any]] | None = None
    site_class: str = "D"


class PakistaniBoqRequest(BaseModel):
    session_id: str | None = None
    run_id: str | None = None
    archetype_id: str | None = "lahore_soft_story_3f"
    building_spec: dict[str, Any] | None = None
    retrofit_plan: dict[str, Any] | None = None
    province: str = "Punjab"
    pkr_per_usd: float = Field(default=278.5, gt=0.0)
    contractor_overhead_profit_pct: float = Field(default=15.0, ge=0.0, le=50.0)


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------
@router.post("/api/hazard/suite")
async def api_hazard_suite(req: HazardSuiteRequest) -> dict[str, Any]:
    """Select and scale 7-11 BCP-2021 / ASCE 7-22 ground motions and optionally run OpenSeesPy suite."""
    from engine.record_selection import run_suite_evaluation, select_and_scale_suite

    try:
        building, plan, active_run, _ = _resolve_context(
            session_id=req.session_id,
            run_id=req.run_id,
            archetype_id=req.archetype_id,
            building_spec=req.building_spec,
            retrofit_plan=req.retrofit_plan,
        )
        site_class = req.site_class or ((active_run or {}).get("summary") or {}).get("site_class") or "D"
        if req.evaluate:
            res = await asyncio.to_thread(
                run_suite_evaluation,
                building_spec=building,
                retrofit_plan=plan,
                city_id=req.city_id,
                site_class=site_class,
                risk_category=req.risk_category,
                n_records=req.n_records,
                parallel=req.parallel,
            )
            # Add UI-friendly aliases while keeping all canonical keys
            res.setdefault("records", res.get("per_record", []))
            res.setdefault(
                "statistics",
                {
                    "mean_drift_pct": res.get("mean_drift_pct"),
                    "median_drift_pct": res.get("median_drift_pct"),
                    "p84_drift_pct": res.get("p84_drift_pct"),
                    "beta": res.get("beta"),
                    "passes_code": res.get("passes_code"),
                },
            )
            return res
        return await asyncio.to_thread(
            select_and_scale_suite,
            building_spec=building,
            city_id=req.city_id,
            site_class=site_class,
            risk_category=req.risk_category,
            n_records=req.n_records,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/uq/run")
async def api_uq_run(req: UQRunRequest) -> dict[str, Any]:
    """Run Latin Hypercube / Monte Carlo epistemic & aleatory uncertainty quantification."""
    from engine.uncertainty import run_uncertainty_quantification

    try:
        building, plan, active_run, _ = _resolve_context(
            session_id=req.session_id,
            run_id=req.run_id,
            archetype_id=req.archetype_id,
            building_spec=req.building_spec,
            retrofit_plan=req.retrofit_plan,
        )
        gm_id = req.ground_motion_id or (active_run or {}).get("ground_motion_id") or "muzaffarabad_2005_z4"
        site_class = _normalize_sim_site_class(req.site_class or ((active_run or {}).get("summary") or {}).get("site_class"))
        res = await asyncio.to_thread(
            run_uncertainty_quantification,
            building_spec=building,
            ground_motion_id=gm_id,
            retrofit_plan=plan,
            n_samples=req.n_samples,
            site_class=site_class,
            city_id=req.city_id,
            seed=req.seed,
            parallel=req.parallel,
        )
        # Provide UI-friendly percentile & tornado aliases alongside canonical keys
        res.setdefault(
            "percentiles",
            {
                "p16": res.get("p16_drift_pct"),
                "p50": res.get("p50_drift_pct"),
                "p84": res.get("p84_drift_pct"),
            },
        )
        res.setdefault("collapse_probability", res.get("prob_exceed_cp_pct"))
        res.setdefault("tornado", res.get("parameter_sensitivities", []))
        return res
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/optimize/nsga2")
async def api_optimize_nsga2(req: NSGA2OptimizeRequest) -> dict[str, Any]:
    """Run NSGA-II + Gaussian Process surrogate multi-objective retrofit optimizer."""
    from agent.optimizer import optimize_retrofit_design

    try:
        building, _plan, active_run, _ = _resolve_context(
            session_id=req.session_id,
            run_id=req.run_id,
            archetype_id=req.archetype_id,
            building_spec=req.building_spec,
        )
        gm_id = req.ground_motion_id or (active_run or {}).get("ground_motion_id") or "muzaffarabad_2005_z4"
        site_class = _normalize_sim_site_class(req.site_class or ((active_run or {}).get("summary") or {}).get("site_class"))
        constraints = RetrofitConstraints(
            forbid_story1_braces=req.forbid_story1_braces,
            max_budget_usd=req.max_budget_usd,
            max_base_shear_ratio=req.max_base_shear_ratio,
            target_drift_pct=req.target_drift_pct,
        )
        res = await asyncio.to_thread(
            optimize_retrofit_design,
            building_spec=building,
            ground_motion_id=gm_id,
            constraints=constraints,
            site_class=site_class,
            city_id=req.city_id,
            pop_size=req.pop_size,
            generations=req.generations,
            seed=req.seed,
        )
        # Alias `pareto_front` for UI table compatibility
        res.setdefault("pareto_front", res.get("pareto_solutions", []))
        return res
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/api/codes/search")
def api_codes_search(
    q: str = Query(..., min_length=1, description="Engineering code query"),
    top_k: int = Query(default=5, ge=1, le=20),
    standard: str | None = Query(default=None, description="Optional standard filter e.g. BCP-2021, ACI 318-19"),
) -> dict[str, Any]:
    """Search authoritative BCP-2021, ACI 318-19, ASCE 41, AISC 341, FEMA P-58 & ATC-20 clauses."""
    from agent.code_rag import retrieve_code_clauses

    clauses = retrieve_code_clauses(query=q, top_k=top_k, standard_filter=standard)
    for c in clauses:
        c.setdefault("text", c.get("criteria", ""))
        c.setdefault("score", c.get("relevance_score", 0.0))
    return {
        "query": q,
        "standard_filter": standard,
        "count": len(clauses),
        "clauses": clauses,
    }


@router.get("/api/runs/{run_id}/grounded-clauses")
def api_run_grounded_clauses(run_id: str) -> dict[str, Any]:
    """Ground a persisted simulation run's engineering findings in exact verbatim code clauses."""
    from agent.code_rag import ground_audit_findings

    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    grounded = ground_audit_findings(run)
    return {"run_id": run_id, **grounded}


@router.post("/api/agent/eval")
async def api_agent_eval(req: EvalRequest | None = None) -> dict[str, Any]:
    """Run the deterministic ADK structural benchmark & numeric hallucination guardrail suite."""
    from agent.eval_harness import run_agent_eval_suite

    cfg = req or EvalRequest()
    return await asyncio.to_thread(
        run_agent_eval_suite,
        pop_size=cfg.pop_size,
        generations=cfg.generations,
        seed=cfg.seed,
    )


@router.post("/api/losses/fema-p58")
async def api_losses_fema_p58(req: FemaP58Request) -> dict[str, Any]:
    """Compute component-level FEMA P-58 losses, indoor casualties, and REDi functional recovery time."""
    from engine.fema_p58 import evaluate_fema_p58

    try:
        building, plan, active_run, baseline_run = _resolve_context(
            session_id=req.session_id,
            run_id=req.run_id,
            archetype_id=req.archetype_id,
            building_spec=req.building_spec,
            retrofit_plan=req.retrofit_plan,
        )
        gm = _resolve_gm(req.ground_motion_id or (active_run or {}).get("ground_motion_id"))
        site_class = _normalize_sim_site_class(req.site_class or ((active_run or {}).get("summary") or {}).get("site_class"))

        if baseline_run is not None:
            base_arg: Any = _run_record_to_sim_dict(baseline_run)
        else:
            base_arg = await asyncio.to_thread(
                run_simulation, building, gm, site_class=site_class, record_telemetry=False
            )

        ret_arg: Any = None
        if active_run is not None and baseline_run is not None and active_run["run_id"] != baseline_run["run_id"]:
            ret_arg = _run_record_to_sim_dict(active_run)
        elif plan is not None:
            ret_arg = await asyncio.to_thread(
                run_simulation,
                building,
                gm,
                retrofit_plan=plan,
                site_class=site_class,
                record_telemetry=False,
            )

        return await asyncio.to_thread(
            evaluate_fema_p58,
            building_spec=building,
            baseline_result=base_arg,
            retrofit_result=ret_arg,
            occupancy_type=req.occupancy_type,
            pkr_rate=req.pkr_rate,
            time_of_day=req.time_of_day,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/post-eq/atc20")
async def api_post_eq_atc20(req: Atc20Request) -> dict[str, Any]:
    """Run ATC-20 Post-Earthquake Rapid/Detailed safety tagging (GREEN/YELLOW/RED placard)."""
    from engine.atc20_vision import evaluate_atc20_inspection

    try:
        building = None
        sim_res = None
        if req.session_id or req.run_id or req.archetype_id or req.building_spec:
            building, _plan, active_run, _ = _resolve_context(
                session_id=req.session_id,
                run_id=req.run_id,
                archetype_id=req.archetype_id,
                building_spec=req.building_spec,
            )
            if active_run is not None:
                sim_res = _run_record_to_sim_dict(active_run)
        return await asyncio.to_thread(
            evaluate_atc20_inspection,
            photo_bytes=None,
            damage_observations=req.damage_observations,
            building_spec=building,
            simulation_result=sim_res,
            aftershock_pga_g=req.aftershock_pga_g,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/post-eq/atc20-upload")
async def api_post_eq_atc20_upload(
    file: UploadFile = File(...),
    crack_width_mm: float = Form(default=0.0),
    residual_drift_pct: float = Form(default=0.0),
    column_spalling: bool = Form(default=False),
    rebar_buckling: bool = Form(default=False),
    falling_hazard: bool = Form(default=False),
    aftershock_pga_g: float = Form(default=0.25),
) -> dict[str, Any]:
    """Upload a post-earthquake structural damage photo for multimodal ATC-20 safety tagging."""
    from engine.atc20_vision import evaluate_atc20_inspection

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded damage photo is empty.")
    obs = {
        "crack_width_mm": crack_width_mm,
        "residual_drift_pct": residual_drift_pct,
        "column_spalling": column_spalling,
        "rebar_buckling": rebar_buckling,
        "falling_hazard": falling_hazard,
    }
    return await asyncio.to_thread(
        evaluate_atc20_inspection,
        photo_bytes=content,
        damage_observations=obs,
        aftershock_pga_g=aftershock_pga_g,
    )


@router.post("/api/post-eq/prioritize")
def api_post_eq_prioritize(req: PostEqPrioritizeRequest) -> dict[str, Any]:
    """Rank municipal buildings by Life-Safety Post-EQ Inspection Priority Index and dispatch teams."""
    from engine.atc20_vision import prioritize_post_eq_inspections

    return prioritize_post_eq_inspections(
        buildings=req.buildings,
        epicenter_pga_g=req.epicenter_pga_g,
        available_teams=req.available_teams,
        inspection_hours_per_bldg=req.inspection_hours_per_bldg,
    )


@router.get("/api/shm/sample")
def api_shm_sample(
    true_f1_hz: float = Query(default=2.35, gt=0.2, le=20.0),
    true_f2_hz: float = Query(default=6.8, gt=0.5, le=30.0),
    duration_s: float = Query(default=20.0, gt=2.0, le=120.0),
    fs_hz: float = Query(default=100.0, ge=25.0, le=500.0),
) -> dict[str, Any]:
    """Generate a synthetic 3-axis smartphone ambient-vibration recording and preview FFT modal extraction."""
    from engine.shm_calibration import (
        extract_modal_frequencies,
        generate_sample_phone_recording,
    )

    recording = generate_sample_phone_recording(
        true_f1_hz=true_f1_hz,
        true_f2_hz=true_f2_hz,
        duration_s=duration_s,
        fs_hz=fs_hz,
    )
    modal = extract_modal_frequencies(recording)
    return {
        **recording,
        "modal": modal,
    }


@router.post("/api/shm/calibrate")
async def api_shm_calibrate(req: ShmCalibrateRequest) -> dict[str, Any]:
    """Calibrate an OpenSeesPy building model against smartphone SHM ambient vibration modal period T1."""
    from engine.shm_calibration import calibrate_building_from_shm

    try:
        building, _plan, active_run, _ = _resolve_context(
            session_id=req.session_id,
            run_id=req.run_id,
            archetype_id=req.archetype_id,
            building_spec=req.building_spec,
        )
        site_class = _normalize_sim_site_class(req.site_class or ((active_run or {}).get("summary") or {}).get("site_class"))
        signal_data = req.signal_data if req.signal_data is not None else req.csv_text
        if req.target_T1_s is None and signal_data is None:
            raise HTTPException(
                status_code=400,
                detail="Provide either target_T1_s, csv_text, or signal_data for SHM calibration.",
            )
        return await asyncio.to_thread(
            calibrate_building_from_shm,
            building_spec=building,
            target_T1_s=req.target_T1_s,
            site_class=site_class,
            signal_data=signal_data,
        )
    except HTTPException:
        raise
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/boq/pakistani")
def api_boq_pakistani(req: PakistaniBoqRequest) -> dict[str, Any]:
    """Generate an itemized Pakistani provincial CSR/MRS 2025-2026 BOQ in PKR/USD and PEC tender notice."""
    from engine.pk_boq import generate_pakistani_boq

    try:
        building, plan, active_run, _ = _resolve_context(
            session_id=req.session_id,
            run_id=req.run_id,
            archetype_id=req.archetype_id,
            building_spec=req.building_spec,
            retrofit_plan=req.retrofit_plan,
        )
        sim_res = _run_record_to_sim_dict(active_run) if active_run is not None else None
        return generate_pakistani_boq(
            building_spec=building,
            retrofit_plan=plan or RetrofitPlan(),
            simulation_result=sim_res,
            province=req.province,
            pkr_per_usd=req.pkr_per_usd,
            contractor_overhead_profit_pct=req.contractor_overhead_profit_pct,
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
