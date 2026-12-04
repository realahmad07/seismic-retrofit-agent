"""Epistemic & Aleatory Uncertainty Quantification (LHS / Monte Carlo + Tornado Sensitivity).

Implements deterministic pure-NumPy Latin Hypercube Sampling (LHS) and Monte Carlo propagation
through 3D nonlinear OpenSeesPy dynamic simulations over 5 uncertain structural & hazard inputs:
  1. Concrete compressive strength `concrete_fc_kpa` (Lognormal, COV = 0.18)
  2. Reinforcing steel yield strength `rebar_fy_kpa` (Lognormal, COV = 0.07)
  3. Seismic floor mass `floor_mass_per_node_t` (Normal, COV = 0.10)
  4. Soft-story stiffness / column dimension perturbation `col_stiffness_factor` (Normal, COV = 0.08)
  5. Ground motion peak ground acceleration `pga_g` (Lognormal, COV = 0.20)

Computes drift percentiles (P16, P50, P84), mean/std, lognormal dispersion beta, ASCE 41 / BCP-2021
performance level exceedance probabilities (IO > 1.0%, LS > 2.0%, CP > 4.0%), design pass confidence,
first-order variance-based Sobol & Spearman rank-correlation tornado sensitivities, and sample cloud.
"""

from __future__ import annotations

import math
import os
import time
from typing import Any, Literal

import numpy as np

from engine.archetypes import (
    CUSTOM_GROUND_MOTIONS,
    GROUND_MOTIONS,
    SITE_CLASSES,
    get_archetype,
    get_ground_motion_spec,
    register_custom_ground_motion,
)
from engine.bcp_hazard import PAKISTAN_CITIES, compute_bcp2021_hazard
from engine.record_selection import (
    DT,
    _OPENSEES_LOCK,
    _coerce_building_spec,
    _coerce_retrofit_plan,
    get_library_record,
    run_parallel,
)
from engine.schemas import BuildingSpec, GroundMotionSpec, RetrofitPlan

COV_CONCRETE_FC = 0.18
COV_REBAR_FY = 0.07
COV_FLOOR_MASS = 0.10
COV_COL_STIFFNESS = 0.08
COV_PGA = 0.20

IO_DRIFT_THRESHOLD_PCT = 1.0
LS_DRIFT_THRESHOLD_PCT = 2.0
CP_DRIFT_THRESHOLD_PCT = 4.0

_GM_ALIASES: dict[str, str] = {
    "muzaffarabad_2005": "muzaffarabad_2005_z4",
    "kashmir_2005": "muzaffarabad_2005_z4",
    "islamabad_margalla": "islamabad_margalla_z3",
    "margalla": "islamabad_margalla_z3",
    "quetta_chaman": "quetta_chaman_z4",
    "quetta_1935": "quetta_chaman_z4",
}

_UQ_TMP_PREFIX = "_uq_tmp_"


def norm_ppf(u: np.ndarray | float) -> np.ndarray:
    """Vectorized Peter Acklam rational approximation to standard normal inverse CDF Phi^-1(u)."""
    p = np.clip(np.asarray(u, dtype=float), 1e-12, 1.0 - 1e-12)

    a = (
        -3.969683028665376e01,
        2.209460984245205e02,
        -2.759285104469687e02,
        1.383577518672690e02,
        -3.066479806614716e01,
        2.506628277459239e00,
    )
    b = (
        -5.447609879822406e01,
        1.615858368580409e02,
        -1.556989798598866e02,
        6.680131188771972e01,
        -1.328068155288572e01,
    )
    c = (
        -7.784894002430293e-03,
        -3.223964580411365e-01,
        -2.400758277161838e00,
        -2.549732539343734e00,
        4.374664141464968e00,
        2.938163982698783e00,
    )
    d = (
        7.784695709041462e-03,
        3.224671290700398e-01,
        2.445134137142996e00,
        3.754408661907416e00,
    )

    p_low = 0.02425
    p_high = 1.0 - p_low

    out = np.empty_like(p, dtype=float)
    low_mask = p < p_low
    high_mask = p > p_high
    mid_mask = ~(low_mask | high_mask)

    if np.any(low_mask):
        q = np.sqrt(-2.0 * np.log(p[low_mask]))
        out[low_mask] = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / (
            (((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0
        )

    if np.any(mid_mask):
        q = p[mid_mask] - 0.5
        r = q * q
        out[mid_mask] = (
            (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5])
            * q
            / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1.0)
        )

    if np.any(high_mask):
        q = np.sqrt(-2.0 * np.log(1.0 - p[high_mask]))
        out[high_mask] = -(
            (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5])
            / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1.0)
        )

    return out


