"""engine.fragility
Parallel Incremental Dynamic Analysis (IDA) collapse fragility and economic ROI engine.

Provides a top-level picklable worker for ProcessPoolExecutor, a lognormal
fragility curve fitter, and an orchestrator that runs OpenSeesPy simulations
in parallel across PGA levels, fits fragility curves and computes economic loss/ROI.
"""

from __future__ import annotations

import math
import os
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from typing import Any

from engine.archetypes import get_ground_motion
from engine.schemas import BuildingSpec, GroundMotionSpec, RetrofitPlan, SimulationResult
from engine.solver import run_simulation


# ---------------------------------------------------------------------------
# Top-level picklable worker for ProcessPoolExecutor (Windows spawn compatible)
# ---------------------------------------------------------------------------
def _ida_worker(payload: dict[str, Any]) -> dict[str, Any]:
    """Execute a single IDA simulation in a child worker process.

    payload must contain:
      - 'variant': 'baseline' | 'retrofit'
      - 'building_spec': dict
      - 'retrofit_plan': dict | None
      - 'ground_motion_id': str
      - 'pga_g': float
      - 'site_class': str
    """
    building_spec = BuildingSpec(**payload["building_spec"])
    retrofit_plan = (
        RetrofitPlan(**payload["retrofit_plan"])
        if payload.get("retrofit_plan")
        else None
    )
    gm = get_ground_motion(payload["ground_motion_id"]).model_copy(
        update={"pga_g": payload["pga_g"]}
    )

    try:
        result: SimulationResult = run_simulation(
            building=building_spec,
            ground_motion=gm,
            retrofit_plan=retrofit_plan,
            site_class=payload["site_class"],
            aftershock=False,
            record_telemetry=False,
        )
        return {
            "variant": payload["variant"],
            "pga_g": payload["pga_g"],
            "max_drift_pct": getattr(result, "max_drift_pct", 0.0),
            "converged": getattr(result, "converged", False),
            "peak_base_shear_kn": getattr(result, "peak_base_shear_kn", 0.0),
        }
    except Exception:
        return {
            "variant": payload["variant"],
            "pga_g": payload["pga_g"],
            "max_drift_pct": 10.0,
            "converged": False,
            "peak_base_shear_kn": 0.0,
        }


# ---------------------------------------------------------------------------
# Lognormal fragility curve fitting and exceedance
# ---------------------------------------------------------------------------
def _fit_lognormal_median(
    pga_levels: list[float], drifts: list[float], threshold_pct: float
) -> float:
    """Interpolate or extrapolate median intensity theta (in g) where drift crosses threshold_pct.

    If all drifts stay below threshold_pct, extrapolate theta via power-law scaling:
    max_pga * (threshold_pct / max(max_drift, 0.15)) ** 0.85, clamped to [0.12, 2.50].
    If already above threshold at lowest PGA, scale downward conservatively without producing NaN or <= 0:
    min_pga * (threshold_pct / max(min_drift, threshold_pct + 0.01)) ** 0.85, clamped to [0.12, 2.50].
    """
    pairs = sorted(zip(pga_levels, drifts), key=lambda x: x[0])
    if not pairs:
        return 0.50

    pgas = [p[0] for p in pairs]
    ds = [p[1] for p in pairs]
    min_pga, min_drift = pgas[0], ds[0]
    max_pga = pgas[-1]
    max_drift = max(ds)

    # If already above threshold at lowest PGA, scale downward conservatively
    if min_drift >= threshold_pct:
        theta = min_pga * (threshold_pct / max(min_drift, threshold_pct + 0.01)) ** 0.85
        return float(max(0.12, min(2.50, theta)))

    # If all drifts stay below threshold_pct, extrapolate theta via power-law scaling
    if max_drift < threshold_pct:
        theta = max_pga * (threshold_pct / max(max_drift, 0.15)) ** 0.85
        return float(max(0.12, min(2.50, theta)))

    # Interpolate crossing point
    for i in range(1, len(pgas)):
        if ds[i] >= threshold_pct:
            pga0, d0 = pgas[i - 1], max(ds[i - 1], 1e-4)
            pga1, d1 = pgas[i], max(ds[i], 1e-4)
            if math.isclose(d1, d0):
                theta = pga1
            else:
                x0, y0 = math.log(pga0), math.log(d0)
                x1, y1 = math.log(pga1), math.log(d1)
                y_target = math.log(threshold_pct)
                x_target = x0 + (y_target - y0) * (x1 - x0) / (y1 - y0)
                theta = math.exp(x_target)
            return float(max(0.12, min(2.50, theta)))

    theta = max_pga * (threshold_pct / max(max_drift, 0.15)) ** 0.85
    return float(max(0.12, min(2.50, theta)))


