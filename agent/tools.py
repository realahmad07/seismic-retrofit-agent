"""Deterministic Google ADK Function Tools for multi-tech retrofit optimization, Red-Team testing, and Pareto ranking."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections import Counter
from typing import Any
from uuid import uuid4

from google.adk.tools import ToolContext
from pydantic import ValidationError

from agent.memory import record_engineering_lesson, retrieve_engineering_memory
from agent.store import run_store

_OPENSEES_LOCK = threading.Lock()

def _run_simulation_locked(*args: Any, **kwargs: Any) -> SimulationResult:
    with _OPENSEES_LOCK:
        return run_simulation(*args, **kwargs)

from engine.archetypes import SITE_CLASSES, get_archetype, get_ground_motion
from engine.ifc_parser import parse_ifc_to_building_spec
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
    """Return valid 1-indexed story and 0-indexed bay/grid_line bounds."""
    return {
        "valid_stories": list(range(1, len(building.story_heights) + 1)),
        "X_axis_bay_indices": list(range(len(building.x_bays))),
        "X_axis_grid_lines": list(range(len(building.y_bays) + 1)),
        "Y_axis_bay_indices": list(range(len(building.y_bays))),
        "Y_axis_grid_lines": list(range(len(building.x_bays) + 1)),
    }


def _validate_bay_item(
    story: int,
    axis: str,
    bay_index: int,
    grid_line: int,
    building: BuildingSpec,
    kind_label: str,
) -> str | None:
    n_stories = len(building.story_heights)
    if story < 1 or story > n_stories:
        return f"{kind_label} story={story} is out of bounds; valid stories are 1..{n_stories}."
    if axis == "X":
        if bay_index < 0 or bay_index >= len(building.x_bays):
            return f"{kind_label} X-axis bay_index={bay_index} out of bounds; valid 0..{len(building.x_bays) - 1}."
        if grid_line < 0 or grid_line > len(building.y_bays):
            return f"{kind_label} X-axis grid_line={grid_line} out of bounds; valid 0..{len(building.y_bays)}."
    else:
        if bay_index < 0 or bay_index >= len(building.y_bays):
            return f"{kind_label} Y-axis bay_index={bay_index} out of bounds; valid 0..{len(building.y_bays) - 1}."
        if grid_line < 0 or grid_line > len(building.x_bays):
            return f"{kind_label} Y-axis grid_line={grid_line} out of bounds; valid 0..{len(building.x_bays)}."
    return None


def _get_active_constraints(tool_context: ToolContext) -> RetrofitConstraints:
    raw = tool_context.state.get("constraints")
    if not raw:
        return RetrofitConstraints()
    return RetrofitConstraints.model_validate(raw)


def _detect_hinge_migration(
    res: SimulationResult,
    baseline: dict[str, Any],
    protected_stories: set[int],
) -> bool:
    base_story_drifts = baseline.get("story_drifts_pct") or {}
    for story, drift_val in res.story_drifts_pct.items():
        if story >= 2 and story not in protected_stories:
            base_s = float(
                base_story_drifts.get(story, base_story_drifts.get(str(story), 0.0))
            )
            if drift_val > 1.5 or (base_s > 0.0 and drift_val > 1.4 * base_s):
                return True
    return False


def _safe_save_run_to_store(**kwargs: Any) -> str:
    """Persist a run via run_store, falling back to in-memory cache if SQLite is read-only."""
    try:
        return run_store.save_run(**kwargs)
    except (sqlite3.OperationalError, sqlite3.DatabaseError, PermissionError, OSError):
        resolved_id = kwargs.get("run_id") or f"run_{kwargs.get('iteration', 0)}_{uuid4().hex[:8]}"
        braces = list(kwargs.get("braces") or [])
        dampers = list(kwargs.get("dampers") or [])
        jackets = list(kwargs.get("jackets") or [])
        base_iso = kwargs.get("base_isolation")
        summary = kwargs.get("summary") or {}
        run_store.runs[resolved_id] = {
            "run_id": resolved_id,
            "session_id": kwargs["session_id"],
            "iteration": int(kwargs.get("iteration", 0)),
            "label": kwargs.get("label", ""),
            "building_spec": kwargs["building_spec"],
            "ground_motion_id": kwargs["ground_motion_id"],
            "braces": braces,
            "dampers": dampers,
            "jackets": jackets,
            "source_ifc_path": kwargs.get("source_ifc_path"),
            "boq": dict(kwargs.get("boq") or summary.get("boq") or {}),
            "red_team_report": kwargs.get("red_team_report"),
            "base_isolation": base_iso,
            "plan": {
                "braces": braces,
                "dampers": dampers,
                "jackets": jackets,
                "base_isolation": base_iso,
            },
            "phasing_schedule": dict(
                kwargs.get("phasing_schedule") or summary.get("phasing_schedule") or {}
            ),
            "summary": summary,
            "telemetry": kwargs.get("telemetry") or {},
        }
        return resolved_id


def _safe_list_session_runs(session_id: str) -> list[dict[str, Any]]:
    """List session runs via run_store with in-memory fallback on SQLite errors."""
    try:
        return run_store.list_session_runs(session_id)
    except (sqlite3.OperationalError, sqlite3.DatabaseError, PermissionError, OSError):
        matches = [
            r for r in run_store.runs.values() if r.get("session_id") == session_id
        ]
        matches.sort(key=lambda r: int(r.get("iteration", 0)))
        return matches


def compute_pareto_frontier(session_id: str) -> dict[str, Any]:
    """Compute non-dominated Pareto-optimal designs across cost, carbon, and drift for session_id."""
    runs = _safe_list_session_runs(session_id)
    all_runs_compact: list[dict[str, Any]] = []

    for r in runs:
        s = r.get("summary") or {}
        braces = r.get("braces") or []
        dampers = r.get("dampers") or []
        jackets = r.get("jackets") or []
        techs: list[str] = []
        if braces:
            techs.append("Brace")
        if dampers:
            techs.append("Damper")
        if jackets:
            techs.append("Jacket")
        tech_mix = "+".join(techs) if techs else "Baseline"

        rt_report = r.get("red_team_report")
        rt_passed = (
            bool(rt_report.get("red_team_passed"))
            if isinstance(rt_report, dict)
            else s.get("red_team_passed")
        )
        cost_usd = float(s.get("estimated_retrofit_cost_usd", 0.0))
        carbon_kg = float(s.get("embodied_carbon_kg_co2e", 0.0))
        drift_pct = float(s.get("max_drift_pct", 0.0))
        passes_code = bool(s.get("passes_code", False))

        all_runs_compact.append(
            {
                "run_id": r["run_id"],
                "iteration": int(r["iteration"]),
                "label": r["label"],
                "max_drift_pct": drift_pct,
                "site_class": str(s.get("site_class", "D")),
                "aftershock_enabled": bool(s.get("aftershock_enabled", False)),
                "residual_drift_pct": float(s.get("residual_drift_pct", 0.0)),
                "sa_at_T1_g": float(s.get("sa_at_T1_g", 0.0)),
                "total_cost_usd": cost_usd,
                "embodied_carbon_kg_co2e": carbon_kg,
                "peak_base_shear_kn": float(s.get("peak_base_shear_kn", 0.0)),
                "max_torsion_ratio": float(s.get("max_torsion_ratio", 1.0)),
                "passes_code": passes_code,
                "red_team_passed": rt_passed,
                "pareto_optimal": False,
                "tech_mix": tech_mix,
            }
        )

    passing = [
        item
        for item in all_runs_compact
        if item["passes_code"] and item["iteration"] > 0
    ]
    for candidate in passing:
        dominated = False
        for other in passing:
            if other["run_id"] == candidate["run_id"]:
                continue
            no_worse = (
                other["total_cost_usd"] <= candidate["total_cost_usd"]
                and other["embodied_carbon_kg_co2e"]
                <= candidate["embodied_carbon_kg_co2e"]
                and other["max_drift_pct"] <= candidate["max_drift_pct"]
            )
            strictly_better = (
                other["total_cost_usd"] < candidate["total_cost_usd"]
                or other["embodied_carbon_kg_co2e"]
                < candidate["embodied_carbon_kg_co2e"]
                or other["max_drift_pct"] < candidate["max_drift_pct"]
            )
            if no_worse and strictly_better:
                dominated = True
                break
        candidate["pareto_optimal"] = not dominated

    rt_certified = [item for item in passing if item["red_team_passed"] is True]
    winners = {
        "lowest_cost_run_id": (
            min(passing, key=lambda x: (x["total_cost_usd"], x["max_drift_pct"]))[
                "run_id"
            ]
            if passing
            else None
        ),
        "lowest_carbon_run_id": (
            min(
                passing,
                key=lambda x: (x["embodied_carbon_kg_co2e"], x["max_drift_pct"]),
            )["run_id"]
            if passing
            else None
        ),
        "safest_drift_run_id": (
            min(passing, key=lambda x: (x["max_drift_pct"], x["total_cost_usd"]))[
                "run_id"
            ]
            if passing
            else None
        ),
        "red_team_certified_run_id": (
            min(rt_certified, key=lambda x: (x["total_cost_usd"], x["max_drift_pct"]))[
                "run_id"
            ]
            if rt_certified
            else None
        ),
    }

    return {
        "session_id": session_id,
        "all_runs_compact": all_runs_compact,
        "winners": winners,
    }


def inspect_structure(
    source_type: str,
    source_id_or_path: str,
    ground_motion_id: str,
    constraints_json: str = "",
    site_class: str = "D",
    aftershock: bool = False,
    city_id: str | None = None,
    risk_category: str = "II",
    masonry_infill: bool = False,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Load a building from an archetype ID or OpenBIM .ifc file and set active ground motion & constraints.

    Args:
        source_type: Either "archetype" or "ifc".
        source_id_or_path: Archetype ID (e.g. "lahore_soft_story_3f") or path to an .ifc file.
        ground_motion_id: Ground motion ID (e.g. "muzaffarabad_2005_z4").
        constraints_json: Optional JSON string for RetrofitConstraints
            (forbid_story1_braces, max_budget_usd, max_base_shear_ratio, target_drift_pct).
        site_class: BCP-2021 / NEHRP soil site class ("B", "C", "D", or "E"). Defaults to "D".
        aftershock: Whether to run continuous mainshock -> settle -> aftershock sequence. Defaults to False.
        tool_context: ADK-injected ToolContext holding session state.

    Returns:
        Compact building geometry, valid bay/grid_line bounds, soft-story indicator, and active constraints.
    """
    # Backward compatibility for legacy 4-arg positional calls: (source_type, path, gm_id, ctx)
    if tool_context is None and not isinstance(constraints_json, str):
        tool_context = constraints_json  # type: ignore[assignment]
        constraints_json = ""
    if tool_context is None:
        return {"error": "ToolContext is required."}

    site_class_norm = (site_class or "D").strip().upper()
    if site_class_norm not in SITE_CLASSES:
        return {
            "error": (
                f"Invalid site_class '{site_class}'. "
                f"Expected one of {sorted(SITE_CLASSES.keys())}."
            )
        }
    aftershock_enabled = bool(aftershock)

    src_kind = source_type.strip().lower()
    metadata: dict[str, Any] | None = None
    source_ifc_path: str | None = None

    try:
        if src_kind == "archetype":
            building = get_archetype(source_id_or_path.strip())
        elif src_kind == "ifc":
            source_ifc_path = source_id_or_path.strip()
            building, metadata = parse_ifc_to_building_spec(source_ifc_path)
        else:
            return {
                "error": f"Unsupported source_type '{source_type}'. Expected 'archetype' or 'ifc'."
            }
        gm = get_ground_motion(ground_motion_id.strip())
    except Exception as exc:
        return {"error": str(exc)}

    constraints = _get_active_constraints(tool_context)
    if constraints_json and constraints_json.strip():
        try:
            constraints = RetrofitConstraints.model_validate_json(constraints_json)
        except Exception as exc:
            return {"error": f"Invalid constraints_json: {exc}"}

    tool_context.state["building_spec"] = building.model_dump()
    tool_context.state["city_id"] = city_id.strip() if isinstance(city_id, str) and city_id.strip() else None
    tool_context.state["risk_category"] = (risk_category or "II").strip().upper()
    tool_context.state["masonry_infill"] = bool(masonry_infill)
    tool_context.state["ground_motion_id"] = gm.id
    tool_context.state["source_ifc_path"] = source_ifc_path
    tool_context.state["constraints"] = constraints.model_dump()
    tool_context.state["site_class"] = site_class_norm
    tool_context.state["aftershock"] = aftershock_enabled
    tool_context.state["iteration"] = 0
    tool_context.state["baseline_summary"] = None
    tool_context.state["red_team_passed"] = False
    tool_context.state["red_team_feedback"] = ""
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
        "constraints": constraints.model_dump(),
        "site_class": site_class_norm,
        "aftershock": aftershock_enabled,
        "brace_placement_bounds": _valid_bounds_summary(building),
    }
    if metadata is not None:
        payload["ifc_metadata"] = metadata
    return payload


