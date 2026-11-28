"""Deterministic Google ADK Function Tools for SeismicGuard structural retrofit optimization."""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from google.adk.tools import ToolContext
from pydantic import ValidationError

from agent.store import run_store
from engine.archetypes import get_archetype, get_ground_motion
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.schemas import BraceSpec, BuildingSpec, SimulationResult
from engine.solver import run_simulation


def _get_session_id(tool_context: ToolContext) -> str:
    """Resolve stable session_id from ADK ToolContext or mock state."""
    session = getattr(tool_context, "session", None)
    sid = getattr(session, "id", None) if session is not None else None
    if sid:
        return str(sid)
    return str(tool_context.state.get("session_id", "default_session"))


def _summarize_hinges(res: SimulationResult) -> tuple[int, dict[int, int]]:
    """Count total plastic hinges and per-story plastic hinge counts."""
    counts = Counter(int(item["story"]) for item in res.plastic_hinge_elements)
    return len(res.plastic_hinge_elements), dict(sorted(counts.items()))


def _valid_bounds_summary(building: BuildingSpec) -> dict[str, Any]:
    """Return valid 1-indexed story and 0-indexed bay/grid_line bounds for BraceSpec."""
    return {
        "valid_stories": list(range(1, len(building.story_heights) + 1)),
        "X_axis_bay_indices": list(range(len(building.x_bays))),
        "X_axis_grid_lines": list(range(len(building.y_bays) + 1)),
        "Y_axis_bay_indices": list(range(len(building.y_bays))),
        "Y_axis_grid_lines": list(range(len(building.x_bays) + 1)),
    }


def _validate_brace_bounds(brace: BraceSpec, building: BuildingSpec) -> str | None:
    """Return an error string if BraceSpec coordinates exceed BuildingSpec grid bounds."""
    n_stories = len(building.story_heights)
    if brace.story < 1 or brace.story > n_stories:
        return f"Brace story={brace.story} is out of bounds; valid stories are 1..{n_stories}."
    if brace.axis == "X":
        if brace.bay_index < 0 or brace.bay_index >= len(building.x_bays):
            return f"X-axis bay_index={brace.bay_index} out of bounds; valid 0..{len(building.x_bays) - 1}."
        if brace.grid_line < 0 or brace.grid_line > len(building.y_bays):
            return f"X-axis grid_line={brace.grid_line} out of bounds; valid 0..{len(building.y_bays)}."
    else:
        if brace.bay_index < 0 or brace.bay_index >= len(building.y_bays):
            return f"Y-axis bay_index={brace.bay_index} out of bounds; valid 0..{len(building.y_bays) - 1}."
        if brace.grid_line < 0 or brace.grid_line > len(building.x_bays):
            return f"Y-axis grid_line={brace.grid_line} out of bounds; valid 0..{len(building.x_bays)}."
    return None


