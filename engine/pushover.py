"""3D nonlinear static pushover analysis (ASCE 41-17) using OpenSeesPy."""

from __future__ import annotations

import math
import time
from typing import Any, Literal

import numpy as np
import openseespy.opensees as ops

from engine.schemas import BuildingSpec, ColumnJacketSpec, RetrofitPlan
from engine.solver import (
    REBAR_E_KPA,
    RECOVERY_ALGORITHMS,
    _create_rc_fiber_section,
    _is_active_bay,
    _nearest_active_master_node,
    _rect_torsion_j,
    _set_algorithm,
    _validate_bay_bounds,
    add_steel_braces,
    resolve_active_topology,
)


def _advance_pushover_substep(
    control_node: int,
    dof: int,
    sub_du: float,
    depth: int,
    max_depth: int = 2,
) -> bool:
    """Attempt a DisplacementControl step with algorithm cycling and dU/2 sub-stepping."""
    for algo in RECOVERY_ALGORITHMS:
        _set_algorithm(algo)
        ops.integrator("DisplacementControl", control_node, dof, sub_du)
        if ops.analyze(1) == 0:
            return True

    if depth >= max_depth:
        return False

    half_du = 0.5 * sub_du
    return _advance_pushover_substep(
        control_node, dof, half_du, depth + 1, max_depth
    ) and _advance_pushover_substep(control_node, dof, half_du, depth + 1, max_depth)


def _compute_bilinear_and_performance(
    curve: list[dict[str, float]],
) -> tuple[dict[str, float], dict[str, dict[str, float] | None]]:
    """Compute ASCE 41-17 idealized bilinear capacity parameters and IO/LS/CP markers."""
    if len(curve) < 2:
        return (
            {
                "v_max_kn": 0.0,
                "max_v_over_w": 0.0,
                "k_e_kn_pct": 0.0,
                "yield_drift_pct": 0.0,
                "v_yield_kn": 0.0,
                "ultimate_drift_pct": 0.0,
                "ductility_mu": 1.0,
            },
            {"io": None, "ls": None, "cp": None},
        )

    drifts = np.array([pt["roof_drift_pct"] for pt in curve], dtype=float)
    shears = np.array([pt["base_shear_kn"] for pt in curve], dtype=float)
    coeffs = np.array([pt["base_shear_coeff"] for pt in curve], dtype=float)

    peak_idx = int(np.argmax(shears))
    v_max_kn = float(shears[peak_idx])
    max_v_over_w = float(coeffs[peak_idx])

    # Ultimate drift: first point after peak where shear drops below 0.80 * v_max_kn, else final drift
    ultimate_drift_pct = float(drifts[-1])
    for i in range(peak_idx + 1, len(shears)):
        if shears[i] < 0.80 * v_max_kn:
            ultimate_drift_pct = float(drifts[i])
            break

    # Effective elastic stiffness k_e at 0.60 * v_max_kn (secant)
    v_06 = 0.60 * v_max_kn
    drift_06 = float(drifts[1]) if len(drifts) > 1 else 0.05
    for i in range(1, len(shears)):
        if shears[i] >= v_06:
            v_prev, v_curr = float(shears[i - 1]), float(shears[i])
            d_prev, d_curr = float(drifts[i - 1]), float(drifts[i])
            frac = (v_06 - v_prev) / max(v_curr - v_prev, 1e-9)
            drift_06 = d_prev + frac * (d_curr - d_prev)
            break
    k_e_kn_pct = v_06 / max(drift_06, 1e-4)

    # Equal-energy bilinear fit up to ultimate_drift_pct
    mask = drifts <= ultimate_drift_pct + 1e-9
    area_curve = float(np.trapezoid(shears[mask], drifts[mask]))
    # Area of bilinear = v_y * (d_u - 0.5 * v_y / k_e) = area_curve
    # 0.5 / k_e * v_y^2 - d_u * v_y + area_curve = 0
    a_coef = 0.5 / max(k_e_kn_pct, 1e-6)
    b_coef = -ultimate_drift_pct
    c_coef = area_curve
    disc = b_coef * b_coef - 4.0 * a_coef * c_coef
    if disc >= 0.0:
        v_yield_kn = (-b_coef - math.sqrt(disc)) / (2.0 * a_coef)
        v_yield_kn = max(0.0, min(v_yield_kn, v_max_kn))
    else:
        v_yield_kn = v_max_kn

    yield_drift_pct = v_yield_kn / max(k_e_kn_pct, 1e-6)
    ductility_mu = round(ultimate_drift_pct / max(yield_drift_pct, 0.05), 2)

    bilinear = {
        "v_max_kn": round(v_max_kn, 2),
        "max_v_over_w": round(max_v_over_w, 4),
        "k_e_kn_pct": round(k_e_kn_pct, 2),
        "yield_drift_pct": round(yield_drift_pct, 3),
        "v_yield_kn": round(v_yield_kn, 2),
        "ultimate_drift_pct": round(ultimate_drift_pct, 3),
        "ductility_mu": ductility_mu,
    }

    # Performance level markers (IO >= 1.0%, LS >= 2.0%, CP >= 4.0% max story drift)
    thresholds = {"io": 1.0, "ls": 2.0, "cp": 4.0}
    markers: dict[str, dict[str, float] | None] = {"io": None, "ls": None, "cp": None}
    for pt in curve:
        for key, thresh in thresholds.items():
            if markers[key] is None and pt["max_story_drift_pct"] >= thresh:
                markers[key] = {
                    "roof_drift_pct": pt["roof_drift_pct"],
                    "base_shear_kn": pt["base_shear_kn"],
                    "max_story_drift_pct": pt["max_story_drift_pct"],
                }

    return bilinear, markers


