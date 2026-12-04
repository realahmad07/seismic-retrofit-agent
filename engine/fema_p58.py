"""Component-level FEMA P-58 seismic loss, REDi functional recovery, and indoor casualty engine.

Implements story-by-story engineering demand parameter (EDP) extraction (Peak Interstory
Drift Ratio `PIDR` and Peak Floor Acceleration `PFA`), lognormal fragility & consequence
functions across Damage States DS1..DS4 for structural, drift-sensitive non-structural,
and acceleration-sensitive non-structural components, Expected Annual Loss (EAL) hazard
integration, Arup REDi functional recovery impediment modeling, and FEMA P-58 time-of-day
indoor casualty estimation with side-by-side Baseline vs. Retrofit Benefit-Cost analysis.
"""

from __future__ import annotations

import math
from typing import Any

from engine.schemas import BuildingSpec, SimulationResult


# ---------------------------------------------------------------------------
# Occupancy Profiles (FEMA P-58 Vol. 1 Ch. 6 & Pakistani Commercial/Public Context)
# ---------------------------------------------------------------------------
OCCUPANCY_PROFILES: dict[str, dict[str, Any]] = {
    "commercial": {
        "label": "Commercial Office / Retail Plaza",
        "replacement_cost_usd_m2": 520.0,
        "daily_revenue_usd_m2": 0.85,
        "peak_density_per_100m2": 3.8,
        "daytime_fraction": 0.90,
        "nighttime_fraction": 0.06,
        "weighted_24h_fraction": 0.38,
        "has_medical_lab": False,
        "has_elevators_min_stories": 3,
        "essential_facility": False,
        "redi_financing_factor": 1.0,
    },
    "residential": {
        "label": "Multi-Family Residential Apartment Block",
        "replacement_cost_usd_m2": 440.0,
        "daily_revenue_usd_m2": 0.35,
        "peak_density_per_100m2": 4.2,
        "daytime_fraction": 0.35,
        "nighttime_fraction": 0.92,
        "weighted_24h_fraction": 0.65,
        "has_medical_lab": False,
        "has_elevators_min_stories": 4,
        "essential_facility": False,
        "redi_financing_factor": 1.15,
    },
    "school": {
        "label": "Educational Facility / School / University",
        "replacement_cost_usd_m2": 490.0,
        "daily_revenue_usd_m2": 0.50,
        "peak_density_per_100m2": 12.5,
        "daytime_fraction": 0.92,
        "nighttime_fraction": 0.02,
        "weighted_24h_fraction": 0.32,
        "has_medical_lab": True,
        "has_elevators_min_stories": 4,
        "essential_facility": False,
        "redi_financing_factor": 1.10,
    },
    "hospital": {
        "label": "Hospital / Acute Healthcare Facility",
        "replacement_cost_usd_m2": 880.0,
        "daily_revenue_usd_m2": 2.10,
        "peak_density_per_100m2": 5.5,
        "daytime_fraction": 0.95,
        "nighttime_fraction": 0.72,
        "weighted_24h_fraction": 0.84,
        "has_medical_lab": True,
        "has_elevators_min_stories": 2,
        "essential_facility": True,
        "redi_financing_factor": 0.65,
    },
    "industrial": {
        "label": "Light Industrial / Engineering Facility",
        "replacement_cost_usd_m2": 460.0,
        "daily_revenue_usd_m2": 0.95,
        "peak_density_per_100m2": 2.4,
        "daytime_fraction": 0.85,
        "nighttime_fraction": 0.25,
        "weighted_24h_fraction": 0.55,
        "has_medical_lab": True,
        "has_elevators_min_stories": 4,
        "essential_facility": False,
        "redi_financing_factor": 0.95,
    },
}