def latin_hypercube_samples(
    n_samples: int,
    n_dims: int = 5,
    seed: int = 42,
    decorrelate_iters: int = 30,
) -> np.ndarray:
    """Generate stratified Latin Hypercube Samples U in (0, 1)^(n_samples x n_dims).

    Guarantees exact 1-per-stratum coverage in every dimension: sorting column j places
    the k-th sample strictly within [k / n_samples, (k + 1) / n_samples).
    Applies deterministic pairwise within-column swaps to minimize spurious input correlation.
    """
    n = int(n_samples)
    d = int(n_dims)
    if n < 1 or d < 1:
        raise ValueError(f"n_samples ({n}) and n_dims ({d}) must be >= 1.")

    rng = np.random.default_rng(int(seed))
    u = np.empty((n, d), dtype=float)
    base_bins = np.arange(n, dtype=float)
    for j in range(d):
        offsets = rng.uniform(0.05, 0.95, size=n)
        strata_vals = (base_bins + offsets) / float(n)
        u[:, j] = strata_vals[rng.permutation(n)]

    if n >= 4 and d >= 2 and decorrelate_iters > 0:
        best_u = u.copy()

        def _max_offdiag_corr(mat: np.ndarray) -> float:
            c = np.corrcoef(mat, rowvar=False)
            off = np.abs(c - np.eye(d))
            return float(np.max(off))

        best_score = _max_offdiag_corr(best_u)
        for _ in range(decorrelate_iters):
            cand = best_u.copy()
            col = int(rng.integers(1, d))
            i1, i2 = rng.choice(n, size=2, replace=False)
            cand[i1, col], cand[i2, col] = cand[i2, col], cand[i1, col]
            score = _max_offdiag_corr(cand)
            if score < best_score:
                best_u = cand
                best_score = score
        u = best_u

    return u


def _lognormal_from_z(mean_val: float, cov: float, z: np.ndarray) -> np.ndarray:
    """Map standard normal variates z -> Lognormal realizations with exact E[X]=mean_val and COV."""
    sigma_ln = math.sqrt(math.log(1.0 + cov * cov))
    mu_ln = math.log(max(mean_val, 1e-9)) - 0.5 * sigma_ln * sigma_ln
    return np.exp(mu_ln + sigma_ln * z)


def _normal_from_z(
    mean_val: float,
    cov: float,
    z: np.ndarray,
    min_val: float,
    max_val: float,
) -> np.ndarray:
    """Map standard normal variates z -> clamped Normal realizations with mean_val and COV."""
    return np.clip(mean_val * (1.0 + cov * z), min_val, max_val)


def _resolve_ground_motion_for_uq(ground_motion_id: str) -> tuple[GroundMotionSpec, np.ndarray | None]:
    """Resolve GroundMotionSpec (and optional library waveform) from ID or friendly alias."""
    gm_key = (ground_motion_id or "muzaffarabad_2005_z4").strip()
    mapped = _GM_ALIASES.get(gm_key.lower(), gm_key)

    if mapped in GROUND_MOTIONS or mapped in CUSTOM_GROUND_MOTIONS:
        return get_ground_motion_spec(mapped), None

    # Prefix match in built-in GROUND_MOTIONS (e.g. "muzaffarabad_2005" -> "muzaffarabad_2005_z4")
    for k in GROUND_MOTIONS:
        if k.startswith(gm_key.lower()):
            return GROUND_MOTIONS[k], None

    # Check 11-record library in engine.record_selection
    try:
        meta, acc_g = get_library_record(gm_key.lower())
        spec = GroundMotionSpec(
            id=str(meta["id"]),
            name=str(meta["name"]),
            pga_g=float(meta["pga_g"]),
            dt=DT,
            duration_s=round(len(acc_g) * DT, 3),
            dominant_freq_hz=float(meta.get("f0_hz") or 2.0),
            seed=abs(hash(str(meta["id"]))) % 90000 + 1000,
        )
        return spec, acc_g
    except KeyError:
        pass

    return get_ground_motion_spec(gm_key), None