def run_pushover_analysis(
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan | None = None,
    direction: Literal["X", "Y"] = "X",
    max_roof_drift_pct: float = 4.5,
    steps: int = 90,
) -> dict[str, Any]:
    """Run a 3D nonlinear static pushover analysis (ASCE 41-17) in OpenSeesPy."""
    t_start = time.perf_counter()
    ops.wipe()
    ops.model("basic", "-ndm", 3, "-ndf", 6)

    braces_list = list(retrofit_plan.braces) if retrofit_plan is not None else []
    jackets_list = list(retrofit_plan.jackets) if retrofit_plan is not None else []
    active_isolation = (
        retrofit_plan.base_isolation if retrofit_plan is not None else None
    )
    is_isolated = bool(active_isolation is not None and active_isolation.enabled)
    jackets_by_story: dict[int, ColumnJacketSpec] = {j.story: j for j in jackets_list}

    xs = [0.0]
    for dx in building_spec.x_bays:
        xs.append(xs[-1] + dx)
    ys = [0.0]
    for dy in building_spec.y_bays:
        ys.append(ys[-1] + dy)
    zs = [active_isolation.isolator_height_m if is_isolated else 0.0]
    for dz in building_spec.story_heights:
        zs.append(zs[-1] + dz)

    nx, ny, nz = len(xs), len(ys), len(zs)
    n_stories = len(building_spec.story_heights)
    total_height = sum(building_spec.story_heights)

    topo = resolve_active_topology(building_spec)
    active_grid_nodes: set[tuple[int, int]] = topo["active_grid_nodes"]
    active_x_bays: dict[tuple[int, int], bool] = topo["active_x_bays"]
    active_y_bays: dict[tuple[int, int], bool] = topo["active_y_bays"]
    ordered_active_nodes = sorted(active_grid_nodes, key=lambda pt: (pt[1], pt[0]))

    node_lookup: dict[tuple[int, int, int], int] = {}
    foundation_nodes: dict[tuple[int, int], int] = {}
    base_node_tags: list[int] = []
    story_nodes: dict[int, list[int]] = {s: [] for s in range(nz)}

    node_tag = 1
    if is_isolated:
        for ix, iy in ordered_active_nodes:
            ops.node(node_tag, xs[ix], ys[iy], 0.0)
            ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
            foundation_nodes[(ix, iy)] = node_tag
            base_node_tags.append(node_tag)
            node_tag += 1

    for iz, z in enumerate(zs):
        for ix, iy in ordered_active_nodes:
            ops.node(node_tag, xs[ix], ys[iy], z)
            node_lookup[(ix, iy, iz)] = node_tag
            story_nodes[iz].append(node_tag)
            if iz == 0 and not is_isolated:
                ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
                base_node_tags.append(node_tag)
            node_tag += 1

    # Midspan nodes for CHEVRON braces (auto-skip inactive void bays)
    midspan_nodes: dict[tuple[str, int, int, int], int] = {}
    for brace in braces_list:
        if brace.pattern == "CHEVRON":
            _validate_bay_bounds(
                building_spec, brace.story, brace.axis, brace.bay_index, brace.grid_line
            )
            if not _is_active_bay(topo, brace.axis, brace.bay_index, brace.grid_line):
                continue
            key = (brace.axis, brace.story, brace.bay_index, brace.grid_line)
            if key not in midspan_nodes:
                if brace.axis == "X":
                    x_mid = 0.5 * (xs[brace.bay_index] + xs[brace.bay_index + 1])
                    y_mid = ys[brace.grid_line]
                else:
                    x_mid = xs[brace.grid_line]
                    y_mid = 0.5 * (ys[brace.bay_index] + ys[brace.bay_index + 1])
                ops.node(node_tag, x_mid, y_mid, zs[brace.story])
                midspan_nodes[key] = node_tag
                node_tag += 1

    # Rigid floor diaphragms
    master_ix, master_iy = _nearest_active_master_node(active_grid_nodes, xs, ys)
    diaphragm_start = 0 if is_isolated else 1
    for s in range(diaphragm_start, nz):
        master_tag = node_lookup[(master_ix, master_iy, s)]
        slaves = [t for t in story_nodes[s] if t != master_tag]
        if slaves:
            ops.rigidDiaphragm(3, master_tag, *slaves)

    # RC materials & fiber sections
    fc_kpa = building_spec.concrete_fc_kpa
    ec_kpa = 4700.0 * math.sqrt(fc_kpa / 1000.0) * 1000.0
    fpc = -fc_kpa
    epsc0 = 2.0 * fpc / ec_kpa
    ops.uniaxialMaterial("Concrete01", 1, fpc, epsc0, 0.25 * fpc, -0.006)
    ops.uniaxialMaterial(
        "Steel02", 2, building_spec.rebar_fy_kpa, REBAR_E_KPA, 0.015, 18.0, 0.925, 0.15
    )

    g_mod = ec_kpa / 2.4
    gj_col = g_mod * _rect_torsion_j(building_spec.col_size_m, building_spec.col_size_m)
    as_col = 0.020 * (building_spec.col_size_m**2)
    _create_rc_fiber_section(
        1, 1, 2, building_spec.col_size_m, building_spec.col_size_m, as_col, gj_col, True
    )
    ops.beamIntegration("Lobatto", 1, 1, 3)

    col_s1_int_tag = 1
    if (
        not math.isclose(building_spec.soft_story_factor, 1.0, rel_tol=1e-6)
        and 1 not in jackets_by_story
    ):
        sf = building_spec.soft_story_factor
        fpc_s1 = fpc * sf
        ec_s1 = ec_kpa * sf
        epsc0_s1 = 2.0 * fpc_s1 / ec_s1
        ops.uniaxialMaterial("Concrete01", 3, fpc_s1, epsc0_s1, 0.25 * fpc_s1, -0.006)
        _create_rc_fiber_section(
            2,
            3,
            2,
            building_spec.col_size_m,
            building_spec.col_size_m,
            as_col * sf,
            gj_col * sf,
            True,
        )
        ops.beamIntegration("Lobatto", 2, 2, 3)
        col_s1_int_tag = 2

    gj_beam = g_mod * _rect_torsion_j(building_spec.beam_w_m, building_spec.beam_h_m)
    as_beam = 0.015 * building_spec.beam_w_m * building_spec.beam_h_m
    _create_rc_fiber_section(
        3, 1, 2, building_spec.beam_w_m, building_spec.beam_h_m, as_beam, gj_beam, False
    )
    ops.beamIntegration("Lobatto", 3, 3, 3)

    jacket_int_tags: dict[int, int] = {}
    next_tag = 10
    for story_j, jspec in jackets_by_story.items():
        if story_j < 1 or story_j > n_stories:
            raise ValueError(f"ColumnJacketSpec story {story_j} out of range 1..{n_stories}")
        col_j_size = building_spec.col_size_m + 2.0 * jspec.added_thickness_m
        fc_j = jspec.concrete_fc_kpa
        ec_j = 4700.0 * math.sqrt(fc_j / 1000.0) * 1000.0
        fpc_j = -fc_j
        epsc0_j = 2.0 * fpc_j / ec_j
        ops.uniaxialMaterial("Concrete01", next_tag, fpc_j, epsc0_j, 0.45 * fpc_j, -0.008)
        gj_j = (ec_j / 2.4) * _rect_torsion_j(col_j_size, col_j_size)
        as_j = as_col * jspec.rebar_ratio_boost
        _create_rc_fiber_section(
            next_tag, next_tag, 2, col_j_size, col_j_size, as_j, gj_j, True
        )
        ops.beamIntegration("Lobatto", next_tag, next_tag, 3)
        jacket_int_tags[story_j] = next_tag
        next_tag += 1

    ops.geomTransf("PDelta", 1, 1.0, 0.0, 0.0)
    ops.geomTransf("Linear", 2, 0.0, 0.0, 1.0)

    ele_tag = 1
    for s in range(1, nz):
        int_tag = jacket_int_tags.get(s, col_s1_int_tag if s == 1 else 1)
        for ix, iy in ordered_active_nodes:
            ops.element(
                "dispBeamColumn",
                ele_tag,
                node_lookup[(ix, iy, s - 1)],
                node_lookup[(ix, iy, s)],
                1,
                int_tag,
            )
            ele_tag += 1

    for s in range(1, nz):
        for iy, ix in sorted(active_x_bays):
            ni = node_lookup[(ix, iy, s)]
            nj = node_lookup[(ix + 1, iy, s)]
            key = ("X", s, ix, iy)
            if key in midspan_nodes:
                n_mid = midspan_nodes[key]
                ops.element("dispBeamColumn", ele_tag, ni, n_mid, 2, 3)
                ele_tag += 1
                ops.element("dispBeamColumn", ele_tag, n_mid, nj, 2, 3)
                ele_tag += 1
            else:
                ops.element("dispBeamColumn", ele_tag, ni, nj, 2, 3)
                ele_tag += 1

    for s in range(1, nz):
        for ix, iy in sorted(active_y_bays):
            ni = node_lookup[(ix, iy, s)]
            nj = node_lookup[(ix, iy + 1, s)]
            key = ("Y", s, iy, ix)
            if key in midspan_nodes:
                n_mid = midspan_nodes[key]
                ops.element("dispBeamColumn", ele_tag, ni, n_mid, 2, 3)
                ele_tag += 1
                ops.element("dispBeamColumn", ele_tag, n_mid, nj, 2, 3)
                ele_tag += 1
            else:
                ops.element("dispBeamColumn", ele_tag, ni, nj, 2, 3)
                ele_tag += 1

    add_steel_braces(
        building=building_spec,
        braces=braces_list,
        node_lookup=node_lookup,
        midspan_nodes=midspan_nodes,
        start_ele_tag=ele_tag + 100,
        brace_mat_tag=9000,
        topology=topo,
    )

    if is_isolated and active_isolation is not None:
        iso_ele_tag = ele_tag + 2000
        for iy, ix in sorted(active_x_bays):
            ops.element(
                "elasticBeamColumn",
                iso_ele_tag,
                node_lookup[(ix, iy, 0)],
                node_lookup[(ix + 1, iy, 0)],
                1.0,
                2.0e8,
                8.0e7,
                0.05,
                0.05,
                0.05,
                2,
            )
            iso_ele_tag += 1
        for ix, iy in sorted(active_y_bays):
            ops.element(
                "elasticBeamColumn",
                iso_ele_tag,
                node_lookup[(ix, iy, 0)],
                node_lookup[(ix, iy + 1, 0)],
                1.0,
                2.0e8,
                8.0e7,
                0.05,
                0.05,
                0.05,
                2,
            )
            iso_ele_tag += 1

        n_grid = len(active_grid_nodes)
        m_total = n_stories * n_grid * building_spec.floor_mass_per_node_t
        w_total = m_total * 9.81
        k_d_total = m_total * ((2.0 * math.pi / active_isolation.target_period_s) ** 2)
        k_d = k_d_total / n_grid
        b_iso = active_isolation.post_yield_stiffness_ratio
        k_1 = k_d / b_iso
        q_d = active_isolation.yield_strength_ratio * w_total / n_grid
        k_v = max(5e5, 500.0 * k_d)

        ops.uniaxialMaterial("Elastic", 9800, k_v)
        ops.uniaxialMaterial("Steel01", 9801, q_d, k_1, b_iso)
        ops.uniaxialMaterial("Elastic", 9802, 1.0e6)

        for ix, iy in ordered_active_nodes:
            ops.element(
                "twoNodeLink",
                iso_ele_tag,
                foundation_nodes[(ix, iy)],
                node_lookup[(ix, iy, 0)],
                "-mat",
                9800,
                9801,
                9801,
                9802,
                9802,
                9802,
                "-dir",
                1,
                2,
                3,
                4,
                5,
                6,
                "-orient",
                0,
                0,
                1,
                1,
                0,
                0,
            )
            iso_ele_tag += 1

    # 1. Gravity analysis (10 steps with LoadControl(0.1))
    ops.timeSeries("Constant", 10)
    ops.pattern("Plain", 10, 10)
    fz = -building_spec.floor_mass_per_node_t * 9.81
    for s in range(1, nz):
        for n_tag in story_nodes[s]:
            ops.load(n_tag, 0.0, 0.0, fz, 0.0, 0.0, 0.0)

    ops.constraints("Transformation")
    ops.numberer("RCM")
    ops.system("BandGeneral")
    ops.test("NormDispIncr", 1e-6, 25)
    ops.algorithm("Newton")
    ops.integrator("LoadControl", 0.1)
    ops.analysis("Static")
    if ops.analyze(10) != 0:
        raise RuntimeError("Pushover gravity step failed to converge")
    ops.loadConst("-time", 0.0)

    # 2. ASCE 41 First-Mode Proportional Inverted-Triangular Lateral Load Pattern
    dof = 1 if direction == "X" else 2
    ops.timeSeries("Linear", 20)
    ops.pattern("Plain", 20, 20)

    z_base = zs[0]
    raw_weights = [
        building_spec.floor_mass_per_node_t * len(story_nodes[s]) * (zs[s] - z_base)
        for s in range(1, nz)
    ]
    total_raw = sum(raw_weights) or 1.0
    for idx, s in enumerate(range(1, nz)):
        f_story = raw_weights[idx] / total_raw
        f_node = f_story / len(story_nodes[s])
        for n_tag in story_nodes[s]:
            if dof == 1:
                ops.load(n_tag, f_node, 0.0, 0.0, 0.0, 0.0, 0.0)
            else:
                ops.load(n_tag, 0.0, f_node, 0.0, 0.0, 0.0, 0.0)

    # 3. Displacement-controlled pushover
    control_roof_node = node_lookup[(master_ix, master_iy, nz - 1)]
    target_disp = (max_roof_drift_pct / 100.0) * total_height
    du = target_disp / max(1, steps)
    total_weight_kn = (
        n_stories * len(active_grid_nodes) * building_spec.floor_mass_per_node_t * 9.81
    )

    ops.test("NormDispIncr", 1e-5, 25)
    ops.algorithm("Newton")
    ops.integrator("DisplacementControl", control_roof_node, dof, du)
    ops.analysis("Static")

    curve: list[dict[str, float]] = [
        {
            "roof_drift_pct": 0.0,
            "base_shear_kn": 0.0,
            "base_shear_coeff": 0.0,
            "max_story_drift_pct": 0.0,
        }
    ]

    for _ in range(steps):
        if ops.analyze(1) != 0:
            ok = _advance_pushover_substep(control_roof_node, dof, du, depth=0)
            if not ok:
                break
            ops.integrator("DisplacementControl", control_roof_node, dof, du)

        ops.reactions()
        u_roof = float(ops.nodeDisp(control_roof_node, dof))
        roof_drift_pct = (u_roof / total_height) * 100.0
        base_shear_kn = abs(sum(float(ops.nodeReaction(t, dof)) for t in base_node_tags))
        base_shear_coeff = base_shear_kn / total_weight_kn

        max_story_drift_pct = 0.0
        for s in range(1, nz):
            u_top = float(ops.nodeDisp(node_lookup[(master_ix, master_iy, s)], dof))
            u_bot = float(ops.nodeDisp(node_lookup[(master_ix, master_iy, s - 1)], dof))
            s_drift = abs(u_top - u_bot) / building_spec.story_heights[s - 1] * 100.0
            if s_drift > max_story_drift_pct:
                max_story_drift_pct = s_drift

        curve.append(
            {
                "roof_drift_pct": round(roof_drift_pct, 4),
                "base_shear_kn": round(base_shear_kn, 2),
                "base_shear_coeff": round(base_shear_coeff, 4),
                "max_story_drift_pct": round(max_story_drift_pct, 4),
            }
        )

    bilinear, performance_levels = _compute_bilinear_and_performance(curve)
    runtime_sec = round(time.perf_counter() - t_start, 3)

    return {
        "direction": direction,
        "runtime_sec": runtime_sec,
        "total_weight_kn": round(total_weight_kn, 2),
        "total_height_m": round(total_height, 3),
        "curve": curve,
        "bilinear": bilinear,
        "performance_levels": performance_levels,
    }