# ---------------------------------------------------------------------------
# FEMA P-58 Component Fragility & Consequence Catalog (DS1..DS4)
# edp_type: "PIDR_PCT" (interstory drift %) or "PFA_G" (peak floor acceleration g)
# repair_classes: REDi Repair Class (1=cosmetic, 2=functional/MEP, 3=life-safety/structural)
# ---------------------------------------------------------------------------
COMPONENT_FRAGILITY_CATALOG: dict[str, dict[str, Any]] = {
    # --- 1. Structural Components ---
    "B1041.001": {
        "id": "B1041.001",
        "name": "RC Moment Frame Columns & Beams",
        "category": "structural",
        "edp_type": "PIDR_PCT",
        "unit": "ea_joint_col",
        "thetas": [0.65, 1.35, 2.35, 3.60],
        "betas": [0.40, 0.38, 0.36, 0.35],
        "unit_repair_cost_usd": [480.0, 1850.0, 4900.0, 9200.0],
        "unit_worker_days": [0.6, 2.4, 6.8, 13.5],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.002, 0.015],
        "falling_hazard_injury": [0.0, 0.002, 0.015, 0.060],
    },
    "B1041.011": {
        "id": "B1041.011",
        "name": "RC Beam-Column Joints",
        "category": "structural",
        "edp_type": "PIDR_PCT",
        "unit": "ea_joint",
        "thetas": [0.60, 1.25, 2.10, 3.25],
        "betas": [0.42, 0.40, 0.38, 0.36],
        "unit_repair_cost_usd": [420.0, 1650.0, 4600.0, 8800.0],
        "unit_worker_days": [0.5, 2.2, 6.2, 12.0],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.002, 0.018],
        "falling_hazard_injury": [0.0, 0.002, 0.018, 0.065],
    },
    "B1044.091": {
        "id": "B1044.091",
        "name": "Masonry Infill Walls (230mm Brick)",
        "category": "structural",
        "edp_type": "PIDR_PCT",
        "unit": "panel_25m2",
        "thetas": [0.25, 0.60, 1.25, 2.15],
        "betas": [0.45, 0.42, 0.40, 0.38],
        "unit_repair_cost_usd": [260.0, 780.0, 1850.0, 3200.0],
        "unit_worker_days": [0.5, 1.4, 3.2, 5.5],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.004, 0.022],
        "falling_hazard_injury": [0.0, 0.005, 0.028, 0.095],
    },
    "B1033.011": {
        "id": "B1033.011",
        "name": "Seismic Retrofit Braces / Dampers",
        "category": "structural",
        "edp_type": "PIDR_PCT",
        "unit": "ea_device",
        "thetas": [1.15, 2.25, 3.60, 5.00],
        "betas": [0.35, 0.35, 0.35, 0.35],
        "unit_repair_cost_usd": [350.0, 1400.0, 3800.0, 6500.0],
        "unit_worker_days": [0.4, 1.5, 4.0, 7.0],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.0, 0.003],
        "falling_hazard_injury": [0.0, 0.0, 0.005, 0.020],
    },
    # --- 2. Non-Structural Drift-Sensitive Components ---
    "B2022.001": {
        "id": "B2022.001",
        "name": "Exterior Glazing & Storefront Curtain Walls",
        "category": "nonstructural_drift",
        "edp_type": "PIDR_PCT",
        "unit": "pane_3m2",
        "thetas": [0.80, 1.55, 2.50, 3.80],
        "betas": [0.38, 0.36, 0.36, 0.35],
        "unit_repair_cost_usd": [120.0, 380.0, 780.0, 1250.0],
        "unit_worker_days": [0.15, 0.45, 0.95, 1.60],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.001, 0.006],
        "falling_hazard_injury": [0.0, 0.004, 0.022, 0.055],
    },
    "C1011.001": {
        "id": "C1011.001",
        "name": "Interior Gypsum / Brick Partitions & Finishes",
        "category": "nonstructural_drift",
        "edp_type": "PIDR_PCT",
        "unit": "wall_10m",
        "thetas": [0.35, 0.85, 1.65, 2.75],
        "betas": [0.45, 0.42, 0.40, 0.38],
        "unit_repair_cost_usd": [190.0, 560.0, 1250.0, 2100.0],
        "unit_worker_days": [0.35, 0.95, 2.10, 3.60],
        "repair_classes": [1, 1, 2, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.0005, 0.004],
        "falling_hazard_injury": [0.0, 0.002, 0.012, 0.040],
    },
    "C2011.001": {
        "id": "C2011.001",
        "name": "Egress Stairways & Fire Exit Doors",
        "category": "nonstructural_drift",
        "edp_type": "PIDR_PCT",
        "unit": "flight_set",
        "thetas": [0.55, 1.25, 2.25, 3.50],
        "betas": [0.40, 0.38, 0.38, 0.36],
        "unit_repair_cost_usd": [450.0, 1650.0, 4400.0, 8200.0],
        "unit_worker_days": [0.6, 2.1, 5.4, 9.8],
        "repair_classes": [1, 3, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.003, 0.015],
        "falling_hazard_injury": [0.0, 0.005, 0.025, 0.075],
    },
    # --- 3. Non-Structural Acceleration-Sensitive Components ---
    "C3032.001": {
        "id": "C3032.001",
        "name": "Suspended Acoustic Ceilings & Luminaires",
        "category": "nonstructural_accel",
        "edp_type": "PFA_G",
        "unit": "grid_25m2",
        "thetas": [0.35, 0.65, 1.05, 1.50],
        "betas": [0.40, 0.38, 0.38, 0.36],
        "unit_repair_cost_usd": [180.0, 540.0, 1180.0, 1950.0],
        "unit_worker_days": [0.25, 0.75, 1.65, 2.80],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.0008, 0.004],
        "falling_hazard_injury": [0.0, 0.006, 0.028, 0.070],
    },
    "D3031.011": {
        "id": "D3031.011",
        "name": "HVAC / Chiller / Standby Generator Equipment",
        "category": "nonstructural_accel",
        "edp_type": "PFA_G",
        "unit": "unit_pkg",
        "thetas": [0.45, 0.85, 1.30, 1.85],
        "betas": [0.40, 0.38, 0.36, 0.35],
        "unit_repair_cost_usd": [850.0, 3200.0, 7800.0, 14500.0],
        "unit_worker_days": [0.8, 2.8, 6.5, 12.0],
        "repair_classes": [1, 2, 2, 2],
        "falling_hazard_lethality": [0.0, 0.0, 0.0005, 0.003],
        "falling_hazard_injury": [0.0, 0.002, 0.010, 0.030],
    },
    "D4011.021": {
        "id": "D4011.021",
        "name": "Fire Sprinkler Piping & Pressurized Risers",
        "category": "nonstructural_accel",
        "edp_type": "PFA_G",
        "unit": "run_30m",
        "thetas": [0.55, 0.95, 1.45, 2.00],
        "betas": [0.42, 0.40, 0.38, 0.36],
        "unit_repair_cost_usd": [320.0, 1250.0, 3400.0, 6200.0],
        "unit_worker_days": [0.4, 1.5, 3.8, 6.8],
        "repair_classes": [1, 2, 3, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.0, 0.001],
        "falling_hazard_injury": [0.0, 0.002, 0.008, 0.025],
    },
    "D1014.011": {
        "id": "D1014.011",
        "name": "Traction Elevators, Counterweights & Rails",
        "category": "nonstructural_accel",
        "edp_type": "PFA_G",
        "unit": "shaft_stop",
        "thetas": [0.32, 0.62, 1.05, 1.60],
        "betas": [0.38, 0.38, 0.36, 0.35],
        "unit_repair_cost_usd": [650.0, 2600.0, 6800.0, 12800.0],
        "unit_worker_days": [0.7, 2.6, 6.4, 11.5],
        "repair_classes": [2, 2, 2, 3],
        "falling_hazard_lethality": [0.0, 0.0, 0.001, 0.008],
        "falling_hazard_injury": [0.0, 0.002, 0.012, 0.035],
    },
    "E2022.101": {
        "id": "E2022.101",
        "name": "Medical / Diagnostic Lab / Server Equipment",
        "category": "nonstructural_accel",
        "edp_type": "PFA_G",
        "unit": "suite_bay",
        "thetas": [0.25, 0.50, 0.85, 1.30],
        "betas": [0.42, 0.40, 0.38, 0.36],
        "unit_repair_cost_usd": [1100.0, 4200.0, 11500.0, 22000.0],
        "unit_worker_days": [0.6, 2.0, 5.2, 9.5],
        "repair_classes": [1, 2, 2, 2],
        "falling_hazard_lethality": [0.0, 0.0, 0.0005, 0.003],
        "falling_hazard_injury": [0.0, 0.004, 0.018, 0.045],
    },
}