def sample_uncertain_parameters(
    building_spec: BuildingSpec | dict[str, Any] | str,
    nominal_pga_g: float,
    n_samples: int = 16,
    seed: int = 42,
    sampling_method: Literal["lhs", "monte_carlo"] = "lhs",
) -> list[dict[str, float]]:
    """Generate LHS or Monte Carlo realizations of the 5 structural & hazard random parameters."""
    building = _coerce_building_spec(building_spec)
    n = int(n_samples)
    if n < 2:
        raise ValueError(f"n_samples must be >= 2 for UQ statistics, got {n_samples}")

    if sampling_method == "lhs":
        u = latin_hypercube_samples(n_samples=n, n_dims=5, seed=seed)
    elif sampling_method == "monte_carlo":
        rng = np.random.default_rng(int(seed))
        u = rng.uniform(1e-6, 1.0 - 1e-6, size=(n, 5))
    else:
        raise ValueError(f"Unsupported sampling_method {sampling_method!r}; use 'lhs' or 'monte_carlo'.")

    z = norm_ppf(u)

    fc_arr = np.maximum(_lognormal_from_z(building.concrete_fc_kpa, COV_CONCRETE_FC, z[:, 0]), 5000.0)
    fy_arr = np.maximum(_lognormal_from_z(building.rebar_fy_kpa, COV_REBAR_FY, z[:, 1]), 120000.0)
    mass_arr = _normal_from_z(
        building.floor_mass_per_node_t,
        COV_FLOOR_MASS,
        z[:, 2],
        min_val=max(0.5, 0.45 * building.floor_mass_per_node_t),
        max_val=1.75 * building.floor_mass_per_node_t,
    )
    stiff_arr = _normal_from_z(1.0, COV_COL_STIFFNESS, z[:, 3], min_val=0.65, max_val=1.35)
    pga_arr = np.maximum(_lognormal_from_z(nominal_pga_g, COV_PGA, z[:, 4]), 0.02)

    samples: list[dict[str, float]] = []
    for i in range(n):
        sf_pert = float(stiff_arr[i])
        # Perturb both column cross-section dimension and ground-story stiffness factor smoothly
        col_dim = max(0.14, building.col_size_m * (1.0 + 0.55 * (sf_pert - 1.0)))
        soft_factor = float(
            np.clip(building.soft_story_factor * (1.0 + 0.45 * (sf_pert - 1.0)), 0.10, 2.0)
        )
        samples.append(
            {
                "sample_index": i,
                "u_fc": round(float(u[i, 0]), 6),
                "u_fy": round(float(u[i, 1]), 6),
                "u_mass": round(float(u[i, 2]), 6),
                "u_col_stiffness": round(float(u[i, 3]), 6),
                "u_pga": round(float(u[i, 4]), 6),
                "concrete_fc_kpa": float(fc_arr[i]),
                "rebar_fy_kpa": float(fy_arr[i]),
                "floor_mass_per_node_t": float(mass_arr[i]),
                "col_stiffness_factor": sf_pert,
                "col_size_m": float(col_dim),
                "soft_story_factor": soft_factor,
                "pga_g": float(pga_arr[i]),
            }
        )
    return samples


