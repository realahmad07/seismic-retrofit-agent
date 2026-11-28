"""3D nonlinear OpenSeesPy structural solver and seismic retrofit evaluator."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from typing import Any, Literal, Sequence

import numpy as np
import openseespy.opensees as ops

from engine.archetypes import generate_ground_motion
from engine.schemas import BraceSpec, BuildingSpec, GroundMotionSpec, SimulationResult

STEEL_DENSITY_KG_M3 = 7850.0
STEEL_COST_USD_PER_KG = 4.5
BRACE_FY_KPA = 345e3
BRACE_E_KPA = 200e6
REBAR_E_KPA = 200e6
BCP_2021_DRIFT_LIMIT_PCT = 2.0
RECOVERY_ALGORITHMS = ("Newton", "ModifiedNewton", "KrylovNewton", "NewtonLineSearch")


@dataclass
class _MemberRecord:
    elem_id: str
    ele_tag: int
    i_id: str
    j_id: str
    kind: Literal["column", "beam", "brace"]
    story: int
    phi_y_z: float = 0.0
    phi_y_y: float = 0.0
    length_m: float = 0.0
    eps_y: float = 0.0
    max_demand_ratio: float = 0.0


def _rect_torsion_j(b: float, h: float) -> float:
    """St. Venant torsional constant J for a rectangular cross-section."""
    a, c = max(b, h), min(b, h)
    ratio = c / a
    return a * (c**3) * (1.0 / 3.0 - 0.21 * ratio * (1.0 - (ratio**4) / 12.0))


def _create_rc_fiber_section(
    sec_tag: int,
    conc_mat_tag: int,
    steel_mat_tag: int,
    width_y: float,
    depth_z: float,
    steel_area_total: float,
    gj: float,
    is_column: bool,
) -> None:
    """Create a 3D fiber section with 6x6 Concrete01 core/cover patch and 8 perimeter Steel02 bars."""
    ops.section("Fiber", sec_tag, "-GJ", gj)
    hy = 0.5 * width_y
    hz = 0.5 * depth_z
    ops.patch("rect", conc_mat_tag, 6, 6, -hy, -hz, hy, hz)

    cover = min(0.04, 0.15 * min(width_y, depth_z))
    yb = hy - cover
    zb = hz - cover

    if is_column:
        bar_area = steel_area_total / 8.0
        coords = (
            (-yb, -zb),
            (0.0, -zb),
            (yb, -zb),
            (yb, 0.0),
            (yb, zb),
            (0.0, zb),
            (-yb, zb),
            (-yb, 0.0),
        )
        for y_loc, z_loc in coords:
            ops.fiber(y_loc, z_loc, bar_area, steel_mat_tag)
    else:
        # Concentrate flexural steel at top/bottom flanges (3 top, 3 bottom) + 2 skin bars
        flange_area = (0.45 * steel_area_total) / 3.0
        skin_area = (0.10 * steel_area_total) / 2.0
        for z_loc in (-zb, zb):
            for y_loc in (-yb, 0.0, yb):
                ops.fiber(y_loc, z_loc, flange_area, steel_mat_tag)
        for y_loc in (-yb, yb):
            ops.fiber(y_loc, 0.0, skin_area, steel_mat_tag)


def _bay_corner_nodes(
    building: BuildingSpec,
    brace: BraceSpec,
    node_lookup: dict[tuple[int, int, int], int],
) -> tuple[int, int, int, int]:
    """Resolve (bot_left, bot_right, top_left, top_right) node tags for a BraceSpec."""
    n_stories = len(building.story_heights)
    if brace.story < 1 or brace.story > n_stories:
        raise ValueError(f"Brace story {brace.story} out of range 1..{n_stories}")

    s_bot = brace.story - 1
    s_top = brace.story

    if brace.axis == "X":
        if brace.bay_index >= len(building.x_bays):
            raise ValueError(f"X bay_index {brace.bay_index} out of range 0..{len(building.x_bays) - 1}")
        if brace.grid_line > len(building.y_bays):
            raise ValueError(f"Y grid_line {brace.grid_line} out of range 0..{len(building.y_bays)}")
        ix, iy = brace.bay_index, brace.grid_line
        return (
            node_lookup[(ix, iy, s_bot)],
            node_lookup[(ix + 1, iy, s_bot)],
            node_lookup[(ix, iy, s_top)],
            node_lookup[(ix + 1, iy, s_top)],
        )

    if brace.bay_index >= len(building.y_bays):
        raise ValueError(f"Y bay_index {brace.bay_index} out of range 0..{len(building.y_bays) - 1}")
    if brace.grid_line > len(building.x_bays):
        raise ValueError(f"X grid_line {brace.grid_line} out of range 0..{len(building.x_bays)}")
    ix, iy = brace.grid_line, brace.bay_index
    return (
        node_lookup[(ix, iy, s_bot)],
        node_lookup[(ix, iy + 1, s_bot)],
        node_lookup[(ix, iy, s_top)],
        node_lookup[(ix, iy + 1, s_top)],
    )


def add_steel_braces(
    building: BuildingSpec,
    braces: Sequence[BraceSpec],
    node_lookup: dict[tuple[int, int, int], int],
    midspan_nodes: dict[tuple[str, int, int, int], int] | None = None,
    start_ele_tag: int = 10000,
    brace_mat_tag: int = 9000,
) -> tuple[list[_MemberRecord], float, float]:
    """Add corotTruss Steel02 braces to the active OpenSees domain and compute mass & cost."""
    if not braces:
        return [], 0.0, 0.0

    ops.uniaxialMaterial("Steel02", brace_mat_tag, BRACE_FY_KPA, BRACE_E_KPA, 0.01, 18.0, 0.925, 0.15)
    eps_y_brace = BRACE_FY_KPA / BRACE_E_KPA

    records: list[_MemberRecord] = []
    total_mass_kg = 0.0
    ele_tag = start_ele_tag

    for b_idx, brace in enumerate(braces):
        bl, br, tl, tr = _bay_corner_nodes(building, brace, node_lookup)
        area_m2 = brace.area_cm2 * 1e-4

        if brace.pattern == "DIAGONAL":
            segments = [(bl, tr)]
        elif brace.pattern == "X_BRACE":
            segments = [(bl, tr), (br, tl)]
        elif brace.pattern == "CHEVRON":
            key = (brace.axis, brace.story, brace.bay_index, brace.grid_line)
            if midspan_nodes is None or key not in midspan_nodes:
                raise ValueError(
                    f"Midspan node missing for CHEVRON brace at {key}. "
                    "Ensure midspan beam nodes are prepared before adding CHEVRON braces."
                )
            mid_node = midspan_nodes[key]
            segments = [(bl, mid_node), (br, mid_node)]
        else:
            raise ValueError(f"Unsupported brace pattern: {brace.pattern}")

        for seg_idx, (ni, nj) in enumerate(segments):
            ci = ops.nodeCoord(ni)
            cj = ops.nodeCoord(nj)
            length_m = math.dist(ci, cj)
            ops.element("corotTruss", ele_tag, ni, nj, area_m2, brace_mat_tag)
            total_mass_kg += length_m * area_m2 * STEEL_DENSITY_KG_M3

            records.append(
                _MemberRecord(
                    elem_id=f"brace_s{brace.story}_{brace.axis}{brace.bay_index}_g{brace.grid_line}_{b_idx}_{seg_idx}",
                    ele_tag=ele_tag,
                    i_id=f"n{ni}",
                    j_id=f"n{nj}",
                    kind="brace",
                    story=brace.story,
                    length_m=length_m,
                    eps_y=eps_y_brace,
                )
            )
            ele_tag += 1

    estimated_cost_usd = total_mass_kg * STEEL_COST_USD_PER_KG
    return records, total_mass_kg, estimated_cost_usd


def _set_algorithm(name: str) -> None:
    if name == "NewtonLineSearch":
        ops.algorithm("NewtonLineSearch", 0.8)
    else:
        ops.algorithm(name)


def _advance_substep(sub_dt: float, depth: int, max_depth: int = 3) -> bool:
    """Attempt a transient step with algorithm cycling and recursive adaptive sub-stepping (down to dt/8)."""
    alg_candidates = RECOVERY_ALGORITHMS[1:] if depth == 0 else RECOVERY_ALGORITHMS
    for alg in alg_candidates:
        _set_algorithm(alg)
        if ops.analyze(1, sub_dt) == 0:
            return True

    if depth >= max_depth:
        return False

    half_dt = 0.5 * sub_dt
    return _advance_substep(half_dt, depth + 1, max_depth) and _advance_substep(half_dt, depth + 1, max_depth)


def _analyze_step_with_recovery(dt: float) -> tuple[bool, int]:
    """Run one transient step of size dt, invoking autonomous convergence recovery on failure."""
    if ops.analyze(1, dt) == 0:
        return True, 0

    recovered = _advance_substep(dt, depth=0, max_depth=3)
    ops.algorithm("Newton")
    return recovered, (1 if recovered else 0)


def _solve_eigen_frequencies() -> tuple[float, float, float]:
    """Compute modes 1 and 2 via default ops.eigen(2), falling back to -fullGenLapack only if needed."""
    lambdas: list[float] | None = None
    try:
        vals = ops.eigen(2)
        if vals and len(vals) >= 2 and all(v > 0.0 for v in vals[:2]):
            lambdas = list(vals[:2])
    except Exception:
        lambdas = None

    if lambdas is None:
        vals = ops.eigen("-fullGenLapack", 2)
        lambdas = list(vals[:2])

    omega1 = math.sqrt(max(lambdas[0], 1e-8))
    omega2 = math.sqrt(max(lambdas[1], omega1 * 1.01))
    t1_sec = 2.0 * math.pi / omega1
    return t1_sec, omega1, omega2


def run_simulation(
    building: BuildingSpec,
    ground_motion: GroundMotionSpec,
    braces: Sequence[BraceSpec] | None = None,
    excitation_axis: Literal["X", "Y", "XY"] = "X",
) -> SimulationResult:
    """Build and run a 3D nonlinear OpenSeesPy simulation for the given building and ground motion."""
    t_start = time.perf_counter()
    ops.wipe()
    ops.model("basic", "-ndm", 3, "-ndf", 6)

    braces_list = list(braces or [])

    xs = [0.0]
    for dx in building.x_bays:
        xs.append(xs[-1] + dx)
    ys = [0.0]
    for dy in building.y_bays:
        ys.append(ys[-1] + dy)
    zs = [0.0]
    for dz in building.story_heights:
        zs.append(zs[-1] + dz)

    nx, ny, nz = len(xs), len(ys), len(zs)
    n_stories = len(building.story_heights)

    # Create primary structural grid nodes
    node_lookup: dict[tuple[int, int, int], int] = {}
    static_nodes: list[dict[str, Any]] = []
    story_nodes: dict[int, list[int]] = {s: [] for s in range(nz)}

    node_tag = 1
    for iz, z in enumerate(zs):
        for iy, y in enumerate(ys):
            for ix, x in enumerate(xs):
                ops.node(node_tag, x, y, z)
                node_lookup[(ix, iy, iz)] = node_tag
                story_nodes[iz].append(node_tag)
                static_nodes.append(
                    {
                        "id": f"n{node_tag}",
                        "x": round(float(x), 4),
                        "y": round(float(y), 4),
                        "z": round(float(z), 4),
                        "story": iz,
                    }
                )
                if iz == 0:
                    ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
                else:
                    m = building.floor_mass_per_node_t
                    ops.mass(node_tag, m, m, m * 1e-3, 1e-6, 1e-6, 1e-6)
                node_tag += 1

    # Prepare midspan nodes if any CHEVRON braces require splitting a top beam
    midspan_nodes: dict[tuple[str, int, int, int], int] = {}
    for brace in braces_list:
        if brace.pattern != "CHEVRON":
            continue
        _bay_corner_nodes(building, brace, node_lookup)
        key = (brace.axis, brace.story, brace.bay_index, brace.grid_line)
        if key in midspan_nodes:
            continue
        if brace.axis == "X":
            x_mid = 0.5 * (xs[brace.bay_index] + xs[brace.bay_index + 1])
            y_mid = ys[brace.grid_line]
        else:
            x_mid = xs[brace.grid_line]
            y_mid = 0.5 * (ys[brace.bay_index] + ys[brace.bay_index + 1])
        z_mid = zs[brace.story]
        ops.node(node_tag, x_mid, y_mid, z_mid)
        ops.mass(node_tag, 1e-3, 1e-3, 1e-3, 1e-6, 1e-6, 1e-6)
        midspan_nodes[key] = node_tag
        static_nodes.append(
            {
                "id": f"n{node_tag}",
                "x": round(float(x_mid), 4),
                "y": round(float(y_mid), 4),
                "z": round(float(z_mid), 4),
                "story": brace.story,
            }
        )
        node_tag += 1

    # Rigid floor diaphragm coupling at each upper story using the center-most grid node as master
    center_ix = (nx - 1) // 2
    center_iy = (ny - 1) // 2
    for s in range(1, nz):
        master_tag = node_lookup[(center_ix, center_iy, s)]
        slaves = [t for t in story_nodes[s] if t != master_tag]
        if slaves:
            ops.rigidDiaphragm(3, master_tag, *slaves)

    # Materials (units: kN, m)
    fc_kpa = building.concrete_fc_kpa
    ec_kpa = 4700.0 * math.sqrt(fc_kpa / 1000.0) * 1000.0
    fpc = -fc_kpa
    epsc0 = 2.0 * fpc / ec_kpa
    fpcu = 0.25 * fpc
    epsu = -0.006

    ops.uniaxialMaterial("Concrete01", 1, fpc, epsc0, fpcu, epsu)
    ops.uniaxialMaterial("Steel02", 2, building.rebar_fy_kpa, REBAR_E_KPA, 0.015, 18.0, 0.925, 0.15)

    # Fiber sections & Lobatto integrations
    g_mod = ec_kpa / 2.4
    j_col = _rect_torsion_j(building.col_size_m, building.col_size_m)
    gj_col = g_mod * j_col
    as_col = 0.020 * (building.col_size_m**2)
    _create_rc_fiber_section(1, 1, 2, building.col_size_m, building.col_size_m, as_col, gj_col, is_column=True)
    ops.beamIntegration("Lobatto", 1, 1, 3)

    # Ground-floor soft-story column material/section when soft_story_factor != 1.0
    col_s1_int_tag = 1
    if not math.isclose(building.soft_story_factor, 1.0, rel_tol=1e-6):
        sf = building.soft_story_factor
        fpc_s1 = fpc * sf
        ec_s1 = ec_kpa * sf
        epsc0_s1 = 2.0 * fpc_s1 / ec_s1
        ops.uniaxialMaterial("Concrete01", 3, fpc_s1, epsc0_s1, 0.25 * fpc_s1, -0.006)
        _create_rc_fiber_section(
            2, 3, 2, building.col_size_m, building.col_size_m, as_col * sf, gj_col * sf, is_column=True
        )
        ops.beamIntegration("Lobatto", 2, 2, 3)
        col_s1_int_tag = 2

    j_beam = _rect_torsion_j(building.beam_w_m, building.beam_h_m)
    gj_beam = g_mod * j_beam
    as_beam = 0.015 * building.beam_w_m * building.beam_h_m
    _create_rc_fiber_section(3, 1, 2, building.beam_w_m, building.beam_h_m, as_beam, gj_beam, is_column=False)
    ops.beamIntegration("Lobatto", 3, 3, 3)

    # Geometric transformations: PDelta for vertical columns, Linear for horizontal beams
    ops.geomTransf("PDelta", 1, 1.0, 0.0, 0.0)
    ops.geomTransf("Linear", 2, 0.0, 0.0, 1.0)

    # Yield curvatures (Priestley RC section approximations)
    eps_y_rebar = building.rebar_fy_kpa / REBAR_E_KPA
    phi_y_col = 2.1 * eps_y_rebar / building.col_size_m
    phi_y_beam_strong = 1.7 * eps_y_rebar / building.beam_h_m
    phi_y_beam_weak = 1.7 * eps_y_rebar / building.beam_w_m

    members: list[_MemberRecord] = []
    ele_tag = 1

    # Columns
    for s in range(1, nz):
        int_tag = col_s1_int_tag if s == 1 else 1
        for iy in range(ny):
            for ix in range(nx):
                ni = node_lookup[(ix, iy, s - 1)]
                nj = node_lookup[(ix, iy, s)]
                ops.element("dispBeamColumn", ele_tag, ni, nj, 1, int_tag)
                members.append(
                    _MemberRecord(
                        elem_id=f"col_s{s}_x{ix}_y{iy}",
                        ele_tag=ele_tag,
                        i_id=f"n{ni}",
                        j_id=f"n{nj}",
                        kind="column",
                        story=s,
                        phi_y_z=phi_y_col,
                        phi_y_y=phi_y_col,
                    )
                )
                ele_tag += 1

    # Beams along X
    for s in range(1, nz):
        for iy in range(ny):
            for ix in range(nx - 1):
                ni = node_lookup[(ix, iy, s)]
                nj = node_lookup[(ix + 1, iy, s)]
                key = ("X", s, ix, iy)
                if key in midspan_nodes:
                    n_mid = midspan_nodes[key]
                    for part, (a, b) in enumerate(((ni, n_mid), (n_mid, nj))):
                        ops.element("dispBeamColumn", ele_tag, a, b, 2, 3)
                        members.append(
                            _MemberRecord(
                                elem_id=f"beamX_s{s}_b{ix}_y{iy}_p{part}",
                                ele_tag=ele_tag,
                                i_id=f"n{a}",
                                j_id=f"n{b}",
                                kind="beam",
                                story=s,
                                phi_y_z=phi_y_beam_weak,
                                phi_y_y=phi_y_beam_strong,
                            )
                        )
                        ele_tag += 1
                else:
                    ops.element("dispBeamColumn", ele_tag, ni, nj, 2, 3)
                    members.append(
                        _MemberRecord(
                            elem_id=f"beamX_s{s}_b{ix}_y{iy}",
                            ele_tag=ele_tag,
                            i_id=f"n{ni}",
                            j_id=f"n{nj}",
                            kind="beam",
                            story=s,
                            phi_y_z=phi_y_beam_weak,
                            phi_y_y=phi_y_beam_strong,
                        )
                    )
                    ele_tag += 1

    # Beams along Y
    for s in range(1, nz):
        for ix in range(nx):
            for iy in range(ny - 1):
                ni = node_lookup[(ix, iy, s)]
                nj = node_lookup[(ix, iy + 1, s)]
                key = ("Y", s, iy, ix)
                if key in midspan_nodes:
                    n_mid = midspan_nodes[key]
                    for part, (a, b) in enumerate(((ni, n_mid), (n_mid, nj))):
                        ops.element("dispBeamColumn", ele_tag, a, b, 2, 3)
                        members.append(
                            _MemberRecord(
                                elem_id=f"beamY_s{s}_b{iy}_x{ix}_p{part}",
                                ele_tag=ele_tag,
                                i_id=f"n{a}",
                                j_id=f"n{b}",
                                kind="beam",
                                story=s,
                                phi_y_z=phi_y_beam_weak,
                                phi_y_y=phi_y_beam_strong,
                            )
                        )
                        ele_tag += 1
                else:
                    ops.element("dispBeamColumn", ele_tag, ni, nj, 2, 3)
                    members.append(
                        _MemberRecord(
                            elem_id=f"beamY_s{s}_b{iy}_x{ix}",
                            ele_tag=ele_tag,
                            i_id=f"n{ni}",
                            j_id=f"n{nj}",
                            kind="beam",
                            story=s,
                            phi_y_z=phi_y_beam_weak,
                            phi_y_y=phi_y_beam_strong,
                        )
                    )
                    ele_tag += 1

    # Steel concentric braces
    brace_records, steel_mass_kg, estimated_cost_usd = add_steel_braces(
        building=building,
        braces=braces_list,
        node_lookup=node_lookup,
        midspan_nodes=midspan_nodes,
        start_ele_tag=ele_tag + 100,
        brace_mat_tag=9000,
    )
    members.extend(brace_records)

    # Static gravity analysis (engages PDelta axial loads on columns before shaking)
    ops.timeSeries("Constant", 10)
    ops.pattern("Plain", 10, 10)
    for s in range(1, nz):
        fz = -building.floor_mass_per_node_t * 9.81
        for n_tag in story_nodes[s]:
            ops.load(n_tag, 0.0, 0.0, fz, 0.0, 0.0, 0.0)

    ops.constraints("Transformation")
    ops.numberer("RCM")
    ops.system("BandGeneral")
    ops.test("NormDispIncr", 1e-6, 25)
    ops.algorithm("Newton")
    ops.integrator("LoadControl", 1.0)
    ops.analysis("Static")
    if ops.analyze(1) != 0:
        raise RuntimeError("Static gravity step failed to converge")
    ops.loadConst("-time", 0.0)

    # Eigenvalue analysis (modes 1 & 2) for fundamental period and 5% Rayleigh damping
    t1_sec, omega1, omega2 = _solve_eigen_frequencies()
    zeta = 0.05
    alpha_m = zeta * (2.0 * omega1 * omega2) / (omega1 + omega2)
    beta_k = zeta * 2.0 / (omega1 + omega2)

    # Dynamic seismic excitation
    dt = ground_motion.dt
    _, accel_mps2 = generate_ground_motion(ground_motion)
    n_steps = len(accel_mps2)

    ops.timeSeries("Path", 1, "-dt", dt, "-values", *accel_mps2.tolist())
    if excitation_axis == "X":
        ops.pattern("UniformExcitation", 1, 1, "-accel", 1)
    elif excitation_axis == "Y":
        ops.pattern("UniformExcitation", 1, 2, "-accel", 1)
    else:
        ops.timeSeries("Path", 2, "-dt", dt, "-values", *(0.3 * accel_mps2).tolist())
        ops.pattern("UniformExcitation", 1, 1, "-accel", 1)
        ops.pattern("UniformExcitation", 2, 2, "-accel", 2)

    ops.wipeAnalysis()
    ops.constraints("Transformation")
    ops.numberer("RCM")
    ops.system("BandGeneral")
    ops.test("NormDispIncr", 1e-4, 25)
    ops.algorithm("Newton")
    ops.integrator("Newmark", 0.5, 0.25)
    ops.rayleigh(alpha_m, 0.0, 0.0, beta_k)
    ops.analysis("Transient")

    # Tracking structures
    story_drifts_pct: dict[int, float] = {s: 0.0 for s in range(1, n_stories + 1)}
    all_node_tags = [int(n["id"][1:]) for n in static_nodes]
    corner_grid = sorted({(0, 0), (nx - 1, 0), (0, ny - 1), (nx - 1, ny - 1)})
    stride = max(1, round((1.0 / 15.0) / dt))
    frames: list[dict[str, Any]] = []

    converged = True
    convergence_recoveries = 0

    # Record initial t=0 frame
    frames.append(
        {
            "t": 0.0,
            "disp": {f"n{n_tag}": [0.0, 0.0, 0.0] for n_tag in all_node_tags},
            "max_story_drift_pct": 0.0,
        }
    )

    for step_idx in range(n_steps):
        ok, rec = _analyze_step_with_recovery(dt)
        convergence_recoveries += rec
        if not ok:
            converged = False
            break

        # Sample perimeter corner nodes once per story for X and Y interstory drift (handles torsion)
        corner_disp = {
            (ix, iy, s): ops.nodeDisp(node_lookup[(ix, iy, s)])
            for s in range(1, n_stories + 1)
            for ix, iy in corner_grid
        }
        step_max_drift_pct = 0.0
        for s in range(1, n_stories + 1):
            h_s = building.story_heights[s - 1]
            max_story_s_drift = 0.0
            for ix, iy in corner_grid:
                d_top = corner_disp[(ix, iy, s)]
                if s == 1:
                    dx, dy = abs(d_top[0]), abs(d_top[1])
                else:
                    d_bot = corner_disp[(ix, iy, s - 1)]
                    dx = abs(d_top[0] - d_bot[0])
                    dy = abs(d_top[1] - d_bot[1])
                drift_pct = (max(dx, dy) / h_s) * 100.0
                if drift_pct > max_story_s_drift:
                    max_story_s_drift = drift_pct
            if max_story_s_drift > story_drifts_pct[s]:
                story_drifts_pct[s] = max_story_s_drift
            if max_story_s_drift > step_max_drift_pct:
                step_max_drift_pct = max_story_s_drift

        # Evaluate member end demands / yielding every 2 steps (0.04s) and on final step
        if step_idx % 2 == 0 or step_idx == n_steps - 1:
            for rec_m in members:
                if rec_m.kind == "brace":
                    def_val = ops.eleResponse(rec_m.ele_tag, "basicDeformation")
                    if not def_val:
                        def_val = ops.eleResponse(rec_m.ele_tag, "deformation")
                    strain = abs(float(def_val[0])) / rec_m.length_m if def_val else 0.0
                    ratio = strain / rec_m.eps_y
                else:
                    d1 = ops.eleResponse(rec_m.ele_tag, "section", 1, "deformation")
                    d3 = ops.eleResponse(rec_m.ele_tag, "section", 3, "deformation")
                    # 3D Fiber section deformation: [eps_axial, kappa_z, kappa_y, twist]
                    r1 = max(abs(d1[1]) / rec_m.phi_y_z, abs(d1[2]) / rec_m.phi_y_y)
                    r3 = max(abs(d3[1]) / rec_m.phi_y_z, abs(d3[2]) / rec_m.phi_y_y)
                    ratio = max(r1, r3)
                if ratio > rec_m.max_demand_ratio:
                    rec_m.max_demand_ratio = ratio

        # Save downsampled ~15 fps frame for Three.js playback
        if (step_idx + 1) % stride == 0 or step_idx == n_steps - 1:
            disp_map = {
                f"n{n_tag}": [round(float(v), 5) for v in ops.nodeDisp(n_tag)[:3]]
                for n_tag in all_node_tags
            }
            frames.append(
                {
                    "t": round((step_idx + 1) * dt, 4),
                    "disp": disp_map,
                    "max_story_drift_pct": round(step_max_drift_pct, 4),
                }
            )

    story_drifts_rounded = {s: round(v, 4) for s, v in story_drifts_pct.items()}
    max_drift_pct = round(max(story_drifts_pct.values(), default=0.0), 4)
    passes_code = converged and (max_drift_pct <= BCP_2021_DRIFT_LIMIT_PCT)

    max_ductility = max((m.max_demand_ratio for m in members), default=0.0)
    plastic_hinge_elements: list[dict[str, Any]] = []
    static_members: list[dict[str, Any]] = []

    for m in members:
        yielded = m.max_demand_ratio >= 1.0
        static_members.append(
            {
                "id": m.elem_id,
                "i": m.i_id,
                "j": m.j_id,
                "kind": m.kind,
                "story": m.story,
                "yielded": yielded,
            }
        )
        if yielded and m.kind in ("column", "beam"):
            plastic_hinge_elements.append(
                {
                    "elem_id": m.elem_id,
                    "story": m.story,
                    "demand_ratio": round(m.max_demand_ratio, 3),
                }
            )

    plastic_hinge_elements.sort(key=lambda item: item["demand_ratio"], reverse=True)
    runtime_sec = round(time.perf_counter() - t_start, 3)

    return SimulationResult(
        archetype_id=building.id or building.name,
        ground_motion_id=ground_motion.id,
        converged=converged,
        convergence_recoveries=convergence_recoveries,
        runtime_sec=runtime_sec,
        T1_sec=round(t1_sec, 4),
        code_limit_drift_pct=BCP_2021_DRIFT_LIMIT_PCT,
        max_drift_pct=max_drift_pct,
        passes_code=passes_code,
        story_drifts_pct=story_drifts_rounded,
        max_ductility_ratio=round(max_ductility, 3),
        plastic_hinge_elements=plastic_hinge_elements,
        retrofit_steel_mass_kg=round(steel_mass_kg, 2),
        estimated_retrofit_cost_usd=round(estimated_cost_usd, 2),
        telemetry={
            "nodes": static_nodes,
            "members": static_members,
            "frames": frames,
        },
    )
