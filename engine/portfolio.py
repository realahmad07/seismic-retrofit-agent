"""engine.portfolio
Municipal Multi-Building Seismic Triage & 0/1 Knapsack Grant Allocator.

Evaluates a portfolio of municipal buildings in parallel using OpenSeesPy
(unretrofitted baseline, code-compliant multi-tech retrofit, and 4-point mini IDA
fragility curves) and computes the mathematically optimal subset of buildings
to fund under a municipal grant budget via exact 0/1 Knapsack enumeration.
"""

from __future__ import annotations

import os
import time
import uuid
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Any, Literal

from engine.archetypes import (
    get_ground_motion,
    islamabad_midrise_4f,
    kashmir_masonry_2f,
    lahore_soft_story_3f,
)
from engine.fragility import _fit_lognormal_median, _lognormal_exceedance_prob
from engine.schemas import (
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    RetrofitPlan,
    SimulationResult,
)
from engine.solver import run_simulation

USD_TO_PKR = 276.4
IDA_MINI_PGA_LEVELS = [0.20, 0.35, 0.50, 0.65]

quetta_clinic_2f = BuildingSpec(
    id="quetta_clinic_2f",
    name="Quetta Emergency Health Clinic (2F, Balochistan)",
    description=(
        "2-story, 2x2 bay essential emergency clinic with 3.6m ground story, "
        "soft_story_factor=0.68, and 18 MPa concrete in Seismic Zone 4."
    ),
    x_bays=[4.5, 4.5],
    y_bays=[4.5, 4.5],
    story_heights=[3.6, 3.2],
    col_size_m=0.30,
    beam_w_m=0.28,
    beam_h_m=0.42,
    concrete_fc_kpa=18000.0,
    rebar_fy_kpa=415000.0,
    soft_story_factor=0.68,
    floor_mass_per_node_t=14.0,
)

kashmir_school_2f = kashmir_masonry_2f.model_copy(
    update={
        "id": "kashmir_school_2f",
        "name": "Muzaffarabad Public High School (2F, AJK)",
    }
)

MUNICIPAL_PORTFOLIO_PRESETS: dict[str, dict[str, Any]] = {
    "lahore_soft_story_3f": {
        "building_id": "lahore_soft_story_3f",
        "archetype_id": "lahore_soft_story_3f",
        "name": "Gulberg Commercial Plaza (3F, Lahore)",
        "category": "Commercial Soft-Story",
        "occupants": 85,
        "default_site_class": "E",
        "priority_weight": 1.15,
        "recommended_summary": "Story 1 RC Jacket + Story 2 Steel Braces",
        "building_spec": lahore_soft_story_3f,
    },
    "kashmir_school_2f": {
        "building_id": "kashmir_school_2f",
        "archetype_id": "kashmir_masonry_2f",
        "name": "Muzaffarabad Public High School (2F, AJK)",
        "category": "Public School",
        "occupants": 240,
        "default_site_class": "C",
        "priority_weight": 1.60,
        "recommended_summary": "2-Story Symmetric CHEVRON Steel Bracing",
        "building_spec": kashmir_school_2f,
    },
    "islamabad_midrise_4f": {
        "building_id": "islamabad_midrise_4f",
        "archetype_id": "islamabad_midrise_4f",
        "name": "G-10 Residential Flats (4F, Islamabad)",
        "category": "Residential Block",
        "occupants": 140,
        "default_site_class": "C",
        "priority_weight": 1.20,
        "recommended_summary": "Symmetric X+Y Steel Perimeter Bracing (Stories 1-4)",
        "building_spec": islamabad_midrise_4f,
    },
    "quetta_clinic_2f": {
        "building_id": "quetta_clinic_2f",
        "archetype_id": "quetta_clinic_2f",
        "name": "Quetta Emergency Health Clinic (2F, Balochistan)",
        "category": "Essential Clinic",
        "occupants": 95,
        "default_site_class": "D",
        "priority_weight": 1.75,
        "recommended_summary": "Symmetric Story 1-2 DIAGONAL Steel Bracing + Story 1 Dampers",
        "building_spec": quetta_clinic_2f,
    },
}