def _rankdata(arr: np.ndarray) -> np.ndarray:
    """Compute 1-based average ranks in pure NumPy (handles ties cleanly)."""
    order = np.argsort(arr, kind="mergesort")
    ranks = np.empty(len(arr), dtype=float)
    sorted_vals = arr[order]
    i = 0
    n = len(arr)
    while i < n:
        j = i
        while j + 1 < n and sorted_vals[j + 1] == sorted_vals[i]:
            j += 1
        avg_rank = 0.5 * (i + j) + 1.0
        ranks[order[i : j + 1]] = avg_rank
        i = j + 1
    return ranks


def _spearman_corr(x: np.ndarray, y: np.ndarray) -> float:
    """Compute Spearman rank correlation rho in [-1, 1] using pure NumPy."""
    if len(x) < 2:
        return 0.0
    rx = _rankdata(x) - np.mean(_rankdata(x))
    ry = _rankdata(y) - np.mean(_rankdata(y))
    denom = float(np.sqrt(np.sum(rx * rx) * np.sum(ry * ry)))
    if denom <= 1e-12:
        return 0.0
    return float(np.clip(np.sum(rx * ry) / denom, -1.0, 1.0))


def _compute_tornado_sensitivities(
    samples: list[dict[str, float]],
    drifts: np.ndarray,
) -> list[dict[str, Any]]:
    """Compute Spearman rank-correlation, first-order Sobol variance indices, and tornado swings."""
    param_defs = [
        ("f'c", "concrete_fc_kpa", "Concrete Strength f'c (kPa)", "lognormal", COV_CONCRETE_FC),
        ("fy", "rebar_fy_kpa", "Rebar Yield Strength fy (kPa)", "lognormal", COV_REBAR_FY),
        ("mass", "floor_mass_per_node_t", "Seismic Floor Mass (t/node)", "normal", COV_FLOOR_MASS),
        (
            "col_stiffness",
            "col_stiffness_factor",
            "Soft-Story / Column Stiffness",
            "normal",
            COV_COL_STIFFNESS,
        ),
        ("pga", "pga_g", "Ground Motion Intensity PGA (g)", "lognormal", COV_PGA),
    ]

    n = len(samples)
    y_log = np.log(np.maximum(drifts, 1e-4))
    y_mean = float(np.mean(y_log))
    y_std = float(np.std(y_log))

    x_std_cols: list[np.ndarray] = []
    for _short, key, _lbl, dist, _cov in param_defs:
        raw = np.array([float(s[key]) for s in samples], dtype=float)
        trans = np.log(np.maximum(raw, 1e-9)) if dist == "lognormal" else raw
        sd = float(np.std(trans))
        x_std_cols.append((trans - float(np.mean(trans))) / (sd if sd > 1e-12 else 1.0))

    x_design = np.column_stack([np.ones(n, dtype=float), *x_std_cols])
    # Standardized log-linear response surface via ridge-stabilized least squares for Sobol S1
    xtx = x_design.T @ x_design + 1e-6 * np.eye(x_design.shape[1])
    coeffs = np.linalg.solve(xtx, x_design.T @ y_log)
    betas = coeffs[1:]  # effect of 1-SD change in standardized input j on ln(drift)

    total_var_y = max(y_std * y_std, 1e-9)
    raw_var_parts = betas * betas
    r2_model = min(1.0, float(np.sum(raw_var_parts)) / total_var_y)
    sum_parts = float(np.sum(raw_var_parts))

    items: list[dict[str, Any]] = []
    for idx, (short_name, key, label, dist, cov) in enumerate(param_defs):
        vals = np.array([float(s[key]) for s in samples], dtype=float)
        rho = _spearman_corr(vals, drifts)
        beta_j = float(betas[idx])
        if sum_parts > 1e-12:
            share = float(raw_var_parts[idx]) / sum_parts
            sobol_s1 = r2_model * share
        else:
            share = 1.0 / len(param_defs)
            sobol_s1 = 0.0

        # Predicted drift at P16 (z = -0.9945) vs P84 (z = +0.9945) of input j, others at median
        z_84 = 0.99445788
        d_at_p16_input = math.exp(y_mean - z_84 * beta_j)
        d_at_p84_input = math.exp(y_mean + z_84 * beta_j)
        swing = abs(d_at_p84_input - d_at_p16_input)

        items.append(
            {
                "parameter": short_name,
                "field": key,
                "label": label,
                "distribution": dist,
                "cov": cov,
                "rank_correlation": round(rho, 4),
                "spearman_rho": round(rho, 4),
                "abs_rank_correlation": round(abs(rho), 4),
                "sobol_index": round(float(sobol_s1), 4),
                "sobol_s1": round(float(sobol_s1), 4),
                "contribution_pct": round(100.0 * share, 2),
                "input_p16_drift_pct": round(d_at_p16_input, 4),
                "input_p84_drift_pct": round(d_at_p84_input, 4),
                "tornado_swing_drift_pct": round(swing, 4),
            }
        )

    items.sort(key=lambda it: (it["sobol_index"], it["abs_rank_correlation"]), reverse=True)
    for rank_idx, item in enumerate(items, start=1):
        item["rank"] = rank_idx
    return items


