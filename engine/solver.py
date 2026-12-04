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
    BRBSpec,
    BaseIsolationSpec,
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    FRPWrapSpec,
    FerrocementSpec,
    FoundationEnlargementSpec,
    GroundMotionSpec,
    RetrofitPlan,
    ShearWallSpec,
    SimulationResult,
    SteelJacketSpec,
)
from engine.shear_joint import (
    DEFAULT_TIE_DIAMETER_MM,
    DEFAULT_TIE_LEGS,
    DEFAULT_TIE_SPACING_M,
    column_shear_capacity,
    frp_shear_contribution_kn,
    joint_position,
    joint_shear_capacity,
    lam_teng_frp_confinement,
    steel_jacket_confinement,
    steel_jacket_shear_kn,
)
from engine.ssi import (
    DEFAULT_FOOTING_DEPTH_M,
    auto_footing_width_m,
    gazetas_footing_springs,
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

FRP_CFRP_COST_USD_PER_M2 = 95.0
FRP_GFRP_COST_USD_PER_M2 = 48.0
FRP_CFRP_CARBON_KG_PER_M2 = 12.5
FRP_GFRP_CARBON_KG_PER_M2 = 4.2

STEEL_JACKET_COST_USD_PER_KG = 4.8

SHEAR_WALL_CONCRETE_COST_USD_PER_M3 = 520.0
SHEAR_WALL_REBAR_COST_USD_PER_KG = 3.8
SHEAR_WALL_CONCRETE_CARBON_KG_PER_M3 = 350.0

BRB_UNIT_COST_USD = 1200.0
BRB_STEEL_COST_USD_PER_KG = 5.0
BRB_CASING_CARBON_KG_PER_UNIT = 85.0

FERROCEMENT_COST_USD_PER_M2 = 38.0
FERROCEMENT_CARBON_KG_PER_M2 = 16.0

FOOTING_CONCRETE_COST_USD_PER_M3 = 420.0
FOOTING_CONCRETE_CARBON_KG_PER_M3 = 340.0
MICROPILE_COST_USD_PER_UNIT = 1150.0
MICROPILE_CARBON_KG_PER_UNIT = 185.0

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
    kind: Literal[
        "column", "beam", "brace", "damper", "isolator", "infill", "brb", "shear_wall"
    ]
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
    grid_ix: int = 0
    grid_iy: int = 0
    frp_wrapped: bool = False
    steel_jacketed: bool = False
    ferrocement_strengthened: bool = False
    col_fc_eff_kpa: float = 0.0
    tie_spacing_m: float = DEFAULT_TIE_SPACING_M
    tie_diameter_mm: float = DEFAULT_TIE_DIAMETER_MM
    tie_legs: int = DEFAULT_TIE_LEGS
    vf_kn: float = 0.0
    vsj_kn: float = 0.0
    max_shear_kn: float = 0.0
    axial_at_max_shear_kn: float = 0.0
    mu_at_max_shear: float = 0.0
    max_shear_dcr: float = 0.0
    ele_tag_2: int = 0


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


def _create_steel_jacketed_column_section(
    sec_tag: int,
    conc_mat_tag: int,
    rebar_mat_tag: int,
    plate_mat_tag: int,
    core_dim_m: float,
    plate_t_m: float,
    rebar_area_total: float,
    gj: float,
    composite_factor: float = 0.65,
) -> None:
    """Create a 3D composite fiber section for a steel-plate-encased RC column."""
    ops.section("Fiber", sec_tag, "-GJ", gj)
    hc = 0.5 * core_dim_m
    ops.patch("rect", conc_mat_tag, 6, 6, -hc, -hc, hc, hc)

    cover = min(0.04, 0.15 * core_dim_m)
    yb = hc - cover
    zb = hc - cover
    bar_area = rebar_area_total / 8.0
    for y_loc, z_loc in (
        (-yb, -zb),
        (0.0, -zb),
        (yb, -zb),
        (yb, 0.0),
        (yb, zb),
        (0.0, zb),
        (-yb, zb),
        (-yb, 0.0),
    ):
        ops.fiber(y_loc, z_loc, bar_area, rebar_mat_tag)

    # Welded perimeter steel plates along all 4 faces (with composite dowel transfer factor)
    face_area = composite_factor * core_dim_m * plate_t_m
    strip_area = face_area / 3.0
    r_plate = hc + 0.5 * plate_t_m
    for offset in (-0.35 * core_dim_m, 0.0, 0.35 * core_dim_m):
        ops.fiber(offset, -r_plate, strip_area, plate_mat_tag)
        ops.fiber(offset, r_plate, strip_area, plate_mat_tag)
        ops.fiber(-r_plate, offset, strip_area, plate_mat_tag)
        ops.fiber(r_plate, offset, strip_area, plate_mat_tag)


def add_buckling_restrained_braces(
    building: BuildingSpec,
    brbs: Sequence[BRBSpec],
    node_lookup: dict[tuple[int, int, int], int],
    midspan_nodes: dict[tuple[str, int, int, int], int] | None = None,
    start_ele_tag: int = 30000,
    start_mat_tag: int = 9100,
    topology: dict[str, Any] | None = None,
) -> tuple[list[_MemberRecord], int, float, float, float]:
    """Add symmetric non-buckling Steel02 corotTruss BRBs and return (records, count, steel_kg, cost_usd, carbon_kg)."""
    if not brbs:
        return [], 0, 0.0, 0.0, 0.0

    topo = topology if topology is not None else resolve_active_topology(building)
    records: list[_MemberRecord] = []
    ele_tag = start_ele_tag
    mat_tag = start_mat_tag
    unit_count = 0
    total_steel_kg = 0.0

    for idx, brb in enumerate(brbs):
        _validate_bay_bounds(
            building, brb.story, brb.axis, brb.bay_index, brb.grid_line
        )
        if not _is_active_bay(topo, brb.axis, brb.bay_index, brb.grid_line):
            continue

        bl, br, tl, tr = _bay_corner_nodes(
            building, brb.story, brb.axis, brb.bay_index, brb.grid_line, node_lookup
        )
        if brb.pattern == "DIAGONAL":
            segments = [(bl, tr)]
            pat_label = "Diagonal BRB"
        elif brb.pattern == "CHEVRON":
            key = (brb.axis, brb.story, brb.bay_index, brb.grid_line)
            if midspan_nodes is None or key not in midspan_nodes:
                raise ValueError(f"Midspan node missing for CHEVRON BRB at {key}.")
            mid_node = midspan_nodes[key]
            segments = [(bl, mid_node), (br, mid_node)]
            pat_label = "Chevron BRB"
        else:
            raise ValueError(f"Unsupported BRB pattern: {brb.pattern}")

        fy_kpa = brb.fy_mpa * 1000.0
        # Yielding steel core spans ~68% of workpoint length -> effective full-length modulus 1.35 * Es
        e_eff_kpa = 1.35 * BRACE_E_KPA
        eps_y_brb = fy_kpa / e_eff_kpa
        ops.uniaxialMaterial(
            "Steel02",
            mat_tag,
            fy_kpa,
            e_eff_kpa,
            0.02,
            18.0,
            0.925,
            0.15,
            0.04,
            1.0,
            0.04,
            1.0,
        )
        area_m2 = brb.core_area_cm2 * 1e-4

        for seg_idx, (ni, nj) in enumerate(segments):
            length_m = math.dist(ops.nodeCoord(ni), ops.nodeCoord(nj))
            ops.element("corotTruss", ele_tag, ni, nj, area_m2, mat_tag)
            # Core steel + restraining outer steel casing (~1.65x core steel mass)
            total_steel_kg += 1.65 * length_m * area_m2 * STEEL_DENSITY_KG_M3
            unit_count += 1
            records.append(
                _MemberRecord(
                    elem_id=f"brb_s{brb.story}_{brb.axis}{brb.bay_index}_g{brb.grid_line}_{idx}_{seg_idx}",
                    ele_tag=ele_tag,
                    i_id=f"n{ni}",
                    j_id=f"n{nj}",
                    kind="brb",
                    story=brb.story,
                    section_label=f"{pat_label} {brb.core_area_cm2:g}cm2 (fy={brb.fy_mpa:g}MPa)",
                    spec={
                        "pattern": brb.pattern,
                        "core_area_cm2": brb.core_area_cm2,
                        "fy_mpa": brb.fy_mpa,
                        "axis": brb.axis,
                    },
                    length_m=length_m,
                    eps_y=eps_y_brb,
                )
            )
            ele_tag += 1
        mat_tag += 1

    cost_usd = unit_count * BRB_UNIT_COST_USD + total_steel_kg * BRB_STEEL_COST_USD_PER_KG
    carbon_kg = (
        total_steel_kg * STEEL_CARBON_KG_PER_KG + unit_count * BRB_CASING_CARBON_KG_PER_UNIT
    )
    return records, unit_count, total_steel_kg, cost_usd, carbon_kg


def add_rc_shear_walls(
    building: BuildingSpec,
    shear_walls: Sequence[ShearWallSpec],
    node_lookup: dict[tuple[int, int, int], int],
    start_ele_tag: int = 40000,
    start_mat_tag: int = 9300,
    topology: dict[str, Any] | None = None,
) -> tuple[list[_MemberRecord], float, float, float, float]:
    """Add nonlinear coupled RC infill shear wall macro-panels and compute BOQ quantities."""
    if not shear_walls:
        return [], 0.0, 0.0, 0.0, 0.0

    topo = topology if topology is not None else resolve_active_topology(building)
    records: list[_MemberRecord] = []
    ele_tag = start_ele_tag
    mat_tag = start_mat_tag
    total_conc_m3 = 0.0
    total_rebar_kg = 0.0

    for idx, sw in enumerate(shear_walls):
        _validate_bay_bounds(
            building, sw.story, sw.axis, sw.bay_index, sw.grid_line
        )
        if not _is_active_bay(topo, sw.axis, sw.bay_index, sw.grid_line):
            continue

        bl, br, tl, tr = _bay_corner_nodes(
            building, sw.story, sw.axis, sw.bay_index, sw.grid_line, node_lookup
        )
        l_w = building.x_bays[sw.bay_index] if sw.axis == "X" else building.y_bays[sw.bay_index]
        h_w = building.story_heights[sw.story - 1]
        l_d = math.hypot(l_w, h_w)
        cos_t = l_w / max(l_d, 1e-6)

        ec_w = 4700.0 * math.sqrt(sw.concrete_fc_kpa / 1000.0) * 1000.0
        i_w = sw.thickness_m * (l_w**3) / 12.0
        a_w = sw.thickness_m * l_w
        k_flex = 6.0 * 0.50 * ec_w * i_w / max(h_w**3, 1e-6)
        k_shear = (0.40 * ec_w * a_w) / max(1.2 * h_w, 1e-6)
        k_lat = 1.0 / (1.0 / k_flex + 1.0 / k_shear)
        a_eq = max(0.05, k_lat * l_d / max(ec_w * (cos_t**2), 1e-6))

        hw_lw = h_w / max(l_w, 1e-6)
        if hw_lw <= 1.5:
            alpha_c = 0.25
        elif hw_lw >= 2.0:
            alpha_c = 0.17
        else:
            alpha_c = 0.25 - 0.08 * (hw_lw - 1.5) / 0.5

        fc_mpa = sw.concrete_fc_kpa / 1000.0
        fy_mpa = building.rebar_fy_kpa / 1000.0
        acv_mm2 = (sw.thickness_m * 1000.0) * (0.85 * l_w * 1000.0)
        vc_wall_kn = alpha_c * math.sqrt(fc_mpa) * acv_mm2 / 1000.0
        vs_wall_kn = sw.rebar_ratio * fy_mpa * acv_mm2 / 1000.0

        fpc_eq = -(vc_wall_kn / max(cos_t, 0.2)) / a_eq
        epsc0_eq = 2.0 * fpc_eq / ec_w
        fy_s_eq = max(500.0, 0.5 * (vs_wall_kn / max(cos_t, 0.2)) / a_eq)
        e_s_eq = max(1e5, REBAR_E_KPA * (sw.rebar_ratio * a_w) / (2.0 * a_eq * max(cos_t, 0.2)))

        mat_c = mat_tag
        mat_s = mat_tag + 1
        mat_p = mat_tag + 2
        mat_tag += 3

        ops.uniaxialMaterial("Concrete01", mat_c, fpc_eq, epsc0_eq, 0.35 * fpc_eq, -0.010)
        ops.uniaxialMaterial("Steel02", mat_s, fy_s_eq, e_s_eq, 0.015, 18.0, 0.925, 0.15)
        ops.uniaxialMaterial("Parallel", mat_p, mat_c, mat_s)

        ops.element("corotTruss", ele_tag, bl, tr, a_eq, mat_p)
        ops.element("corotTruss", ele_tag + 1, br, tl, a_eq, mat_p)

        vol_m3 = sw.thickness_m * l_w * h_w
        rebar_kg = 2.0 * sw.rebar_ratio * vol_m3 * STEEL_DENSITY_KG_M3
        total_conc_m3 += vol_m3
        total_rebar_kg += rebar_kg

        records.append(
            _MemberRecord(
                elem_id=f"wall_{sw.axis}_s{sw.story}_g{sw.grid_line}_b{sw.bay_index}_{idx}",
                ele_tag=ele_tag,
                ele_tag_2=ele_tag + 1,
                i_id=f"n{bl}",
                j_id=f"n{br}",
                k_id=f"n{tr}",
                l_id=f"n{tl}",
                kind="shear_wall",
                story=sw.story,
                axis=sw.axis,
                bay_index=sw.bay_index,
                grid_line=sw.grid_line,
                length_m=l_d,
                diag2_len_m=l_d,
                eps_y=0.0025,
                section_label=f"RC Shear Wall t={int(round(sw.thickness_m * 1000))}mm (f'c={fc_mpa:g}MPa)",
                spec={
                    "thickness_m": sw.thickness_m,
                    "concrete_fc_kpa": sw.concrete_fc_kpa,
                    "rebar_ratio": sw.rebar_ratio,
                    "axis": sw.axis,
                },
            )
        )
        ele_tag += 2

    cost_usd = (
        total_conc_m3 * SHEAR_WALL_CONCRETE_COST_USD_PER_M3
        + total_rebar_kg * SHEAR_WALL_REBAR_COST_USD_PER_KG
    )
    carbon_kg = (
        total_conc_m3 * SHEAR_WALL_CONCRETE_CARBON_KG_PER_M3
        + total_rebar_kg * STEEL_CARBON_KG_PER_KG
    )
    return records, total_conc_m3, total_rebar_kg, cost_usd, carbon_kg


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
    shear_checks_enabled: bool = True,
    ssi_enabled: bool = False,
    enforce_shear_limit: bool = False,
    enable_brittle_failure_check: bool = False,
    frp_wraps: Sequence[FRPWrapSpec] | None = None,
    steel_jackets: Sequence[SteelJacketSpec] | None = None,
    shear_walls: Sequence[ShearWallSpec] | None = None,
    brbs: Sequence[BRBSpec] | None = None,
    ferrocement: Sequence[FerrocementSpec] | None = None,
    footing_enlargements: Sequence[FoundationEnlargementSpec] | None = None,
    _modal_only: bool = False,
    _force_fixed_base: bool = False,
) -> SimulationResult:
    """Build and run a 3D nonlinear OpenSeesPy simulation with multi-tech retrofits and 2D shaking.

    New optional controls (all backwards-compatible):
      * shear_checks_enabled: track ASCE 41 column shear + ACI 318 joint shear demand/capacity.
      * enforce_shear_limit / enable_brittle_failure_check: if True, passes_code also requires zero brittle
        shear/joint failures (DCR > 1.0).
      * ssi_enabled: replace fixed bases with 6-DOF Gazetas soil springs (auto-enabled by
        RetrofitPlan.footing_enlargements).
    """
    t_start = time.perf_counter()

    braces_list = list(braces or [])
    dampers_list = list(dampers or [])
    jackets_list = list(jackets or [])
    frp_list = list(frp_wraps or [])
    steel_jacket_list = list(steel_jackets or [])
    wall_list = list(shear_walls or [])
    brb_list = list(brbs or [])
    ferro_list = list(ferrocement or [])
    footing_list = list(footing_enlargements or [])
    if retrofit_plan is not None:
        braces_list.extend(retrofit_plan.braces)
        dampers_list.extend(retrofit_plan.dampers)
        jackets_list.extend(retrofit_plan.jackets)
        frp_list.extend(retrofit_plan.frp_wraps)
        steel_jacket_list.extend(retrofit_plan.steel_jackets)
        wall_list.extend(retrofit_plan.shear_walls)
        brb_list.extend(retrofit_plan.brbs)
        ferro_list.extend(retrofit_plan.ferrocement)
        footing_list.extend(retrofit_plan.footing_enlargements)

    active_isolation = (
        base_isolation
        if base_isolation is not None
        else (retrofit_plan.base_isolation if retrofit_plan is not None else None)
    )
    is_isolated = bool(active_isolation is not None and active_isolation.enabled)

    ssi_active = (
        (bool(ssi_enabled) or bool(footing_list))
        and not _force_fixed_base
        and not is_isolated
    )
    if ssi_active and not _modal_only:
        fixed_ref = run_simulation(
            building,
            ground_motion,
            braces,
            excitation_axis,
            dampers=dampers,
            jackets=jackets,
            base_isolation=base_isolation,
            retrofit_plan=retrofit_plan,
            excitation_angle_deg=excitation_angle_deg,
            bidirectional=bidirectional,
            site_class=site_class,
            record_telemetry=False,
            city_id=None,
            masonry_infill=masonry_infill,
            shear_checks_enabled=False,
            ssi_enabled=False,
            frp_wraps=frp_wraps,
            steel_jackets=steel_jackets,
            shear_walls=shear_walls,
            brbs=brbs,
            ferrocement=ferrocement,
            footing_enlargements=None,
            _modal_only=True,
            _force_fixed_base=True,
        )
        t1_fixed_sec = fixed_ref.T1_sec
    else:
        t1_fixed_sec = 0.0

    ops.wipe()
    ops.model("basic", "-ndm", 3, "-ndf", 6)

    jackets_by_story: dict[int, ColumnJacketSpec] = {j.story: j for j in jackets_list}
    frp_by_story: dict[int, FRPWrapSpec] = {f.story: f for f in frp_list}
    steelj_by_story: dict[int, SteelJacketSpec] = {sj.story: sj for sj in steel_jacket_list}
    ferro_by_story: dict[int, FerrocementSpec] = {f.story: f for f in ferro_list}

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

    for spec_item in (*frp_list, *steel_jacket_list, *ferro_list):
        if spec_item.story < 1 or spec_item.story > n_stories:
            raise ValueError(
                f"{type(spec_item).__name__} story {spec_item.story} out of range 1..{n_stories}"
            )

    topo = resolve_active_topology(building)
    active_cells: set[tuple[int, int]] = topo["active_cells"]
    active_grid_nodes: set[tuple[int, int]] = topo["active_grid_nodes"]
    active_x_bays: dict[tuple[int, int], bool] = topo["active_x_bays"]
    active_y_bays: dict[tuple[int, int], bool] = topo["active_y_bays"]
    ordered_active_nodes = sorted(active_grid_nodes, key=lambda pt: (pt[1], pt[0]))

    # SSI footing sizing & Gazetas (1991) / NIST GCR 12-917 spring parameters
    service_axial_kn = n_stories * building.floor_mass_per_node_t * 9.81
    b_foot_auto = auto_footing_width_m(service_axial_kn, site_class)
    d_foot_auto = DEFAULT_FOOTING_DEPTH_M
    footing_concrete_m3 = 0.0
    micropile_count = 0
    footing_cost_usd = 0.0
    footing_carbon_kg = 0.0
    ssi_spring_params: dict[str, Any] = {}
    b_foot_eff = b_foot_auto
    d_foot_eff = d_foot_auto
    n_micropiles_per_col = 0

    if footing_list:
        gov_foot = max(
            footing_list,
            key=lambda f: (f.footing_width_m, f.micro_piles, f.footing_depth_m),
        )
        b_foot_eff = max(b_foot_auto, gov_foot.footing_width_m)
        d_foot_eff = max(d_foot_auto, gov_foot.footing_depth_m)
        n_micropiles_per_col = gov_foot.micro_piles
        added_per_footing = max(
            0.0,
            (b_foot_eff**2) * d_foot_eff - (b_foot_auto**2) * d_foot_auto,
        )
        # Ensure non-zero retrofit concrete even when enlarged spec matches auto width
        if added_per_footing < 0.05:
            added_per_footing = 0.25 * (b_foot_eff**2) * d_foot_eff
        footing_concrete_m3 = added_per_footing * len(ordered_active_nodes)
        micropile_count = n_micropiles_per_col * len(ordered_active_nodes)
        footing_cost_usd = (
            footing_concrete_m3 * FOOTING_CONCRETE_COST_USD_PER_M3
            + micropile_count * MICROPILE_COST_USD_PER_UNIT
        )
        footing_carbon_kg = (
            footing_concrete_m3 * FOOTING_CONCRETE_CARBON_KG_PER_M3
            + micropile_count * MICROPILE_CARBON_KG_PER_UNIT
        )

    if ssi_active:
        ssi_spring_params = gazetas_footing_springs(
            site_class=site_class,
            footing_width_m=b_foot_eff,
            footing_length_m=b_foot_eff,
            embedment_m=d_foot_eff,
            micro_piles=n_micropiles_per_col,
            degraded=True,
        )

    # Create primary structural grid nodes (strictly on active_grid_nodes)
    node_lookup: dict[tuple[int, int, int], int] = {}
    foundation_nodes: dict[tuple[int, int], int] = {}
    soil_base_nodes: dict[tuple[int, int], int] = {}
    footing_node_tags: list[int] = []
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

    if ssi_active:
        # Fixed far-field soil anchor nodes at z=0 beneath each flexible pad footing
        for ix, iy in ordered_active_nodes:
            x, y = xs[ix], ys[iy]
            ops.node(node_tag, x, y, 0.0)
            ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
            soil_base_nodes[(ix, iy)] = node_tag
            base_node_tags.append(node_tag)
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
            if iz == 0 and not is_isolated and not ssi_active:
                ops.fix(node_tag, 1, 1, 1, 1, 1, 1)
                base_node_tags.append(node_tag)
            elif iz == 0 and ssi_active:
                m_foot = max(0.5, (b_foot_eff**2) * d_foot_eff * 2.4)
                i_rot = m_foot * (b_foot_eff**2) / 12.0
                ops.mass(node_tag, m_foot, m_foot, m_foot, i_rot, i_rot, 2.0 * i_rot)
                footing_node_tags.append(node_tag)
            elif iz == 0 and is_isolated:
                m_iso = 0.25 * building.floor_mass_per_node_t
                ops.mass(node_tag, m_iso, m_iso, m_iso * 1e-3, 1e-6, 1e-6, 1e-6)
            else:
                m = building.floor_mass_per_node_t
                ops.mass(node_tag, m, m, m * 1e-3, 1e-6, 1e-6, 1e-6)
            node_tag += 1

    if ssi_active:
        # 6-DOF zeroLength Gazetas soil springs + radiation dashpots at each footing
        ssi_mat_tags: list[int] = []
        base_ssi_mat = 9850
        for dof_idx, (k_key, c_key) in enumerate(
            (
                ("Kx", "Cx"),
                ("Ky", "Cy"),
                ("Kz", "Cz"),
                ("Krx", "Crx"),
                ("Kry", "Cry"),
                ("Ktz", "Ctz"),
            )
        ):
            m_el = base_ssi_mat + dof_idx * 3
            m_vis = m_el + 1
            m_par = m_el + 2
            ops.uniaxialMaterial("Elastic", m_el, float(ssi_spring_params[k_key]))
            ops.uniaxialMaterial("Viscous", m_vis, float(ssi_spring_params[c_key]), 1.0)
            ops.uniaxialMaterial("Parallel", m_par, m_el, m_vis)
            ssi_mat_tags.append(m_par)

        ssi_ele_tag = 75000
        for ix, iy in ordered_active_nodes:
            ops.element(
                "zeroLength",
                ssi_ele_tag,
                soil_base_nodes[(ix, iy)],
                node_lookup[(ix, iy, 0)],
                "-mat",
                *ssi_mat_tags,
                "-dir",
                1,
                2,
                3,
                4,
                5,
                6,
            )
            ssi_ele_tag += 1

    # Prepare midspan nodes if any CHEVRON braces, dampers, or BRBs require splitting an active top beam
    midspan_nodes: dict[tuple[str, int, int, int], int] = {}
    chevron_items: list[tuple[Literal["X", "Y"], int, int, int]] = []
    for item in (*braces_list, *dampers_list, *brb_list):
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

    # Ground-floor soft-story column section (overridden if Story 1 has column strengthening)
    col_s1_int_tag = 1
    s1_col_strengthened = (
        1 in jackets_by_story or 1 in frp_by_story or 1 in steelj_by_story
    )
    if (
        not math.isclose(building.soft_story_factor, 1.0, rel_tol=1e-6)
        and not s1_col_strengthened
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

    # Per-story strengthened column sections (RC Jacket, FRP Wrap, and/or Steel Plate Jacket)
    next_mat_tag = 10
    next_sec_tag = 10
    next_int_tag = 10
    jacket_concrete_m3 = 0.0
    frp_area_m2 = 0.0
    frp_cost_usd = 0.0
    frp_carbon_kg = 0.0
    steel_jacket_kg = 0.0
    steel_jacket_cost_usd = 0.0
    steel_jacket_carbon_kg = 0.0
    col_story_meta: dict[int, dict[str, Any]] = {}

    for s in range(1, n_stories + 1):
        jspec = jackets_by_story.get(s)
        fspec = frp_by_story.get(s)
        sjspec = steelj_by_story.get(s)
        h_s = building.story_heights[s - 1]
        n_cols_s = len(active_grid_nodes)

        if jspec is None and fspec is None and sjspec is None:
            is_soft_s1 = (
                s == 1 and not math.isclose(building.soft_story_factor, 1.0, rel_tol=1e-6)
            )
            fc_eff_s = fc_kpa * building.soft_story_factor if is_soft_s1 else fc_kpa
            col_story_meta[s] = {
                "int_tag": col_s1_int_tag if s == 1 else 1,
                "col_dim": building.col_size_m,
                "fc_eff_kpa": fc_eff_s,
                "jacketed": False,
                "frp_wrapped": False,
                "steel_jacketed": False,
                "tie_spacing_m": DEFAULT_TIE_SPACING_M,
                "tie_diameter_mm": DEFAULT_TIE_DIAMETER_MM,
                "tie_legs": DEFAULT_TIE_LEGS,
                "vf_kn": 0.0,
                "vsj_kn": 0.0,
                "sec_lbl": f"RC {int(round(building.col_size_m * 1000))}x{int(round(building.col_size_m * 1000))}mm",
            }
            continue

        if jspec is not None and (jspec.story < 1 or jspec.story > n_stories):
            raise ValueError(
                f"ColumnJacketSpec story {jspec.story} out of range 1..{n_stories}"
            )

        col_core_dim = (
            building.col_size_m + 2.0 * jspec.added_thickness_m
            if jspec is not None
            else building.col_size_m
        )
        fc_work_kpa = jspec.concrete_fc_kpa if jspec is not None else fc_kpa
        as_work = as_col * jspec.rebar_ratio_boost if jspec is not None else as_col
        epsu_work = -0.008 if jspec is not None else -0.006
        fpcu_frac = 0.45 if jspec is not None else 0.25
        tie_s = 0.10 if jspec is not None else DEFAULT_TIE_SPACING_M
        tie_d = 10.0 if jspec is not None else DEFAULT_TIE_DIAMETER_MM
        tie_l = 4 if jspec is not None else DEFAULT_TIE_LEGS
        vf_kn = 0.0
        vsj_kn = 0.0
        labels: list[str] = []

        if jspec is not None:
            added_area = (col_core_dim**2) - (building.col_size_m**2)
            jacket_concrete_m3 += added_area * h_s * n_cols_s
            labels.append(
                f"Jacketed RC {int(round(col_core_dim * 1000))}x{int(round(col_core_dim * 1000))}mm"
            )

        if fspec is not None:
            conf = lam_teng_frp_confinement(
                fc_mpa=fc_work_kpa / 1000.0,
                dim_m=col_core_dim,
                layers=fspec.layers,
                thickness_mm=fspec.thickness_mm,
                modulus_gpa=fspec.elastic_modulus_gpa,
                strength_mpa=fspec.tensile_strength_mpa,
            )
            fc_work_kpa = max(fc_work_kpa, conf["fcc_mpa"] * 1000.0)
            epsu_work = min(epsu_work, -0.006 * conf["ecu_ratio"])
            fpcu_frac = max(fpcu_frac, 0.70)
            vf_kn = frp_shear_contribution_kn(
                layers=fspec.layers,
                thickness_mm=fspec.thickness_mm,
                modulus_gpa=fspec.elastic_modulus_gpa,
                d_m=0.88 * col_core_dim,
                strength_mpa=fspec.tensile_strength_mpa,
            )
            wrap_area = 4.0 * col_core_dim * h_s * fspec.layers * n_cols_s
            frp_area_m2 += wrap_area
            rate_usd = (
                FRP_CFRP_COST_USD_PER_M2
                if fspec.fiber_type == "CFRP"
                else FRP_GFRP_COST_USD_PER_M2
            )
            rate_co2 = (
                FRP_CFRP_CARBON_KG_PER_M2
                if fspec.fiber_type == "CFRP"
                else FRP_GFRP_CARBON_KG_PER_M2
            )
            frp_cost_usd += wrap_area * rate_usd
            frp_carbon_kg += wrap_area * rate_co2
            labels.append(f"{fspec.layers}-ply {fspec.fiber_type} Wrap")

        col_outer_dim = col_core_dim
        if sjspec is not None:
            t_pl_m = sjspec.plate_thickness_mm / 1000.0
            conf_sj = steel_jacket_confinement(
                fc_mpa=fc_work_kpa / 1000.0,
                dim_m=col_core_dim,
                plate_t_mm=sjspec.plate_thickness_mm,
                fy_mpa=sjspec.fy_mpa,
            )
            fc_work_kpa = max(fc_work_kpa, conf_sj["fcc_mpa"] * 1000.0)
            epsu_work = min(epsu_work, -0.006 * conf_sj["ecu_ratio"])
            fpcu_frac = max(fpcu_frac, 0.65)
            vsj_kn = steel_jacket_shear_kn(
                plate_t_mm=sjspec.plate_thickness_mm,
                fy_mpa=sjspec.fy_mpa,
                dim_m=col_core_dim,
            )
            col_outer_dim = col_core_dim + 2.0 * t_pl_m
            vol_steel = ((col_outer_dim**2) - (col_core_dim**2)) * h_s * n_cols_s
            sj_mass = vol_steel * STEEL_DENSITY_KG_M3
            steel_jacket_kg += sj_mass
            steel_jacket_cost_usd += sj_mass * STEEL_JACKET_COST_USD_PER_KG
            steel_jacket_carbon_kg += sj_mass * STEEL_CARBON_KG_PER_KG
            labels.append(f"Steel Jacket {sjspec.plate_thickness_mm:g}mm")

        ec_w = 4700.0 * math.sqrt(fc_work_kpa / 1000.0) * 1000.0
        fpc_w = -fc_work_kpa
        epsc0_w = 2.0 * fpc_w / ec_w
        conc_tag = next_mat_tag
        next_mat_tag += 1
        ops.uniaxialMaterial(
            "Concrete01", conc_tag, fpc_w, epsc0_w, fpcu_frac * fpc_w, epsu_work
        )

        gj_w = (ec_w / 2.4) * _rect_torsion_j(col_core_dim, col_core_dim)
        if sjspec is not None:
            t_pl_m = sjspec.plate_thickness_mm / 1000.0
            plate_mat = next_mat_tag
            next_mat_tag += 1
            ops.uniaxialMaterial(
                "Steel02",
                plate_mat,
                sjspec.fy_mpa * 1000.0,
                BRACE_E_KPA,
                0.015,
                18.0,
                0.925,
                0.15,
            )
            g_steel = BRACE_E_KPA / 2.6
            j_box = 2.0 * t_pl_m * ((col_core_dim + t_pl_m) ** 3)
            gj_w += 0.65 * g_steel * j_box
            _create_steel_jacketed_column_section(
                next_sec_tag,
                conc_tag,
                2,
                plate_mat,
                col_core_dim,
                t_pl_m,
                as_work,
                gj_w,
            )
        else:
            _create_rc_fiber_section(
                next_sec_tag,
                conc_tag,
                2,
                col_core_dim,
                col_core_dim,
                as_work,
                gj_w,
                is_column=True,
            )

        ops.beamIntegration("Lobatto", next_int_tag, next_sec_tag, 3)
        col_story_meta[s] = {
            "int_tag": next_int_tag,
            "col_dim": col_outer_dim,
            "fc_eff_kpa": fc_work_kpa,
            "jacketed": bool(jspec is not None),
            "frp_wrapped": bool(fspec is not None),
            "steel_jacketed": bool(sjspec is not None),
            "tie_spacing_m": tie_s,
            "tie_diameter_mm": tie_d,
            "tie_legs": tie_l,
            "vf_kn": vf_kn,
            "vsj_kn": vsj_kn,
            "sec_lbl": " + ".join(labels),
        }
        next_sec_tag += 1
        next_int_tag += 1

    # Geometric transformations
    ops.geomTransf("PDelta", 1, 1.0, 0.0, 0.0)
    ops.geomTransf("Linear", 2, 0.0, 0.0, 1.0)

    eps_y_rebar = building.rebar_fy_kpa / REBAR_E_KPA
    phi_y_beam_strong = 1.7 * eps_y_rebar / building.beam_h_m
    phi_y_beam_weak = 1.7 * eps_y_rebar / building.beam_w_m

    members: list[_MemberRecord] = []
    col_by_grid_story: dict[tuple[int, int, int], _MemberRecord] = {}
    joint_x_beams: dict[tuple[int, int, int], list[tuple[int, int]]] = {}
    joint_y_beams: dict[tuple[int, int, int], list[tuple[int, int]]] = {}
    ele_tag = 1

    # Columns
    for s in range(1, nz):
        cmeta = col_story_meta[s]
        int_tag = cmeta["int_tag"]
        col_dim = cmeta["col_dim"]
        phi_y_c = 2.1 * eps_y_rebar / col_dim

        for ix, iy in ordered_active_nodes:
            ni = node_lookup[(ix, iy, s - 1)]
            nj = node_lookup[(ix, iy, s)]
            ops.element("dispBeamColumn", ele_tag, ni, nj, 1, int_tag)
            rec_col = _MemberRecord(
                elem_id=f"col_s{s}_x{ix}_y{iy}",
                ele_tag=ele_tag,
                i_id=f"n{ni}",
                j_id=f"n{nj}",
                kind="column",
                story=s,
                section_label=cmeta["sec_lbl"],
                section_w_m=round(col_dim, 4),
                section_h_m=round(col_dim, 4),
                jacketed=cmeta["jacketed"],
                frp_wrapped=cmeta["frp_wrapped"],
                steel_jacketed=cmeta["steel_jacketed"],
                col_fc_eff_kpa=cmeta["fc_eff_kpa"],
                tie_spacing_m=cmeta["tie_spacing_m"],
                tie_diameter_mm=cmeta["tie_diameter_mm"],
                tie_legs=cmeta["tie_legs"],
                vf_kn=cmeta["vf_kn"],
                vsj_kn=cmeta["vsj_kn"],
                grid_ix=ix,
                grid_iy=iy,
                phi_y_z=phi_y_c,
                phi_y_y=phi_y_c,
            )
            members.append(rec_col)
            col_by_grid_story[(ix, iy, s)] = rec_col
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
                    if part == 0:
                        joint_x_beams.setdefault((ix, iy, s), []).append((ele_tag, 4))
                    else:
                        joint_x_beams.setdefault((ix + 1, iy, s), []).append((ele_tag, 10))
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
                joint_x_beams.setdefault((ix, iy, s), []).append((ele_tag, 4))
                joint_x_beams.setdefault((ix + 1, iy, s), []).append((ele_tag, 10))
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
                    if part == 0:
                        joint_y_beams.setdefault((ix, iy, s), []).append((ele_tag, 3))
                    else:
                        joint_y_beams.setdefault((ix, iy + 1, s), []).append((ele_tag, 9))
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
                joint_y_beams.setdefault((ix, iy, s), []).append((ele_tag, 3))
                joint_y_beams.setdefault((ix, iy + 1, s), []).append((ele_tag, 9))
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

    # Buckling-Restrained Braces (BRBs)
    brb_records, brb_units, brb_steel_kg, brb_cost_usd, brb_carbon_kg = (
        add_buckling_restrained_braces(
            building=building,
            brbs=brb_list,
            node_lookup=node_lookup,
            midspan_nodes=midspan_nodes,
            start_ele_tag=ele_tag + 4000,
            start_mat_tag=9100,
            topology=topo,
        )
    )
    members.extend(brb_records)

    # Cast-in-place RC Infill Shear Walls
    (
        wall_records,
        shear_wall_concrete_m3,
        shear_wall_rebar_kg,
        shear_wall_cost_usd,
        shear_wall_carbon_kg,
    ) = add_rc_shear_walls(
        building=building,
        shear_walls=wall_list,
        node_lookup=node_lookup,
        start_ele_tag=ele_tag + 6000,
        start_mat_tag=9300,
        topology=topo,
    )
    members.extend(wall_records)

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
    ferrocement_area_m2 = 0.0
    ferrocement_cost_usd = 0.0
    ferrocement_carbon_kg = 0.0
    infill_stories: set[int] = set()
    if masonry_infill and n_stories >= 2:
        infill_stories.update(range(2, n_stories + 1))
    if ferro_by_story:
        infill_stories.update(ferro_by_story.keys())

    if infill_stories:
        t_inf = 0.23
        e_me = 2.2e6
        e_c = 4700.0 * math.sqrt(building.concrete_fc_kpa / 1000.0) * 1000.0
        i_col = (building.col_size_m**4) / 12.0
        infill_mat_tag = 9950
        ops.uniaxialMaterial("Concrete01", infill_mat_tag, -4000.0, -0.0020, -800.0, -0.0060)
        ferro_mat_tags: dict[int, tuple[int, float]] = {}
        next_ferro_mat = 9955
        for st_f, fspec_m in sorted(ferro_by_story.items()):
            t_fc_tot = 2.0 * (fspec_m.mortar_thickness_mm / 1000.0)
            t_comp = t_inf + t_fc_tot
            fc_m_kpa = fspec_m.mortar_fc_mpa * 1000.0
            e_fc_kpa = 4700.0 * math.sqrt(fspec_m.mortar_fc_mpa) * 1000.0
            # Weighted composite masonry + ferrocement jacket compressive strength & stiffness
            fm_comp_kpa = (4000.0 * t_inf + 0.85 * fc_m_kpa * t_fc_tot) / t_comp
            em_comp_kpa = (e_me * t_inf + e_fc_kpa * t_fc_tot) / t_comp
            fpc_fc = -fm_comp_kpa
            epsc0_fc = 2.0 * fpc_fc / em_comp_kpa
            # Welded wire mesh provides confinement (higher residual strength & ductility) + tensile truss action
            rho_mesh = 0.0035 * fspec_m.mesh_layers * (t_fc_tot / t_comp)
            fy_mesh_eq = max(250.0, rho_mesh * 400000.0)
            e_mesh_eq = max(5e4, rho_mesh * REBAR_E_KPA)

            m_fc_c = next_ferro_mat
            m_fc_s = next_ferro_mat + 1
            m_fc_p = next_ferro_mat + 2
            next_ferro_mat += 3
            ops.uniaxialMaterial(
                "Concrete01", m_fc_c, fpc_fc, epsc0_fc, 0.55 * fpc_fc, -0.0120
            )
            ops.uniaxialMaterial(
                "Steel02", m_fc_s, fy_mesh_eq, e_mesh_eq, 0.02, 18.0, 0.925, 0.15
            )
            ops.uniaxialMaterial("Parallel", m_fc_p, m_fc_c, m_fc_s)
            ferro_mat_tags[st_f] = (m_fc_p, t_comp)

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
            nonlocal ferrocement_area_m2, ferrocement_cost_usd, ferrocement_carbon_kg
            r_inf = math.hypot(l_bay, h_st)
            sin_2theta = (2.0 * h_st * l_bay) / max(r_inf * r_inf, 1e-6)
            fspec_m = ferro_by_story.get(story_num)
            if fspec_m is not None:
                mat_use, t_use = ferro_mat_tags[story_num]
                e_use = 4.5e6
                lambda_1 = ((e_use * t_use * sin_2theta) / max(4.0 * e_c * i_col * h_st, 1e-6)) ** 0.25
                a_strut = 0.175 * ((lambda_1 * h_st) ** -0.4) * r_inf
                a_area = max(0.06, min(0.45, a_strut * t_use))
                lbl = (
                    f"Ferrocement Infill ({fspec_m.mesh_layers}L mesh, "
                    f"t={fspec_m.mortar_thickness_mm:g}mm, fm={fspec_m.mortar_fc_mpa:g}MPa)"
                )
                area_faces = 2.0 * l_bay * h_st
                ferrocement_area_m2 += area_faces
                ferrocement_cost_usd += area_faces * (
                    FERROCEMENT_COST_USD_PER_M2 + 6.0 * max(0, fspec_m.mesh_layers - 1)
                )
                ferrocement_carbon_kg += area_faces * FERROCEMENT_CARBON_KG_PER_M2
                is_ferro = True
            else:
                mat_use = infill_mat_tag
                lambda_1 = ((e_me * t_inf * sin_2theta) / max(4.0 * e_c * i_col * h_st, 1e-6)) ** 0.25
                a_strut = 0.175 * ((lambda_1 * h_st) ** -0.4) * r_inf
                a_area = max(0.04, min(0.35, a_strut * t_inf))
                lbl = f"9in Brick Infill (w={a_strut:.2f}m, fm=4MPa)"
                is_ferro = False

            ops.element("truss", infill_ele_tag, n_i, n_k, a_area, mat_use)
            infill_ele_tag += 1
            ops.element("truss", infill_ele_tag, n_j, n_l, a_area, mat_use)
            infill_ele_tag += 1

            infill_panel_count += 1
            members.append(
                _MemberRecord(
                    elem_id=f"infill_{axis_name}_s{story_num}_g{g_line}_b{b_idx}",
                    ele_tag=infill_ele_tag - 2,
                    ele_tag_2=infill_ele_tag - 1,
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
                    ferrocement_strengthened=is_ferro,
                    section_label=lbl,
                )
            )

        for story_num in sorted(infill_stories):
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

    if _modal_only:
        return SimulationResult(
            archetype_id=building.id or building.name,
            ground_motion_id=ground_motion.id,
            converged=True,
            convergence_recoveries=0,
            runtime_sec=round(time.perf_counter() - t_start, 3),
            T1_sec=round(t1_sec, 4),
            max_drift_pct=0.0,
            passes_code=True,
            story_drifts_pct={s: 0.0 for s in range(1, n_stories + 1)},
            max_ductility_ratio=0.0,
        )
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
    peak_footing_rotation_rad = 0.0
    peak_footing_settlement_mm = 0.0
    mainshock_max_drift_pct = 0.0
    residual_drift_pct = 0.0
    aftershock_max_drift_pct = 0.0

    # Capture static gravity footing settlement / rotation when SSI springs are active
    if ssi_active:
        for fn_tag in footing_node_tags:
            df_g = ops.nodeDisp(fn_tag)
            peak_footing_settlement_mm = max(
                peak_footing_settlement_mm, abs(min(0.0, float(df_g[2]))) * 1000.0
            )
            peak_footing_rotation_rad = max(
                peak_footing_rotation_rad, math.hypot(float(df_g[3]), float(df_g[4]))
            )

    # Precompute column shear parameters & beam-column joint trackers (ASCE 41-17 / ACI 318-19)
    col_records = [m for m in members if m.kind == "column"]
    frame_force_tags: set[int] = set()
    col_shear_precomp: dict[int, tuple[float, float, float, float, float, float]] = {}
    joint_trackers: list[dict[str, Any]] = []
    jd_beam = max(0.875 * building.beam_h_m, 1e-3)

    if shear_checks_enabled:
        for cm in col_records:
            frame_force_tags.add(cm.ele_tag)
            col_w = cm.section_w_m or building.col_size_m
            col_h = cm.section_h_m or building.col_size_m
            h_s = building.story_heights[cm.story - 1]
            fc_mpa = max(cm.col_fc_eff_kpa or building.concrete_fc_kpa, 1000.0) / 1000.0
            sqrt_fc = math.sqrt(fc_mpa)
            ag_mm2 = (col_w * 1000.0) * (col_h * 1000.0)
            d_m = 0.88 * col_h
            m_vd = min(4.0, max(2.0, 0.5 * h_s / max(d_m, 1e-6)))
            vc_base_kn = (0.5 * sqrt_fc / m_vd) * 0.8 * ag_mm2 / 1000.0
            nu_denom_n = 0.5 * sqrt_fc * ag_mm2
            nu_cap_n = 0.70 * fc_mpa * ag_mm2
            cap0 = column_shear_capacity(
                fc_kpa=cm.col_fc_eff_kpa or building.concrete_fc_kpa,
                width_m=col_w,
                depth_m=col_h,
                height_m=h_s,
                axial_kn=0.0,
                fy_kpa=building.rebar_fy_kpa,
                tie_spacing_m=cm.tie_spacing_m,
                tie_diameter_mm=cm.tie_diameter_mm,
                tie_legs=cm.tie_legs,
                mu_demand=0.0,
                vf_kn=cm.vf_kn,
                v_steel_jacket_kn=cm.vsj_kn,
            )
            col_shear_precomp[cm.ele_tag] = (
                vc_base_kn,
                nu_denom_n,
                nu_cap_n,
                cap0["Vs_kn"],
                cm.vf_kn,
                cm.vsj_kn,
            )

        for s in range(1, n_stories + 1):
            cmeta_s = col_story_meta[s]
            col_dim_j = cmeta_s["col_dim"]
            fc_j_kpa = cmeta_s["fc_eff_kpa"]
            confined_j = bool(
                cmeta_s["jacketed"] or cmeta_s["frp_wrapped"] or cmeta_s["steel_jacketed"]
            )
            phi_j = 0.85 if confined_j else 0.75
            for ix, iy in ordered_active_nodes:
                xb = joint_x_beams.get((ix, iy, s), [])
                yb = joint_y_beams.get((ix, iy, s), [])
                for bt, _ in xb:
                    frame_force_tags.add(bt)
                for bt, _ in yb:
                    frame_force_tags.add(bt)
                pos = joint_position(ix, iy, active_grid_nodes)
                vn_j_kn = joint_shear_capacity(
                    fc_kpa=fc_j_kpa,
                    col_dim_m=col_dim_j,
                    beam_w_m=building.beam_w_m,
                    position=pos,
                    confined=confined_j,
                )
                c_bot = col_by_grid_story[(ix, iy, s)].ele_tag
                c_top = col_by_grid_story[(ix, iy, s + 1)].ele_tag if s < n_stories else None
                joint_trackers.append(
                    {
                        "joint_id": f"joint_s{s}_x{ix}_y{iy}",
                        "story": s,
                        "ix": ix,
                        "iy": iy,
                        "position": pos,
                        "confined": confined_j,
                        "x_beams": xb,
                        "y_beams": yb,
                        "col_bot": c_bot,
                        "col_top": c_top,
                        "vn_joint_kn": vn_j_kn,
                        "phi_vn_joint_kn": phi_j * vn_j_kn,
                        "max_vj_kn": 0.0,
                        "max_dcr": 0.0,
                    }
                )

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

        s_disp_start = 0 if (is_isolated or ssi_active) else 1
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
        if ssi_active:
            for fn_tag in footing_node_tags:
                d_ft = ops.nodeDisp(fn_tag)
                settle_mm = abs(min(0.0, float(d_ft[2]))) * 1000.0
                if settle_mm > peak_footing_settlement_mm:
                    peak_footing_settlement_mm = settle_mm
                rot_rad = math.hypot(float(d_ft[3]), float(d_ft[4]))
                if rot_rad > peak_footing_rotation_rad:
                    peak_footing_rotation_rad = rot_rad

        step_max_drift_pct = 0.0
        step_story_drift_pct: dict[int, float] = {}
        for s in range(1, n_stories + 1):
            h_s = building.story_heights[s - 1]
            dx_vals: list[float] = []
            dy_vals: list[float] = []
            for ix, iy in corner_grid:
                d_top = corner_disp[(ix, iy, s)]
                if s == 1 and not is_isolated and not ssi_active:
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

        # Evaluate member end demands / yielding + ASCE 41 column & joint shear every 2 steps
        if step_idx % 2 == 0 or step_idx == n_steps - 1:
            for rec_m in members:
                if rec_m.kind in ("isolator", "infill"):
                    continue
                if rec_m.kind in ("brace", "damper", "brb"):
                    def_val = ops.eleResponse(rec_m.ele_tag, "basicDeformation")
                    if not def_val:
                        def_val = ops.eleResponse(rec_m.ele_tag, "deformation")
                    strain = abs(float(def_val[0])) / rec_m.length_m if def_val else 0.0
                    ratio = strain / max(rec_m.eps_y, 1e-6)
                elif rec_m.kind == "shear_wall":
                    d_w1 = ops.eleResponse(rec_m.ele_tag, "basicDeformation")
                    d_w2 = ops.eleResponse(rec_m.ele_tag_2, "basicDeformation") if rec_m.ele_tag_2 else []
                    s1 = abs(float(d_w1[0])) / max(rec_m.length_m, 1e-6) if d_w1 else 0.0
                    s2 = abs(float(d_w2[0])) / max(rec_m.diag2_len_m, 1e-6) if d_w2 else 0.0
                    ratio = max(s1, s2) / max(rec_m.eps_y, 1e-6)
                else:
                    d1 = ops.eleResponse(rec_m.ele_tag, "section", 1, "deformation")
                    d3 = ops.eleResponse(rec_m.ele_tag, "section", 3, "deformation")
                    r1 = max(abs(d1[1]) / rec_m.phi_y_z, abs(d1[2]) / rec_m.phi_y_y)
                    r3 = max(abs(d3[1]) / rec_m.phi_y_z, abs(d3[2]) / rec_m.phi_y_y)
                    ratio = max(r1, r3)
                if ratio > rec_m.max_demand_ratio:
                    rec_m.max_demand_ratio = ratio

            if shear_checks_enabled and frame_force_tags and (
                step_idx % 6 == 0 or step_idx == n_steps - 1
            ):
                ef_map = {t: ops.eleForce(t) for t in frame_force_tags}
                for cm in col_records:
                    ef = ef_map[cm.ele_tag]
                    vu_kn = math.hypot(float(ef[0]), float(ef[1]))
                    nu_kn = max(0.0, float(ef[2]))
                    vc_base_kn, nu_denom_n, nu_cap_n, vs_kn, vf_kn, vsj_kn = col_shear_precomp[cm.ele_tag]
                    n_n = min(nu_kn * 1000.0, nu_cap_n)
                    vc_kn = vc_base_kn * math.sqrt(1.0 + n_n / nu_denom_n)
                    mu_cur = cm.max_demand_ratio
                    if mu_cur <= 2.0:
                        k_deg = 1.0
                    elif mu_cur >= 6.0:
                        k_deg = 0.7
                    else:
                        k_deg = 1.0 - 0.3 * (mu_cur - 2.0) / 4.0
                    phi_vn_kn = 0.75 * (k_deg * (vc_kn + vs_kn) + vf_kn + vsj_kn)
                    dcr_s = vu_kn / max(phi_vn_kn, 1e-6)
                    if dcr_s > cm.max_shear_dcr:
                        cm.max_shear_dcr = dcr_s
                        cm.max_shear_kn = vu_kn
                        cm.axial_at_max_shear_kn = nu_kn
                        cm.mu_at_max_shear = mu_cur

                for jnt in joint_trackers:
                    sum_my = abs(sum(float(ef_map[bt][mi]) for bt, mi in jnt["x_beams"]))
                    sum_mx = abs(sum(float(ef_map[bt][mi]) for bt, mi in jnt["y_beams"]))
                    ef_cb = ef_map[jnt["col_bot"]]
                    if jnt["col_top"] is not None:
                        ef_ct = ef_map[jnt["col_top"]]
                        vcx = 0.5 * (abs(float(ef_cb[0])) + abs(float(ef_ct[0])))
                        vcy = 0.5 * (abs(float(ef_cb[1])) + abs(float(ef_ct[1])))
                    else:
                        vcx = abs(float(ef_cb[0]))
                        vcy = abs(float(ef_cb[1]))
                    vj_x = max(0.0, sum_my / jd_beam - vcx)
                    vj_y = max(0.0, sum_mx / jd_beam - vcy)
                    vj_u = max(vj_x, vj_y)
                    dcr_j = vj_u / max(jnt["phi_vn_joint_kn"], 1e-6)
                    if dcr_j > jnt["max_dcr"]:
                        jnt["max_dcr"] = dcr_j
                        jnt["max_vj_kn"] = vj_u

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
                        continue
                    elif rec_m.kind == "column":
                        h_s = building.story_heights[rec_m.story - 1]
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        inst_drift = (math.hypot(dj[0] - di[0], dj[1] - di[1]) / h_s) * 100.0
                        yd_pct = 0.95
                        if rec_m.story == 1 and not (
                            rec_m.jacketed or rec_m.frp_wrapped or rec_m.steel_jacketed
                        ):
                            yd_pct *= max(0.55, building.soft_story_factor)
                        if rec_m.jacketed or rec_m.steel_jacketed or rec_m.frp_wrapped:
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
                    elif rec_m.kind in ("brace", "brb"):
                        ci = node_coords[rec_m.i_id]
                        cj = node_coords[rec_m.j_id]
                        di = disp_map[rec_m.i_id]
                        dj = disp_map[rec_m.j_id]
                        l_cur = math.dist(
                            (ci[0] + di[0], ci[1] + di[1], ci[2] + di[2]),
                            (cj[0] + dj[0], cj[1] + dj[1], cj[2] + dj[2]),
                        )
                        strain = abs(l_cur - rec_m.length_m) / max(rec_m.length_m, 1e-6)
                        dcr = strain / max(rec_m.eps_y, 0.001)
                    elif rec_m.kind in ("infill", "shear_wall"):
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
                        eps1 = abs(rec_m.length_m - l_cur_1) / max(rec_m.length_m, 1e-6)
                        eps2 = abs(rec_m.diag2_len_m - l_cur_2) / max(rec_m.diag2_len_m, 1e-6)
                        if rec_m.kind == "infill":
                            eps1 = max(0.0, (rec_m.length_m - l_cur_1) / max(rec_m.length_m, 1e-6))
                            eps2 = max(0.0, (rec_m.diag2_len_m - l_cur_2) / max(rec_m.diag2_len_m, 1e-6))
                            eps_ref = 0.0040 if rec_m.ferrocement_strengthened else 0.0020
                            dcr = max(eps1, eps2) / eps_ref
                            rec_m.max_demand_ratio = max(rec_m.max_demand_ratio, dcr)
                        else:
                            dcr = max(eps1, eps2) / max(rec_m.eps_y, 0.0025)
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

    # Aggregate ASCE 41-17 column shear & ACI 318-19 beam-column joint shear checks
    max_shear_dcr = 0.0
    max_joint_dcr = 0.0
    brittle_shear_failures: list[dict[str, Any]] = []
    joint_failures: list[dict[str, Any]] = []

    if shear_checks_enabled:
        for cm in col_records:
            if cm.max_shear_dcr > max_shear_dcr:
                max_shear_dcr = cm.max_shear_dcr
            if cm.max_shear_dcr > 1.0:
                cap_pk = column_shear_capacity(
                    fc_kpa=cm.col_fc_eff_kpa or building.concrete_fc_kpa,
                    width_m=cm.section_w_m or building.col_size_m,
                    depth_m=cm.section_h_m or building.col_size_m,
                    height_m=building.story_heights[cm.story - 1],
                    axial_kn=cm.axial_at_max_shear_kn,
                    fy_kpa=building.rebar_fy_kpa,
                    tie_spacing_m=cm.tie_spacing_m,
                    tie_diameter_mm=cm.tie_diameter_mm,
                    tie_legs=cm.tie_legs,
                    mu_demand=cm.mu_at_max_shear,
                    vf_kn=cm.vf_kn,
                    v_steel_jacket_kn=cm.vsj_kn,
                )
                brittle_shear_failures.append(
                    {
                        "elem_id": cm.elem_id,
                        "story": cm.story,
                        "ix": cm.grid_ix,
                        "iy": cm.grid_iy,
                        "vu_kn": round(cm.max_shear_kn, 2),
                        "vn_kn": round(cap_pk["Vn_kn"], 2),
                        "phi_vn_kn": round(cap_pk["phi_Vn_kn"], 2),
                        "vc_kn": round(cap_pk["Vc_kn"], 2),
                        "vs_kn": round(cap_pk["Vs_kn"], 2),
                        "vf_kn": round(cap_pk["Vf_kn"], 2),
                        "vsj_kn": round(cap_pk["Vsj_kn"], 2),
                        "k_factor": round(cap_pk["k"], 3),
                        "shear_dcr": round(cm.max_shear_dcr, 3),
                        "failure_mode": "brittle_column_shear",
                    }
                )
        brittle_shear_failures.sort(key=lambda item: item["shear_dcr"], reverse=True)

        for jnt in joint_trackers:
            if jnt["max_dcr"] > max_joint_dcr:
                max_joint_dcr = jnt["max_dcr"]
            if jnt["max_dcr"] > 1.0:
                joint_failures.append(
                    {
                        "joint_id": jnt["joint_id"],
                        "story": jnt["story"],
                        "ix": jnt["ix"],
                        "iy": jnt["iy"],
                        "position": jnt["position"],
                        "confined": jnt["confined"],
                        "vj_demand_kn": round(jnt["max_vj_kn"], 2),
                        "vn_joint_kn": round(jnt["vn_joint_kn"], 2),
                        "phi_vn_joint_kn": round(jnt["phi_vn_joint_kn"], 2),
                        "joint_dcr": round(jnt["max_dcr"], 3),
                        "failure_mode": "beam_column_joint_shear",
                    }
                )
        joint_failures.sort(key=lambda item: item["joint_dcr"], reverse=True)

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
    if shear_checks_enabled and (enforce_shear_limit or enable_brittle_failure_check):
        passes_code = passes_code and (max_shear_dcr <= 1.0) and (max_joint_dcr <= 1.0)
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
        if m.kind == "column" and shear_checks_enabled:
            entry["shear_dcr"] = round(m.max_shear_dcr, 3)
            if m.frp_wrapped:
                entry["frp_wrapped"] = True
            if m.steel_jacketed:
                entry["steel_jacketed"] = True
        if m.kind in ("infill", "shear_wall"):
            entry["k"] = m.k_id
            entry["l"] = m.l_id
            entry["axis"] = m.axis
            entry["bay_index"] = m.bay_index
            entry["grid_line"] = m.grid_line
            if m.kind == "infill":
                crushed = m.max_demand_ratio > 1.0
                if crushed:
                    crushed_infill_panels += 1
                entry["crushed"] = crushed
                if m.ferrocement_strengthened:
                    entry["ferrocement_strengthened"] = True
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

    # Bill of Quantities & Embodied Carbon (all original + 6 expanded retrofit technologies)
    total_steel_mass_kg = (
        steel_mass_kg + steel_jacket_kg + brb_steel_kg + shear_wall_rebar_kg
    )
    steel_carbon_kg = steel_mass_kg * STEEL_CARBON_KG_PER_KG
    jacket_cost_usd = jacket_concrete_m3 * JACKET_COST_USD_PER_M3
    jacket_carbon_kg = jacket_concrete_m3 * JACKET_CARBON_KG_PER_M3
    total_cost_usd = (
        steel_cost_usd
        + damper_cost_usd
        + jacket_cost_usd
        + isolator_cost_usd
        + frp_cost_usd
        + steel_jacket_cost_usd
        + shear_wall_cost_usd
        + brb_cost_usd
        + ferrocement_cost_usd
        + footing_cost_usd
    )
    total_carbon_kg = (
        steel_carbon_kg
        + damper_carbon_kg
        + jacket_carbon_kg
        + isolator_carbon_kg
        + frp_carbon_kg
        + steel_jacket_carbon_kg
        + shear_wall_carbon_kg
        + brb_carbon_kg
        + ferrocement_carbon_kg
        + footing_carbon_kg
    )

    boq = {
        "steel_kg": round(steel_mass_kg, 2),
        "steel_cost_usd": round(steel_cost_usd, 2),
        "damper_units": damper_count,
        "damper_cost_usd": round(damper_cost_usd, 2),
        "jacket_concrete_m3": round(jacket_concrete_m3, 3),
        "jacket_cost_usd": round(jacket_cost_usd, 2),
        "isolator_units": isolator_count,
        "isolator_cost_usd": round(isolator_cost_usd, 2),
        "frp_area_m2": round(frp_area_m2, 2),
        "frp_cost_usd": round(frp_cost_usd, 2),
        "steel_jacket_kg": round(steel_jacket_kg, 2),
        "steel_jacket_cost_usd": round(steel_jacket_cost_usd, 2),
        "shear_wall_concrete_m3": round(shear_wall_concrete_m3, 3),
        "shear_wall_rebar_kg": round(shear_wall_rebar_kg, 2),
        "shear_wall_cost_usd": round(shear_wall_cost_usd, 2),
        "brb_units": brb_units,
        "brb_steel_kg": round(brb_steel_kg, 2),
        "brb_cost_usd": round(brb_cost_usd, 2),
        "ferrocement_area_m2": round(ferrocement_area_m2, 2),
        "ferrocement_cost_usd": round(ferrocement_cost_usd, 2),
        "footing_concrete_m3": round(footing_concrete_m3, 3),
        "micropile_count": micropile_count,
        "footing_cost_usd": round(footing_cost_usd, 2),
        "total_cost_usd": round(total_cost_usd, 2),
        "embodied_carbon_kg_co2e": round(total_carbon_kg, 2),
    }

    if is_isolated and active_isolation is not None:
        t1_sec = max(t1_sec, active_isolation.target_period_s)

    if ssi_active and t1_fixed_sec > 1e-6:
        ssi_period_elongation_ratio = round(max(1.0, t1_sec / t1_fixed_sec), 4)
    else:
        ssi_period_elongation_ratio = 1.0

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
        retrofit_steel_mass_kg=round(total_steel_mass_kg, 2),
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
        shear_checks_enabled=shear_checks_enabled,
        max_shear_dcr=round(max_shear_dcr, 3),
        max_joint_dcr=round(max_joint_dcr, 3),
        brittle_shear_failures=brittle_shear_failures,
        joint_failures=joint_failures,
        ssi_enabled=ssi_active,
        ssi_period_elongation_ratio=ssi_period_elongation_ratio,
        peak_footing_rotation_rad=round(peak_footing_rotation_rad, 6),
        peak_footing_settlement_mm=round(peak_footing_settlement_mm, 3),
        telemetry={
            "nodes": static_nodes,
            "members": static_members,
            "frames": frames,
            "hysteresis": hysteresis,
            "modes": telemetry_modes,
            "active_cells": active_cells_telemetry,
            "footprint_shape": building.footprint_shape,
            "facade_style": building.facade_style,
            "frp_wraps": [f.model_dump() for f in frp_list],
            "steel_jackets": [sj.model_dump() for sj in steel_jacket_list],
            "shear_walls": [sw.model_dump() for sw in wall_list],
            "brbs": [b.model_dump() for b in brb_list],
            "ferrocement": [fc.model_dump() for fc in ferro_list],
            "footing_enlargements": [fe.model_dump() for fe in footing_list],
            "ssi_summary": {
                "enabled": ssi_active,
                "site_class": site_class,
                "T1_fixed_sec": round(t1_fixed_sec, 4) if ssi_active else round(t1_sec, 4),
                "T1_ssi_sec": round(t1_sec, 4),
                "period_elongation_ratio": ssi_period_elongation_ratio,
                "peak_footing_rotation_rad": round(peak_footing_rotation_rad, 6),
                "peak_footing_settlement_mm": round(peak_footing_settlement_mm, 3),
                "footing_width_m": round(b_foot_eff, 3),
                "footing_depth_m": round(d_foot_eff, 3),
                "micro_piles_per_footing": n_micropiles_per_col,
                "springs": {
                    k: round(float(v), 2)
                    for k, v in ssi_spring_params.items()
                    if isinstance(v, (int, float))
                },
            },
            "shear_joint_summary": {
                "enabled": shear_checks_enabled,
                "max_shear_dcr": round(max_shear_dcr, 3),
                "max_joint_dcr": round(max_joint_dcr, 3),
                "brittle_shear_failure_count": len(brittle_shear_failures),
                "joint_failure_count": len(joint_failures),
            },
        },
    )
