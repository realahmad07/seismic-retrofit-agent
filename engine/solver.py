"""3D nonlinear OpenSeesPy structural solver supporting braces, viscous dampers, RC jackets, and 2D shaking."""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from typing import Any, Literal, Sequence

import numpy as np
import openseespy.opensees as ops

from engine.archetypes import generate_ground_motion
from engine.code_audit import compute_code_audit
from engine.phasing import compute_construction_phasing
from engine.bcp_hazard import compute_bcp2021_hazard
from engine.spectrum import compute_response_spectrum, interpolate_sa
from engine.schemas import (
    BaseIsolationSpec,
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    GroundMotionSpec,
    RetrofitPlan,
    SimulationResult,
)

STEEL_DENSITY_KG_M3 = 7850.0
STEEL_COST_USD_PER_KG = 4.5
STEEL_CARBON_KG_PER_KG = 1.85

DAMPER_COST_USD_PER_UNIT = 3600.0
DAMPER_CARBON_KG_PER_UNIT = 420.0

JACKET_COST_USD_PER_M3 = 680.0
JACKET_CARBON_KG_PER_M3 = 360.0

ISOLATOR_COST_USD_PER_UNIT = 2450.0
ISOLATOR_CARBON_KG_PER_UNIT = 310.0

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
    kind: Literal["column", "beam", "brace", "damper", "isolator", "infill"]
    story: int
    section_label: str = ""
    section_w_m: float | None = None
    section_h_m: float | None = None
    jacketed: bool = False
    spec: dict[str, Any] = field(default_factory=dict)
    phi_y_z: float = 0.0
    phi_y_y: float = 0.0
    length_m: float = 0.0
    eps_y: float = 0.0
    max_demand_ratio: float = 0.0
    k_id: str = ""
    l_id: str = ""
    diag2_len_m: float = 0.0
    axis: str = ""
    bay_index: int = 0
    grid_line: int = 0
    is_perimeter: bool | None = None


def resolve_active_topology(spec: BuildingSpec) -> dict[str, Any]:
    """Resolve active cells, grid nodes, X/Y bays, and perimeter flags from BuildingSpec.cell_mask."""
    n_bx = len(spec.x_bays)
    n_by = len(spec.y_bays)

    if spec.cell_mask is None:
        active_cells: set[tuple[int, int]] = {
            (iy, ix) for iy in range(n_by) for ix in range(n_bx)
        }
    else:
        if len(spec.cell_mask) != n_by or any(len(row) != n_bx for row in spec.cell_mask):
            raise ValueError(
                f"cell_mask shape must be {n_by}x{n_bx} (len(y_bays) x len(x_bays)), "
                f"got {len(spec.cell_mask)} rows."
            )
        active_cells = {
            (iy, ix)
            for iy in range(n_by)
            for ix in range(n_bx)
            if int(spec.cell_mask[iy][ix]) != 0
        }
        if not active_cells:
            raise ValueError("cell_mask must contain at least one active cell (1).")

    active_grid_nodes: set[tuple[int, int]] = set()
    for iy, ix in active_cells:
        active_grid_nodes.add((ix, iy))
        active_grid_nodes.add((ix + 1, iy))
        active_grid_nodes.add((ix + 1, iy + 1))
        active_grid_nodes.add((ix, iy + 1))

    active_x_bays: dict[tuple[int, int], bool] = {}
    for iy in range(n_by + 1):
        for ix in range(n_bx):
            below = (iy - 1, ix) in active_cells
            above = (iy, ix) in active_cells
            if below or above:
                active_x_bays[(iy, ix)] = below != above

    active_y_bays: dict[tuple[int, int], bool] = {}
    for ix in range(n_bx + 1):
        for iy in range(n_by):
            left = (iy, ix - 1) in active_cells
            right = (iy, ix) in active_cells
            if left or right:
                active_y_bays[(ix, iy)] = left != right

    return {
        "active_cells": active_cells,
        "active_grid_nodes": active_grid_nodes,
        "active_x_bays": active_x_bays,
        "active_y_bays": active_y_bays,
    }


def _validate_bay_bounds(
    building: BuildingSpec,
    story: int,
    axis: Literal["X", "Y"],
    bay_index: int,
    grid_line: int,
) -> None:
    """Validate that story, bay_index, and grid_line fall within the BuildingSpec grid."""
    n_stories = len(building.story_heights)
    if story < 1 or story > n_stories:
        raise ValueError(f"Story {story} out of range 1..{n_stories}")

    if axis == "X":
        if bay_index < 0 or bay_index >= len(building.x_bays):
            raise ValueError(
                f"X bay_index {bay_index} out of range 0..{len(building.x_bays) - 1}"
            )
        if grid_line < 0 or grid_line > len(building.y_bays):
            raise ValueError(
                f"Y grid_line {grid_line} out of range 0..{len(building.y_bays)}"
            )
    else:
        if bay_index < 0 or bay_index >= len(building.y_bays):
            raise ValueError(
                f"Y bay_index {bay_index} out of range 0..{len(building.y_bays) - 1}"
            )
        if grid_line < 0 or grid_line > len(building.x_bays):
            raise ValueError(
                f"X grid_line {grid_line} out of range 0..{len(building.x_bays)}"
            )


def _is_active_bay(
    topo: dict[str, Any],
    axis: Literal["X", "Y"],
    bay_index: int,
    grid_line: int,
) -> bool:
    """Return True if the specified X or Y bay is active in the resolved topology."""
    if axis == "X":
        return (grid_line, bay_index) in topo["active_x_bays"]
    return (grid_line, bay_index) in topo["active_y_bays"]


def _nearest_active_master_node(
    active_grid_nodes: set[tuple[int, int]],
    xs: Sequence[float],
    ys: Sequence[float],
) -> tuple[int, int]:
    """Select the active grid node (ix, iy) closest to the active footprint's plan center."""
    active_xs = [xs[ix] for ix, _ in active_grid_nodes]
    active_ys = [ys[iy] for _, iy in active_grid_nodes]
    plan_cx = 0.5 * (min(active_xs) + max(active_xs))
    plan_cy = 0.5 * (min(active_ys) + max(active_ys))
    return min(
        active_grid_nodes,
        key=lambda pt: (
            (xs[pt[0]] - plan_cx) ** 2 + (ys[pt[1]] - plan_cy) ** 2,
            pt[1],
            pt[0],
        ),
    )


def _active_corner_grid(
    active_grid_nodes: set[tuple[int, int]],
    xs: Sequence[float],
    ys: Sequence[float],
) -> list[tuple[int, int]]:
    """Return extremal convex-hull active (ix, iy) grid nodes for drift and torsion tracking."""
    pts = sorted(active_grid_nodes, key=lambda pt: (xs[pt[0]], ys[pt[1]]))
    if len(pts) <= 2:
        return pts

    def _cross(o: tuple[int, int], a: tuple[int, int], b: tuple[int, int]) -> float:
        return (xs[a[0]] - xs[o[0]]) * (ys[b[1]] - ys[o[1]]) - (
            ys[a[1]] - ys[o[1]]
        ) * (xs[b[0]] - xs[o[0]])

    lower: list[tuple[int, int]] = []
    for p in pts:
        while len(lower) >= 2 and _cross(lower[-2], lower[-1], p) <= 1e-9:
            lower.pop()
        lower.append(p)

    upper: list[tuple[int, int]] = []
    for p in reversed(pts):
        while len(upper) >= 2 and _cross(upper[-2], upper[-1], p) <= 1e-9:
            upper.pop()
        upper.append(p)

    return sorted(set(lower[:-1] + upper[:-1]))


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
        flange_area = (0.45 * steel_area_total) / 3.0
        skin_area = (0.10 * steel_area_total) / 2.0
        for z_loc in (-zb, zb):
            for y_loc in (-yb, 0.0, yb):
                ops.fiber(y_loc, z_loc, flange_area, steel_mat_tag)
        for y_loc in (-yb, yb):
            ops.fiber(y_loc, 0.0, skin_area, steel_mat_tag)


