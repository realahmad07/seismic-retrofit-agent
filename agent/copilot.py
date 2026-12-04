"""Conversational Structural Copilot for Phase 10B (Google ADK Live + Deterministic Offline Fallback)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections import Counter
from typing import Any, Literal
from uuid import uuid4

from dotenv import load_dotenv
from google.adk.agents import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import ValidationError

from agent.store import run_store
from agent.tools import (
    _run_simulation_locked,
    _safe_list_session_runs,
    _safe_save_run_to_store,
    _valid_bounds_summary,
    _validate_bay_item,
    compute_pareto_frontier,
)
from engine.archetypes import get_ground_motion
from engine.schemas import (
    BaseIsolationSpec,
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    RetrofitConstraints,
    RetrofitPlan,
    SimulationResult,
)
from engine.solver import run_simulation

load_dotenv()

COPILOT_INSTRUCTION = """You are SeismicGuard Structural Copilot, an expert seismic retrofit co-design assistant.

You help structural engineers inspect, modify, and stress-test an active OpenSeesPy building retrofit session.
Rules:
1. Always call `get_active_design_context` first when you need the current building geometry, valid bay/grid_line bounds, active RetrofitPlan, or active metrics.
2. When the user asks to modify braces, dampers, or RC column jackets, call `apply_retrofit_edit(braces_json, dampers_json, jackets_json, edit_summary)` with valid JSON arrays respecting `valid_bounds`.
3. When the user asks to stress-test, audit, or red-team a design, call `stress_test_active_design(run_id)` (pass empty string for the active/latest run).
4. When the user asks to compare runs or check cost/carbon/drift trade-offs, call `compare_session_designs()`.
5. For purely informational questions (e.g., explaining drift, torsion, or why a design failed), answer concisely using verified metrics from `get_active_design_context` or `compare_session_designs` without running unnecessary simulations.
6. Always cite exact `run_id`s, Peak Drift (%), Cost ($), Embodied Carbon (kg CO2e), Torsion Ratio, and Red-Team status from tool outputs. Never invent numbers.
"""


def _is_gemini_configured() -> bool:
    key = (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    return bool(key and key != "your_gemini_api_key_here")


def _summarize_simulation(
    res: SimulationResult,
    *,
    iteration: int,
    label: str,
    rationale: str,
    baseline_drift_pct: float,
    target_drift_pct: float,
) -> dict[str, Any]:
    hinge_counts = Counter(int(item["story"]) for item in res.plastic_hinge_elements)
    critical_story = (
        max(res.story_drifts_pct, key=lambda s: res.story_drifts_pct[s])
        if res.story_drifts_pct
        else 1
    )
    return {
        "iteration": iteration,
        "label": label,
        "rationale": rationale,
        "converged": res.converged,
        "convergence_recoveries": res.convergence_recoveries,
        "T1_sec": res.T1_sec,
        "site_class": res.site_class,
        "aftershock_enabled": res.aftershock_enabled,
        "sa_at_T1_g": res.sa_at_T1_g,
        "max_drift_pct": res.max_drift_pct,
        "mainshock_max_drift_pct": res.mainshock_max_drift_pct,
        "residual_drift_pct": res.residual_drift_pct,
        "aftershock_max_drift_pct": res.aftershock_max_drift_pct,
        "code_limit_drift_pct": res.code_limit_drift_pct,
        "target_drift_pct": target_drift_pct,
        "drift_reduction_pct": round(baseline_drift_pct - res.max_drift_pct, 4),
        "passes_code": res.passes_code,
        "story_drifts_pct": res.story_drifts_pct,
        "story_drifts_x_pct": res.story_drifts_x_pct,
        "story_drifts_y_pct": res.story_drifts_y_pct,
        "peak_base_shear_kn": res.peak_base_shear_kn,
        "max_torsion_ratio": res.max_torsion_ratio,
        "torsional_irregularity": res.torsional_irregularity,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": len(res.plastic_hinge_elements),
        "plastic_hinges_by_story": dict(sorted(hinge_counts.items())),
        "critical_story": critical_story,
        "retrofit_steel_mass_kg": res.retrofit_steel_mass_kg,
        "damper_count": res.damper_count,
        "jacket_concrete_m3": res.jacket_concrete_m3,
        "estimated_retrofit_cost_usd": res.estimated_retrofit_cost_usd,
        "total_cost_usd": res.estimated_retrofit_cost_usd,
        "embodied_carbon_kg_co2e": res.embodied_carbon_kg_co2e,
        "boq": res.boq,
        "runtime_sec": res.runtime_sec,
    }


def _compact_run_view(run: dict[str, Any]) -> dict[str, Any]:
    """Return a compact (<2 KB) view of a run without raw telemetry."""
    s = run.get("summary") or {}
    rt = run.get("red_team_report")
    return {
        "run_id": run["run_id"],
        "iteration": int(run.get("iteration", 0)),
        "label": run.get("label", ""),
        "braces_count": len(run.get("braces") or []),
        "dampers_count": len(run.get("dampers") or []),
        "jackets_count": len(run.get("jackets") or []),
        "max_drift_pct": s.get("max_drift_pct"),
        "passes_code": s.get("passes_code"),
        "estimated_retrofit_cost_usd": s.get("estimated_retrofit_cost_usd"),
        "embodied_carbon_kg_co2e": s.get("embodied_carbon_kg_co2e"),
        "peak_base_shear_kn": s.get("peak_base_shear_kn"),
        "max_torsion_ratio": s.get("max_torsion_ratio"),
        "story_drifts_pct": s.get("story_drifts_pct"),
        "red_team_passed": (
            rt.get("red_team_passed")
            if isinstance(rt, dict)
            else s.get("red_team_passed")
        ),
    }


def _execute_plan_simulation(
    *,
    session_id: str,
    building: BuildingSpec,
    building_spec_dict: dict[str, Any],
    ground_motion_id: str,
    site_class: str,
    aftershock: bool,
    constraints: RetrofitConstraints,
    baseline_drift_pct: float,
    source_ifc_path: str | None,
    plan: RetrofitPlan,
    edit_summary: str,
) -> dict[str, Any]:
    """Run OpenSeesPy simulation for a RetrofitPlan and persist as 'Copilot Edit'."""
    gm = get_ground_motion(ground_motion_id)
    res = _run_simulation_locked(
        building,
        gm,
        retrofit_plan=plan,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
    )
    existing_runs = _safe_list_session_runs(session_id)
    next_iter = max((int(r.get("iteration", 0)) for r in existing_runs), default=0) + 1
    label = "Copilot Edit"
    summary = _summarize_simulation(
        res,
        iteration=next_iter,
        label=label,
        rationale=edit_summary,
        baseline_drift_pct=baseline_drift_pct,
        target_drift_pct=constraints.target_drift_pct,
    )
    new_run_id = _safe_save_run_to_store(
        session_id=session_id,
        iteration=next_iter,
        label=label,
        building_spec=building_spec_dict,
        ground_motion_id=gm.id,
        braces=[b.model_dump() for b in plan.braces],
        dampers=[d.model_dump() for d in plan.dampers],
        jackets=[j.model_dump() for j in plan.jackets],
        base_isolation=plan.base_isolation.model_dump() if plan.base_isolation else None,
        source_ifc_path=source_ifc_path,
        boq=res.boq,
        summary=summary,
        telemetry=res.telemetry,
    )
    saved = run_store.get_run(new_run_id) or run_store.runs.get(new_run_id)
    assert saved is not None
    return saved


def _execute_red_team_for_run(
    *,
    run_id: str,
    constraints: RetrofitConstraints,
    baseline_shear: float,
    site_class: str,
    aftershock: bool,
) -> dict[str, Any]:
    """Run the 4-scenario Red-Team stress test on run_id and persist via run_store."""
    run = run_store.get_run(run_id)
    if run is None:
        raise KeyError(f"Run '{run_id}' not found in RunStore.")

    building = BuildingSpec.model_validate(run["building_spec"])
    plan = RetrofitPlan(
        braces=[BraceSpec.model_validate(b) for b in run.get("braces", [])],
        dampers=[DamperSpec.model_validate(d) for d in run.get("dampers", [])],
        jackets=[ColumnJacketSpec.model_validate(j) for j in run.get("jackets", [])],
        base_isolation=(
            BaseIsolationSpec.model_validate(run["base_isolation"])
            if run.get("base_isolation")
            else None
        ),
    )

    stress_matrix = [
        ("muzaffarabad_2005_z4_0deg", "muzaffarabad_2005_z4", 0.0),
        ("muzaffarabad_2005_z4_90deg", "muzaffarabad_2005_z4", 90.0),
        ("quetta_chaman_z4_0deg", "quetta_chaman_z4", 0.0),
        ("islamabad_margalla_z3_0deg", "islamabad_margalla_z3", 0.0),
    ]
    scenarios: list[dict[str, Any]] = []
    failure_reasons: list[str] = []

    for label_sc, gm_id, angle in stress_matrix:
        gm = get_ground_motion(gm_id)
        res = _run_simulation_locked(
            building,
            gm,
            retrofit_plan=plan,
            bidirectional=True,
            excitation_angle_deg=angle,
            site_class=site_class,
            aftershock=aftershock,
        )
        ok_drift = res.converged and res.max_drift_pct <= constraints.target_drift_pct
        ok_torsion = res.max_torsion_ratio <= 1.25
        ok_shear = (
            constraints.max_base_shear_ratio is None
            or baseline_shear <= 0.0
            or res.peak_base_shear_kn
            <= baseline_shear * constraints.max_base_shear_ratio
        )
        passed = ok_drift and ok_torsion and ok_shear

        if not ok_drift:
            axis_note = (
                "Y-axis lateral weakness"
                if abs(angle - 90.0) < 1e-3
                else "excessive drift"
            )
            failure_reasons.append(
                f"{label_sc}: drift {res.max_drift_pct:.2f}% > {constraints.target_drift_pct:.2f}% ({axis_note})"
            )
        if not ok_torsion:
            failure_reasons.append(
                f"{label_sc}: torsion ratio {res.max_torsion_ratio:.3f} > 1.25"
            )
        if not ok_shear:
            failure_reasons.append(
                f"{label_sc}: base shear {res.peak_base_shear_kn:.1f} kN exceeded cap"
            )

        scenarios.append(
            {
                "name": label_sc,
                "max_drift_pct": res.max_drift_pct,
                "residual_drift_pct": res.residual_drift_pct,
                "sa_at_T1_g": res.sa_at_T1_g,
                "max_torsion_ratio": res.max_torsion_ratio,
                "peak_base_shear_kn": res.peak_base_shear_kn,
                "passed": passed,
            }
        )

    worst = max(scenarios, key=lambda sc: sc["max_drift_pct"])
    report = {
        "run_id": run_id,
        "site_class": site_class,
        "aftershock_enabled": aftershock,
        "red_team_passed": all(sc["passed"] for sc in scenarios),
        "scenarios": scenarios,
        "worst_case_scenario": worst["name"],
        "failure_reasons": failure_reasons,
    }
    try:
        run_store.update_run_red_team(run_id, report)
    except (sqlite3.OperationalError, sqlite3.DatabaseError, PermissionError, OSError):
        run["red_team_report"] = report
        if isinstance(run.get("summary"), dict):
            run["summary"]["red_team_passed"] = bool(report.get("red_team_passed"))
    return report


def _symmetric_perim_dampers(
    building: BuildingSpec,
    stories: list[int],
    pattern: Literal["DIAGONAL", "CHEVRON"] = "DIAGONAL",
    axes: tuple[Literal["X", "Y"], ...] = ("X", "Y"),
) -> list[DamperSpec]:
    """Create symmetric perimeter DamperSpec units across opposite grid lines."""
    x_perim = [0] if len(building.y_bays) == 0 else [0, len(building.y_bays)]
    y_perim = [0] if len(building.x_bays) == 0 else [0, len(building.x_bays)]
    items: list[DamperSpec] = []
    for s in stories:
        if "X" in axes:
            for g in x_perim:
                items.append(
                    DamperSpec(
                        story=s,
                        axis="X",
                        bay_index=0,
                        grid_line=g,
                        pattern=pattern,
                    )
                )
        if "Y" in axes:
            for g in y_perim:
                items.append(
                    DamperSpec(
                        story=s,
                        axis="Y",
                        bay_index=0,
                        grid_line=g,
                        pattern=pattern,
                    )
                )
    return items


def _symmetric_perim_braces(
    building: BuildingSpec,
    stories: list[int],
    pattern: Literal["X_BRACE", "DIAGONAL", "CHEVRON"] = "DIAGONAL",
    axes: tuple[Literal["X", "Y"], ...] = ("X", "Y"),
    area_cm2: float = 25.0,
) -> list[BraceSpec]:
    """Create symmetric perimeter BraceSpec units across opposite grid lines."""
    x_perim = [0] if len(building.y_bays) == 0 else [0, len(building.y_bays)]
    y_perim = [0] if len(building.x_bays) == 0 else [0, len(building.x_bays)]
    items: list[BraceSpec] = []
    for s in stories:
        if "X" in axes:
            for g in x_perim:
                items.append(
                    BraceSpec(
                        story=s,
                        axis="X",
                        bay_index=0,
                        grid_line=g,
                        pattern=pattern,
                        area_cm2=area_cm2,
                    )
                )
        if "Y" in axes:
            for g in y_perim:
                items.append(
                    BraceSpec(
                        story=s,
                        axis="Y",
                        bay_index=0,
                        grid_line=g,
                        pattern=pattern,
                        area_cm2=area_cm2,
                    )
                )
    return items


def _dedup_dampers(existing: list[DamperSpec], additions: list[DamperSpec]) -> list[DamperSpec]:
    seen = {(d.story, d.axis, d.bay_index, d.grid_line) for d in existing}
    out = list(existing)
    for d in additions:
        key = (d.story, d.axis, d.bay_index, d.grid_line)
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def _dedup_braces(existing: list[BraceSpec], additions: list[BraceSpec]) -> list[BraceSpec]:
    seen = {(b.story, b.axis, b.bay_index, b.grid_line) for b in existing}
    out = list(existing)
    for b in additions:
        key = (b.story, b.axis, b.bay_index, b.grid_line)
        if key not in seen:
            seen.add(key)
            out.append(b)
    return out


def _extract_story_number(
    text: str, n_stories: int, default: int, near_keyword: str | None = None
) -> int:
    if near_keyword and near_keyword in text:
        idx = text.find(near_keyword)
        window = text[max(0, idx - 25) : idx + len(near_keyword) + 25]
        m_win = re.search(r"(?:story\s*|s)(\d+)", window)
        if m_win:
            val = int(m_win.group(1))
            return min(max(1, val), n_stories)
    match = re.search(r"(?:story\s*|s)(\d+)", text)
    if not match:
        return min(max(1, default), n_stories)
    val = int(match.group(1))
    return min(max(1, val), n_stories)


async def _run_live_adk_turn(
    *,
    session_id: str,
    message: str,
    active_run: dict[str, Any],
    baseline_run: dict[str, Any],
    building: BuildingSpec,
    building_spec_dict: dict[str, Any],
    ground_motion_id: str,
    site_class: str,
    aftershock: bool,
    constraints: RetrofitConstraints,
) -> dict[str, Any]:
    """Run one conversational turn with Google ADK LlmAgent and 4 session-bound tools."""
    baseline_drift = float((baseline_run.get("summary") or {}).get("max_drift_pct", 0.0))
    baseline_shear = float(
        (baseline_run.get("summary") or {}).get("peak_base_shear_kn", 0.0)
    )
    source_ifc_path = baseline_run.get("source_ifc_path")

    turn_state: dict[str, Any] = {
        "active_run_id": active_run["run_id"],
        "created_run_id": None,
        "red_team_report": None,
        "tool_actions": [],
    }

    def get_active_design_context() -> dict[str, Any]:
        """Return compact active building, bounds, constraints, RetrofitPlan, and metrics (< 2 KB)."""
        turn_state["tool_actions"].append("get_active_design_context")
        cur_run = run_store.get_run(turn_state["active_run_id"]) or active_run
        return {
            "session_id": session_id,
            "active_run": _compact_run_view(cur_run),
            "building_name": building.name,
            "valid_bounds": _valid_bounds_summary(building),
            "ground_motion_id": ground_motion_id,
            "site_class": site_class,
            "aftershock": aftershock,
            "constraints": constraints.model_dump(),
            "active_plan": {
                "braces": cur_run.get("braces") or [],
                "dampers": cur_run.get("dampers") or [],
                "jackets": cur_run.get("jackets") or [],
            },
        }

    def apply_retrofit_edit(
        braces_json: str,
        dampers_json: str,
        jackets_json: str,
        edit_summary: str,
        base_isolation_json: str = "",
    ) -> dict[str, Any]:
        """Validate and simulate a modified RetrofitPlan in OpenSeesPy and persist to RunStore."""
        turn_state["tool_actions"].append("apply_retrofit_edit")

        def _parse_arr(raw: str, name: str) -> tuple[list[Any] | None, str | None]:
            try:
                parsed = json.loads((raw or "[]").strip() or "[]")
            except json.JSONDecodeError as exc:
                return None, f"Invalid JSON in {name}: {exc}"
            if not isinstance(parsed, list):
                return None, f"{name} must be a JSON array."
            return parsed, None

        raw_b, err_b = _parse_arr(braces_json, "braces_json")
        raw_d, err_d = _parse_arr(dampers_json, "dampers_json")
        raw_j, err_j = _parse_arr(jackets_json, "jackets_json")
        for err in (err_b, err_d, err_j):
            if err:
                return {"status": "validation_error", "error": err}

        assert raw_b is not None and raw_d is not None and raw_j is not None
        brace_specs: list[BraceSpec] = []
        for idx, item in enumerate(raw_b):
            try:
                b = BraceSpec.model_validate(item)
            except ValidationError as exc:
                return {"status": "validation_error", "error": f"Brace {idx}: {exc}"}
            berr = _validate_bay_item(
                b.story, b.axis, b.bay_index, b.grid_line, building, "Brace"
            )
            if berr:
                return {"status": "validation_error", "error": berr}
            brace_specs.append(b)

        damper_specs: list[DamperSpec] = []
        for idx, item in enumerate(raw_d):
            try:
                d = DamperSpec.model_validate(item)
            except ValidationError as exc:
                return {"status": "validation_error", "error": f"Damper {idx}: {exc}"}
            derr = _validate_bay_item(
                d.story, d.axis, d.bay_index, d.grid_line, building, "Damper"
            )
            if derr:
                return {"status": "validation_error", "error": derr}
            damper_specs.append(d)

        jacket_specs: list[ColumnJacketSpec] = []
        n_stories = len(building.story_heights)
        for idx, item in enumerate(raw_j):
            try:
                j = ColumnJacketSpec.model_validate(item)
            except ValidationError as exc:
                return {"status": "validation_error", "error": f"Jacket {idx}: {exc}"}
            if j.story < 1 or j.story > n_stories:
                return {
                    "status": "validation_error",
                    "error": f"Jacket story={j.story} out of bounds 1..{n_stories}.",
                }
            jacket_specs.append(j)

        base_iso_spec: BaseIsolationSpec | None = None
        iso_txt = (base_isolation_json or "").strip()
        if iso_txt and iso_txt != "{}":
            try:
                iso_data = json.loads(iso_txt)
                if not isinstance(iso_data, dict):
                    return {
                        "status": "validation_error",
                        "error": "base_isolation_json must be a JSON object.",
                    }
                base_iso_spec = BaseIsolationSpec.model_validate(iso_data)
            except (json.JSONDecodeError, ValidationError) as exc:
                return {
                    "status": "validation_error",
                    "error": f"Invalid base_isolation_json: {exc}",
                }

        plan = RetrofitPlan(
            braces=brace_specs,
            dampers=damper_specs,
            jackets=jacket_specs,
            base_isolation=base_iso_spec,
        )
        saved = _execute_plan_simulation(
            session_id=session_id,
            building=building,
            building_spec_dict=building_spec_dict,
            ground_motion_id=ground_motion_id,
            site_class=site_class,
            aftershock=aftershock,
            constraints=constraints,
            baseline_drift_pct=baseline_drift,
            source_ifc_path=source_ifc_path,
            plan=plan,
            edit_summary=edit_summary,
        )
        turn_state["created_run_id"] = saved["run_id"]
        turn_state["active_run_id"] = saved["run_id"]
        return _compact_run_view(saved)

    def stress_test_active_design(run_id: str = "") -> dict[str, Any]:
        """Run the 4-scenario Red-Team stress test on run_id (or active run) and persist."""
        turn_state["tool_actions"].append("stress_test_active_design")
        target_id = (run_id or "").strip() or turn_state["active_run_id"]
        report = _execute_red_team_for_run(
            run_id=target_id,
            constraints=constraints,
            baseline_shear=baseline_shear,
            site_class=site_class,
            aftershock=aftershock,
        )
        turn_state["red_team_report"] = report
        return report

    def compare_session_designs() -> dict[str, Any]:
        """Return compact Pareto frontier winners and run metrics for the session."""
        turn_state["tool_actions"].append("compare_session_designs")
        pareto = compute_pareto_frontier(session_id)
        return {
            "session_id": session_id,
            "winners": pareto.get("winners", {}),
            "runs": pareto.get("all_runs_compact", [])[:12],
        }

    model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    agent = LlmAgent(
        name="structural_copilot_agent",
        model=model_name,
        description="Interactive structural retrofit co-design copilot.",
        instruction=COPILOT_INSTRUCTION,
        tools=[
            get_active_design_context,
            apply_retrofit_edit,
            stress_test_active_design,
            compare_session_designs,
        ],
        generate_content_config=types.GenerateContentConfig(temperature=0.2),
    )

    app_name = "seismic_guard_copilot"
    user_id = "structural_engineer"
    adk_session_id = f"copilot_{session_id}_{uuid4().hex[:8]}"
    session_service = InMemorySessionService()
    await session_service.create_session(
        app_name=app_name,
        user_id=user_id,
        session_id=adk_session_id,
        state={"session_id": session_id},
    )
    runner = Runner(
        app_name=app_name,
        agent=agent,
        session_service=session_service,
    )
    content = types.Content(
        role="user",
        parts=[types.Part.from_text(text=message)],
    )

    reply_chunks: list[str] = []
    async for event in runner.run_async(
        user_id=user_id,
        session_id=adk_session_id,
        new_message=content,
    ):
        if event.is_final_response():
            parts = getattr(getattr(event, "content", None), "parts", None) or []
            for part in parts:
                txt = getattr(part, "text", None)
                if txt and not getattr(part, "thought", False):
                    reply_chunks.append(txt)

    reply_text = "\n".join(reply_chunks).strip()
    if not reply_text:
        raise RuntimeError("Empty response from Gemini ADK copilot.")

    created_run = (
        run_store.get_run(turn_state["created_run_id"])
        if turn_state["created_run_id"]
        else None
    )
    pareto = compute_pareto_frontier(session_id)
    return {
        "session_id": session_id,
        "reply_text": reply_text,
        "copilot_mode": "gemini_adk",
        "tool_actions": turn_state["tool_actions"],
        "created_run": created_run,
        "red_team_report": turn_state["red_team_report"],
        "pareto": pareto,
    }


def _run_offline_parser_turn(
    *,
    session_id: str,
    message: str,
    active_run: dict[str, Any],
    baseline_run: dict[str, Any],
    building: BuildingSpec,
    building_spec_dict: dict[str, Any],
    ground_motion_id: str,
    site_class: str,
    aftershock: bool,
    constraints: RetrofitConstraints,
) -> dict[str, Any]:
    """Deterministic offline parser that executes real OpenSeesPy edits & Red-Team audits."""
    text = message.lower().strip()
    n_stories = len(building.story_heights)
    baseline_drift = float((baseline_run.get("summary") or {}).get("max_drift_pct", 0.0))
    baseline_shear = float(
        (baseline_run.get("summary") or {}).get("peak_base_shear_kn", 0.0)
    )
    source_ifc_path = baseline_run.get("source_ifc_path")

    braces = [BraceSpec.model_validate(b) for b in (active_run.get("braces") or [])]
    dampers = [DamperSpec.model_validate(d) for d in (active_run.get("dampers") or [])]
    jackets = [
        ColumnJacketSpec.model_validate(j) for j in (active_run.get("jackets") or [])
    ]
    base_isolation = (
        BaseIsolationSpec.model_validate(active_run["base_isolation"])
        if active_run.get("base_isolation")
        else None
    )

    tool_actions: list[str] = []
    edit_notes: list[str] = []
    modified = False

    wants_open_ground = any(
        kw in text
        for kw in (
            "open ground floor",
            "ground floor open",
            "open ground",
            "remove story 1 brace",
            "removing story 1 brace",
            "no s1 brace",
            "no story 1 brace",
            "driveway",
        )
    ) or bool(re.search(r"(?:remove|removing|strip|no)\s+(?:story\s*1|s1)\s+brace", text))
    wants_jacket = "jacket" in text
    wants_damper = any(kw in text for kw in ("damper", "viscous"))
    explicit_brace_pat = any(
        kw in text
        for kw in ("x-brace", "x brace", "chevron brace", "diagonal brace")
    )
    damper_only_pat = any(
        kw in text for kw in ("chevron damper", "diagonal damper")
    )
    wants_pattern = explicit_brace_pat or (
        any(kw in text for kw in ("chevron", "diagonal"))
        and not wants_damper
        and not damper_only_pat
    )
    wants_y_axis = any(kw in text for kw in ("y-axis", "y axis", "torsion", "90"))
    wants_cheaper = any(
        kw in text for kw in ("cheaper", "reduce cost", "lighter", "budget", "save cost")
    )
    wants_red_team = any(
        kw in text for kw in ("red team", "red-team", "stress test", "audit")
    )
    wants_base_isolation = any(
        kw in text
        for kw in ("base isolation", "base-isolation", "isolator", "lead rubber", "lrb")
    )

    if wants_base_isolation:
        base_isolation = BaseIsolationSpec(enabled=True, target_period_s=2.2)
        before_cnt = len(braces)
        braces = [b for b in braces if b.story != 1]
        removed = before_cnt - len(braces)
        edit_notes.append(
            f"Enabled Lead-Rubber Base Isolation (T=2.2s)"
            + (f" and removed {removed} Story 1 brace(s)" if removed else "")
        )
        modified = True

    if wants_open_ground:
        before_cnt = len(braces)
        braces = [b for b in braces if b.story != 1]
        removed = before_cnt - len(braces)
        if not any(j.story == 1 for j in jackets):
            jackets.append(ColumnJacketSpec(story=1, added_thickness_m=0.12))
        damper_stories = [1, 2] if n_stories >= 2 else [1]
        dampers = _dedup_dampers(
            dampers, _symmetric_perim_dampers(building, damper_stories, "DIAGONAL")
        )
        edit_notes.append(
            f"Removed {removed} Story 1 brace(s), ensured Story 1 RC column jacket (0.12 m), "
            f"and added symmetric Story {'/'.join(map(str, damper_stories))} DIAGONAL dampers"
        )
        modified = True

    if wants_jacket:
        target_story = _extract_story_number(
            text, n_stories, default=1, near_keyword="jacket"
        )
        if not any(j.story == target_story for j in jackets):
            jackets.append(ColumnJacketSpec(story=target_story, added_thickness_m=0.12))
            edit_notes.append(
                f"Added Story {target_story} RC column jacket (+0.12 m/face)"
            )
            modified = True

    if wants_damper:
        target_story = _extract_story_number(
            text,
            n_stories,
            default=(2 if n_stories >= 2 else 1),
            near_keyword="damper" if "damper" in text else "viscous",
        )
        damper_pat = "CHEVRON" if "chevron" in text else "DIAGONAL"
        new_dampers = _symmetric_perim_dampers(building, [target_story], damper_pat)
        before_d = len(dampers)
        dampers = _dedup_dampers(dampers, new_dampers)
        if len(dampers) == before_d:
            # Update pattern on that story if dampers already existed there
            dampers = [
                d.model_copy(update={"pattern": damper_pat})
                if d.story == target_story
                else d
                for d in dampers
            ]
        edit_notes.append(
            f"Configured symmetric Story {target_story} {damper_pat} viscous dampers"
        )
        modified = True

    if wants_pattern:
        if "chevron" in text:
            target_pat: Literal["X_BRACE", "DIAGONAL", "CHEVRON"] = "CHEVRON"
        elif "diagonal" in text:
            target_pat = "DIAGONAL"
        else:
            target_pat = "X_BRACE"

        if braces:
            braces = [b.model_copy(update={"pattern": target_pat}) for b in braces]
            edit_notes.append(f"Switched {len(braces)} braces to {target_pat}")
        else:
            stories = (
                list(range(2, n_stories + 1))
                if (wants_open_ground and n_stories >= 2)
                else list(range(1, n_stories + 1))
            )
            braces = _symmetric_perim_braces(building, stories, target_pat)
            edit_notes.append(
                f"Added symmetric perimeter {target_pat} braces on stories {stories}"
            )
        modified = True

    if wants_y_axis:
        y_stories = sorted({b.story for b in braces}) or (
            list(range(2, n_stories + 1))
            if (wants_open_ground and n_stories >= 2)
            else list(range(1, n_stories + 1))
        )
        if wants_open_ground:
            y_stories = [s for s in y_stories if s != 1]
        if y_stories:
            braces = _dedup_braces(
                braces,
                _symmetric_perim_braces(
                    building, y_stories, pattern="DIAGONAL", axes=("Y",)
                ),
            )
        damper_stories = [1] if wants_open_ground else [min(2, n_stories)]
        dampers = _dedup_dampers(
            dampers,
            _symmetric_perim_dampers(
                building, damper_stories, pattern="DIAGONAL", axes=("Y",)
            ),
        )
        edit_notes.append("Added symmetric Y-axis perimeter bracing/damping for torsion & 90deg control")
        modified = True

    if wants_cheaper:
        if braces:
            braces = [
                b.model_copy(
                    update={
                        "area_cm2": round(max(18.0, b.area_cm2 * 0.8), 1),
                        "pattern": "DIAGONAL" if b.pattern == "X_BRACE" else b.pattern,
                    }
                )
                for b in braces
            ]
            edit_notes.append(
                "Trimmed brace cross-sectional areas by ~20% (min 18.0 cm2) and switched X_BRACE to DIAGONAL"
            )
            modified = True

    created_run: dict[str, Any] | None = None
    target_run = active_run

    if modified:
        plan = RetrofitPlan(
            braces=braces,
            dampers=dampers,
            jackets=jackets,
            base_isolation=base_isolation,
        )
        created_run = _execute_plan_simulation(
            session_id=session_id,
            building=building,
            building_spec_dict=building_spec_dict,
            ground_motion_id=ground_motion_id,
            site_class=site_class,
            aftershock=aftershock,
            constraints=constraints,
            baseline_drift_pct=baseline_drift,
            source_ifc_path=source_ifc_path,
            plan=plan,
            edit_summary="; ".join(edit_notes),
        )
        target_run = created_run
        tool_actions.append("apply_retrofit_edit")

    red_team_report: dict[str, Any] | None = None
    if wants_red_team:
        red_team_report = _execute_red_team_for_run(
            run_id=target_run["run_id"],
            constraints=constraints,
            baseline_shear=baseline_shear,
            site_class=site_class,
            aftershock=aftershock,
        )
        tool_actions.append("stress_test_active_design")
        if created_run is not None:
            created_run = run_store.get_run(created_run["run_id"])

    if not modified and not wants_red_team:
        tool_actions.append("get_active_design_context")

    pareto = compute_pareto_frontier(session_id)
    s = target_run.get("summary") or {}
    drift = float(s.get("max_drift_pct", 0.0))
    cost = float(s.get("estimated_retrofit_cost_usd", 0.0))
    carbon = float(s.get("embodied_carbon_kg_co2e", 0.0))
    torsion = float(s.get("max_torsion_ratio", 1.0))
    passes = bool(s.get("passes_code", False))

    parts: list[str] = []
    if modified:
        parts.append(f"Applied Copilot Edit ({target_run['run_id']}): {'; '.join(edit_notes)}.")
        parts.append(
            f"OpenSeesPy results: Max Drift {drift:.2f}% ({'PASS' if passes else 'FAIL'} <= {constraints.target_drift_pct:.2f}%), "
            f"Cost ${cost:,.0f}, Carbon {carbon:,.0f} kg CO2e, Torsion {torsion:.2f}."
        )
    else:
        parts.append(
            f"Active design {target_run['run_id']} ({target_run.get('label', '')}): "
            f"Max Drift {drift:.2f}% ({'PASS' if passes else 'FAIL'} <= {constraints.target_drift_pct:.2f}%), "
            f"Cost ${cost:,.0f}, Carbon {carbon:,.0f} kg CO2e, Torsion {torsion:.2f}, "
            f"{len(braces)} braces, {len(dampers)} dampers, {len(jackets)} jacketed stories."
        )

    if red_team_report is not None:
        rt_status = "PASS" if red_team_report["red_team_passed"] else "FAIL"
        parts.append(
            f"Red-Team 4-scenario stress test: {rt_status} "
            f"(worst case: {red_team_report['worst_case_scenario']})."
        )
        if red_team_report["failure_reasons"]:
            parts.append("Issues: " + "; ".join(red_team_report["failure_reasons"]))

    return {
        "session_id": session_id,
        "reply_text": " ".join(parts),
        "copilot_mode": "offline_parser",
        "tool_actions": tool_actions,
        "created_run": created_run,
        "red_team_report": red_team_report,
        "pareto": pareto,
    }


async def run_copilot_turn(
    session_id: str,
    message: str,
    active_run_id: str | None = None,
) -> dict[str, Any]:
    """Execute one conversational structural copilot turn (Live Gemini ADK or Offline Parser)."""
    runs = run_store.list_session_runs(session_id)
    if not runs:
        raise KeyError(f"Session '{session_id}' not found in RunStore.")

    active_run: dict[str, Any] | None = None
    if active_run_id:
        active_run = next((r for r in runs if r["run_id"] == active_run_id), None)
    if active_run is None:
        active_run = run_store.get_best_passing_run(session_id) or runs[-1]

    baseline_run = next((r for r in runs if int(r.get("iteration", -1)) == 0), runs[0])
    building_spec_dict = active_run["building_spec"]
    building = BuildingSpec.model_validate(building_spec_dict)
    ground_motion_id = str(
        active_run.get("ground_motion_id")
        or baseline_run.get("ground_motion_id")
        or "muzaffarabad_2005_z4"
    )
    active_summary = active_run.get("summary") or {}
    base_summary = baseline_run.get("summary") or {}
    site_class = str(
        active_summary.get("site_class") or base_summary.get("site_class") or "D"
    ).strip().upper()
    aftershock = bool(
        active_summary.get(
            "aftershock_enabled", base_summary.get("aftershock_enabled", False)
        )
    )
    target_drift = float(
        active_summary.get("target_drift_pct")
        or active_summary.get("code_limit_drift_pct")
        or 2.0
    )
    constraints = RetrofitConstraints(target_drift_pct=target_drift)

    if _is_gemini_configured():
        try:
            return await _run_live_adk_turn(
                session_id=session_id,
                message=message,
                active_run=active_run,
                baseline_run=baseline_run,
                building=building,
                building_spec_dict=building_spec_dict,
                ground_motion_id=ground_motion_id,
                site_class=site_class,
                aftershock=aftershock,
                constraints=constraints,
            )
        except Exception:
            pass

    return _run_offline_parser_turn(
        session_id=session_id,
        message=message,
        active_run=active_run,
        baseline_run=baseline_run,
        building=building,
        building_spec_dict=building_spec_dict,
        ground_motion_id=ground_motion_id,
        site_class=site_class,
        aftershock=aftershock,
        constraints=constraints,
    )