def _lognormal_exceedance_prob(pga: float, theta: float, beta: float = 0.35) -> float:
    """Compute lognormal cumulative probability of exceedance using math.erf:

    0.5 * (1.0 + math.erf((math.log(pga / theta)) / (0.35 * math.sqrt(2))))
    """
    if pga <= 0.0 or theta <= 0.0:
        return 0.0
    z = (math.log(pga / theta)) / (beta * math.sqrt(2.0))
    prob = 0.5 * (1.0 + math.erf(z))
    return float(max(0.0, min(1.0, prob)))


# ---------------------------------------------------------------------------
# Parallel IDA Orchestration & Economic ROI Analysis
# ---------------------------------------------------------------------------
def run_parallel_fragility_analysis(
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan | None,
    ground_motion_id: str,
    site_class: str = "D",
    retrofit_cost_usd: float = 0.0,
    pga_levels: list[float] | None = None,
) -> dict[str, Any]:
    """Run parallel IDA simulations across PGA levels and compute fragility curves & economic ROI.

    Default pga_levels = [0.15, 0.25, 0.35, 0.45, 0.55, 0.65].
    Max workers: 2 if os.getenv("K_SERVICE") else min(4, os.cpu_count() or 2).
    Run 12 parallel runs (6 baseline with retrofit_plan=None, 6 retrofit).
    """
    if pga_levels is None:
        pga_levels = [0.15, 0.25, 0.35, 0.45, 0.55, 0.65]

    pga_levels = sorted(pga_levels)
    max_workers = 2 if os.getenv("K_SERVICE") else min(4, os.cpu_count() or 2)

    spec_dict = building_spec.model_dump()
    retro_dict = retrofit_plan.model_dump() if retrofit_plan is not None else None

    payloads: list[dict[str, Any]] = []
    # Baseline runs
    for pga in pga_levels:
        payloads.append(
            {
                "variant": "baseline",
                "building_spec": spec_dict,
                "retrofit_plan": None,
                "ground_motion_id": ground_motion_id,
                "pga_g": pga,
                "site_class": site_class,
            }
        )
    # Retrofit runs
    for pga in pga_levels:
        payloads.append(
            {
                "variant": "retrofit",
                "building_spec": spec_dict,
                "retrofit_plan": retro_dict,
                "ground_motion_id": ground_motion_id,
                "pga_g": pga,
                "site_class": site_class,
            }
        )

    t_start = time.perf_counter()
    results: list[dict[str, Any]] = []

    with ProcessPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(_ida_worker, p): p for p in payloads}
        for future in as_completed(futures):
            p = futures[future]
            try:
                res = future.result()
                results.append(res)
            except Exception:
                results.append(
                    {
                        "variant": p["variant"],
                        "pga_g": p["pga_g"],
                        "max_drift_pct": 10.0,
                        "converged": False,
                        "peak_base_shear_kn": 0.0,
                    }
                )

    runtime_sec = time.perf_counter() - t_start

    base_by_pga = {r["pga_g"]: r for r in results if r["variant"] == "baseline"}
    retro_by_pga = {r["pga_g"]: r for r in results if r["variant"] == "retrofit"}

    ida_curves: list[dict[str, Any]] = []
    for pga in pga_levels:
        b_res = base_by_pga.get(
            pga,
            {"max_drift_pct": 0.0, "converged": False, "peak_base_shear_kn": 0.0},
        )
        r_res = retro_by_pga.get(
            pga,
            {"max_drift_pct": 0.0, "converged": False, "peak_base_shear_kn": 0.0},
        )
        ida_curves.append(
            {
                "pga_g": pga,
                "baseline_drift_pct": round(float(b_res.get("max_drift_pct", 0.0)), 3),
                "retrofit_drift_pct": round(float(r_res.get("max_drift_pct", 0.0)), 3),
                "baseline_converged": bool(b_res.get("converged", False)),
                "retrofit_converged": bool(r_res.get("converged", False)),
                "baseline_base_shear_kn": round(
                    float(b_res.get("peak_base_shear_kn", 0.0)), 2
                ),
                "retrofit_base_shear_kn": round(
                    float(r_res.get("peak_base_shear_kn", 0.0)), 2
                ),
            }
        )

    base_drifts = [
        float(base_by_pga.get(pga, {}).get("max_drift_pct", 0.0)) for pga in pga_levels
    ]
    retro_drifts = [
        float(retro_by_pga.get(pga, {}).get("max_drift_pct", 0.0)) for pga in pga_levels
    ]

    median_ls_base = _fit_lognormal_median(pga_levels, base_drifts, 2.0)
    median_col_base = _fit_lognormal_median(pga_levels, base_drifts, 4.0)
    median_ls_retro = _fit_lognormal_median(pga_levels, retro_drifts, 2.0)
    median_col_retro = _fit_lognormal_median(pga_levels, retro_drifts, 4.0)

    # Build smooth 16-point S-curves
    curve_pga_g = [round(0.05 * i, 2) for i in range(1, 17)]
    base_col_curve = [
        round(_lognormal_exceedance_prob(p, median_col_base) * 100.0, 2)
        for p in curve_pga_g
    ]
    retro_col_curve = [
        round(_lognormal_exceedance_prob(p, median_col_retro) * 100.0, 2)
        for p in curve_pga_g
    ]
    base_ls_curve = [
        round(_lognormal_exceedance_prob(p, median_ls_base) * 100.0, 2)
        for p in curve_pga_g
    ]
    retro_ls_curve = [
        round(_lognormal_exceedance_prob(p, median_ls_retro) * 100.0, 2)
        for p in curve_pga_g
    ]

    # Economics calculation
    gm = get_ground_motion(ground_motion_id)
    design_pga_g = gm.pga_g

    floor_area_m2 = round(
        sum(building_spec.x_bays)
        * sum(building_spec.y_bays)
        * len(building_spec.story_heights),
        2,
    )
    replacement_value_usd = round(floor_area_m2 * 450.0, 2)

    p_col_base = _lognormal_exceedance_prob(design_pga_g, median_col_base) * 100.0
    p_col_retro = _lognormal_exceedance_prob(design_pga_g, median_col_retro) * 100.0
    p_ls_base = _lognormal_exceedance_prob(design_pga_g, median_ls_base) * 100.0
    p_ls_retro = _lognormal_exceedance_prob(design_pga_g, median_ls_retro) * 100.0

    baseline_collapse_prob_pct = round(p_col_base, 2)
    retrofit_collapse_prob_pct = round(p_col_retro, 2)
    baseline_ls_prob_pct = round(p_ls_base, 2)
    retrofit_ls_prob_pct = round(p_ls_retro, 2)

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

    return {
        "ground_motion_id": ground_motion_id,
        "site_class": site_class,
        "design_pga_g": design_pga_g,
        "parallel_workers": max_workers,
        "runtime_sec": round(runtime_sec, 3),
        "ida_curves": ida_curves,
        "fragility_curves": {
            "pga_g": curve_pga_g,
            "baseline_collapse_pct": base_col_curve,
            "retrofit_collapse_pct": retro_col_curve,
            "baseline_ls_pct": base_ls_curve,
            "retrofit_ls_pct": retro_ls_curve,
        },
        "medians_g": {
            "baseline_ls": round(median_ls_base, 3),
            "retrofit_ls": round(median_ls_retro, 3),
            "baseline_collapse": round(median_col_base, 3),
            "retrofit_collapse": round(median_col_retro, 3),
        },
        "economics": {
            "floor_area_m2": floor_area_m2,
            "replacement_value_usd": replacement_value_usd,
            "retrofit_cost_usd": round(retrofit_cost_usd, 2),
            "baseline_collapse_prob_pct": baseline_collapse_prob_pct,
            "retrofit_collapse_prob_pct": retrofit_collapse_prob_pct,
            "baseline_ls_prob_pct": baseline_ls_prob_pct,
            "retrofit_ls_prob_pct": retrofit_ls_prob_pct,
            "expected_loss_baseline_usd": expected_loss_baseline_usd,
            "expected_loss_retrofit_usd": expected_loss_retrofit_usd,
            "loss_avoided_usd": loss_avoided_usd,
            "retrofit_roi_multiple": retrofit_roi_multiple,
        },
    }