def _bay_corner_nodes(
    building: BuildingSpec,
    story: int,
    axis: Literal["X", "Y"],
    bay_index: int,
    grid_line: int,
    node_lookup: dict[tuple[int, int, int], int],
) -> tuple[int, int, int, int]:
    """Resolve (bot_left, bot_right, top_left, top_right) node tags for a bay on a story."""
    _validate_bay_bounds(building, story, axis, bay_index, grid_line)

    s_bot = story - 1
    s_top = story

    if axis == "X":
        ix, iy = bay_index, grid_line
        return (
            node_lookup[(ix, iy, s_bot)],
            node_lookup[(ix + 1, iy, s_bot)],
            node_lookup[(ix, iy, s_top)],
            node_lookup[(ix + 1, iy, s_top)],
        )

    ix, iy = grid_line, bay_index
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
    topology: dict[str, Any] | None = None,
) -> tuple[list[_MemberRecord], float, float]:
    """Add corotTruss Steel02 braces to the active OpenSees domain and compute mass & cost."""
    if not braces:
        return [], 0.0, 0.0

    topo = topology if topology is not None else resolve_active_topology(building)
    eps_y_brace = BRACE_FY_KPA / BRACE_E_KPA
    mat_created = False

    records: list[_MemberRecord] = []
    total_mass_kg = 0.0
    ele_tag = start_ele_tag

    for b_idx, brace in enumerate(braces):
        _validate_bay_bounds(
            building, brace.story, brace.axis, brace.bay_index, brace.grid_line
        )
        if not _is_active_bay(topo, brace.axis, brace.bay_index, brace.grid_line):
            continue

        if not mat_created:
            ops.uniaxialMaterial(
                "Steel02", brace_mat_tag, BRACE_FY_KPA, BRACE_E_KPA, 0.01, 18.0, 0.925, 0.15
            )
            mat_created = True

        bl, br, tl, tr = _bay_corner_nodes(
            building,
            brace.story,
            brace.axis,
            brace.bay_index,
            brace.grid_line,
            node_lookup,
        )
        area_m2 = brace.area_cm2 * 1e-4

        if brace.pattern == "DIAGONAL":
            segments = [(bl, tr)]
            pat_label = "Diagonal Brace"
        elif brace.pattern == "X_BRACE":
            segments = [(bl, tr), (br, tl)]
            pat_label = "X-Brace"
        elif brace.pattern == "CHEVRON":
            key = (brace.axis, brace.story, brace.bay_index, brace.grid_line)
            if midspan_nodes is None or key not in midspan_nodes:
                raise ValueError(
                    f"Midspan node missing for CHEVRON brace at {key}. "
                    "Ensure midspan beam nodes are prepared before adding CHEVRON braces."
                )
            mid_node = midspan_nodes[key]
            segments = [(bl, mid_node), (br, mid_node)]
            pat_label = "Chevron Brace"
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
                    section_label=f"Steel {pat_label} {brace.area_cm2:g}cm2",
                    spec={
                        "pattern": brace.pattern,
                        "area_cm2": brace.area_cm2,
                        "axis": brace.axis,
                    },
                    length_m=length_m,
                    eps_y=eps_y_brace,
                )
            )
            ele_tag += 1

    estimated_cost_usd = total_mass_kg * STEEL_COST_USD_PER_KG
    return records, total_mass_kg, estimated_cost_usd


def add_viscous_dampers(
    building: BuildingSpec,
    dampers: Sequence[DamperSpec],
    node_lookup: dict[tuple[int, int, int], int],
    midspan_nodes: dict[tuple[str, int, int, int], int] | None = None,
    start_ele_tag: int = 20000,
    start_mat_tag: int = 9500,
    topology: dict[str, Any] | None = None,
) -> tuple[list[_MemberRecord], int, float, float]:
    """Add ViscousDamper (Maxwell) truss elements and return (records, unit_count, cost_usd, carbon_kg)."""
    if not dampers:
        return [], 0, 0.0, 0.0

    topo = topology if topology is not None else resolve_active_topology(building)
    records: list[_MemberRecord] = []
    ele_tag = start_ele_tag
    mat_tag = start_mat_tag
    unit_count = 0

    for d_idx, damper in enumerate(dampers):
        _validate_bay_bounds(
            building, damper.story, damper.axis, damper.bay_index, damper.grid_line
        )
        if not _is_active_bay(topo, damper.axis, damper.bay_index, damper.grid_line):
            continue

        bl, br, tl, tr = _bay_corner_nodes(
            building,
            damper.story,
            damper.axis,
            damper.bay_index,
            damper.grid_line,
            node_lookup,
        )

        if damper.pattern == "DIAGONAL":
            segments = [(bl, tr)]
        elif damper.pattern == "CHEVRON":
            key = (damper.axis, damper.story, damper.bay_index, damper.grid_line)
            if midspan_nodes is None or key not in midspan_nodes:
                raise ValueError(
                    f"Midspan node missing for CHEVRON damper at {key}. "
                    "Ensure midspan beam nodes are prepared before adding CHEVRON dampers."
                )
            mid_node = midspan_nodes[key]
            segments = [(bl, mid_node), (br, mid_node)]
        else:
            raise ValueError(f"Unsupported damper pattern: {damper.pattern}")

        for seg_idx, (ni, nj) in enumerate(segments):
            length_m = math.dist(ops.nodeCoord(ni), ops.nodeCoord(nj))
            # Scale force-displacement (K, Cd) to stress-strain for truss(A=1.0)
            k_mat = damper.strut_stiffness_kn_m * length_m
            cd_mat = damper.damping_coeff_kns_m * (length_m**damper.alpha)

            try:
                ops.uniaxialMaterial(
                    "ViscousDamper", mat_tag, k_mat, cd_mat, damper.alpha
                )
            except Exception:
                ops.uniaxialMaterial(
                    "Viscous", mat_tag, damper.damping_coeff_kns_m * length_m, 1.0
                )

            ops.element("truss", ele_tag, ni, nj, 1.0, mat_tag)
            unit_count += 1
            records.append(
                _MemberRecord(
                    elem_id=f"damper_s{damper.story}_{damper.axis}{damper.bay_index}_g{damper.grid_line}_{d_idx}_{seg_idx}",
                    ele_tag=ele_tag,
                    i_id=f"n{ni}",
                    j_id=f"n{nj}",
                    kind="damper",
                    story=damper.story,
                    section_label=f"Viscous Damper {int(round(damper.damping_coeff_kns_m))}kN·s/m",
                    spec={
                        "Cd": damper.damping_coeff_kns_m,
                        "alpha": damper.alpha,
                        "K": damper.strut_stiffness_kn_m,
                        "pattern": damper.pattern,
                        "axis": damper.axis,
                    },
                    length_m=length_m,
                    eps_y=0.02,
                )
            )
            ele_tag += 1
            mat_tag += 1

    cost_usd = unit_count * DAMPER_COST_USD_PER_UNIT
    carbon_kg = unit_count * DAMPER_CARBON_KG_PER_UNIT
    return records, unit_count, cost_usd, carbon_kg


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
    return _advance_substep(half_dt, depth + 1, max_depth) and _advance_substep(
        half_dt, depth + 1, max_depth
    )


def _analyze_step_with_recovery(dt: float) -> tuple[bool, int]:
    """Run one transient step of size dt, invoking autonomous convergence recovery on failure."""
    if ops.analyze(1, dt) == 0:
        return True, 0

    recovered = _advance_substep(dt, depth=0, max_depth=3)
    ops.algorithm("Newton")
    return recovered, (1 if recovered else 0)


def _solve_eigen_frequencies(n_modes: int = 2) -> tuple[float, float, float, list[float]]:
    """Compute eigenvalues via ops.eigen(n_modes), falling back to -fullGenLapack only if needed."""
    lambdas: list[float] | None = None
    try:
        vals = ops.eigen(n_modes)
        if vals and len(vals) >= n_modes and all(v > 0.0 for v in vals[:n_modes]):
            lambdas = list(vals[:n_modes])
    except Exception:
        lambdas = None

    if lambdas is None:
        vals = ops.eigen("-fullGenLapack", n_modes)
        lambdas = list(vals[:n_modes])

    omega1 = math.sqrt(max(lambdas[0], 1e-8))
    omega2 = math.sqrt(max(lambdas[1], omega1 * 1.01)) if len(lambdas) > 1 else omega1 * 1.25
    t1_sec = 2.0 * math.pi / omega1
    return t1_sec, omega1, omega2, lambdas