def inspect_structure(
    source_type: str,
    source_id_or_path: str,
    ground_motion_id: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Load a building from an archetype ID or OpenBIM .ifc file and set the active ground motion.

    Args:
        source_type: Either "archetype" or "ifc".
        source_id_or_path: Archetype ID (e.g. "lahore_soft_story_3f") or path to an .ifc file.
        ground_motion_id: Ground motion ID (e.g. "muzaffarabad_2005_z4").
        tool_context: ADK-injected ToolContext holding session state.

    Returns:
        Compact building geometry, valid BraceSpec bounds, soft-story indicator, and ground motion metadata.
    """
    src_kind = source_type.strip().lower()
    metadata: dict[str, Any] | None = None

    try:
        if src_kind == "archetype":
            building = get_archetype(source_id_or_path.strip())
        elif src_kind == "ifc":
            building, metadata = parse_ifc_to_building_spec(source_id_or_path.strip())
        else:
            return {"error": f"Unsupported source_type '{source_type}'. Expected 'archetype' or 'ifc'."}
        gm = get_ground_motion(ground_motion_id.strip())
    except Exception as exc:
        return {"error": str(exc)}

    tool_context.state["building_spec"] = building.model_dump()
    tool_context.state["ground_motion_id"] = gm.id
    tool_context.state["iteration"] = 0
    tool_context.state["baseline_summary"] = None
    if metadata is not None:
        tool_context.state["ifc_metadata"] = metadata

    payload: dict[str, Any] = {
        "status": "loaded",
        "source_type": src_kind,
        "building_id": building.id or building.name,
        "name": building.name,
        "x_bays_m": building.x_bays,
        "y_bays_m": building.y_bays,
        "story_heights_m": building.story_heights,
        "col_size_m": building.col_size_m,
        "beam_w_m": building.beam_w_m,
        "beam_h_m": building.beam_h_m,
        "soft_story_factor": building.soft_story_factor,
        "floor_mass_per_node_t": building.floor_mass_per_node_t,
        "concrete_fc_kpa": building.concrete_fc_kpa,
        "rebar_fy_kpa": building.rebar_fy_kpa,
        "ground_motion": {
            "id": gm.id,
            "name": gm.name,
            "pga_g": gm.pga_g,
            "dominant_freq_hz": gm.dominant_freq_hz,
            "duration_s": gm.duration_s,
        },
        "brace_placement_bounds": _valid_bounds_summary(building),
    }
    if metadata is not None:
        payload["ifc_metadata"] = metadata
    return payload


def run_baseline_simulation(tool_context: ToolContext) -> dict[str, Any]:
    """Run the unretrofitted 3D nonlinear OpenSeesPy baseline simulation for the active structure.

    Args:
        tool_context: ADK-injected ToolContext holding active building_spec and ground_motion_id.

    Returns:
        Compact baseline seismic performance metrics (without raw 3D telemetry frames).
    """
    raw_spec = tool_context.state.get("building_spec")
    gm_id = tool_context.state.get("ground_motion_id")
    if not raw_spec or not gm_id:
        return {"error": "No active structure loaded. Call inspect_structure first."}

    building = BuildingSpec.model_validate(raw_spec)
    gm = get_ground_motion(str(gm_id))
    res = run_simulation(building, gm, braces=None)

    hinge_total, hinge_by_story = _summarize_hinges(res)
    critical_story = max(res.story_drifts_pct, key=lambda s: res.story_drifts_pct[s]) if res.story_drifts_pct else 1
    session_id = _get_session_id(tool_context)

    compact_summary: dict[str, Any] = {
        "iteration": 0,
        "label": "Unretrofitted Baseline",
        "converged": res.converged,
        "convergence_recoveries": res.convergence_recoveries,
        "T1_sec": res.T1_sec,
        "max_drift_pct": res.max_drift_pct,
        "code_limit_drift_pct": res.code_limit_drift_pct,
        "passes_code": res.passes_code,
        "story_drifts_pct": res.story_drifts_pct,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": hinge_total,
        "plastic_hinges_by_story": hinge_by_story,
        "critical_story": critical_story,
        "retrofit_steel_mass_kg": 0.0,
        "estimated_retrofit_cost_usd": 0.0,
        "runtime_sec": res.runtime_sec,
    }

    run_id = run_store.save_run(
        session_id=session_id,
        iteration=0,
        label="Unretrofitted Baseline",
        building_spec=raw_spec,
        ground_motion_id=gm.id,
        braces=[],
        summary=compact_summary,
        telemetry=res.telemetry,
    )

    tool_context.state["iteration"] = 0
    tool_context.state["baseline_summary"] = compact_summary

    return {"run_id": run_id, **compact_summary}


def test_retrofit_design(
    braces_json: str,
    rationale: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Evaluate a steel bracing retrofit layout in OpenSeesPy and compare against the baseline.

    Args:
        braces_json: JSON array of BraceSpec objects with keys:
            story (1-indexed int), axis ("X"|"Y"), bay_index (0-indexed int),
            grid_line (0-indexed int), pattern ("X_BRACE"|"DIAGONAL"|"CHEVRON"), area_cm2 (float).
        rationale: Brief structural engineering rationale for this iteration.
        tool_context: ADK-injected ToolContext holding active building state.

    Returns:
        Compact performance, drift reduction, hinge migration warning, steel weight, and cost metrics.
    """
    raw_spec = tool_context.state.get("building_spec")
    gm_id = tool_context.state.get("ground_motion_id")
    if not raw_spec or not gm_id:
        return {"error": "No active structure loaded. Call inspect_structure first."}

    building = BuildingSpec.model_validate(raw_spec)
    gm = get_ground_motion(str(gm_id))

    try:
        parsed = json.loads(braces_json)
    except json.JSONDecodeError as exc:
        return {"error": f"Invalid JSON in braces_json: {exc}", "valid_bounds": _valid_bounds_summary(building)}

    if not isinstance(parsed, list) or not parsed:
        return {
            "error": "braces_json must be a non-empty JSON list of brace objects.",
            "valid_bounds": _valid_bounds_summary(building),
        }

    brace_specs: list[BraceSpec] = []
    for idx, item in enumerate(parsed):
        try:
            brace = BraceSpec.model_validate(item)
        except ValidationError as exc:
            return {
                "error": f"Brace item {idx} failed schema validation: {exc}",
                "valid_bounds": _valid_bounds_summary(building),
            }
        bounds_err = _validate_brace_bounds(brace, building)
        if bounds_err:
            return {"error": bounds_err, "valid_bounds": _valid_bounds_summary(building)}
        brace_specs.append(brace)

    res = run_simulation(building, gm, braces=brace_specs)
    iteration = int(tool_context.state.get("iteration", 0)) + 1
    tool_context.state["iteration"] = iteration

    hinge_total, hinge_by_story = _summarize_hinges(res)
    baseline = tool_context.state.get("baseline_summary") or {}
    base_max_drift = float(baseline.get("max_drift_pct", res.max_drift_pct))
    drift_reduction_pct = round(base_max_drift - res.max_drift_pct, 4)

    base_story_drifts = baseline.get("story_drifts_pct") or {}
    braced_stories = {b.story for b in brace_specs}
    hinge_migration_warning = False
    for story, drift_val in res.story_drifts_pct.items():
        if story >= 2 and story not in braced_stories:
            base_s = float(base_story_drifts.get(story, base_story_drifts.get(str(story), 0.0)))
            if drift_val > 1.5 or (base_s > 0.0 and drift_val > 1.4 * base_s):
                hinge_migration_warning = True
                break

    session_id = _get_session_id(tool_context)
    label = f"Iteration {iteration}: {rationale.strip()[:80]}"
    compact_summary: dict[str, Any] = {
        "iteration": iteration,
        "label": label,
        "rationale": rationale,
        "converged": res.converged,
        "convergence_recoveries": res.convergence_recoveries,
        "T1_sec": res.T1_sec,
        "max_drift_pct": res.max_drift_pct,
        "code_limit_drift_pct": res.code_limit_drift_pct,
        "drift_reduction_pct": drift_reduction_pct,
        "passes_code": res.passes_code,
        "story_drifts_pct": res.story_drifts_pct,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": hinge_total,
        "plastic_hinges_by_story": hinge_by_story,
        "hinge_migration_warning": hinge_migration_warning,
        "retrofit_steel_mass_kg": res.retrofit_steel_mass_kg,
        "estimated_retrofit_cost_usd": res.estimated_retrofit_cost_usd,
        "runtime_sec": res.runtime_sec,
    }

    run_id = run_store.save_run(
        session_id=session_id,
        iteration=iteration,
        label=label,
        building_spec=raw_spec,
        ground_motion_id=gm.id,
        braces=[b.model_dump() for b in brace_specs],
        summary=compact_summary,
        telemetry=res.telemetry,
    )

    return {"run_id": run_id, **compact_summary}


def get_optimization_leaderboard(tool_context: ToolContext) -> dict[str, Any]:
    """Return all simulation iterations in the active session ranked by BCP-2021 compliance and cost.

    Args:
        tool_context: ADK-injected ToolContext identifying the current session.

    Returns:
        Ranked leaderboard of compact run summaries and the winning compliant run_id.
    """
    session_id = _get_session_id(tool_context)
    runs = run_store.list_session_runs(session_id)
    ranked = sorted(
        runs,
        key=lambda r: (
            not bool(r["summary"].get("passes_code", False)),
            float(r["summary"].get("estimated_retrofit_cost_usd", float("inf"))),
            float(r["summary"].get("max_drift_pct", float("inf"))),
            int(r["iteration"]),
        ),
    )

    leaderboard = [
        {
            "run_id": r["run_id"],
            "iteration": r["iteration"],
            "label": r["label"],
            "brace_count": len(r["braces"]),
            **r["summary"],
        }
        for r in ranked
    ]

    best = run_store.get_best_passing_run(session_id)
    return {
        "session_id": session_id,
        "total_runs": len(leaderboard),
        "best_passing_run_id": best["run_id"] if best else None,
        "best_passing_summary": best["summary"] if best else None,
        "leaderboard": leaderboard,
    }