def run_baseline_simulation(tool_context: ToolContext) -> dict[str, Any]:
    """Run the bi-directional (100% X + 30% Y) unretrofitted baseline OpenSeesPy simulation.

    Args:
        tool_context: ADK-injected ToolContext holding active building_spec and ground_motion_id.

    Returns:
        Compact baseline seismic performance metrics, X/Y drifts, base shear, torsion, and hinges.
    """
    raw_spec = tool_context.state.get("building_spec")
    gm_id = tool_context.state.get("ground_motion_id")
    if not raw_spec or not gm_id:
        return {"error": "No active structure loaded. Call inspect_structure first."}

    building = BuildingSpec.model_validate(raw_spec)
    gm = get_ground_motion(str(gm_id))
    site_class = str(tool_context.state.get("site_class", "D"))
    aftershock = bool(tool_context.state.get("aftershock", False))
    city_id = tool_context.state.get("city_id")
    risk_category = str(tool_context.state.get("risk_category", "II"))
    masonry_infill = bool(tool_context.state.get("masonry_infill", False))
    res = _run_simulation_locked(
        building,
        gm,
        braces=None,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
        city_id=city_id,
        risk_category=risk_category,
        masonry_infill=masonry_infill,
    )

    hinge_total, hinge_by_story = _summarize_hinges(res)
    critical_story = (
        max(res.story_drifts_pct, key=lambda s: res.story_drifts_pct[s])
        if res.story_drifts_pct
        else 1
    )
    session_id = _get_session_id(tool_context)

    compact_summary: dict[str, Any] = {
        "iteration": 0,
        "label": "Unretrofitted Baseline",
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
        "passes_code": res.passes_code,
        "story_drifts_pct": res.story_drifts_pct,
        "story_drifts_x_pct": res.story_drifts_x_pct,
        "story_drifts_y_pct": res.story_drifts_y_pct,
        "peak_base_shear_kn": res.peak_base_shear_kn,
        "max_torsion_ratio": res.max_torsion_ratio,
        "torsional_irregularity": res.torsional_irregularity,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": hinge_total,
        "plastic_hinges_by_story": hinge_by_story,
        "critical_story": critical_story,
        "retrofit_steel_mass_kg": 0.0,
        "estimated_retrofit_cost_usd": 0.0,
        "embodied_carbon_kg_co2e": 0.0,
        "runtime_sec": res.runtime_sec,
    }

    run_id = _safe_save_run_to_store(
        session_id=session_id,
        iteration=0,
        label="Unretrofitted Baseline",
        building_spec=raw_spec,
        ground_motion_id=gm.id,
        braces=[],
        source_ifc_path=tool_context.state.get("source_ifc_path"),
        boq=res.boq,
        summary=compact_summary,
        telemetry=res.telemetry,
    )

    tool_context.state["iteration"] = 0
    tool_context.state["baseline_summary"] = compact_summary
    tool_context.state["baseline_peak_base_shear_kn"] = res.peak_base_shear_kn
    tool_context.state["baseline_max_drift_pct"] = res.max_drift_pct
    tool_context.state["baseline_torsion_ratio"] = res.max_torsion_ratio

    return {"run_id": run_id, **compact_summary}