def _extract_3d_eigenmodes(
    lambdas: list[float],
    all_node_tags: list[int],
    story_nodes: dict[int, list[int]],
    floor_mass_per_node_t: float,
) -> tuple[list[float], list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract normalized 3D mode shapes and effective modal mass participation for Modes 1..3."""
    mass_by_node: dict[int, float] = {}
    total_mass = 0.0
    for s, tags in story_nodes.items():
        m = 0.0 if s == 0 else float(floor_mass_per_node_t)
        for nt in tags:
            mass_by_node[nt] = m
            total_mass += m
    total_mass = max(total_mass, 1e-6)

    modal_periods_s: list[float] = []
    modal_summary: list[dict[str, Any]] = []
    telemetry_modes: list[dict[str, Any]] = []

    for mode_idx, lam in enumerate(lambdas[:3], start=1):
        omega = math.sqrt(max(float(lam), 1e-8))
        period_s = round(2.0 * math.pi / omega, 4)
        freq_hz = round(1.0 / max(period_s, 1e-6), 3)
        modal_periods_s.append(period_s)

        raw_vec: dict[int, tuple[float, float, float]] = {}
        lx = 0.0
        ly = 0.0
        m_star = 0.0
        max_lat = 0.0

        for nt in all_node_tags:
            vx = float(ops.nodeEigenvector(nt, mode_idx, 1))
            vy = float(ops.nodeEigenvector(nt, mode_idx, 2))
            vz = float(ops.nodeEigenvector(nt, mode_idx, 3))
            raw_vec[nt] = (vx, vy, vz)
            m = mass_by_node.get(nt, 0.0)
            if m > 0.0:
                lx += m * vx
                ly += m * vy
                m_star += m * (vx * vx + vy * vy)
            max_lat = max(max_lat, abs(vx), abs(vy))

        if m_star > 1e-12:
            m_eff_x = (lx * lx) / m_star
            m_eff_y = (ly * ly) / m_star
            mass_x_pct = round(min(100.0, 100.0 * m_eff_x / total_mass), 1)
            mass_y_pct = round(min(100.0, 100.0 * m_eff_y / total_mass), 1)
        else:
            mass_x_pct = 0.0
            mass_y_pct = 0.0

        if mass_x_pct >= mass_y_pct * 1.5 and mass_x_pct >= 20.0:
            mode_type = "X-Sway"
        elif mass_y_pct >= mass_x_pct * 1.5 and mass_y_pct >= 20.0:
            mode_type = "Y-Sway"
        else:
            mode_type = "Torsional / Coupled"

        norm = max_lat if max_lat > 1e-12 else 1.0
        shapes = {
            f"n{nt}": [
                round(vx / norm, 4),
                round(vy / norm, 4),
                round(vz / norm, 4),
            ]
            for nt, (vx, vy, vz) in raw_vec.items()
        }

        summary_item = {
            "mode": mode_idx,
            "period_s": period_s,
            "freq_hz": freq_hz,
            "mass_x_pct": mass_x_pct,
            "mass_y_pct": mass_y_pct,
            "mode_type": mode_type,
        }
        modal_summary.append(summary_item)
        telemetry_modes.append({**summary_item, "shapes": shapes})

    return modal_periods_s, modal_summary, telemetry_modes


def run_simulation(
    building: BuildingSpec,
    ground_motion: GroundMotionSpec,
    braces: Sequence[BraceSpec] | None = None,
    excitation_axis: Literal["X", "Y", "XY"] = "X",
    *,
    dampers: Sequence[DamperSpec] | None = None,
    jackets: Sequence[ColumnJacketSpec] | None = None,
    base_isolation: BaseIsolationSpec | None = None,
    retrofit_plan: RetrofitPlan | None = None,
    excitation_angle_deg: float = 0.0,
    bidirectional: bool = True,
    site_class: str = "D",
    aftershock: bool = False,
    record_telemetry: bool = True,
    city_id: str | None = None,
    risk_category: str = "II",
    masonry_infill: bool = False,
) -> SimulationResult:
    """Build and run a 3D nonlinear OpenSeesPy simulation with multi-tech retrofits and 2D shaking."""
    t_start = time.perf_counter()
    ops.wipe()
    ops.model("basic", "-ndm", 3, "-ndf", 6)

    braces_list = list(braces or [])
    dampers_list = list(dampers or [])
    jackets_list = list(jackets or [])
    if retrofit_plan is not None:
        braces_list.extend(retrofit_plan.braces)
        dampers_list.extend(retrofit_plan.dampers)
        jackets_list.extend(retrofit_plan.jackets)

    active_isolation = (
        base_isolation
        if base_isolation is not None
        else (retrofit_plan.base_isolation if retrofit_plan is not None else None)
    )
    is_isolated = bool(active_isolation is not None and active_isolation.enabled)

    jackets_by_story: dict[int, ColumnJacketSpec] = {j.story: j for j in jackets_list}

    xs = [0.0]
    for dx in building.x_bays:
        xs.append(xs[-1] + dx)
    ys = [0.0]
    for dy in building.y_bays:
        ys.append(ys[-1] + dy)
    zs = [active_isolation.isolator_height_m if is_isolated else 0.0]
    for dz in building.story_heights:
        zs.append(zs[-1] + dz)

    nx, ny, nz = len(xs), len(ys), len(zs)
    n_stories = len(building.story_heights)
    total_height = sum(building.story_heights)

    topo = resolve_active_topology(building)
    active_cells: set[tuple[int, int]] = topo["active_cells"]
    active_grid_nodes: set[tuple[int, int]] = topo["active_grid_nodes"]
    active_x_bays: dict[tuple[int, int], bool] = topo["active_x_bays"]
    active_y_bays: dict[tuple[int, int], bool] = topo["active_y_bays"]
    ordered_active_nodes = sorted(active_grid_nodes, key=lambda pt: (pt[1], pt[0]))

    # Create primary structural grid nodes (strictly on active_grid_nodes)
    node_lookup: dict[tuple[int, int, int], int] = {}
    foundation_nodes: dict[tuple[int, int], int] = {}
    base_node_tags: list[int] = []
    static_nodes: list[dict[str, Any]] = []
    story_nodes: dict[int, list[int]] = {s: [] for s in range(nz)}

    node_tag = 1
    if is_isolated:
        for ix, iy in ordered_active_nodes:
            x, y = xs[ix], ys[iy]
            ops.node(node_tag, x, y, 0.0)
            ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
            foundation_nodes[(ix, iy)] = node_tag
            base_node_tags.append(node_tag)
            static_nodes.append(
                {
                    "id": f"n{node_tag}",
                    "x": round(float(x), 4),
                    "y": round(float(y), 4),
                    "z": 0.0,
                    "story": 0,
                }
            )
            node_tag += 1

    for iz, z in enumerate(zs):
        for ix, iy in ordered_active_nodes:
            x, y = xs[ix], ys[iy]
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
            if iz == 0 and not is_isolated:
                ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
                base_node_tags.append(node_tag)
            elif iz == 0 and is_isolated:
                m_iso = 0.25 * building.floor_mass_per_node_t
                ops.mass(node_tag, m_iso, m_iso, m_iso * 1e-3, 1e-6, 1e-6, 1e-6)
            else:
                m = building.floor_mass_per_node_t
                ops.mass(node_tag, m, m, m * 1e-3, 1e-6, 1e-6, 1e-6)
            node_tag += 1

    # Prepare midspan nodes if any CHEVRON braces or dampers require splitting an active top beam
    midspan_nodes: dict[tuple[str, int, int, int], int] = {}
    chevron_items: list[tuple[Literal["X", "Y"], int, int, int]] = []
    for item in (*braces_list, *dampers_list):
        if item.pattern == "CHEVRON":
            _validate_bay_bounds(
                building, item.story, item.axis, item.bay_index, item.grid_line
            )
            if not _is_active_bay(topo, item.axis, item.bay_index, item.grid_line):
                continue
            chevron_items.append(
                (item.axis, item.story, item.bay_index, item.grid_line)
            )

    for axis_c, story_c, bay_c, grid_c in chevron_items:
        key = (axis_c, story_c, bay_c, grid_c)
        if key in midspan_nodes:
            continue
        if axis_c == "X":
            x_mid = 0.5 * (xs[bay_c] + xs[bay_c + 1])
            y_mid = ys[grid_c]
        else:
            x_mid = xs[grid_c]
            y_mid = 0.5 * (ys[bay_c] + ys[bay_c + 1])
        z_mid = zs[story_c]
        ops.node(node_tag, x_mid, y_mid, z_mid)
        ops.mass(node_tag, 1e-3, 1e-3, 1e-3, 1e-6, 1e-6, 1e-6)
        midspan_nodes[key] = node_tag
        static_nodes.append(
            {
                "id": f"n{node_tag}",
                "x": round(float(x_mid), 4),
                "y": round(float(y_mid), 4),
                "z": round(float(z_mid), 4),
                "story": story_c,
            }
        )
        node_tag += 1

    # Rigid floor diaphragm coupling at each upper story (and isolator-top mat if isolated)
    master_ix, master_iy = _nearest_active_master_node(active_grid_nodes, xs, ys)
    diaphragm_start = 0 if is_isolated else 1
    for s in range(diaphragm_start, nz):
        master_tag = node_lookup[(master_ix, master_iy, s)]
        slaves = [t for t in story_nodes[s] if t != master_tag]
        if slaves:
            ops.rigidDiaphragm(3, master_tag, *slaves)

    # Base RC materials (units: kN, m)
    fc_kpa = building.concrete_fc_kpa
    ec_kpa = 4700.0 * math.sqrt(fc_kpa / 1000.0) * 1000.0
    fpc = -fc_kpa
    epsc0 = 2.0 * fpc / ec_kpa
    fpcu = 0.25 * fpc
    epsu = -0.006

    ops.uniaxialMaterial("Concrete01", 1, fpc, epsc0, fpcu, epsu)
    ops.uniaxialMaterial(
        "Steel02", 2, building.rebar_fy_kpa, REBAR_E_KPA, 0.015, 18.0, 0.925, 0.15
    )

    g_mod = ec_kpa / 2.4
    j_col = _rect_torsion_j(building.col_size_m, building.col_size_m)
    gj_col = g_mod * j_col
    as_col = 0.020 * (building.col_size_m**2)
    _create_rc_fiber_section(
        1,
        1,
        2,
        building.col_size_m,
        building.col_size_m,
        as_col,
        gj_col,
        is_column=True,
    )
    ops.beamIntegration("Lobatto", 1, 1, 3)

    # Ground-floor soft-story column section (overridden if Story 1 is jacketed)
    col_s1_int_tag = 1
    if (
        not math.isclose(building.soft_story_factor, 1.0, rel_tol=1e-6)
        and 1 not in jackets_by_story
    ):
        sf = building.soft_story_factor
        fpc_s1 = fpc * sf
        ec_s1 = ec_kpa * sf
        epsc0_s1 = 2.0 * fpc_s1 / ec_s1
        ops.uniaxialMaterial("Concrete01", 3, fpc_s1, epsc0_s1, 0.25 * fpc_s1, -0.006)
        _create_rc_fiber_section(
            2,
            3,
            2,
            building.col_size_m,
            building.col_size_m,
            as_col * sf,
            gj_col * sf,
            is_column=True,
        )
        ops.beamIntegration("Lobatto", 2, 2, 3)
        col_s1_int_tag = 2

    # Beam fiber section
    j_beam = _rect_torsion_j(building.beam_w_m, building.beam_h_m)
    gj_beam = g_mod * j_beam
    as_beam = 0.015 * building.beam_w_m * building.beam_h_m
    _create_rc_fiber_section(
        3, 1, 2, building.beam_w_m, building.beam_h_m, as_beam, gj_beam, is_column=False
    )
    ops.beamIntegration("Lobatto", 3, 3, 3)

    # Jacketed column materials & fiber sections per jacketed story
    jacket_int_tags: dict[int, tuple[int, float]] = {}
    next_mat_tag = 10
    next_sec_tag = 10
    next_int_tag = 10
    jacket_concrete_m3 = 0.0

    for story_j, jspec in jackets_by_story.items():
        if story_j < 1 or story_j > n_stories:
            raise ValueError(
                f"ColumnJacketSpec story {story_j} out of range 1..{n_stories}"
            )
        col_j_size = building.col_size_m + 2.0 * jspec.added_thickness_m
        fc_j = jspec.concrete_fc_kpa
        ec_j = 4700.0 * math.sqrt(fc_j / 1000.0) * 1000.0
        fpc_j = -fc_j
        epsc0_j = 2.0 * fpc_j / ec_j
        ops.uniaxialMaterial(
            "Concrete01", next_mat_tag, fpc_j, epsc0_j, 0.45 * fpc_j, -0.008
        )

        gj_j = (ec_j / 2.4) * _rect_torsion_j(col_j_size, col_j_size)
        as_j = as_col * jspec.rebar_ratio_boost
        _create_rc_fiber_section(
            next_sec_tag,
            next_mat_tag,
            2,
            col_j_size,
            col_j_size,
            as_j,
            gj_j,
            is_column=True,
        )
        ops.beamIntegration("Lobatto", next_int_tag, next_sec_tag, 3)
        jacket_int_tags[story_j] = (next_int_tag, col_j_size)

        h_j = building.story_heights[story_j - 1]
        added_area = (col_j_size**2) - (building.col_size_m**2)
        jacket_concrete_m3 += added_area * h_j * len(active_grid_nodes)

        next_mat_tag += 1
        next_sec_tag += 1
        next_int_tag += 1

    # Geometric transformations
    ops.geomTransf("PDelta", 1, 1.0, 0.0, 0.0)
    ops.geomTransf("Linear", 2, 0.0, 0.0, 1.0)

    eps_y_rebar = building.rebar_fy_kpa / REBAR_E_KPA
    phi_y_col_base = 2.1 * eps_y_rebar / building.col_size_m
    phi_y_beam_strong = 1.7 * eps_y_rebar / building.beam_h_m
    phi_y_beam_weak = 1.7 * eps_y_rebar / building.beam_w_m

    members: list[_MemberRecord] = []
    ele_tag = 1

    # Columns
    for s in range(1, nz):
        if s in jacket_int_tags:
            int_tag, col_dim = jacket_int_tags[s]
            is_jacketed = True
            phi_y_c = 2.1 * eps_y_rebar / col_dim
            sec_lbl = f"Jacketed RC {int(round(col_dim * 1000))}x{int(round(col_dim * 1000))}mm"
        else:
            int_tag = col_s1_int_tag if s == 1 else 1
            col_dim = building.col_size_m
            is_jacketed = False
            phi_y_c = phi_y_col_base
            sec_lbl = f"RC {int(round(col_dim * 1000))}x{int(round(col_dim * 1000))}mm"

        for ix, iy in ordered_active_nodes:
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
                    section_label=sec_lbl,
                    section_w_m=round(col_dim, 4),
                    section_h_m=round(col_dim, 4),
                    jacketed=is_jacketed,
                    phi_y_z=phi_y_c,
                    phi_y_y=phi_y_c,
                )
            )
            ele_tag += 1

    beam_lbl = f"RC Beam {int(round(building.beam_w_m * 1000))}x{int(round(building.beam_h_m * 1000))}mm"

    # Beams along X (strictly on active_x_bays)
    for s in range(1, nz):
        for (iy, ix), is_perim in sorted(active_x_bays.items()):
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
                            section_label=beam_lbl,
                            section_w_m=building.beam_w_m,
                            section_h_m=building.beam_h_m,
                            phi_y_z=phi_y_beam_weak,
                            phi_y_y=phi_y_beam_strong,
                            is_perimeter=is_perim,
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
                        section_label=beam_lbl,
                        section_w_m=building.beam_w_m,
                        section_h_m=building.beam_h_m,
                        phi_y_z=phi_y_beam_weak,
                        phi_y_y=phi_y_beam_strong,
                        is_perimeter=is_perim,
                    )
                )
                ele_tag += 1

    # Beams along Y (strictly on active_y_bays)
    for s in range(1, nz):
        for (ix, iy), is_perim in sorted(active_y_bays.items()):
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
                            section_label=beam_lbl,
                            section_w_m=building.beam_w_m,
                            section_h_m=building.beam_h_m,
                            phi_y_z=phi_y_beam_weak,
                            phi_y_y=phi_y_beam_strong,
                            is_perimeter=is_perim,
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
                        section_label=beam_lbl,
                        section_w_m=building.beam_w_m,
                        section_h_m=building.beam_h_m,
                        phi_y_z=phi_y_beam_weak,
                        phi_y_y=phi_y_beam_strong,
                        is_perimeter=is_perim,
                    )
                )
                ele_tag += 1

    # Steel concentric braces
    brace_records, steel_mass_kg, steel_cost_usd = add_steel_braces(
        building=building,
        braces=braces_list,
        node_lookup=node_lookup,
        midspan_nodes=midspan_nodes,
        start_ele_tag=ele_tag + 100,
        brace_mat_tag=9000,
        topology=topo,
    )
    members.extend(brace_records)

    # Viscous fluid dampers
    damper_records, damper_count, damper_cost_usd, damper_carbon_kg = (
        add_viscous_dampers(
            building=building,
            dampers=dampers_list,
            node_lookup=node_lookup,
            midspan_nodes=midspan_nodes,
            start_ele_tag=ele_tag + 1000,
            start_mat_tag=9500,
            topology=topo,
        )
    )
    members.extend(damper_records)

    isolator_count = 0
    isolator_cost_usd = 0.0
    isolator_carbon_kg = 0.0
    if is_isolated and active_isolation is not None:
        iso_ele_tag = ele_tag + 2000
        # Rigid base-mat tie beams between isolator-top nodes (iz = 0) along active bays
        for iy, ix in sorted(active_x_bays):
            ni = node_lookup[(ix, iy, 0)]
            nj = node_lookup[(ix + 1, iy, 0)]
            ops.element("elasticBeamColumn", iso_ele_tag, ni, nj, 1.0, 2.0e8, 8.0e7, 0.05, 0.05, 0.05, 2)
            iso_ele_tag += 1
        for ix, iy in sorted(active_y_bays):
            ni = node_lookup[(ix, iy, 0)]
            nj = node_lookup[(ix, iy + 1, 0)]
            ops.element("elasticBeamColumn", iso_ele_tag, ni, nj, 1.0, 2.0e8, 8.0e7, 0.05, 0.05, 0.05, 2)
            iso_ele_tag += 1

        n_grid = len(active_grid_nodes)
        m_total = n_stories * n_grid * building.floor_mass_per_node_t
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

        iso_label = f"LRB Isolator (T={active_isolation.target_period_s:.1f}s, Qd={q_d:.0f}kN)"
        for ix, iy in ordered_active_nodes:
            base_tag = foundation_nodes[(ix, iy)]
            iso_top_tag = node_lookup[(ix, iy, 0)]
            ops.element(
                "twoNodeLink",
                iso_ele_tag,
                base_tag,
                iso_top_tag,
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
            members.append(
                _MemberRecord(
                    elem_id=f"iso_{ix}_{iy}",
                    ele_tag=iso_ele_tag,
                    i_id=f"n{base_tag}",
                    j_id=f"n{iso_top_tag}",
                    kind="isolator",
                    story=0,
                    section_label=iso_label,
                )
            )
            iso_ele_tag += 1
            isolator_count += 1

        isolator_cost_usd = isolator_count * ISOLATOR_COST_USD_PER_UNIT
        isolator_carbon_kg = isolator_count * ISOLATOR_CARBON_KG_PER_UNIT

    infill_panel_count = 0
    if masonry_infill and n_stories >= 2:
        t_inf = 0.23
        e_me = 2.2e6
        e_c = 4700.0 * math.sqrt(building.concrete_fc_kpa / 1000.0) * 1000.0
        i_col = (building.col_size_m**4) / 12.0
        infill_mat_tag = 9950
        ops.uniaxialMaterial("Concrete01", infill_mat_tag, -4000.0, -0.0020, -800.0, -0.0060)
        infill_ele_tag = 85000

        def _add_infill_bay(
            story_num: int,
            axis_name: str,
            b_idx: int,
            g_line: int,
            n_i: int,
            n_j: int,
            n_k: int,
            n_l: int,
            l_bay: float,
            h_st: float,
        ) -> None:
            nonlocal infill_ele_tag, infill_panel_count
            r_inf = math.hypot(l_bay, h_st)
            sin_2theta = (2.0 * h_st * l_bay) / max(r_inf * r_inf, 1e-6)
            lambda_1 = ((e_me * t_inf * sin_2theta) / max(4.0 * e_c * i_col * h_st, 1e-6)) ** 0.25
            a_strut = 0.175 * ((lambda_1 * h_st) ** -0.4) * r_inf
            a_area = max(0.04, min(0.35, a_strut * t_inf))

            ops.element("truss", infill_ele_tag, n_i, n_k, a_area, infill_mat_tag)
            infill_ele_tag += 1
            ops.element("truss", infill_ele_tag, n_j, n_l, a_area, infill_mat_tag)
            infill_ele_tag += 1

            infill_panel_count += 1
            members.append(
                _MemberRecord(
                    elem_id=f"infill_{axis_name}_s{story_num}_g{g_line}_b{b_idx}",
                    ele_tag=infill_ele_tag - 2,
                    i_id=f"n{n_i}",
                    j_id=f"n{n_j}",
                    k_id=f"n{n_k}",
                    l_id=f"n{n_l}",
                    kind="infill",
                    story=story_num,
                    axis=axis_name,
                    bay_index=b_idx,
                    grid_line=g_line,
                    length_m=r_inf,
                    diag2_len_m=r_inf,
                    section_label=f"9in Brick Infill (w={a_strut:.2f}m, fm=4MPa)",
                )
            )

        for story_num in range(2, n_stories + 1):
            iz_bot = story_num - 1
            iz_top = story_num
            h_st = building.story_heights[story_num - 1]
            # Perimeter X-axis bays (strictly where is_perimeter is True)
            for (g_y, bx), is_perim in sorted(active_x_bays.items()):
                if not is_perim:
                    continue
                _add_infill_bay(
                    story_num,
                    "X",
                    bx,
                    g_y,
                    node_lookup[(bx, g_y, iz_bot)],
                    node_lookup[(bx + 1, g_y, iz_bot)],
                    node_lookup[(bx + 1, g_y, iz_top)],
                    node_lookup[(bx, g_y, iz_top)],
                    building.x_bays[bx],
                    h_st,
                )
            # Perimeter Y-axis bays (strictly where is_perimeter is True)
            for (g_x, by), is_perim in sorted(active_y_bays.items()):
                if not is_perim:
                    continue
                _add_infill_bay(
                    story_num,
                    "Y",
                    by,
                    g_x,
                    node_lookup[(g_x, by, iz_bot)],
                    node_lookup[(g_x, by + 1, iz_bot)],
                    node_lookup[(g_x, by + 1, iz_top)],
                    node_lookup[(g_x, by, iz_top)],
                    building.y_bays[by],
                    h_st,
                )

    # Static gravity analysis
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

    # Eigenvalue analysis (modes 1..3 when recording telemetry, else 1..2 for Rayleigh damping)
    all_node_tags = [int(n["id"][1:]) for n in static_nodes]
    n_eig = 3 if record_telemetry else 2
    t1_sec, omega1, omega2, lambdas = _solve_eigen_frequencies(n_modes=n_eig)
    if record_telemetry:
        modal_periods_s, modal_summary, telemetry_modes = _extract_3d_eigenmodes(
            lambdas=lambdas,
            all_node_tags=all_node_tags,
            story_nodes=story_nodes,
            floor_mass_per_node_t=building.floor_mass_per_node_t,
        )
    else:
        modal_periods_s = [round(t1_sec, 4)]
        modal_summary = []
        telemetry_modes = []
    zeta = 0.05
    alpha_m = zeta * (2.0 * omega1 * omega2) / (omega1 + omega2)
    beta_k = zeta * 2.0 / (omega1 + omega2)

    # Dynamic seismic excitation (100% / 30% bi-directional rule)
    dt = ground_motion.dt
    _, accel_primary_main = generate_ground_motion(ground_motion, site_class=site_class)
    bcp_hazard: dict[str, Any] = {}
    gm_scale_factor = 1.0
    if city_id:
        bcp_hazard = compute_bcp2021_hazard(city_id, site_class=site_class, risk_category=risk_category)
        peak_g = float(np.max(np.abs(accel_primary_main))) / 9.81
        if peak_g > 1e-9:
            gm_scale_factor = float(bcp_hazard["design_pga_g"]) / peak_g
        accel_primary_main = accel_primary_main * gm_scale_factor

    response_spectrum = compute_response_spectrum(accel_primary_main / 9.81, dt)
    if bcp_hazard:
        response_spectrum["bcp_design_sa_g"] = bcp_hazard["design_spectrum"]["sa_g"]
    sa_at_T1_g = round(interpolate_sa(response_spectrum, t1_sec), 4)

    n_main = len(accel_primary_main)
    n_settle = 0
    n_after = 0

    if bidirectional:
        gm_orth = ground_motion.model_copy(update={"seed": ground_motion.seed + 101})
        _, accel_orth_main = generate_ground_motion(gm_orth, site_class=site_class)
        accel_minor_main = 0.30 * accel_orth_main * gm_scale_factor
    else:
        gm_orth = None
        accel_minor_main = None

    if aftershock:
        n_settle = max(1, int(round(2.0 / dt)))
        accel_primary_settle = np.zeros(n_settle, dtype=float)
        gm_after = ground_motion.model_copy(
            update={"duration_s": 5.0, "pga_g": ground_motion.pga_g * 0.65}
        )
        _, accel_primary_after = generate_ground_motion(
            gm_after, site_class=site_class, seed_offset=777
        )
        n_after = len(accel_primary_after)
        accel_primary = np.concatenate(
            [accel_primary_main, accel_primary_settle, accel_primary_after]
        )

        if bidirectional and gm_orth is not None and accel_minor_main is not None:
            accel_minor_settle = np.zeros(n_settle, dtype=float)
            gm_orth_after = gm_orth.model_copy(
                update={"duration_s": 5.0, "pga_g": gm_orth.pga_g * 0.65}
            )
            _, accel_orth_after = generate_ground_motion(
                gm_orth_after, site_class=site_class, seed_offset=777
            )
            accel_minor_after = 0.30 * accel_orth_after
            accel_minor = np.concatenate(
                [accel_minor_main, accel_minor_settle, accel_minor_after]
            )
        else:
            accel_minor = None
    else:
        accel_primary = accel_primary_main
        accel_minor = accel_minor_main

    n_steps = len(accel_primary)

    is_y_primary = abs((excitation_angle_deg % 180.0) - 90.0) < 1e-3
    if bidirectional and accel_minor is not None:
        if is_y_primary:
            ops.timeSeries("Path", 1, "-dt", dt, "-values", *accel_minor.tolist())
            ops.timeSeries("Path", 2, "-dt", dt, "-values", *accel_primary.tolist())
            ops.pattern("UniformExcitation", 1, 1, "-accel", 1)
            ops.pattern("UniformExcitation", 2, 2, "-accel", 2)
        else:
            ops.timeSeries("Path", 1, "-dt", dt, "-values", *accel_primary.tolist())
            ops.timeSeries("Path", 2, "-dt", dt, "-values", *accel_minor.tolist())
            ops.pattern("UniformExcitation", 1, 1, "-accel", 1)
            ops.pattern("UniformExcitation", 2, 2, "-accel", 2)
    else:
        ops.timeSeries("Path", 1, "-dt", dt, "-values", *accel_primary.tolist())
        if excitation_axis == "Y" or is_y_primary:
            ops.pattern("UniformExcitation", 1, 2, "-accel", 1)
        else:
            ops.pattern("UniformExcitation", 1, 1, "-accel", 1)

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
    story_drifts_x_pct: dict[int, float] = {s: 0.0 for s in range(1, n_stories + 1)}
    story_drifts_y_pct: dict[int, float] = {s: 0.0 for s in range(1, n_stories + 1)}
    max_torsion_ratio = 1.0
    peak_base_shear_kn = 0.0
    peak_footing_uplift_kn = 0.0
    peak_isolator_disp_mm = 0.0
    mainshock_max_drift_pct = 0.0
    residual_drift_pct = 0.0
    aftershock_max_drift_pct = 0.0

    node_coords = {n["id"]: (n["x"], n["y"], n["z"]) for n in static_nodes}
    prev_damper_dl: dict[int, float] = {}
    prev_frame_t = 0.0
    roof_master_tag = node_lookup[(master_ix, master_iy, n_stories)]
    corner_grid = _active_corner_grid(active_grid_nodes, xs, ys)
    stride = max(1, round((1.0 / 15.0) / dt))
    frames: list[dict[str, Any]] = []
    hysteresis: list[dict[str, Any]] = []

    converged = True
    convergence_recoveries = 0

    if record_telemetry:
        frames.append(
            {
                "t": 0.0,
                "phase": "mainshock",
                "disp": {f"n{n_tag}": [0.0, 0.0, 0.0] for n_tag in all_node_tags},
                "max_story_drift_pct": 0.0,
                "stress": [0.0] * len(members),
            }
        )
        hysteresis.append(
            {
                "t": 0.0,
                "phase": "mainshock",
                "ag_g": 0.0,
                "roof_drift_pct": 0.0,
                "base_shear_kn": 0.0,
            }
        )

    settle_end_idx = n_main + n_settle - 1
    phase_boundaries = {n_steps - 1}
    if aftershock:
        phase_boundaries.add(n_main - 1)
        phase_boundaries.add(settle_end_idx)

    for step_idx in range(n_steps):
        ok, rec = _analyze_step_with_recovery(dt)
        convergence_recoveries += rec
        if not ok:
            converged = False
            break

        if not aftershock or step_idx < n_main:
            phase = "mainshock"
        elif step_idx <= settle_end_idx:
            phase = "settle"
        else:
            phase = "aftershock"

        s_disp_start = 0 if is_isolated else 1
        corner_disp = {
            (ix, iy, s): ops.nodeDisp(node_lookup[(ix, iy, s)])
            for s in range(s_disp_start, n_stories + 1)
            for ix, iy in corner_grid
        }
        if is_isolated:
            for ix, iy in corner_grid:
                d_iso = corner_disp[(ix, iy, 0)]
                iso_disp_mm = math.hypot(d_iso[0], d_iso[1]) * 1000.0
                if iso_disp_mm > peak_isolator_disp_mm:
                    peak_isolator_disp_mm = iso_disp_mm
        step_max_drift_pct = 0.0
        step_story_drift_pct: dict[int, float] = {}
        for s in range(1, n_stories + 1):
            h_s = building.story_heights[s - 1]
            dx_vals: list[float] = []
            dy_vals: list[float] = []
            for ix, iy in corner_grid:
                d_top = corner_disp[(ix, iy, s)]
                if s == 1 and not is_isolated:
                    dx, dy = abs(d_top[0]), abs(d_top[1])
                else:
                    d_bot = corner_disp[(ix, iy, s - 1)]
                    dx = abs(d_top[0] - d_bot[0])
                    dy = abs(d_top[1] - d_bot[1])
                dx_vals.append(dx)
                dy_vals.append(dy)

            max_dx = max(dx_vals)
            max_dy = max(dy_vals)
            avg_dx = sum(dx_vals) / len(dx_vals)
            avg_dy = sum(dy_vals) / len(dy_vals)
            if avg_dx > 0.002:
                max_torsion_ratio = max(max_torsion_ratio, max_dx / avg_dx)
            if avg_dy > 0.002:
                max_torsion_ratio = max(max_torsion_ratio, max_dy / avg_dy)

            drift_x = (max_dx / h_s) * 100.0
            drift_y = (max_dy / h_s) * 100.0
            drift_s = max(drift_x, drift_y)
            step_story_drift_pct[s] = drift_s
            if drift_x > story_drifts_x_pct[s]:
                story_drifts_x_pct[s] = drift_x
            if drift_y > story_drifts_y_pct[s]:
                story_drifts_y_pct[s] = drift_y
            if drift_s > story_drifts_pct[s]:
                story_drifts_pct[s] = drift_s
            if drift_s > step_max_drift_pct:
                step_max_drift_pct = drift_s

        if phase == "mainshock":
            if step_max_drift_pct > mainshock_max_drift_pct:
                mainshock_max_drift_pct = step_max_drift_pct
        elif phase == "settle":
            residual_drift_pct = step_max_drift_pct
        else:
            if step_max_drift_pct > aftershock_max_drift_pct:
                aftershock_max_drift_pct = step_max_drift_pct

        # Evaluate member end demands / yielding every 2 steps (0.04s) and on final step
        if step_idx % 2 == 0 or step_idx == n_steps - 1:
            for rec_m in members:
                if rec_m.kind in ("isolator", "infill"):
                    continue
                if rec_m.kind in ("brace", "damper"):
                    def_val = ops.eleResponse(rec_m.ele_tag, "basicDeformation")
                    if not def_val:
                        def_val = ops.eleResponse(rec_m.ele_tag, "deformation")
                    strain = abs(float(def_val[0])) / rec_m.length_m if def_val else 0.0
                    ratio = strain / rec_m.eps_y
                else:
                    d1 = ops.eleResponse(rec_m.ele_tag, "section", 1, "deformation")
                    d3 = ops.eleResponse(rec_m.ele_tag, "section", 3, "deformation")
                    r1 = max(abs(d1[1]) / rec_m.phi_y_z, abs(d1[2]) / rec_m.phi_y_y)
                    r3 = max(abs(d3[1]) / rec_m.phi_y_z, abs(d3[2]) / rec_m.phi_y_y)
                    ratio = max(r1, r3)
                if ratio > rec_m.max_demand_ratio:
                    rec_m.max_demand_ratio = ratio

        # Save downsampled ~15 fps frame and base-shear hysteresis point
        if (step_idx + 1) % stride == 0 or step_idx in phase_boundaries:
            ops.reactions()
            fx_sum = sum(float(ops.nodeReaction(bn, 1)) for bn in base_node_tags)
            fy_sum = sum(float(ops.nodeReaction(bn, 2)) for bn in base_node_tags)
            for bn in base_node_tags:
                rz_kn = float(ops.nodeReaction(bn, 3))
                if rz_kn < 0.0:
                    # Downward reaction on base node means upward tension/uplift on footing
                    uplift_kn = abs(rz_kn)
                    if uplift_kn > peak_footing_uplift_kn:
                        peak_footing_uplift_kn = uplift_kn
            shear_mag = math.hypot(fx_sum, fy_sum)
            if shear_mag > peak_base_shear_kn:
                peak_base_shear_kn = shear_mag

            if record_telemetry:
                t_cur = round((step_idx + 1) * dt, 4)
                disp_map = {
                    f"n{n_tag}": [round(float(v), 5) for v in ops.nodeDisp(n_tag)[:3]]
                    for n_tag in all_node_tags
                }
                dt_frame = max(t_cur - prev_frame_t, dt)
                frame_stress: list[float] = []
                for rec_m in members:
                    if rec_m.kind == "isolator":
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        iso_stress = math.hypot(dj[0] - di[0], dj[1] - di[1]) / 0.30
                        frame_stress.append(round(min(1.5, max(0.0, iso_stress)), 3))
                    elif rec_m.kind == "column":
                        h_s = building.story_heights[rec_m.story - 1]
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        inst_drift = (math.hypot(dj[0] - di[0], dj[1] - di[1]) / h_s) * 100.0
                        yd_pct = 0.95
                        if rec_m.story == 1 and not rec_m.jacketed:
                            yd_pct *= max(0.55, building.soft_story_factor)
                        if rec_m.jacketed:
                            yd_pct *= 1.35
                        dcr_inst = inst_drift / yd_pct
                        if phase == "settle":
                            dcr = 0.80 * dcr_inst + 0.20 * min(1.5, rec_m.max_demand_ratio)
                        else:
                            dcr = max(
                                dcr_inst,
                                min(1.5, 0.35 * rec_m.max_demand_ratio + 0.65 * dcr_inst),
                            )
                    elif rec_m.kind == "beam":
                        d_story = step_story_drift_pct.get(rec_m.story, step_max_drift_pct)
                        dcr = d_story / 1.45
                        if rec_m.max_demand_ratio >= 1.0 and phase != "settle":
                            dcr = max(
                                dcr,
                                min(1.5, 0.25 * rec_m.max_demand_ratio + 0.75 * dcr),
                            )
                    elif rec_m.kind == "brace":
                        ci = node_coords[rec_m.i_id]
                        cj = node_coords[rec_m.j_id]
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        l_cur = math.dist(
                            (ci[0] + di[0], ci[1] + di[1], ci[2] + di[2]),
                            (cj[0] + dj[0], cj[1] + dj[1], cj[2] + dj[2]),
                        )
                        strain = abs(l_cur - rec_m.length_m) / max(rec_m.length_m, 1e-6)
                        dcr = strain / 0.001725
                    elif rec_m.kind == "infill":
                        ci = node_coords[rec_m.i_id]
                        cj = node_coords[rec_m.j_id]
                        ck = node_coords[rec_m.k_id]
                        cl = node_coords[rec_m.l_id]
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        dk = disp_map[rec_m.k_id]
                        dl_disp = disp_map[rec_m.l_id]
                        l_cur_1 = math.dist(
                            (ci[0] + di[0], ci[1] + di[1], ci[2] + di[2]),
                            (ck[0] + dk[0], ck[1] + dk[1], ck[2] + dk[2]),
                        )
                        l_cur_2 = math.dist(
                            (cj[0] + dj[0], cj[1] + dj[1], cj[2] + dj[2]),
                            (cl[0] + dl_disp[0], cl[1] + dl_disp[1], cl[2] + dl_disp[2]),
                        )
                        eps1 = max(0.0, (rec_m.length_m - l_cur_1) / max(rec_m.length_m, 1e-6))
                        eps2 = max(0.0, (rec_m.diag2_len_m - l_cur_2) / max(rec_m.diag2_len_m, 1e-6))
                        dcr = max(eps1, eps2) / 0.0020
                        rec_m.max_demand_ratio = max(rec_m.max_demand_ratio, dcr)
                    else:  # damper
                        ci = node_coords[rec_m.i_id]
                        cj = node_coords[rec_m.j_id]
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        l_cur = math.dist(
                            (ci[0] + di[0], ci[1] + di[1], ci[2] + di[2]),
                            (cj[0] + dj[0], cj[1] + dj[1], cj[2] + dj[2]),
                        )
                        dl = l_cur - rec_m.length_m
                        vel = abs(dl - prev_damper_dl.get(rec_m.ele_tag, 0.0)) / dt_frame
                        prev_damper_dl[rec_m.ele_tag] = dl
                        dcr = vel / 0.25
                    frame_stress.append(round(min(1.5, max(0.0, dcr)), 2))
                prev_frame_t = t_cur

                frames.append(
                    {
                        "t": t_cur,
                        "phase": phase,
                        "disp": disp_map,
                        "max_story_drift_pct": round(step_max_drift_pct, 4),
                        "stress": frame_stress,
                    }
                )

                roof_d = ops.nodeDisp(roof_master_tag)
                if is_y_primary:
                    signed_shear = -fy_sum
                    roof_drift_pct = (float(roof_d[1]) / total_height) * 100.0
                else:
                    signed_shear = -fx_sum
                    roof_drift_pct = (float(roof_d[0]) / total_height) * 100.0

                hysteresis.append(
                    {
                        "t": t_cur,
                        "phase": phase,
                        "ag_g": round(float(accel_primary[step_idx]) / 9.81, 4),
                        "roof_drift_pct": round(roof_drift_pct, 4),
                        "base_shear_kn": round(signed_shear, 2),
                    }
                )

    story_drifts_rounded = {s: round(v, 4) for s, v in story_drifts_pct.items()}
    story_drifts_x_rounded = {s: round(v, 4) for s, v in story_drifts_x_pct.items()}
    story_drifts_y_rounded = {s: round(v, 4) for s, v in story_drifts_y_pct.items()}
    if aftershock:
        max_drift_pct = round(max(mainshock_max_drift_pct, aftershock_max_drift_pct), 4)
    else:
        max_drift_pct = round(max(story_drifts_pct.values(), default=0.0), 4)
        mainshock_max_drift_pct = max_drift_pct
    drift_limit_pct = float(bcp_hazard["allowable_drift_pct"]) if bcp_hazard else BCP_2021_DRIFT_LIMIT_PCT
    passes_code = converged and (max_drift_pct <= drift_limit_pct)
    torsional_irregularity = max_torsion_ratio > 1.20

    max_ductility = max((m.max_demand_ratio for m in members), default=0.0)
    plastic_hinge_elements: list[dict[str, Any]] = []
    static_members: list[dict[str, Any]] = []
    crushed_infill_panels = 0

    for m in members:
        yielded = (m.max_demand_ratio >= 1.0) if m.kind != "damper" else False
        entry: dict[str, Any] = {
            "id": m.elem_id,
            "i": m.i_id,
            "j": m.j_id,
            "kind": m.kind,
            "story": m.story,
            "yielded": yielded,
            "section_label": m.section_label,
            "demand_ratio": round(m.max_demand_ratio, 3),
        }
        if m.kind == "infill":
            crushed = m.max_demand_ratio > 1.0
            if crushed:
                crushed_infill_panels += 1
            entry["k"] = m.k_id
            entry["l"] = m.l_id
            entry["axis"] = m.axis
            entry["bay_index"] = m.bay_index
            entry["grid_line"] = m.grid_line
            entry["crushed"] = crushed
        if m.jacketed:
            entry["jacketed"] = True
        if m.section_w_m is not None:
            entry["section_w_m"] = m.section_w_m
        if m.section_h_m is not None:
            entry["section_h_m"] = m.section_h_m
        if m.spec:
            entry["spec"] = m.spec
        if m.is_perimeter is not None:
            entry["is_perimeter"] = m.is_perimeter
        static_members.append(entry)

        if yielded and m.kind in ("column", "beam"):
            plastic_hinge_elements.append(
                {
                    "elem_id": m.elem_id,
                    "story": m.story,
                    "demand_ratio": round(m.max_demand_ratio, 3),
                }
            )

    plastic_hinge_elements.sort(key=lambda item: item["demand_ratio"], reverse=True)

    # Bill of Quantities & Embodied Carbon
    steel_carbon_kg = steel_mass_kg * STEEL_CARBON_KG_PER_KG
    jacket_cost_usd = jacket_concrete_m3 * JACKET_COST_USD_PER_M3
    jacket_carbon_kg = jacket_concrete_m3 * JACKET_CARBON_KG_PER_M3
    total_cost_usd = steel_cost_usd + damper_cost_usd + jacket_cost_usd + isolator_cost_usd
    total_carbon_kg = steel_carbon_kg + damper_carbon_kg + jacket_carbon_kg + isolator_carbon_kg

    boq = {
        "steel_kg": round(steel_mass_kg, 2),
        "steel_cost_usd": round(steel_cost_usd, 2),
        "damper_units": damper_count,
        "damper_cost_usd": round(damper_cost_usd, 2),
        "jacket_concrete_m3": round(jacket_concrete_m3, 3),
        "jacket_cost_usd": round(jacket_cost_usd, 2),
        "isolator_units": isolator_count,
        "isolator_cost_usd": round(isolator_cost_usd, 2),
        "total_cost_usd": round(total_cost_usd, 2),
        "embodied_carbon_kg_co2e": round(total_carbon_kg, 2),
    }

    if is_isolated and active_isolation is not None:
        t1_sec = max(t1_sec, active_isolation.target_period_s)

    runtime_sec = round(time.perf_counter() - t_start, 3)

    code_audit = compute_code_audit(
        building=building,
        braces=braces,
        jackets=jackets,
        base_isolation=active_isolation,
        peak_base_shear_kn=peak_base_shear_kn,
        peak_footing_uplift_kn=peak_footing_uplift_kn,
        max_drift_pct=max_drift_pct,
        record_members=members,
        bcp_hazard=bcp_hazard,
        max_torsion_ratio=max_torsion_ratio,
        allowable_drift_pct=drift_limit_pct,
        base_isolated=is_isolated,
        peak_isolator_disp_mm=peak_isolator_disp_mm,
    )

    phasing_schedule = compute_construction_phasing(building, retrofit_plan)

    active_cells_telemetry = [
        {
            "story": s,
            "ix": ix,
            "iy": iy,
            "corners": [
                f"n{node_lookup[(ix, iy, s)]}",
                f"n{node_lookup[(ix + 1, iy, s)]}",
                f"n{node_lookup[(ix + 1, iy + 1, s)]}",
                f"n{node_lookup[(ix, iy + 1, s)]}",
            ],
        }
        for s in range(1, nz)
        for iy, ix in sorted(active_cells)
    ]

    return SimulationResult(
        archetype_id=building.id or building.name,
        ground_motion_id=ground_motion.id,
        converged=converged,
        convergence_recoveries=convergence_recoveries,
        runtime_sec=runtime_sec,
        T1_sec=round(t1_sec, 4),
        code_limit_drift_pct=drift_limit_pct,
        max_drift_pct=max_drift_pct,
        passes_code=passes_code,
        story_drifts_pct=story_drifts_rounded,
        max_ductility_ratio=round(max_ductility, 3),
        plastic_hinge_elements=plastic_hinge_elements,
        retrofit_steel_mass_kg=round(steel_mass_kg, 2),
        estimated_retrofit_cost_usd=round(total_cost_usd, 2),
        excitation_angle_deg=excitation_angle_deg,
        bidirectional=bidirectional,
        peak_base_shear_kn=round(peak_base_shear_kn, 2),
        story_drifts_x_pct=story_drifts_x_rounded,
        story_drifts_y_pct=story_drifts_y_rounded,
        max_torsion_ratio=round(max_torsion_ratio, 3),
        torsional_irregularity=torsional_irregularity,
        damper_count=damper_count,
        jacket_concrete_m3=round(jacket_concrete_m3, 3),
        embodied_carbon_kg_co2e=round(total_carbon_kg, 2),
        boq=boq,
        site_class=site_class,
        aftershock_enabled=aftershock,
        mainshock_max_drift_pct=round(mainshock_max_drift_pct, 4),
        residual_drift_pct=round(residual_drift_pct, 4),
        aftershock_max_drift_pct=round(aftershock_max_drift_pct, 4),
        sa_at_T1_g=sa_at_T1_g,
        response_spectrum=response_spectrum,
        modal_periods_s=modal_periods_s,
        modal_summary=modal_summary,
        base_isolated=is_isolated,
        isolator_count=isolator_count,
        peak_isolator_disp_mm=round(peak_isolator_disp_mm, 2),
        code_audit=code_audit,
        city_id=city_id,
        risk_category=risk_category,
        bcp_hazard=bcp_hazard,
        masonry_infill_enabled=masonry_infill,
        infill_panel_count=infill_panel_count,
        crushed_infill_panels=crushed_infill_panels,
        phasing_schedule=phasing_schedule,
        telemetry={
            "nodes": static_nodes,
            "members": static_members,
            "frames": frames,
            "hysteresis": hysteresis,
            "modes": telemetry_modes,
            "active_cells": active_cells_telemetry,
            "footprint_shape": building.footprint_shape,
            "facade_style": building.facade_style,
        },
    )