def _to_building_spec(spec: BuildingSpec | dict[str, Any]) -> BuildingSpec:
    if isinstance(spec, BuildingSpec):
        return spec
    return BuildingSpec(**spec)


def _sim_attr(sim: SimulationResult | dict[str, Any], key: str, default: Any = None) -> Any:
    if isinstance(sim, dict):
        return sim.get(key, default)
    return getattr(sim, key, default)


def _lognormal_cdf(demand: float, theta: float, beta: float) -> float:
    if demand <= 1e-9 or theta <= 1e-9 or beta <= 1e-6:
        return 0.0
    z = math.log(demand / theta) / (beta * math.sqrt(2.0))
    return float(max(0.0, min(1.0, 0.5 * (1.0 + math.erf(z)))))


def _active_plan_geometry(building: BuildingSpec) -> dict[str, Any]:
    """Compute active floor area, active column count, and perimeter bay count per story."""
    nx = len(building.x_bays)
    ny = len(building.y_bays)
    if building.cell_mask is None:
        active_cells = {(iy, ix) for iy in range(ny) for ix in range(nx)}
    else:
        active_cells = {
            (iy, ix)
            for iy in range(min(ny, len(building.cell_mask)))
            for ix in range(min(nx, len(building.cell_mask[iy])))
            if int(building.cell_mask[iy][ix]) != 0
        }
        if not active_cells:
            active_cells = {(0, 0)}

    floor_area_per_story = sum(
        building.x_bays[ix] * building.y_bays[iy] for iy, ix in active_cells
    )
    active_nodes = set()
    for iy, ix in active_cells:
        active_nodes.update(
            ((ix, iy), (ix + 1, iy), (ix + 1, iy + 1), (ix, iy + 1))
        )

    perim_length = 0.0
    perim_bays = 0
    for iy in range(ny + 1):
        for ix in range(nx):
            below = (iy - 1, ix) in active_cells
            above = (iy, ix) in active_cells
            if below != above:
                perim_length += building.x_bays[ix]
                perim_bays += 1
    for ix in range(nx + 1):
        for iy in range(ny):
            left = (iy, ix - 1) in active_cells
            right = (iy, ix) in active_cells
            if left != right:
                perim_length += building.y_bays[iy]
                perim_bays += 1

    return {
        "floor_area_per_story_m2": floor_area_per_story,
        "total_floor_area_m2": floor_area_per_story * len(building.story_heights),
        "n_columns_per_story": len(active_nodes),
        "perim_length_m": perim_length,
        "perim_bays_per_story": max(2, perim_bays),
    }


def _extract_pga_from_result(sim: SimulationResult | dict[str, Any]) -> float:
    """Infer effective peak ground acceleration (g) from SimulationResult metadata."""
    telemetry = _sim_attr(sim, "telemetry") or {}
    hysteresis = telemetry.get("hysteresis") or []
    if hysteresis:
        peak_ag = max((abs(float(h.get("ag_g", 0.0))) for h in hysteresis), default=0.0)
        if peak_ag > 0.02:
            return round(peak_ag, 4)

    resp = _sim_attr(sim, "response_spectrum") or {}
    sa_list = resp.get("sa_g") or []
    if sa_list:
        return round(max(0.05, float(sa_list[0])), 4)

    bcp = _sim_attr(sim, "bcp_hazard") or {}
    if bcp.get("design_pga_g"):
        return float(bcp["design_pga_g"])

    sa_t1 = float(_sim_attr(sim, "sa_at_T1_g", 0.0) or 0.0)
    if sa_t1 > 0.01:
        return round(max(0.08, sa_t1 / 2.2), 4)

    gm_id = str(_sim_attr(sim, "ground_motion_id", ""))
    if "quetta" in gm_id:
        return 0.50
    if "islamabad" in gm_id:
        return 0.32
    return 0.45


def estimate_story_edps(
    building_spec: BuildingSpec | dict[str, Any],
    sim_result: SimulationResult | dict[str, Any],
    intensity_scale: float = 1.0,
) -> dict[str, Any]:
    """Compute story-by-story Peak Interstory Drift Ratio (PIDR %) and Peak Floor Acceleration (PFA g).

    Combines OpenSeesPy simulated story drifts with FEMA P-58 / NIST GCR 18-917-43 height-wise
    floor acceleration amplification, accounting for base isolation, viscous supplemental damping,
    and nonlinear ductility saturation.
    """
    bldg = _to_building_spec(building_spec)
    n_stories = len(bldg.story_heights)
    total_h = max(sum(bldg.story_heights), 1.0)

    raw_story_drifts = _sim_attr(sim_result, "story_drifts_pct") or {}
    max_drift = float(_sim_attr(sim_result, "max_drift_pct", 0.0) or 0.0)

    story_pidr_pct: dict[int, float] = {}
    for s in range(1, n_stories + 1):
        val = raw_story_drifts.get(s, raw_story_drifts.get(str(s), max_drift * 0.75))
        story_pidr_pct[s] = round(max(0.005, float(val) * intensity_scale), 4)

    pga_g = _extract_pga_from_result(sim_result) * intensity_scale
    sa_t1_g = float(_sim_attr(sim_result, "sa_at_T1_g", 0.0) or (pga_g * 2.1)) * intensity_scale
    base_isolated = bool(_sim_attr(sim_result, "base_isolated", False))
    damper_count = int(_sim_attr(sim_result, "damper_count", 0) or 0)
    max_ductility = max(1.0, float(_sim_attr(sim_result, "max_ductility_ratio", 1.0) or 1.0) * intensity_scale)

    # Nonlinear saturation reduces elastic floor acceleration amplification (FEMA P-58 Eq. 5-8)
    ductility_sat = 1.0 / math.sqrt(1.0 + 0.35 * max(0.0, max_ductility - 1.0))
    damping_reduction = 1.0 / (1.0 + 0.055 * min(damper_count, 8))

    story_pfa_g: dict[int, float] = {0: round(pga_g * (0.42 if base_isolated else 1.0), 4)}
    z_cum = 0.0
    for s in range(1, n_stories + 1):
        z_cum += bldg.story_heights[s - 1]
        h_ratio = z_cum / total_h
        if base_isolated:
            iso_red = max(0.28, 1.0 - float(_sim_attr(sim_result, "isolation_shear_reduction_pct", 55.0) or 55.0) / 100.0)
            pfa_s = pga_g * iso_red * (1.0 + 0.35 * h_ratio) * damping_reduction
        else:
            # ASCE 7 / FEMA P-58 modal amplification profile blended with Sa(T1)
            modal_amp = 1.0 + (1.65 * ductility_sat) * (h_ratio**0.85)
            spectral_anchor = 0.55 * pga_g * modal_amp + 0.45 * min(sa_t1_g, pga_g * 2.8) * (0.45 + 0.75 * h_ratio) * ductility_sat
            pfa_s = max(0.85 * pga_g, spectral_anchor * damping_reduction)
        story_pfa_g[s] = round(max(0.01, pfa_s), 4)

    # Residual drift (from OpenSees settle phase if available, else FEMA P-58 Eq. 5-13 permanent drift model)
    sim_res_drift = float(_sim_attr(sim_result, "residual_drift_pct", 0.0) or 0.0) * intensity_scale
    peak_pidr = max(story_pidr_pct.values(), default=0.0)
    yield_drift_pct = 0.75 * max(0.55, bldg.soft_story_factor)
    if sim_res_drift > 1e-4:
        residual_drift_pct = sim_res_drift
    elif peak_pidr <= yield_drift_pct:
        residual_drift_pct = 0.0
    elif peak_pidr < 4.0 * yield_drift_pct:
        residual_drift_pct = 0.30 * (peak_pidr - yield_drift_pct)
    else:
        residual_drift_pct = max(0.0, peak_pidr - 3.0 * yield_drift_pct)

    return {
        "pga_g": round(pga_g, 4),
        "peak_pidr_pct": round(peak_pidr, 4),
        "peak_pfa_g": round(max(story_pfa_g.values()), 4),
        "residual_drift_pct": round(residual_drift_pct, 4),
        "story_pidr_pct": story_pidr_pct,
        "story_pfa_g": story_pfa_g,
    }