def _uq_worker(payload: dict[str, Any]) -> dict[str, Any]:
    """Top-level picklable worker executing one perturbed LHS/MC realization in OpenSeesPy."""
    from engine.solver import run_simulation

    idx = int(payload["sample_index"])
    sc = str(payload["site_class"]).upper()
    rc = str(payload.get("risk_category", "II")).upper()
    amp_scale = float(SITE_CLASSES.get(sc, SITE_CLASSES["D"])["amp_scale"])
    sampled_pga = float(payload["pga_g"])
    nominal_pga = float(payload["nominal_pga_g"])
    nominal_fc = float(payload["nominal_fc_kpa"])
    tmp_gid: str | None = None

    try:
        b_dict = dict(payload["building_spec"])
        b_dict["concrete_fc_kpa"] = float(payload["concrete_fc_kpa"])
        b_dict["rebar_fy_kpa"] = float(payload["rebar_fy_kpa"])
        b_dict["floor_mass_per_node_t"] = float(payload["floor_mass_per_node_t"])
        b_dict["col_size_m"] = float(payload["col_size_m"])
        b_dict["soft_story_factor"] = float(payload["soft_story_factor"])
        building = BuildingSpec.model_validate(b_dict)

        plan = (
            RetrofitPlan.model_validate(payload["retrofit_plan"])
            if payload.get("retrofit_plan") is not None
            else None
        )

        # If city_id was used to derive nominal_pga_g, compensate site_class amp_scale so OpenSeesPy
        # receives exact sampled_pga; if city_id was None, preserve solver's native site_class scaling.
        pga_for_gm = (
            sampled_pga / max(amp_scale, 1e-6)
            if payload.get("pga_includes_site_amp", False)
            else sampled_pga
        )

        if payload.get("custom_acc_g") is not None:
            acc_base = np.asarray(payload["custom_acc_g"], dtype=float)
            pk = max(float(np.max(np.abs(acc_base))), 1e-6)
            acc_scaled = acc_base * (pga_for_gm / pk)
            tmp_gid = f"{_UQ_TMP_PREFIX}{idx}_{os.getpid()}"
            gm = register_custom_ground_motion(
                gm_id=tmp_gid,
                name=str(payload["gm_spec"]["name"]),
                acc_g=acc_scaled,
                dt=float(payload["gm_spec"]["dt"]),
                pga_g=max(pga_for_gm, 1e-4),
                duration_s=float(payload["gm_spec"]["duration_s"]),
                dominant_freq_hz=float(payload["gm_spec"]["dominant_freq_hz"]),
                source_format="UQ_CUSTOM",
                filename=f"{tmp_gid}.at2",
            )
        else:
            gm = GroundMotionSpec.model_validate(payload["gm_spec"]).model_copy(
                update={"pga_g": max(pga_for_gm, 1e-4)}
            )

        with _OPENSEES_LOCK:
            res = run_simulation(
                building=building,
                ground_motion=gm,
                retrofit_plan=plan,
                site_class=sc,
                risk_category=rc,
                city_id=None,  # Prevent solver from overwriting perturbed sample PGA
                bidirectional=bool(payload.get("bidirectional", True)),
                aftershock=False,
                record_telemetry=False,
            )

        drift = float(res.max_drift_pct)
        conv = bool(res.converged)
        if not conv or not math.isfinite(drift) or drift > 15.0:
            collapse_proxy = min(
                15.0,
                6.5
                * (sampled_pga / max(nominal_pga, 0.10))
                * ((nominal_fc / max(building.concrete_fc_kpa, 5000.0)) ** 0.20),
            )
            drift = min(15.0, max(drift if math.isfinite(drift) else collapse_proxy, collapse_proxy))
            conv = False

        return {
            "sample_index": idx,
            "max_drift_pct": drift,
            "peak_base_shear_kn": float(res.peak_base_shear_kn),
            "T1_sec": float(res.T1_sec),
            "max_ductility_ratio": float(res.max_ductility_ratio),
            "converged": conv,
        }
    except Exception as exc:
        collapse_proxy = 7.5 * (sampled_pga / max(nominal_pga, 0.10))
        return {
            "sample_index": idx,
            "max_drift_pct": float(collapse_proxy),
            "peak_base_shear_kn": 0.0,
            "T1_sec": 0.0,
            "max_ductility_ratio": 0.0,
            "converged": False,
            "error": str(exc),
        }
    finally:
        if tmp_gid is not None:
            CUSTOM_GROUND_MOTIONS.pop(tmp_gid, None)