def _build_recommended_retrofit(
    building_id: str,
    spec: BuildingSpec,
    forbid_story1_braces: bool = False,
) -> tuple[RetrofitPlan, str]:
    """Construct a symmetric, code-compliant RetrofitPlan tailored to the building."""
    n_stories = len(spec.story_heights)
    nx_bays = len(spec.x_bays)
    ny_bays = len(spec.y_bays)

    braces: list[BraceSpec] = []
    dampers: list[DamperSpec] = []
    jackets: list[ColumnJacketSpec] = []

    if building_id == "lahore_soft_story_3f":
        jackets.append(
            ColumnJacketSpec(
                story=1,
                added_thickness_m=0.12,
                concrete_fc_kpa=32000.0,
                rebar_ratio_boost=1.6,
            )
        )
        if forbid_story1_braces:
            dampers.extend(
                [
                    DamperSpec(
                        story=1,
                        axis="X",
                        bay_index=0,
                        grid_line=0,
                        pattern="DIAGONAL",
                        damping_coeff_kns_m=750.0,
                    ),
                    DamperSpec(
                        story=1,
                        axis="X",
                        bay_index=nx_bays - 1,
                        grid_line=ny_bays,
                        pattern="DIAGONAL",
                        damping_coeff_kns_m=750.0,
                    ),
                ]
            )
            summary = "Story 1 RC Jacket + Open-Bay Dampers + Story 2 Steel Braces"
        else:
            summary = "Story 1 RC Jacket + Story 2 Steel Braces"

        if n_stories >= 2:
            braces.extend(
                [
                    BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
                    BraceSpec(story=2, axis="X", bay_index=0, grid_line=ny_bays, pattern="X_BRACE", area_cm2=25.0),
                    BraceSpec(story=2, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
                    BraceSpec(story=2, axis="Y", bay_index=0, grid_line=nx_bays, pattern="X_BRACE", area_cm2=25.0),
                ]
            )
        return RetrofitPlan(braces=braces, dampers=dampers, jackets=jackets), summary

    if building_id == "kashmir_school_2f":
        if forbid_story1_braces:
            jackets.append(
                ColumnJacketSpec(
                    story=1,
                    added_thickness_m=0.10,
                    concrete_fc_kpa=30000.0,
                    rebar_ratio_boost=1.5,
                )
            )
            dampers.extend(
                [
                    DamperSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
                    DamperSpec(story=1, axis="X", bay_index=0, grid_line=ny_bays, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
                ]
            )
            if n_stories >= 2:
                braces.extend(
                    [
                        BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="CHEVRON", area_cm2=20.0),
                        BraceSpec(story=2, axis="X", bay_index=0, grid_line=ny_bays, pattern="CHEVRON", area_cm2=20.0),
                        BraceSpec(story=2, axis="Y", bay_index=0, grid_line=0, pattern="CHEVRON", area_cm2=20.0),
                        BraceSpec(story=2, axis="Y", bay_index=0, grid_line=nx_bays, pattern="CHEVRON", area_cm2=20.0),
                    ]
                )
            return RetrofitPlan(braces=braces, dampers=dampers, jackets=jackets), "Story 1 RC Jacket + Dampers + Story 2 CHEVRON Braces"

        for st in range(1, min(2, n_stories) + 1):
            braces.extend(
                [
                    BraceSpec(story=st, axis="X", bay_index=0, grid_line=0, pattern="CHEVRON", area_cm2=20.0),
                    BraceSpec(story=st, axis="X", bay_index=0, grid_line=ny_bays, pattern="CHEVRON", area_cm2=20.0),
                    BraceSpec(story=st, axis="Y", bay_index=0, grid_line=0, pattern="CHEVRON", area_cm2=20.0),
                    BraceSpec(story=st, axis="Y", bay_index=0, grid_line=nx_bays, pattern="CHEVRON", area_cm2=20.0),
                ]
            )
        return RetrofitPlan(braces=braces), "2-Story Symmetric CHEVRON Steel Bracing"

    if building_id == "islamabad_midrise_4f":
        if forbid_story1_braces:
            jackets.append(
                ColumnJacketSpec(
                    story=1,
                    added_thickness_m=0.10,
                    concrete_fc_kpa=32000.0,
                    rebar_ratio_boost=1.5,
                )
            )
            dampers.extend(
                [
                    DamperSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", damping_coeff_kns_m=700.0),
                    DamperSpec(story=1, axis="X", bay_index=0, grid_line=ny_bays, pattern="DIAGONAL", damping_coeff_kns_m=700.0),
                    DamperSpec(story=1, axis="Y", bay_index=0, grid_line=0, pattern="DIAGONAL", damping_coeff_kns_m=700.0),
                    DamperSpec(story=1, axis="Y", bay_index=0, grid_line=nx_bays, pattern="DIAGONAL", damping_coeff_kns_m=700.0),
                ]
            )
            for st in range(2, n_stories + 1):
                braces.extend(
                    [
                        BraceSpec(story=st, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=20.0),
                        BraceSpec(story=st, axis="X", bay_index=0, grid_line=ny_bays, pattern="X_BRACE", area_cm2=20.0),
                        BraceSpec(story=st, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=20.0),
                        BraceSpec(story=st, axis="Y", bay_index=0, grid_line=nx_bays, pattern="X_BRACE", area_cm2=20.0),
                    ]
                )
            return RetrofitPlan(braces=braces, dampers=dampers, jackets=jackets), "Story 1 RC Jacket + Dampers + Upper Perimeter Bracing"

        for st in range(1, n_stories + 1):
            braces.extend(
                [
                    BraceSpec(story=st, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=20.0),
                    BraceSpec(story=st, axis="X", bay_index=0, grid_line=ny_bays, pattern="X_BRACE", area_cm2=20.0),
                    BraceSpec(story=st, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=20.0),
                    BraceSpec(story=st, axis="Y", bay_index=0, grid_line=nx_bays, pattern="X_BRACE", area_cm2=20.0),
                ]
            )
        return RetrofitPlan(braces=braces), "Symmetric X+Y Steel Perimeter Bracing (Stories 1-4)"

    if building_id == "quetta_clinic_2f":
        dampers.extend(
            [
                DamperSpec(story=1, axis="X", bay_index=nx_bays - 1, grid_line=0, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
                DamperSpec(story=1, axis="X", bay_index=nx_bays - 1, grid_line=ny_bays, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
            ]
        )
        if forbid_story1_braces:
            jackets.append(
                ColumnJacketSpec(
                    story=1,
                    added_thickness_m=0.10,
                    concrete_fc_kpa=32000.0,
                    rebar_ratio_boost=1.5,
                )
            )
            if n_stories >= 2:
                braces.extend(
                    [
                        BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=22.0),
                        BraceSpec(story=2, axis="X", bay_index=0, grid_line=ny_bays, pattern="DIAGONAL", area_cm2=22.0),
                        BraceSpec(story=2, axis="Y", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=22.0),
                        BraceSpec(story=2, axis="Y", bay_index=0, grid_line=nx_bays, pattern="DIAGONAL", area_cm2=22.0),
                    ]
                )
            return RetrofitPlan(braces=braces, dampers=dampers, jackets=jackets), "Story 1 RC Jacket + Dampers + Story 2 DIAGONAL Bracing"

        for st in range(1, min(2, n_stories) + 1):
            braces.extend(
                [
                    BraceSpec(story=st, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=22.0),
                    BraceSpec(story=st, axis="X", bay_index=0, grid_line=ny_bays, pattern="DIAGONAL", area_cm2=22.0),
                    BraceSpec(story=st, axis="Y", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=22.0),
                    BraceSpec(story=st, axis="Y", bay_index=0, grid_line=nx_bays, pattern="DIAGONAL", area_cm2=22.0),
                ]
            )
        return RetrofitPlan(braces=braces, dampers=dampers), "Symmetric Story 1-2 DIAGONAL Steel Bracing + Story 1 Dampers"

    # Generic fallback for custom IFC / Vision Photo buildings
    if forbid_story1_braces:
        jackets.append(
            ColumnJacketSpec(
                story=1,
                added_thickness_m=0.10,
                concrete_fc_kpa=32000.0,
                rebar_ratio_boost=1.5,
            )
        )
        dampers.extend(
            [
                DamperSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
                DamperSpec(story=1, axis="X", bay_index=0, grid_line=ny_bays, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
                DamperSpec(story=1, axis="Y", bay_index=0, grid_line=0, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
                DamperSpec(story=1, axis="Y", bay_index=0, grid_line=nx_bays, pattern="DIAGONAL", damping_coeff_kns_m=650.0),
            ]
        )
        if n_stories >= 2:
            braces.extend(
                [
                    BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
                    BraceSpec(story=2, axis="X", bay_index=0, grid_line=ny_bays, pattern="X_BRACE", area_cm2=25.0),
                    BraceSpec(story=2, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
                    BraceSpec(story=2, axis="Y", bay_index=0, grid_line=nx_bays, pattern="X_BRACE", area_cm2=25.0),
                ]
            )
        return RetrofitPlan(braces=braces, dampers=dampers, jackets=jackets), "Story 1 RC Jacket + Open-Bay Dampers + Upper Bracing"

    for st in range(1, min(2, n_stories) + 1):
        braces.extend(
            [
                BraceSpec(story=st, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
                BraceSpec(story=st, axis="X", bay_index=0, grid_line=ny_bays, pattern="X_BRACE", area_cm2=25.0),
                BraceSpec(story=st, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=25.0),
                BraceSpec(story=st, axis="Y", bay_index=0, grid_line=nx_bays, pattern="X_BRACE", area_cm2=25.0),
            ]
        )
    return RetrofitPlan(braces=braces), "Symmetric X+Y Steel Perimeter Bracing"


# ---------------------------------------------------------------------------
# Top-level picklable worker for ProcessPoolExecutor (Windows spawn compatible)
# ---------------------------------------------------------------------------
def _portfolio_building_worker(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate a single municipal building (baseline, retrofit, and 4-pt mini IDA) in a worker process."""
    building_id: str = payload["building_id"]
    name: str = payload["name"]
    category: str = payload["category"]
    occupants: int = int(payload["occupants"])
    site_class: str = payload.get("site_class", "D")
    priority_weight: float = float(payload.get("priority_weight", 1.0))
    ground_motion_id: str = payload["ground_motion_id"]
    forbid_story1_braces: bool = bool(payload.get("forbid_story1_braces", False))
    archetype_id: str = payload.get("archetype_id", building_id)

    building_spec = BuildingSpec(**payload["building_spec"])
    gm = get_ground_motion(ground_motion_id)

    retrofit_plan, retrofit_summary = _build_recommended_retrofit(
        building_id=building_id,
        spec=building_spec,
        forbid_story1_braces=forbid_story1_braces,
    )

    # a) Unretrofitted baseline at design ground motion
    base_res: SimulationResult = run_simulation(
        building=building_spec,
        ground_motion=gm,
        retrofit_plan=None,
        site_class=site_class,
        aftershock=False,
        record_telemetry=False,
    )

    # b) Code-compliant Retrofit candidate at design ground motion
    retro_res: SimulationResult = run_simulation(
        building=building_spec,
        ground_motion=gm,
        retrofit_plan=retrofit_plan,
        site_class=site_class,
        aftershock=False,
        record_telemetry=False,
    )

    baseline_drift_pct = round(float(base_res.max_drift_pct), 3)
    retrofit_drift_pct = round(float(retro_res.max_drift_pct), 3)
    baseline_passes = bool(base_res.passes_code)
    retrofit_passes = bool(retro_res.passes_code)
    retrofit_cost_usd = round(float(retro_res.estimated_retrofit_cost_usd), 2)
    retrofit_cost_pkr = round(retrofit_cost_usd * USD_TO_PKR, 2)

    # c) Mini 4-point IDA fragility sweep
    pga_levels = list(IDA_MINI_PGA_LEVELS)
    base_drifts: list[float] = []
    retro_drifts: list[float] = []

    for pga in pga_levels:
        gm_scaled = gm.model_copy(update={"pga_g": pga})
        try:
            b_pt = run_simulation(
                building=building_spec,
                ground_motion=gm_scaled,
                retrofit_plan=None,
                site_class=site_class,
                aftershock=False,
                record_telemetry=False,
            )
            base_drifts.append(float(b_pt.max_drift_pct))
        except Exception:
            base_drifts.append(10.0)

        try:
            r_pt = run_simulation(
                building=building_spec,
                ground_motion=gm_scaled,
                retrofit_plan=retrofit_plan,
                site_class=site_class,
                aftershock=False,
                record_telemetry=False,
            )
            retro_drifts.append(float(r_pt.max_drift_pct))
        except Exception:
            retro_drifts.append(10.0)

    median_ls_base = _fit_lognormal_median(pga_levels, base_drifts, 2.0)
    median_col_base = _fit_lognormal_median(pga_levels, base_drifts, 4.0)
    median_ls_retro = _fit_lognormal_median(pga_levels, retro_drifts, 2.0)
    median_col_retro = _fit_lognormal_median(pga_levels, retro_drifts, 4.0)

    design_pga_g = float(gm.pga_g)
    p_col_base = _lognormal_exceedance_prob(design_pga_g, median_col_base) * 100.0
    p_col_retro = _lognormal_exceedance_prob(design_pga_g, median_col_retro) * 100.0
    p_ls_base = _lognormal_exceedance_prob(design_pga_g, median_ls_base) * 100.0
    p_ls_retro = _lognormal_exceedance_prob(design_pga_g, median_ls_retro) * 100.0

    baseline_collapse_prob_pct = round(p_col_base, 2)
    retrofit_collapse_prob_pct = round(p_col_retro, 2)

    floor_area_m2 = round(
        sum(building_spec.x_bays)
        * sum(building_spec.y_bays)
        * len(building_spec.story_heights),
        2,
    )
    replacement_value_usd = round(floor_area_m2 * 450.0, 2)

    expected_loss_baseline_usd = round(
        replacement_value_usd
        * (
            (p_col_base / 100.0) * 1.0
            + max(0.0, (p_ls_base - p_col_base) / 100.0) * 0.30
        ),
        2,
    )
    expected_loss_retrofit_usd = round(
        replacement_value_usd
        * (
            (p_col_retro / 100.0) * 1.0
            + max(0.0, (p_ls_retro - p_col_retro) / 100.0) * 0.30
        ),
        2,
    )
    loss_avoided_usd = round(
        max(0.0, expected_loss_baseline_usd - expected_loss_retrofit_usd), 2
    )
    retrofit_roi_multiple = round(
        loss_avoided_usd / max(retrofit_cost_usd, 1.0), 2
    )

    # d) Life-safety & priority scoring
    lives_protected = round(
        occupants * max(0.0, baseline_collapse_prob_pct - retrofit_collapse_prob_pct) / 100.0 * 0.35,
        1,
    )
    priority_score = round(
        (lives_protected * 15000.0 * priority_weight + loss_avoided_usd)
        / max(retrofit_cost_usd, 1.0),
        3,
    )

    return {
        "building_id": building_id,
        "archetype_id": archetype_id,
        "name": name,
        "category": category,
        "occupants": occupants,
        "site_class": site_class,
        "priority_weight": priority_weight,
        "baseline_drift_pct": baseline_drift_pct,
        "retrofit_drift_pct": retrofit_drift_pct,
        "baseline_passes": baseline_passes,
        "retrofit_passes": retrofit_passes,
        "baseline_collapse_prob_pct": baseline_collapse_prob_pct,
        "retrofit_collapse_prob_pct": retrofit_collapse_prob_pct,
        "lives_protected": lives_protected,
        "replacement_value_usd": replacement_value_usd,
        "loss_avoided_usd": loss_avoided_usd,
        "retrofit_cost_usd": retrofit_cost_usd,
        "retrofit_cost_pkr": retrofit_cost_pkr,
        "retrofit_roi_multiple": retrofit_roi_multiple,
        "priority_score": priority_score,
        "retrofit_summary": retrofit_summary,
        "retrofit_plan": retrofit_plan.model_dump(),
        "building_spec": building_spec.model_dump(),
    }


# ---------------------------------------------------------------------------
# Exact 0/1 Knapsack Municipal Grant Allocator
# ---------------------------------------------------------------------------
def solve_municipal_knapsack(
    buildings: list[dict[str, Any]],
    budget_usd: float,
    objective: Literal["lives_and_value", "lives_only", "max_roi"] = "lives_and_value",
) -> dict[str, Any]:
    """Solve exact 0/1 Knapsack via 2^N bitmask enumeration and compute district KPIs."""
    n = len(buildings)
    budget_usd = max(0.0, float(budget_usd))

    best_mask = 0
    best_score = (-1.0, -1.0, 0.0)  # (primary, tie_breaker, -cost)

    for mask in range(1 << n):
        total_cost = 0.0
        lives = 0.0
        weighted_lives_value = 0.0
        loss_avoided = 0.0
        roi_sum = 0.0

        for i in range(n):
            if mask & (1 << i):
                b = buildings[i]
                total_cost += float(b.get("retrofit_cost_usd", 0.0))
                if total_cost > budget_usd + 1e-6:
                    break
                b_lives = float(b.get("lives_protected", 0.0))
                b_weight = float(b.get("priority_weight", 1.0))
                b_loss = float(b.get("loss_avoided_usd", 0.0))
                b_roi = float(b.get("retrofit_roi_multiple", 0.0))

                lives += b_lives
                loss_avoided += b_loss
                roi_sum += b_roi
                weighted_lives_value += b_lives * 15000.0 * b_weight + b_loss
        else:
            if objective == "lives_only":
                score = (lives, weighted_lives_value, -total_cost)
            elif objective == "max_roi":
                score = (loss_avoided, roi_sum, -total_cost)
            else:
                score = (weighted_lives_value, lives, -total_cost)

            if score > best_score:
                best_score = score
                best_mask = mask

    tagged: list[dict[str, Any]] = []
    for i, b in enumerate(buildings):
        copy_b = dict(b)
        copy_b["decision"] = "FUND" if (best_mask & (1 << i)) else "DEFER"
        tagged.append(copy_b)

    # Sort: FUND first, then by priority_score descending, lives_protected descending
    tagged.sort(
        key=lambda x: (
            0 if x["decision"] == "FUND" else 1,
            -float(x.get("priority_score", 0.0)),
            -float(x.get("lives_protected", 0.0)),
        )
    )
    for idx, b in enumerate(tagged, start=1):
        b["rank"] = idx

    funded = [b for b in tagged if b["decision"] == "FUND"]
    deferred = [b for b in tagged if b["decision"] == "DEFER"]

    allocated_usd = round(sum(float(b.get("retrofit_cost_usd", 0.0)) for b in funded), 2)
    remaining_usd = round(max(0.0, budget_usd - allocated_usd), 2)
    budget_utilization_pct = round(
        (allocated_usd / budget_usd * 100.0) if budget_usd > 0 else 0.0, 1
    )

    total_occ = sum(int(b.get("occupants", 0)) for b in tagged)
    if total_occ > 0:
        risk_before = sum(
            float(b.get("baseline_collapse_prob_pct", 0.0)) * int(b.get("occupants", 0))
            for b in tagged
        ) / total_occ
        risk_after = sum(
            (
                float(b.get("retrofit_collapse_prob_pct", 0.0))
                if b["decision"] == "FUND"
                else float(b.get("baseline_collapse_prob_pct", 0.0))
            )
            * int(b.get("occupants", 0))
            for b in tagged
        ) / total_occ
    elif n > 0:
        risk_before = sum(float(b.get("baseline_collapse_prob_pct", 0.0)) for b in tagged) / n
        risk_after = sum(
            float(b.get("retrofit_collapse_prob_pct", 0.0))
            if b["decision"] == "FUND"
            else float(b.get("baseline_collapse_prob_pct", 0.0))
            for b in tagged
        ) / n
    else:
        risk_before = 0.0
        risk_after = 0.0

    risk_before = round(risk_before, 2)
    risk_after = round(risk_after, 2)
    risk_reduction = round(max(0.0, risk_before - risk_after), 2)

    total_lives_protected = round(
        sum(float(b.get("lives_protected", 0.0)) for b in funded), 1
    )
    total_loss_avoided_usd = round(
        sum(float(b.get("loss_avoided_usd", 0.0)) for b in funded), 2
    )
    portfolio_roi_multiple = (
        round(total_loss_avoided_usd / max(allocated_usd, 1.0), 2)
        if funded
        else 0.0
    )

    if funded:
        funded_names = ", ".join(b["name"].split(" (")[0] for b in funded)
        exec_rec = (
            f"Fund {len(funded)}/{n} priority structures ({funded_names}) utilizing "
            f"${allocated_usd:,.0f} ({budget_utilization_pct:.1f}% of grant) to protect "
            f"~{total_lives_protected:.1f} lives, avoid ${total_loss_avoided_usd:,.0f} in expected "
            f"losses ({portfolio_roi_multiple:.2f}x ROI), and cut district collapse risk from "
            f"{risk_before:.1f}% to {risk_after:.1f}%."
        )
        if deferred:
            top_def = deferred[0]
            exec_rec += (
                f" Defer {len(deferred)} structure(s); next in queue: "
                f"{top_def['name']} (${float(top_def['retrofit_cost_usd']):,.0f} required)."
            )
    else:
        exec_rec = (
            f"Grant budget (${budget_usd:,.0f}) is below the minimum single-building retrofit cost. "
            f"Increase allocation to at least ${min((float(b['retrofit_cost_usd']) for b in tagged), default=0.0):,.0f} "
            "to unlock life-safety retrofits."
        )

    summary = {
        "budget_usd": round(budget_usd, 2),
        "budget_pkr": round(budget_usd * USD_TO_PKR, 2),
        "allocated_usd": allocated_usd,
        "allocated_pkr": round(allocated_usd * USD_TO_PKR, 2),
        "remaining_usd": remaining_usd,
        "remaining_pkr": round(remaining_usd * USD_TO_PKR, 2),
        "budget_utilization_pct": budget_utilization_pct,
        "funded_count": len(funded),
        "deferred_count": len(deferred),
        "total_buildings": n,
        "district_collapse_risk_before_pct": risk_before,
        "district_collapse_risk_after_pct": risk_after,
        "district_risk_reduction_pct": risk_reduction,
        "total_lives_protected": total_lives_protected,
        "total_loss_avoided_usd": total_loss_avoided_usd,
        "total_loss_avoided_pkr": round(total_loss_avoided_usd * USD_TO_PKR, 2),
        "portfolio_roi_multiple": portfolio_roi_multiple,
        "executive_recommendation": exec_rec,
    }

    return {
        "summary": summary,
        "buildings": tagged,
    }


# ---------------------------------------------------------------------------
# Parallel Municipal Portfolio Triage Orchestrator
# ---------------------------------------------------------------------------
def run_municipal_portfolio_triage(
    budget_usd: float,
    ground_motion_id: str = "muzaffarabad_2005_z4",
    objective: Literal["lives_and_value", "lives_only", "max_roi"] = "lives_and_value",
    custom_building_spec: dict[str, Any] | None = None,
    custom_building_name: str | None = None,
    forbid_story1_braces: bool = False,
) -> dict[str, Any]:
    """Evaluate all municipal presets (+ optional custom building) in parallel and run 0/1 Knapsack."""
    # Validate ground motion exists upfront
    get_ground_motion(ground_motion_id)

    max_workers = 2 if os.getenv("K_SERVICE") else min(4, os.cpu_count() or 2)
    payloads: list[dict[str, Any]] = []

    for b_id, preset in MUNICIPAL_PORTFOLIO_PRESETS.items():
        spec: BuildingSpec = preset["building_spec"]
        payloads.append(
            {
                "building_id": b_id,
                "archetype_id": preset["archetype_id"],
                "name": preset["name"],
                "category": preset["category"],
                "occupants": preset["occupants"],
                "site_class": preset["default_site_class"],
                "priority_weight": preset["priority_weight"],
                "ground_motion_id": ground_motion_id,
                "forbid_story1_braces": forbid_story1_braces,
                "building_spec": spec.model_dump(),
            }
        )

    if custom_building_spec is not None:
        c_spec = BuildingSpec(**custom_building_spec)
        c_id = c_spec.id or "custom_active_building"
        c_name = custom_building_name or c_spec.name or "Active Custom Building"
        payloads.append(
            {
                "building_id": c_id,
                "archetype_id": c_id,
                "name": c_name,
                "category": "Custom Audit Building",
                "occupants": 110,
                "site_class": "D",
                "priority_weight": 1.35,
                "ground_motion_id": ground_motion_id,
                "forbid_story1_braces": forbid_story1_braces,
                "building_spec": c_spec.model_dump(),
            }
        )

    t_start = time.perf_counter()
    evaluated: list[dict[str, Any]] = []

    with ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_portfolio_building_worker, p): p for p in payloads}
        for future in as_completed(futures):
            evaluated.append(future.result())

    runtime_sec = round(time.perf_counter() - t_start, 3)

    knapsack_out = solve_municipal_knapsack(
        buildings=evaluated,
        budget_usd=budget_usd,
        objective=objective,
    )

    return {
        "portfolio_id": f"port_{uuid.uuid4().hex[:10]}",
        "ground_motion_id": ground_motion_id,
        "objective": objective,
        "usd_to_pkr": USD_TO_PKR,
        "runtime_sec": runtime_sec,
        "parallel_workers": max_workers,
        "summary": knapsack_out["summary"],
        "buildings": knapsack_out["buildings"],
    }