def _story_retrofit_flags(sim_result: SimulationResult | dict[str, Any], n_stories: int) -> dict[str, Any]:
    """Inspect telemetry/boq to identify jacketed stories and brace/damper counts per story."""
    telemetry = _sim_attr(sim_result, "telemetry") or {}
    members = telemetry.get("members") or []
    jacketed_stories: set[int] = set()
    devices_by_story: dict[int, int] = {s: 0 for s in range(1, n_stories + 1)}

    for m in members:
        s = int(m.get("story", 0) or 0)
        if m.get("jacketed") and 1 <= s <= n_stories:
            jacketed_stories.add(s)
        if m.get("kind") in ("brace", "damper", "brb", "shear_wall") and 1 <= s <= n_stories:
            devices_by_story[s] += 1

    # Fallback if record_telemetry=False
    if not members:
        jacket_m3 = float(_sim_attr(sim_result, "jacket_concrete_m3", 0.0) or 0.0)
        if jacket_m3 > 0.01:
            jacketed_stories.add(1)
        d_cnt = int(_sim_attr(sim_result, "damper_count", 0) or 0)
        steel_kg = float(_sim_attr(sim_result, "retrofit_steel_mass_kg", 0.0) or 0.0)
        est_dev = d_cnt + (2 if steel_kg > 100.0 else 0)
        if est_dev > 0:
            for s in range(1, n_stories + 1):
                devices_by_story[s] = max(1, est_dev // n_stories)

    return {
        "jacketed_stories": jacketed_stories,
        "devices_by_story": devices_by_story,
    }


def _evaluate_single_state(
    building: BuildingSpec,
    sim_result: SimulationResult | dict[str, Any],
    occupancy_type: str,
    pkr_rate: float,
    time_of_day: str = "peak",
    intensity_scale: float = 1.0,
) -> dict[str, Any]:
    """Evaluate component-level FEMA P-58 losses, REDi recovery, and casualties at one intensity scale."""
    occ_key = occupancy_type.strip().lower()
    occ = OCCUPANCY_PROFILES.get(occ_key, OCCUPANCY_PROFILES["commercial"])
    geom = _active_plan_geometry(building)
    n_stories = len(building.story_heights)
    area_story = geom["floor_area_per_story_m2"]
    total_area = geom["total_floor_area_m2"]
    replacement_cost_usd = total_area * float(occ["replacement_cost_usd_m2"])

    edps = estimate_story_edps(building, sim_result, intensity_scale=intensity_scale)
    flags = _story_retrofit_flags(sim_result, n_stories)
    masonry_enabled = bool(_sim_attr(sim_result, "masonry_infill_enabled", False))
    open_ground = building.soft_story_factor < 0.85

    # Global collapse & demolition fragilities
    has_retrofit = (
        bool(flags["jacketed_stories"])
        or sum(flags["devices_by_story"].values()) > 0
        or bool(_sim_attr(sim_result, "base_isolated", False))
        or float(_sim_attr(sim_result, "estimated_retrofit_cost_usd", 0.0) or 0.0) > 100.0
    )
    theta_collapse_drift = 4.6 if has_retrofit else (3.3 if open_ground else 3.9)
    max_shear_dcr = float(_sim_attr(sim_result, "max_shear_dcr", 0.0) or 0.0) * intensity_scale
    if max_shear_dcr > 1.05 and not has_retrofit:
        theta_collapse_drift *= max(0.68, 1.0 / (max_shear_dcr**0.45))

    p_collapse = _lognormal_cdf(edps["peak_pidr_pct"], theta_collapse_drift, 0.35)
    if not bool(_sim_attr(sim_result, "converged", True)) and intensity_scale >= 0.99:
        p_collapse = max(p_collapse, 0.65)

    p_demolish_given_nc = _lognormal_cdf(edps["residual_drift_pct"], 1.00, 0.30)

    story_breakdown: list[dict[str, Any]] = []
    component_totals: dict[str, dict[str, Any]] = {}
    category_repair_usd = {
        "structural": 0.0,
        "nonstructural_drift": 0.0,
        "nonstructural_accel": 0.0,
    }

    story_worker_days: dict[int, float] = {s: 0.0 for s in range(1, n_stories + 1)}
    story_rc_worker_days: dict[int, dict[int, float]] = {
        s: {1: 0.0, 2: 0.0, 3: 0.0} for s in range(1, n_stories + 1)
    }
    max_expected_rc = 0
    non_collapse_fatality_rate = 0.0
    non_collapse_injury_rate = 0.0

    has_elevators = n_stories >= int(occ["has_elevators_min_stories"])
    has_med_lab = bool(occ["has_medical_lab"])

    for s in range(1, n_stories + 1):
        pidr_s = edps["story_pidr_pct"][s]
        pfa_s = edps["story_pfa_g"][s]
        is_jacketed = s in flags["jacketed_stories"]
        dev_count = flags["devices_by_story"][s]

        # Component quantities on story s
        quantities: dict[str, float] = {
            "B1041.001": float(geom["n_columns_per_story"]),
            "B1041.011": float(geom["n_columns_per_story"]),
            "B1044.091": (
                0.0
                if (s == 1 and open_ground and not masonry_enabled)
                else float(geom["perim_bays_per_story"]) * (1.0 if masonry_enabled or s > 1 else 0.4)
            ),
            "B1033.011": float(dev_count),
            "B2022.001": max(2.0, geom["perim_length_m"] * building.story_heights[s - 1] * (0.55 if s == 1 and open_ground else 0.28) / 3.0),
            "C1011.001": max(1.5, area_story / 18.0),
            "C2011.001": max(1.0, round(area_story / 220.0, 1)),
            "C3032.001": max(1.0, area_story / 25.0),
            "D3031.011": (1.5 if s in (1, n_stories) else 0.5) * max(1.0, area_story / 140.0),
            "D4011.021": max(1.0, area_story / 45.0),
            "D1014.011": (1.0 if has_elevators else 0.0) * max(1.0, round(area_story / 300.0)),
            "E2022.101": (max(1.0, area_story / 65.0) if has_med_lab else 0.0),
        }

        story_cost_nc = 0.0
        story_comps: list[dict[str, Any]] = []

        for cid, qty in quantities.items():
            if qty <= 1e-6:
                continue
            spec_c = COMPONENT_FRAGILITY_CATALOG[cid]
            demand = pidr_s if spec_c["edp_type"] == "PIDR_PCT" else pfa_s

            # Ductility / confinement shift for jacketed or higher-grade RC structural members
            theta_mult = 1.0
            if cid in ("B1041.001", "B1041.011"):
                fc_factor = (building.concrete_fc_kpa / 21000.0) ** 0.25
                theta_mult *= fc_factor
                if is_jacketed:
                    theta_mult *= 1.55
                elif s == 1 and building.soft_story_factor < 0.80:
                    theta_mult *= max(0.72, building.soft_story_factor + 0.15)

            thetas = [t * theta_mult for t in spec_c["thetas"]]
            betas = spec_c["betas"]
            p_exceed = [_lognormal_cdf(demand, th, bt) for th, bt in zip(thetas, betas)]

            ds_probs = [
                max(0.0, 1.0 - p_exceed[0]),
                max(0.0, p_exceed[0] - p_exceed[1]),
                max(0.0, p_exceed[1] - p_exceed[2]),
                max(0.0, p_exceed[2] - p_exceed[3]),
                p_exceed[3],
            ]

            comp_cost = qty * sum(
                ds_probs[k + 1] * spec_c["unit_repair_cost_usd"][k] for k in range(4)
            )
            comp_wdays = qty * sum(
                ds_probs[k + 1] * spec_c["unit_worker_days"][k] for k in range(4)
            )

            story_cost_nc += comp_cost
            story_worker_days[s] += comp_wdays
            category_repair_usd[spec_c["category"]] += comp_cost

            for k in range(4):
                rc_k = spec_c["repair_classes"][k]
                wd_k = qty * ds_probs[k + 1] * spec_c["unit_worker_days"][k]
                story_rc_worker_days[s][rc_k] += wd_k
                if ds_probs[k + 1] >= 0.15 and rc_k > max_expected_rc:
                    max_expected_rc = rc_k

            # Falling hazard casualty contribution normalized per story
            story_weight = 1.0 / n_stories
            non_collapse_fatality_rate += story_weight * sum(
                ds_probs[k + 1] * spec_c["falling_hazard_lethality"][k] for k in range(4)
            )
            non_collapse_injury_rate += story_weight * sum(
                ds_probs[k + 1] * spec_c["falling_hazard_injury"][k] for k in range(4)
            )

            if cid not in component_totals:
                component_totals[cid] = {
                    "id": cid,
                    "name": spec_c["name"],
                    "category": spec_c["category"],
                    "edp_type": spec_c["edp_type"],
                    "total_quantity": 0.0,
                    "expected_repair_cost_usd": 0.0,
                    "expected_worker_days": 0.0,
                    "max_ds3_ds4_prob": 0.0,
                }
            component_totals[cid]["total_quantity"] = round(
                component_totals[cid]["total_quantity"] + qty, 2
            )
            component_totals[cid]["expected_repair_cost_usd"] += comp_cost
            component_totals[cid]["expected_worker_days"] += comp_wdays
            component_totals[cid]["max_ds3_ds4_prob"] = max(
                component_totals[cid]["max_ds3_ds4_prob"], ds_probs[3] + ds_probs[4]
            )

            story_comps.append(
                {
                    "id": cid,
                    "name": spec_c["name"],
                    "category": spec_c["category"],
                    "quantity": round(qty, 2),
                    "demand": round(demand, 4),
                    "ds_probabilities": [round(p, 4) for p in ds_probs],
                    "expected_repair_cost_usd": round(comp_cost, 2),
                }
            )

        story_breakdown.append(
            {
                "story": s,
                "pidr_pct": pidr_s,
                "pfa_g": pfa_s,
                "direct_component_repair_usd": round(story_cost_nc, 2),
                "worker_days": round(story_worker_days[s], 2),
                "components": story_comps,
            }
        )

    direct_repair_nc_usd = sum(s["direct_component_repair_usd"] for s in story_breakdown)

    # Combine Non-Collapse Repair, Residual-Drift Demolition, and Collapse Replacement (FEMA P-58 Eq. 6-1)
    p_repairable = (1.0 - p_collapse) * (1.0 - p_demolish_given_nc)
    p_demolish_total = (1.0 - p_collapse) * p_demolish_given_nc

    expected_repair_cost_usd = min(
        1.12 * replacement_cost_usd,
        p_collapse * (1.08 * replacement_cost_usd)
        + p_demolish_total * (1.05 * replacement_cost_usd)
        + p_repairable * min(replacement_cost_usd, direct_repair_nc_usd),
    )

    # Crew-based Repair Schedule (FEMA P-58: ~1 worker per 28 m^2 floor area, min 3 workers/story)
    crew_per_story = max(3.0, area_story / 28.0)
    story_days = [story_worker_days[s] / crew_per_story for s in range(1, n_stories + 1)]
    serial_repair_days_nc = sum(story_days)
    parallel_repair_days_nc = (
        (max(story_days) + 0.25 * (serial_repair_days_nc - max(story_days)))
        if story_days
        else 0.0
    )

    rc3_days_nc = max(
        (story_rc_worker_days[s][3] / crew_per_story for s in range(1, n_stories + 1)),
        default=0.0,
    )
    rc23_days_nc = max(
        (
            (story_rc_worker_days[s][2] + story_rc_worker_days[s][3]) / crew_per_story
            for s in range(1, n_stories + 1)
        ),
        default=0.0,
    )

    rebuild_days = 180.0 + 45.0 * n_stories
    p_replace = p_collapse + p_demolish_total
    serial_repair_days = p_repairable * serial_repair_days_nc + p_replace * rebuild_days
    parallel_repair_days = p_repairable * parallel_repair_days_nc + p_replace * rebuild_days

    # --- Arup REDi Functional Recovery Impediment Model ---
    essential = bool(occ["essential_facility"])
    fin_mult = float(occ["redi_financing_factor"])
    loss_ratio = expected_repair_cost_usd / max(replacement_cost_usd, 1.0)

    if loss_ratio < 0.02 and max_expected_rc <= 1:
        inspection_days = 0.5 if essential else 1.5
        eng_mob_days = 0.0
        financing_days = 2.0 * fin_mult
        contractor_mob_days = 3.0 if essential else 7.0
    elif max_expected_rc == 2 and loss_ratio < 0.15:
        inspection_days = 1.0 if essential else 3.0
        eng_mob_days = 7.0 if essential else 18.0
        financing_days = 14.0 * fin_mult
        contractor_mob_days = 7.0 if essential else 16.0
    else:
        scale_imp = min(1.8, 0.75 + 1.8 * loss_ratio)
        inspection_days = (1.5 if essential else 5.0) * min(1.3, scale_imp)
        eng_mob_days = (16.0 if essential else 38.0) * scale_imp
        financing_days = 35.0 * fin_mult * scale_imp
        contractor_mob_days = (12.0 if essential else 26.0) * scale_imp

    # Utility disruption (power, water, gas) driven by ground PGA (REDi Table 4)
    pga_eff = edps["pga_g"]
    if pga_eff < 0.18:
        utility_days = 0.5
    elif pga_eff < 0.35:
        utility_days = 2.5 + 12.0 * (pga_eff - 0.18)
    else:
        utility_days = 4.5 + 24.0 * (pga_eff - 0.35)
    if essential:
        utility_days *= 0.45  # Emergency backup power/water priority

    # Governing REDi pre-repair mobilization path: inspection + max(eng + contractor, financing)
    mobilization_impediment_days = inspection_days + max(
        eng_mob_days + contractor_mob_days, financing_days
    )

    reoccupancy_nc = (
        (inspection_days + 0.5 * contractor_mob_days + rc3_days_nc)
        if rc3_days_nc > 0.5
        else (inspection_days if loss_ratio > 0.03 else 0.0)
    )
    functional_nc = max(
        inspection_days + utility_days,
        mobilization_impediment_days + rc23_days_nc if rc23_days_nc > 0.3 else utility_days,
    )
    full_nc = mobilization_impediment_days + parallel_repair_days_nc

    reoccupancy_days = p_repairable * reoccupancy_nc + p_replace * (60.0 + rebuild_days)
    functional_recovery_days = p_repairable * functional_nc + p_replace * (65.0 + rebuild_days)
    full_recovery_days = p_repairable * full_nc + p_replace * (75.0 + rebuild_days)

    # Ensure strict physical ordering: reoccupancy <= functional_recovery <= full_recovery
    functional_recovery_days = max(reoccupancy_days, functional_recovery_days)
    full_recovery_days = max(functional_recovery_days, full_recovery_days)

    # --- FEMA P-58 Indoor Casualty Estimation ---
    peak_pop = (total_area / 100.0) * float(occ["peak_density_per_100m2"])
    pop_day = peak_pop * float(occ["daytime_fraction"])
    pop_night = peak_pop * float(occ["nighttime_fraction"])
    pop_24h = peak_pop * float(occ["weighted_24h_fraction"])

    if time_of_day == "daytime":
        pop_active = pop_day
    elif time_of_day == "nighttime":
        pop_active = pop_night
    elif time_of_day == "weighted_24h":
        pop_active = pop_24h
    else:
        pop_active = max(pop_day, pop_night)

    # Collapse volume fraction (soft-story collapses primarily crush ground story + partial upper collapse)
    collapse_vol_fraction = (0.55 if (open_ground and n_stories >= 3) else 0.78)
    collapse_lethality = 0.24 * collapse_vol_fraction
    collapse_injury_prob = 0.48 * collapse_vol_fraction

    total_fatality_prob = min(
        0.85,
        p_collapse * collapse_lethality + (1.0 - p_collapse) * min(0.08, non_collapse_fatality_rate),
    )
    total_injury_prob = min(
        0.90,
        p_collapse * collapse_injury_prob + (1.0 - p_collapse) * min(0.22, non_collapse_injury_rate),
    )

    comp_summary_list = [
        {
            **v,
            "expected_repair_cost_usd": round(v["expected_repair_cost_usd"], 2),
            "expected_repair_cost_pkr": round(v["expected_repair_cost_usd"] * pkr_rate, 0),
            "expected_worker_days": round(v["expected_worker_days"], 2),
            "max_ds3_ds4_prob": round(v["max_ds3_ds4_prob"], 4),
        }
        for v in component_totals.values()
    ]
    comp_summary_list.sort(key=lambda x: x["expected_repair_cost_usd"], reverse=True)

    return {
        "edps": edps,
        "replacement_cost_usd": round(replacement_cost_usd, 2),
        "replacement_cost_pkr": round(replacement_cost_usd * pkr_rate, 0),
        "collapse_probability": round(p_collapse, 4),
        "demolition_probability": round(p_demolish_total, 4),
        "expected_repair_cost_usd": round(expected_repair_cost_usd, 2),
        "expected_repair_cost_pkr": round(expected_repair_cost_usd * pkr_rate, 0),
        "loss_ratio_pct": round(100.0 * expected_repair_cost_usd / max(replacement_cost_usd, 1.0), 2),
        "category_repair_cost_usd": {k: round(v, 2) for k, v in category_repair_usd.items()},
        "repair_schedule": {
            "serial_repair_days": round(serial_repair_days, 1),
            "parallel_repair_days": round(parallel_repair_days, 1),
            "crew_size_per_story": round(crew_per_story, 1),
        },
        "redi_recovery": {
            "reoccupancy_days": round(reoccupancy_days, 1),
            "functional_recovery_days": round(functional_recovery_days, 1),
            "full_recovery_days": round(full_recovery_days, 1),
            "impediment_factors_days": {
                "inspection": round(inspection_days, 1),
                "engineering_mobilization": round(eng_mob_days, 1),
                "financing": round(financing_days, 1),
                "contractor_mobilization": round(contractor_mob_days, 1),
                "utility_restoration": round(utility_days, 1),
                "governing_pre_repair_mobilization": round(mobilization_impediment_days, 1),
            },
        },
        "casualties": {
            "time_of_day_model": time_of_day,
            "exposed_occupants": round(pop_active, 1),
            "exposed_occupants_daytime": round(pop_day, 1),
            "exposed_occupants_nighttime": round(pop_night, 1),
            "expected_fatalities": round(pop_active * total_fatality_prob, 3),
            "expected_injuries": round(pop_active * total_injury_prob, 3),
            "daytime_fatalities": round(pop_day * total_fatality_prob, 3),
            "nighttime_fatalities": round(pop_night * total_fatality_prob, 3),
            "fatality_rate_pct": round(100.0 * total_fatality_prob, 3),
            "injury_rate_pct": round(100.0 * total_injury_prob, 3),
        },
        "story_losses": story_breakdown,
        "component_losses": comp_summary_list,
    }


def _compute_expected_annual_loss(
    building: BuildingSpec,
    sim_result: SimulationResult | dict[str, Any],
    occupancy_type: str,
    pkr_rate: float,
) -> dict[str, Any]:
    """Integrate Expected Loss over a power-law seismic hazard curve lambda(PGA) = k0 * PGA^(-k).

    Anchored at Design Basis Earthquake (10% in 50 yr -> MAF = 0.002105/yr) and MCE (1.5*DBE,
    2% in 50 yr -> MAF = 0.000404/yr), giving realistic FEMA P-58 Expected Annual Loss (EAL).
    """
    base_pga = max(0.10, _extract_pga_from_result(sim_result))
    lambda_dbe = -math.log(1.0 - 0.10) / 50.0  # 0.002107 / yr
    lambda_mce = -math.log(1.0 - 0.02) / 50.0  # 0.000404 / yr
    k_slope = math.log(lambda_dbe / lambda_mce) / math.log(1.5)  # ~4.07 -> blend with 3.0 regional slope
    k_haz = 3.15
    k0 = lambda_dbe * (base_pga**k_haz)

    scales = [0.20, 0.35, 0.55, 0.75, 1.00, 1.25, 1.55, 2.00]
    pgas = [base_pga * sc for sc in scales]
    maf = [k0 * (p ** (-k_haz)) for p in pgas]
    losses = [
        _evaluate_single_state(
            building, sim_result, occupancy_type, pkr_rate, intensity_scale=sc
        )["expected_repair_cost_usd"]
        for sc in scales
    ]

    eal_usd = 0.0
    for i in range(len(scales) - 1):
        d_lambda = abs(maf[i] - maf[i + 1])
        eal_usd += 0.5 * (losses[i] + losses[i + 1]) * d_lambda
    # Residual tail contribution beyond 2.0 * DBE
    eal_usd += losses[-1] * maf[-1]

    occ = OCCUPANCY_PROFILES.get(occupancy_type.strip().lower(), OCCUPANCY_PROFILES["commercial"])
    repl_usd = _active_plan_geometry(building)["total_floor_area_m2"] * float(occ["replacement_cost_usd_m2"])
    return {
        "eal_usd": round(eal_usd, 2),
        "eal_pkr": round(eal_usd * pkr_rate, 0),
        "eal_ratio_pct": round(100.0 * eal_usd / max(repl_usd, 1.0), 3),
        "hazard_curve_points": [
            {
                "pga_g": round(p, 3),
                "annual_exceedance_freq": round(lmb, 6),
                "expected_loss_usd": round(ls, 2),
            }
            for p, lmb, ls in zip(pgas, maf, losses)
        ],
    }


def evaluate_fema_p58(
    building_spec: BuildingSpec | dict[str, Any],
    baseline_result: SimulationResult | dict[str, Any],
    retrofit_result: SimulationResult | dict[str, Any] | None = None,
    occupancy_type: str = "commercial",
    pkr_rate: float = 278.5,
    discount_rate: float = 0.05,
    horizon_years: int = 50,
    time_of_day: str = "peak",
) -> dict[str, Any]:
    """Run full component-level FEMA P-58, REDi functional recovery, and casualty evaluation.

    Compares Baseline vs. Retrofitted performance side-by-side when `retrofit_result` is provided,
    reporting net lives saved, downtime days avoided, EAL savings, and 50-year NPV Benefit-Cost Ratio.
    """
    bldg = _to_building_spec(building_spec)
    occ_key = occupancy_type.strip().lower()
    if occ_key not in OCCUPANCY_PROFILES:
        raise ValueError(
            f"Unsupported occupancy_type {occupancy_type!r}. Available: {sorted(OCCUPANCY_PROFILES)}"
        )
    occ = OCCUPANCY_PROFILES[occ_key]
    geom = _active_plan_geometry(bldg)

    base_eval = _evaluate_single_state(
        bldg, baseline_result, occ_key, pkr_rate, time_of_day=time_of_day, intensity_scale=1.0
    )
    base_eal = _compute_expected_annual_loss(bldg, baseline_result, occ_key, pkr_rate)
    base_eval["eal_usd"] = base_eal["eal_usd"]
    base_eval["eal_pkr"] = base_eal["eal_pkr"]
    base_eval["eal_ratio_pct"] = base_eal["eal_ratio_pct"]
    base_eval["hazard_loss_curve"] = base_eal["hazard_curve_points"]

    output: dict[str, Any] = {
        "methodology": "FEMA P-58-1 + Arup REDi Functional Recovery",
        "building_name": bldg.name,
        "occupancy_type": occ_key,
        "occupancy_label": occ["label"],
        "total_floor_area_m2": round(geom["total_floor_area_m2"], 2),
        "pkr_per_usd": pkr_rate,
        "baseline": base_eval,
        "retrofit": None,
        "comparison": None,
    }

    if retrofit_result is not None:
        retro_eval = _evaluate_single_state(
            bldg, retrofit_result, occ_key, pkr_rate, time_of_day=time_of_day, intensity_scale=1.0
        )
        retro_eal = _compute_expected_annual_loss(bldg, retrofit_result, occ_key, pkr_rate)
        retro_eval["eal_usd"] = retro_eal["eal_usd"]
        retro_eval["eal_pkr"] = retro_eal["eal_pkr"]
        retro_eval["eal_ratio_pct"] = retro_eal["eal_ratio_pct"]
        retro_eval["hazard_loss_curve"] = retro_eal["hazard_curve_points"]

        retrofit_cost_usd = float(_sim_attr(retrofit_result, "estimated_retrofit_cost_usd", 0.0) or 0.0)
        if retrofit_cost_usd <= 0.0:
            boq = _sim_attr(retrofit_result, "boq") or {}
            retrofit_cost_usd = float(boq.get("total_cost_usd", 0.0) or 0.0)
        if retrofit_cost_usd <= 0.0:
            retrofit_cost_usd = max(2500.0, 0.08 * base_eval["replacement_cost_usd"])

        repair_saved_usd = max(
            0.0, base_eval["expected_repair_cost_usd"] - retro_eval["expected_repair_cost_usd"]
        )
        eal_saved_usd = max(0.0, base_eval["eal_usd"] - retro_eval["eal_usd"])

        downtime_avoided_days = max(
            0.0,
            base_eval["redi_recovery"]["functional_recovery_days"]
            - retro_eval["redi_recovery"]["functional_recovery_days"],
        )
        reocc_avoided_days = max(
            0.0,
            base_eval["redi_recovery"]["reoccupancy_days"]
            - retro_eval["redi_recovery"]["reoccupancy_days"],
        )
        full_rec_avoided_days = max(
            0.0,
            base_eval["redi_recovery"]["full_recovery_days"]
            - retro_eval["redi_recovery"]["full_recovery_days"],
        )

        lives_saved = max(
            0.0,
            base_eval["casualties"]["expected_fatalities"]
            - retro_eval["casualties"]["expected_fatalities"],
        )
        injuries_avoided = max(
            0.0,
            base_eval["casualties"]["expected_injuries"]
            - retro_eval["casualties"]["expected_injuries"],
        )

        # Present Value Annuity Factor over horizon_years
        if discount_rate > 1e-6:
            pv_factor = (1.0 - (1.0 + discount_rate) ** (-horizon_years)) / discount_rate
        else:
            pv_factor = float(horizon_years)

        # Annualized business interruption + value of statistical safety + EAL savings
        lambda_dbe = -math.log(1.0 - 0.10) / 50.0
        daily_bi_usd = geom["total_floor_area_m2"] * float(occ["daily_revenue_usd_m2"])
        annual_downtime_saved_usd = downtime_avoided_days * daily_bi_usd * (lambda_dbe * 2.2)
        pv_benefits_usd = (eal_saved_usd + annual_downtime_saved_usd) * pv_factor + 0.35 * repair_saved_usd
        bcr = pv_benefits_usd / max(retrofit_cost_usd, 1.0)
        npv_usd = pv_benefits_usd - retrofit_cost_usd
        annual_total_saving = max(1e-3, eal_saved_usd + annual_downtime_saved_usd)
        payback_yrs = min(99.9, retrofit_cost_usd / annual_total_saving)

        output["retrofit"] = retro_eval
        output["comparison"] = {
            "retrofit_capital_cost_usd": round(retrofit_cost_usd, 2),
            "retrofit_capital_cost_pkr": round(retrofit_cost_usd * pkr_rate, 0),
            "scenario_repair_cost_saved_usd": round(repair_saved_usd, 2),
            "scenario_repair_cost_saved_pkr": round(repair_saved_usd * pkr_rate, 0),
            "eal_saved_usd": round(eal_saved_usd, 2),
            "eal_saved_pkr": round(eal_saved_usd * pkr_rate, 0),
            "downtime_days_avoided": round(downtime_avoided_days, 1),
            "reoccupancy_days_avoided": round(reocc_avoided_days, 1),
            "full_recovery_days_avoided": round(full_rec_avoided_days, 1),
            "net_lives_saved": round(lives_saved, 3),
            "injuries_avoided": round(injuries_avoided, 3),
            "discount_rate": discount_rate,
            "horizon_years": horizon_years,
            "pv_benefits_usd": round(pv_benefits_usd, 2),
            "npv_net_benefit_usd": round(npv_usd, 2),
            "npv_net_benefit_pkr": round(npv_usd * pkr_rate, 0),
            "benefit_cost_ratio": round(bcr, 2),
            "payback_years": round(payback_yrs, 1),
        }

    return output