def run_comparative_pushover(
    building_spec: BuildingSpec,
    retrofit_plan: RetrofitPlan | None = None,
    direction: Literal["X", "Y"] = "X",
) -> dict[str, Any]:
    """Run both Baseline and Active Retrofit pushover analyses and compare capacity."""
    t_start = time.perf_counter()
    baseline = run_pushover_analysis(
        building_spec=building_spec,
        retrofit_plan=None,
        direction=direction,
    )
    retrofit = run_pushover_analysis(
        building_spec=building_spec,
        retrofit_plan=retrofit_plan,
        direction=direction,
    )
    runtime_sec = round(time.perf_counter() - t_start, 3)

    v_base = baseline["bilinear"]["v_max_kn"]
    v_ret = retrofit["bilinear"]["v_max_kn"]
    strength_gain_pct = round(((v_ret - v_base) / max(v_base, 1e-6)) * 100.0, 2)

    k_base = baseline["bilinear"]["k_e_kn_pct"]
    k_ret = retrofit["bilinear"]["k_e_kn_pct"]
    stiffness_ratio = round(k_ret / max(k_base, 1e-6), 2)

    io_base = baseline["performance_levels"]["io"]
    io_ret = retrofit["performance_levels"]["io"]
    ls_base = baseline["performance_levels"]["ls"]
    ls_ret = retrofit["performance_levels"]["ls"]

    return {
        "direction": direction,
        "runtime_sec": runtime_sec,
        "baseline": baseline,
        "retrofit": retrofit,
        "comparison": {
            "strength_gain_pct": strength_gain_pct,
            "stiffness_ratio": stiffness_ratio,
            "ductility_baseline": baseline["bilinear"]["ductility_mu"],
            "ductility_retrofit": retrofit["bilinear"]["ductility_mu"],
            "io_shear_baseline_kn": io_base["base_shear_kn"] if io_base else None,
            "io_shear_retrofit_kn": io_ret["base_shear_kn"] if io_ret else None,
            "ls_shear_baseline_kn": ls_base["base_shear_kn"] if ls_base else None,
            "ls_shear_retrofit_kn": ls_ret["base_shear_kn"] if ls_ret else None,
        },
    }