def _lognormal_exceedance_pct(threshold_pct: float, mu_ln: float, sigma_ln: float) -> float:
    """Compute parametric lognormal exceedance probability P(D > threshold_pct) * 100."""
    if threshold_pct <= 0.0:
        return 100.0
    z = (math.log(threshold_pct) - mu_ln) / max(sigma_ln, 1e-4)
    prob = 0.5 * math.erfc(z / math.sqrt(2.0))
    return float(np.clip(prob * 100.0, 0.0, 100.0))


def run_uncertainty_quantification(
    building_spec: BuildingSpec | dict[str, Any] | str,
    ground_motion_id: str = "muzaffarabad_2005",
    retrofit_plan: RetrofitPlan | dict[str, Any] | None = None,
    n_samples: int = 16,
    site_class: str = "D",
    city_id: str | None = None,
    seed: int = 42,
    *,
    parallel: bool = True,
    sampling_method: Literal["lhs", "monte_carlo"] = "lhs",
    target_drift_pct: float | None = None,
    risk_category: str = "II",
    bidirectional: bool = True,
) -> dict[str, Any]:
    """Run Latin Hypercube / Monte Carlo epistemic + aleatory UQ across OpenSeesPy simulations."""
    t_start = time.perf_counter()
    building = _coerce_building_spec(building_spec)
    plan = _coerce_retrofit_plan(retrofit_plan)
    sc = (site_class or "D").strip().upper()
    if sc not in SITE_CLASSES:
        raise ValueError(f"Unknown site_class {site_class!r}. Available: {sorted(SITE_CLASSES)}")

    base_gm, lib_acc_g = _resolve_ground_motion_for_uq(ground_motion_id)
    custom_acc_g: list[float] | None = None
    if lib_acc_g is not None:
        custom_acc_g = lib_acc_g.tolist()
    elif base_gm.id in CUSTOM_GROUND_MOTIONS:
        custom_acc_g = CUSTOM_GROUND_MOTIONS[base_gm.id]["acc_g"].tolist()

    pga_includes_site_amp = False
    bcp_hazard: dict[str, Any] = {}
    if city_id and city_id.strip().lower() in PAKISTAN_CITIES:
        bcp_hazard = compute_bcp2021_hazard(city_id, site_class=sc, risk_category=risk_category)
        nominal_pga_g = float(bcp_hazard["design_pga_g"])
        pga_includes_site_amp = True
        default_limit_pct = float(bcp_hazard["allowable_drift_pct"])
    else:
        nominal_pga_g = float(base_gm.pga_g)
        default_limit_pct = 2.0

    limit_pct = float(target_drift_pct) if target_drift_pct is not None else default_limit_pct

    param_samples = sample_uncertain_parameters(
        building_spec=building,
        nominal_pga_g=nominal_pga_g,
        n_samples=n_samples,
        seed=seed,
        sampling_method=sampling_method,
    )

    spec_dict = building.model_dump()
    plan_dict = plan.model_dump() if plan is not None else None
    gm_dict = base_gm.model_dump()

    payloads = [
        {
            **ps,
            "building_spec": spec_dict,
            "retrofit_plan": plan_dict,
            "gm_spec": gm_dict,
            "custom_acc_g": custom_acc_g,
            "site_class": sc,
            "risk_category": risk_category,
            "nominal_pga_g": nominal_pga_g,
            "nominal_fc_kpa": building.concrete_fc_kpa,
            "pga_includes_site_amp": pga_includes_site_amp,
            "bidirectional": bidirectional,
        }
        for ps in param_samples
    ]

    sim_outputs = run_parallel(_uq_worker, payloads, parallel=parallel)
    sim_by_idx = {int(r["sample_index"]): r for r in sim_outputs}
    ordered_outputs = [sim_by_idx[i] for i in range(len(param_samples))]

    drifts = np.array([float(r["max_drift_pct"]) for r in ordered_outputs], dtype=float)
    shears = np.array([float(r["peak_base_shear_kn"]) for r in ordered_outputs], dtype=float)
    periods_t1 = np.array([float(r["T1_sec"]) for r in ordered_outputs], dtype=float)

    mean_drift = float(np.mean(drifts))
    std_drift = float(np.std(drifts, ddof=1)) if len(drifts) > 1 else 0.0
    p16_emp = float(np.percentile(drifts, 16))
    p50_emp = float(np.percentile(drifts, 50))
    p84_emp = float(np.percentile(drifts, 84))

    ln_drifts = np.log(np.maximum(drifts, 1e-4))
    mu_ln = float(np.mean(ln_drifts))
    sigma_ln = max(float(np.std(ln_drifts, ddof=1)) if len(drifts) > 1 else 0.15, 0.04)

    # Blend empirical quantiles with lognormal fit only if needed to break exact numerical ties
    p16_drift = p16_emp
    p50_drift = p50_emp
    p84_drift = p84_emp
    if not (p16_drift < p50_drift < p84_drift):
        p16_drift = float(math.exp(mu_ln - 0.994458 * sigma_ln))
        p50_drift = float(math.exp(mu_ln))
        p84_drift = float(math.exp(mu_ln + 0.994458 * sigma_ln))

    prob_io = _lognormal_exceedance_pct(IO_DRIFT_THRESHOLD_PCT, mu_ln, sigma_ln)
    prob_ls = _lognormal_exceedance_pct(LS_DRIFT_THRESHOLD_PCT, mu_ln, sigma_ln)
    prob_cp = _lognormal_exceedance_pct(CP_DRIFT_THRESHOLD_PCT, mu_ln, sigma_ln)
    prob_exceed_target = _lognormal_exceedance_pct(limit_pct, mu_ln, sigma_ln)
    confidence_pass = max(0.0, min(100.0, 100.0 - prob_exceed_target))

    emp_io = float(np.mean(drifts > IO_DRIFT_THRESHOLD_PCT) * 100.0)
    emp_ls = float(np.mean(drifts > LS_DRIFT_THRESHOLD_PCT) * 100.0)
    emp_cp = float(np.mean(drifts > CP_DRIFT_THRESHOLD_PCT) * 100.0)
    emp_pass = float(np.mean(drifts <= limit_pct) * 100.0)

    sensitivities = _compute_tornado_sensitivities(param_samples, drifts)
    sensitivity_map = {item["parameter"]: item for item in sensitivities}

    sample_cloud: list[dict[str, Any]] = []
    for ps, sim in zip(param_samples, ordered_outputs):
        d_val = float(sim["max_drift_pct"])
        sample_cloud.append(
            {
                "sample_index": int(ps["sample_index"]),
                "concrete_fc_kpa": round(float(ps["concrete_fc_kpa"]), 1),
                "rebar_fy_kpa": round(float(ps["rebar_fy_kpa"]), 1),
                "floor_mass_per_node_t": round(float(ps["floor_mass_per_node_t"]), 3),
                "col_stiffness_factor": round(float(ps["col_stiffness_factor"]), 4),
                "col_size_m": round(float(ps["col_size_m"]), 4),
                "soft_story_factor": round(float(ps["soft_story_factor"]), 4),
                "pga_g": round(float(ps["pga_g"]), 4),
                "max_drift_pct": round(d_val, 4),
                "peak_base_shear_kn": round(float(sim["peak_base_shear_kn"]), 2),
                "T1_sec": round(float(sim["T1_sec"]), 4),
                "max_ductility_ratio": round(float(sim["max_ductility_ratio"]), 3),
                "converged": bool(sim["converged"]),
                "passes_target": bool(sim["converged"] and d_val <= limit_pct),
            }
        )

    runtime_sec = round(time.perf_counter() - t_start, 3)
    valid_t1 = periods_t1[periods_t1 > 0.0]

    return {
        "archetype_id": building.id or building.name,
        "ground_motion_id": base_gm.id,
        "site_class": sc,
        "city_id": city_id,
        "sampling_method": sampling_method,
        "n_samples": len(sample_cloud),
        "seed": int(seed),
        "target_drift_pct": round(limit_pct, 3),
        "nominal_pga_g": round(nominal_pga_g, 4),
        "p16_drift_pct": round(p16_drift, 4),
        "p50_drift_pct": round(p50_drift, 4),
        "p84_drift_pct": round(p84_drift, 4),
        "mean_drift_pct": round(mean_drift, 4),
        "std_drift_pct": round(std_drift, 4),
        "lognormal_dispersion_beta": round(sigma_ln, 4),
        "mean_base_shear_kn": round(float(np.mean(shears)), 2),
        "p84_base_shear_kn": round(float(np.percentile(shears, 84)), 2),
        "mean_T1_sec": round(float(np.mean(valid_t1)) if len(valid_t1) > 0 else 0.0, 4),
        "prob_exceed_io_pct": round(prob_io, 2),
        "prob_exceed_ls_pct": round(prob_ls, 2),
        "prob_exceed_cp_pct": round(prob_cp, 2),
        "confidence_pass_pct": round(confidence_pass, 2),
        "empirical_prob_exceed_io_pct": round(emp_io, 2),
        "empirical_prob_exceed_ls_pct": round(emp_ls, 2),
        "empirical_prob_exceed_cp_pct": round(emp_cp, 2),
        "empirical_confidence_pass_pct": round(emp_pass, 2),
        "converged_count": sum(1 for s in sample_cloud if s["converged"]),
        "parameter_sensitivities": sensitivities,
        "sensitivity_by_parameter": sensitivity_map,
        "sample_cloud": sample_cloud,
        "samples": sample_cloud,
        "parameter_distributions": {
            "concrete_fc_kpa": {"distribution": "lognormal", "mean": building.concrete_fc_kpa, "cov": COV_CONCRETE_FC},
            "rebar_fy_kpa": {"distribution": "lognormal", "mean": building.rebar_fy_kpa, "cov": COV_REBAR_FY},
            "floor_mass_per_node_t": {"distribution": "normal", "mean": building.floor_mass_per_node_t, "cov": COV_FLOOR_MASS},
            "col_stiffness_factor": {"distribution": "normal", "mean": 1.0, "cov": COV_COL_STIFFNESS},
            "pga_g": {"distribution": "lognormal", "mean": round(nominal_pga_g, 4), "cov": COV_PGA},
        },
        "runtime_sec": runtime_sec,
    }