def test_retrofit_design(
    braces_json: str,
    rationale: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Evaluate a steel bracing retrofit layout in OpenSeesPy and compare against the baseline.

    Args:
        braces_json: JSON array of BraceSpec objects.
        rationale: Brief structural engineering rationale for this iteration.
        tool_context: ADK-injected ToolContext holding active building state.

    Returns:
        Compact performance, drift reduction, hinge migration warning, steel weight, and cost metrics.
    """
    return test_multi_tech_retrofit(
        braces_json=braces_json,
        dampers_json="[]",
        jackets_json="[]",
        rationale=rationale,
        tool_context=tool_context,
    )


def test_multi_tech_retrofit(
    braces_json: str,
    dampers_json: str,
    jackets_json: str,
    rationale: str,
    tool_context: ToolContext,
    base_isolation_json: str = "",
    specialist_tag: str = "ARCHITECT",
) -> dict[str, Any]:
    """Evaluate a combined Steel Braces + Viscous Dampers + RC Column Jacketing + Base Isolation retrofit in OpenSeesPy.

    Args:
        braces_json: JSON array of BraceSpec objects (use "[]" if none).
        dampers_json: JSON array of DamperSpec objects (use "[]" if none).
        jackets_json: JSON array of ColumnJacketSpec objects (use "[]" if none).
        rationale: Concise structural engineering rationale for this candidate.
        tool_context: ADK-injected ToolContext holding active building and constraint state.
        base_isolation_json: Optional JSON object for BaseIsolationSpec (use "" or "{}" if none).

    Returns:
        Compact performance metrics, BOQ, carbon footprint, constraint checks, and run_id.
    """
    raw_spec = tool_context.state.get("building_spec")
    gm_id = tool_context.state.get("ground_motion_id")
    if not raw_spec or not gm_id:
        return {"error": "No active structure loaded. Call inspect_structure first."}

    building = BuildingSpec.model_validate(raw_spec)
    gm = get_ground_motion(str(gm_id))
    constraints = _get_active_constraints(tool_context)

    def _parse_list(raw_json: str, name: str) -> tuple[list[Any] | None, str | None]:
        txt = (raw_json or "[]").strip() or "[]"
        try:
            data = json.loads(txt)
        except json.JSONDecodeError as exc:
            return None, f"Invalid JSON in {name}: {exc}"
        if not isinstance(data, list):
            return None, f"{name} must be a JSON array."
        return data, None

    raw_braces, err_b = _parse_list(braces_json, "braces_json")
    raw_dampers, err_d = _parse_list(dampers_json, "dampers_json")
    raw_jackets, err_j = _parse_list(jackets_json, "jackets_json")
    for err in (err_b, err_d, err_j):
        if err:
            return {
                "status": "validation_error",
                "error": err,
                "valid_bounds": _valid_bounds_summary(building),
            }

    base_iso_spec: BaseIsolationSpec | None = None
    iso_txt = (base_isolation_json or "").strip()
    if iso_txt and iso_txt != "{}":
        try:
            iso_data = json.loads(iso_txt)
            if not isinstance(iso_data, dict):
                return {
                    "status": "validation_error",
                    "error": "base_isolation_json must be a JSON object.",
                    "valid_bounds": _valid_bounds_summary(building),
                }
            base_iso_spec = BaseIsolationSpec.model_validate(iso_data)
        except (json.JSONDecodeError, ValidationError) as exc:
            return {
                "status": "validation_error",
                "error": f"Invalid base_isolation_json: {exc}",
                "valid_bounds": _valid_bounds_summary(building),
            }

    assert (
        raw_braces is not None and raw_dampers is not None and raw_jackets is not None
    )
    if not (
        raw_braces
        or raw_dampers
        or raw_jackets
        or (base_iso_spec is not None and base_iso_spec.enabled)
    ):
        return {
            "status": "validation_error",
            "error": "At least one brace, damper, column jacket, or enabled base isolation must be specified.",
            "valid_bounds": _valid_bounds_summary(building),
        }

    brace_specs: list[BraceSpec] = []
    for idx, item in enumerate(raw_braces):
        try:
            brace = BraceSpec.model_validate(item)
        except ValidationError as exc:
            return {
                "status": "validation_error",
                "error": f"Brace {idx} invalid: {exc}",
                "valid_bounds": _valid_bounds_summary(building),
            }
        berr = _validate_bay_item(
            brace.story, brace.axis, brace.bay_index, brace.grid_line, building, "Brace"
        )
        if berr:
            return {
                "status": "validation_error",
                "error": berr,
                "valid_bounds": _valid_bounds_summary(building),
            }
        if constraints.forbid_story1_braces and brace.story == 1:
            return {
                "status": "constraint_violation",
                "error": (
                    "Story 1 braces forbidden by open-ground-floor constraint. "
                    "Use RC Column Jacketing (jackets_json) and/or Viscous Dampers (dampers_json) instead."
                ),
            }
        brace_specs.append(brace)

    damper_specs: list[DamperSpec] = []
    for idx, item in enumerate(raw_dampers):
        try:
            damper = DamperSpec.model_validate(item)
        except ValidationError as exc:
            return {
                "status": "validation_error",
                "error": f"Damper {idx} invalid: {exc}",
                "valid_bounds": _valid_bounds_summary(building),
            }
        derr = _validate_bay_item(
            damper.story,
            damper.axis,
            damper.bay_index,
            damper.grid_line,
            building,
            "Damper",
        )
        if derr:
            return {
                "status": "validation_error",
                "error": derr,
                "valid_bounds": _valid_bounds_summary(building),
            }
        damper_specs.append(damper)

    jacket_specs: list[ColumnJacketSpec] = []
    n_stories = len(building.story_heights)
    for idx, item in enumerate(raw_jackets):
        try:
            jacket = ColumnJacketSpec.model_validate(item)
        except ValidationError as exc:
            return {
                "status": "validation_error",
                "error": f"Jacket {idx} invalid: {exc}",
                "valid_bounds": _valid_bounds_summary(building),
            }
        if jacket.story < 1 or jacket.story > n_stories:
            return {
                "status": "validation_error",
                "error": f"Jacket story={jacket.story} out of bounds 1..{n_stories}.",
                "valid_bounds": _valid_bounds_summary(building),
            }
        jacket_specs.append(jacket)

    plan = RetrofitPlan(
        braces=brace_specs,
        dampers=damper_specs,
        jackets=jacket_specs,
        base_isolation=base_iso_spec,
    )
    site_class = str(tool_context.state.get("site_class", "D"))
    aftershock = bool(tool_context.state.get("aftershock", False))
    city_id = tool_context.state.get("city_id")
    risk_category = str(tool_context.state.get("risk_category", "II"))
    masonry_infill = bool(tool_context.state.get("masonry_infill", False))
    res = _run_simulation_locked(
        building,
        gm,
        retrofit_plan=plan,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
        city_id=city_id,
        risk_category=risk_category,
        masonry_infill=masonry_infill,
    )

    iteration = int(tool_context.state.get("iteration", 0)) + 1
    tool_context.state["iteration"] = iteration

    hinge_total, hinge_by_story = _summarize_hinges(res)
    baseline = tool_context.state.get("baseline_summary") or {}
    base_max_drift = float(baseline.get("max_drift_pct", res.max_drift_pct))
    drift_reduction_pct = round(base_max_drift - res.max_drift_pct, 4)

    protected_stories = (
        {b.story for b in brace_specs}
        | {d.story for d in damper_specs}
        | {j.story for j in jacket_specs}
    )
    hinge_migration_warning = _detect_hinge_migration(res, baseline, protected_stories)

    baseline_shear = float(
        tool_context.state.get("baseline_peak_base_shear_kn")
        or baseline.get("peak_base_shear_kn")
        or 0.0
    )
    passes_target_drift = res.converged and (
        res.max_drift_pct <= constraints.target_drift_pct
    )
    passes_budget = (
        constraints.max_budget_usd is None
        or res.estimated_retrofit_cost_usd <= constraints.max_budget_usd
    )
    passes_base_shear_cap = (
        constraints.max_base_shear_ratio is None
        or baseline_shear <= 0.0
        or res.peak_base_shear_kn <= baseline_shear * constraints.max_base_shear_ratio
    )
    passes_torsion = res.max_torsion_ratio <= 1.25

    session_id = _get_session_id(tool_context)
    label = f"Iteration {iteration}: {rationale.strip()[:76]}"
    compact_summary: dict[str, Any] = {
        "iteration": iteration,
        "label": label,
        "specialist_tag": specialist_tag,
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
        "target_drift_pct": constraints.target_drift_pct,
        "drift_reduction_pct": drift_reduction_pct,
        "passes_code": res.passes_code,
        "passes_target_drift": passes_target_drift,
        "passes_budget": passes_budget,
        "passes_base_shear_cap": passes_base_shear_cap,
        "passes_torsion": passes_torsion,
        "story_drifts_pct": res.story_drifts_pct,
        "story_drifts_x_pct": res.story_drifts_x_pct,
        "story_drifts_y_pct": res.story_drifts_y_pct,
        "peak_base_shear_kn": res.peak_base_shear_kn,
        "max_torsion_ratio": res.max_torsion_ratio,
        "torsional_irregularity": res.torsional_irregularity,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": hinge_total,
        "plastic_hinges_by_story": hinge_by_story,
        "hinge_migration_warning": hinge_migration_warning,
        "retrofit_steel_mass_kg": res.retrofit_steel_mass_kg,
        "damper_count": res.damper_count,
        "jacket_concrete_m3": res.jacket_concrete_m3,
        "estimated_retrofit_cost_usd": res.estimated_retrofit_cost_usd,
        "total_cost_usd": res.estimated_retrofit_cost_usd,
        "embodied_carbon_kg_co2e": res.embodied_carbon_kg_co2e,
        "boq": res.boq,
        "runtime_sec": res.runtime_sec,
    }

    run_id = _safe_save_run_to_store(
        session_id=session_id,
        iteration=iteration,
        label=label,
        building_spec=raw_spec,
        ground_motion_id=gm.id,
        braces=[b.model_dump() for b in brace_specs],
        dampers=[d.model_dump() for d in damper_specs],
        jackets=[j.model_dump() for j in jacket_specs],
        base_isolation=base_iso_spec.model_dump() if base_iso_spec else None,
        source_ifc_path=tool_context.state.get("source_ifc_path"),
        boq=res.boq,
        summary=compact_summary,
        telemetry=res.telemetry,
    )
    tool_context.state["latest_candidate_run_id"] = run_id

    return {"run_id": run_id, **compact_summary}


def run_red_team_stress_test(run_id: str, tool_context: ToolContext) -> dict[str, Any]:
    """Stress-test a candidate run across 4 adversarial multi-angle & multi-hazard seismic scenarios.

    Args:
        run_id: The RunStore ID of the candidate retrofit design to attack.
        tool_context: ADK-injected ToolContext holding constraints and baseline metrics.

    Returns:
        Compact 4-scenario stress-test report with pass/fail status, worst-case scenario, and failure reasons.
    """
    run = run_store.get_run(run_id)
    if run is None:
        return {"error": f"Run '{run_id}' not found in RunStore."}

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
    constraints = _get_active_constraints(tool_context)
    baseline_shear = float(tool_context.state.get("baseline_peak_base_shear_kn") or 0.0)
    site_class = str(tool_context.state.get("site_class", "D"))
    aftershock = bool(tool_context.state.get("aftershock", False))
    city_id = tool_context.state.get("city_id")
    risk_category = str(tool_context.state.get("risk_category", "II"))
    masonry_infill = bool(tool_context.state.get("masonry_infill", False))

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
            city_id=city_id,
            risk_category=risk_category,
            masonry_infill=masonry_infill,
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
                f"{label_sc}: base shear {res.peak_base_shear_kn:.1f} kN exceeded foundation cap"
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
    red_team_passed = all(sc["passed"] for sc in scenarios)

    report = {
        "run_id": run_id,
        "site_class": site_class,
        "aftershock_enabled": aftershock,
        "red_team_passed": red_team_passed,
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
    tool_context.state["last_red_team_report"] = report
    return report


def submit_red_team_verdict(
    approved: bool,
    feedback: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Record Red-Team approval or rejection; escalate LoopAgent to exit cleanly when approved.

    Args:
        approved: True if the candidate passed all Red-Team stress tests and constraints, False otherwise.
        feedback: Specific structural critique or certification summary for the Architect/Pareto stages.
        tool_context: ADK-injected ToolContext whose actions.escalate exits the LoopAgent when approved.

    Returns:
        Compact verdict confirmation.
    """
    tool_context.state["red_team_passed"] = bool(approved)
    tool_context.state["red_team_feedback"] = feedback
    if approved and getattr(tool_context, "actions", None) is not None:
        tool_context.actions.escalate = True
    return {
        "approved": bool(approved),
        "escalated": bool(approved),
        "feedback": feedback,
    }


def get_pareto_frontier(tool_context: ToolContext) -> dict[str, Any]:
    """Return all session runs with Pareto multi-objective optimality and winner IDs.

    Args:
        tool_context: ADK-injected ToolContext identifying the current session.

    Returns:
        Compact all_runs_compact list and winners dictionary (cost, carbon, drift, Red-Team certified).
    """
    session_id = _get_session_id(tool_context)
    return compute_pareto_frontier(session_id)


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

    compact_keys = (
        "T1_sec",
        "site_class",
        "aftershock_enabled",
        "sa_at_T1_g",
        "max_drift_pct",
        "residual_drift_pct",
        "passes_code",
        "plastic_hinges_total",
        "retrofit_steel_mass_kg",
        "estimated_retrofit_cost_usd",
        "embodied_carbon_kg_co2e",
        "peak_base_shear_kn",
        "max_torsion_ratio",
    )
    leaderboard = [
        {
            "run_id": r["run_id"],
            "iteration": r["iteration"],
            "label": r["label"],
            "brace_count": len(r["braces"]),
            **{k: r["summary"][k] for k in compact_keys if k in r["summary"]},
        }
        for r in ranked
    ]

    best = run_store.get_best_passing_run(session_id)
    best_compact = (
        {k: best["summary"][k] for k in compact_keys if k in best["summary"]}
        if best
        else None
    )
    return {
        "session_id": session_id,
        "total_runs": len(leaderboard),
        "best_passing_run_id": best["run_id"] if best else None,
        "best_passing_summary": best_compact,
        "leaderboard": leaderboard,
    }


def retrieve_engineering_memory_tool(tool_context: ToolContext) -> dict[str, Any]:
    """Retrieve verified cross-session structural engineering lessons (< 1.2 KB) for the active building."""
    raw_spec = tool_context.state.get("building_spec")
    if not raw_spec:
        return {"memory_hits": 0, "backend": run_store.db_backend, "lessons": []}
    building = BuildingSpec.model_validate(raw_spec)
    site_class = str(tool_context.state.get("site_class") or "D")
    city_id = tool_context.state.get("city_id")
    constraints = _get_active_constraints(tool_context)
    try:
        res = retrieve_engineering_memory(
            building_spec=building,
            site_class=site_class,
            city_id=city_id,
            forbid_story1_braces=constraints.forbid_story1_braces,
            top_k=3,
        )
    except Exception:
        res = {"memory_hits": 0, "backend": "memory", "lessons": []}
    tool_context.state["memory_context"] = res
    return res


def record_engineering_lesson_tool(
    winning_run_id: str,
    tool_context: ToolContext,
) -> dict[str, Any]:
    """Record a verified physical engineering lesson from a passing winning run into episodic memory."""
    session_id = _get_session_id(tool_context)
    raw_spec = tool_context.state.get("building_spec")
    if not raw_spec:
        return {"saved": False, "reason": "No active building_spec"}
    building = BuildingSpec.model_validate(raw_spec)
    runs = run_store.list_session_runs(session_id)
    winning_run = next((r for r in runs if r.get("run_id") == winning_run_id), None)
    if not winning_run:
        return {"saved": False, "reason": f"Run {winning_run_id} not found"}
    rejected_runs = [
        r for r in runs
        if r.get("run_id") != winning_run_id and int(r.get("iteration", 0)) > 0
        and not (r.get("summary") or {}).get("passes_code")
    ]
    site_class = str(tool_context.state.get("site_class") or "D")
    city_id = tool_context.state.get("city_id")
    constraints = tool_context.state.get("constraints") or {}
    try:
        return record_engineering_lesson(
            session_id=session_id,
            building_spec=building,
            winning_run=winning_run,
            rejected_runs=rejected_runs,
            site_class=site_class,
            city_id=city_id,
            constraints=constraints,
        )
    except Exception as exc:
        return {"saved": False, "reason": str(exc)}


def search_building_code_clauses_tool(
    query: str,
    top_k: int = 5,
    standard_filter: str = "",
) -> dict[str, Any]:
    """Retrieve verbatim BCP-2021, ACI 318-19, ASCE 41, AISC 341, FEMA P-58 & ATC-20 clauses via hybrid RAG."""
    from agent.code_rag import retrieve_code_clauses

    std = standard_filter.strip() or None
    clauses = retrieve_code_clauses(query=query, top_k=top_k, standard_filter=std)
    return {"query": query, "count": len(clauses), "clauses": clauses}


def ground_run_code_clauses_tool(run_id: str, tool_context: ToolContext) -> dict[str, Any]:
    """Ground a simulation run's seismic metrics in exact authoritative building code clauses."""
    from agent.code_rag import ground_audit_findings

    run = run_store.get_run(run_id)
    if run is None:
        return {"error": f"Run '{run_id}' not found."}
    grounded = ground_audit_findings(run)
    tool_context.state["last_grounded_clauses"] = grounded.get("clause_ids", [])
    return {"run_id": run_id, **grounded}


def run_nsga2_optimizer_tool(
    pop_size: int = 6,
    generations: int = 2,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Run the NSGA-II + GP surrogate multi-objective retrofit optimizer for the active session structure."""
    from agent.optimizer import optimize_retrofit_design

    if tool_context is None:
        return {"error": "ToolContext is required."}
    raw_spec = tool_context.state.get("building_spec")
    gm_id = tool_context.state.get("ground_motion_id")
    if not raw_spec or not gm_id:
        return {"error": "No active structure loaded. Call inspect_structure first."}
    building = BuildingSpec.model_validate(raw_spec)
    constraints = _get_active_constraints(tool_context)
    site_class = str(tool_context.state.get("site_class", "D"))
    city_id = tool_context.state.get("city_id")
    res = optimize_retrofit_design(
        building_spec=building,
        ground_motion_id=str(gm_id),
        constraints=constraints,
        site_class=site_class,
        city_id=city_id,
        pop_size=int(pop_size),
        generations=int(generations),
    )
    tool_context.state["last_nsga2_best"] = res.get("best_balanced")
    return {
        "evaluations_count": res.get("evaluations_count"),
        "cache_hits": res.get("cache_hits"),
        "pareto_count": len(res.get("pareto_solutions") or []),
        "best_balanced": res.get("best_balanced"),
        "best_cheapest_passing": res.get("best_cheapest_passing"),
        "best_lowest_drift": res.get("best_lowest_drift"),
    }
