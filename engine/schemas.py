"""Pydantic v2 schemas for SeismicGuard structural models, multi-tech retrofits, ground motions, and results."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class BuildingSpec(BaseModel):
    """Parametric 3D reinforced concrete frame building specification (units: m, tonnes, kPa)."""

    id: str = Field(default="", description="Optional stable archetype identifier")
    name: str = Field(..., min_length=1, description="Human-readable building name")
    description: str = Field(
        ..., description="Engineering description and vulnerability context"
    )
    x_bays: list[float] = Field(
        ..., min_length=1, description="Bay widths along global X axis (m)"
    )
    y_bays: list[float] = Field(
        ..., min_length=1, description="Bay widths along global Y axis (m)"
    )
    story_heights: list[float] = Field(
        ..., min_length=1, description="Story heights from ground upward (m)"
    )
    col_size_m: float = Field(
        ..., gt=0.1, description="Square RC column width/depth (m)"
    )
    beam_w_m: float = Field(..., gt=0.1, description="RC beam web width (m)")
    beam_h_m: float = Field(..., gt=0.1, description="RC beam total depth (m)")
    soft_story_factor: float = Field(
        default=1.0,
        gt=0.05,
        le=2.0,
        description="Multiplier (<1.0 weakens ground-floor column stiffness and rebar for open-ground plazas)",
    )
    floor_mass_per_node_t: float = Field(
        ..., gt=0.0, description="Lumped seismic mass per upper floor node (tonnes)"
    )
    concrete_fc_kpa: float = Field(
        ..., gt=1000.0, description="Concrete compressive strength f'c (kPa)"
    )
    rebar_fy_kpa: float = Field(
        ..., gt=50000.0, description="Reinforcing steel yield strength fy (kPa)"
    )
    cell_mask: list[list[int]] | None = Field(
        default=None,
        description="Optional len(y_bays) x len(x_bays) plan occupancy mask (1=active cell, 0=void)",
    )
    footprint_shape: str = Field(
        default="Rect",
        description="Plan footprint archetype (Rect, L-Shape, U-Shape, T-Shape, Stepped, etc.)",
    )
    facade_style: str = Field(
        default="soft_story_plaza",
        description="Architectural facade style identifier",
    )
    origin_city_building_id: str | None = Field(
        default=None,
        description="Optional Tier 1 City Map building identifier",
    )
    origin_preset_id: str | None = Field(
        default=None,
        description="Optional Tier 1 City Map preset identifier",
    )


class BraceSpec(BaseModel):
    """Specification for a steel concentric bracing retrofit placed in a building bay."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    axis: Literal["X", "Y"] = Field(
        ..., description="In-plane orientation axis of the braced bay"
    )
    bay_index: int = Field(
        ..., ge=0, description="0-indexed bay index along the braced axis"
    )
    grid_line: int = Field(
        ..., ge=0, description="0-indexed frame grid line along the perpendicular axis"
    )
    pattern: Literal["X_BRACE", "DIAGONAL", "CHEVRON"] = Field(
        default="X_BRACE",
        description="Bracing configuration",
    )
    area_cm2: float = Field(
        default=25.0, gt=0.0, description="Cross-sectional area per brace member (cm^2)"
    )
    aisc_section: str | None = Field(
        default=None, description="Matched AISC steel profile name (e.g. 'HSS 125x125x8')"
    )


class DamperSpec(BaseModel):
    """Specification for a nonlinear/linear viscous fluid damper installed in a bay."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    axis: Literal["X", "Y"] = Field(..., description="In-plane orientation axis")
    bay_index: int = Field(
        ..., ge=0, description="0-indexed bay index along the damped axis"
    )
    grid_line: int = Field(
        ..., ge=0, description="0-indexed frame grid line along the perpendicular axis"
    )
    pattern: Literal["DIAGONAL", "CHEVRON"] = Field(
        default="DIAGONAL",
        description="Damper mounting configuration",
    )
    damping_coeff_kns_m: float = Field(
        default=650.0,
        gt=0.0,
        description="Viscous damping coefficient Cd (kN*s/m)",
    )
    alpha: float = Field(
        default=1.0,
        ge=0.5,
        le=1.0,
        description="Velocity exponent (0.5-1.0; default 1.0 for linear viscous stability)",
    )
    strut_stiffness_kn_m: float = Field(
        default=120000.0,
        gt=0.0,
        description="In-series steel mounting strut axial stiffness K (kN/m)",
    )


class ColumnJacketSpec(BaseModel):
    """Specification for RC column jacketing on all columns of a target story."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    added_thickness_m: float = Field(
        default=0.10,
        gt=0.0,
        le=0.5,
        description="Added concrete jacket thickness per face (m), enlarging column width and depth by 2*t",
    )
    concrete_fc_kpa: float = Field(
        default=32000.0,
        gt=1000.0,
        description="High-strength confined jacket concrete compressive strength f'c (kPa)",
    )
    rebar_ratio_boost: float = Field(
        default=1.5,
        ge=1.0,
        le=5.0,
        description="Multiplier on longitudinal column reinforcement area",
    )


class BaseIsolationSpec(BaseModel):
    """Specification for base isolation bearings beneath the superstructure."""

    enabled: bool = True
    bearing_type: Literal["LEAD_RUBBER", "FRICTION_PENDULUM"] = "LEAD_RUBBER"
    target_period_s: float = Field(default=2.2, ge=1.5, le=3.5)
    yield_strength_ratio: float = Field(default=0.06, ge=0.03, le=0.15)
    post_yield_stiffness_ratio: float = Field(default=0.10, ge=0.05, le=0.25)
    isolator_height_m: float = Field(default=0.35, gt=0.1, le=1.0)


class FRPWrapSpec(BaseModel):
    """Specification for CFRP/GFRP fiber-reinforced polymer column wrapping on a target story."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    layers: int = Field(default=2, ge=1, le=20, description="Number of FRP fabric plies/layers")
    fiber_type: Literal["CFRP", "GFRP"] = Field(
        default="CFRP", description="Fiber polymer composite type"
    )
    tensile_strength_mpa: float = Field(
        default=3800.0, gt=0.0, description="Ultimate tensile strength f_fu (MPa)"
    )
    elastic_modulus_gpa: float = Field(
        default=230.0, gt=0.0, description="Tensile elastic modulus E_f (GPa)"
    )
    thickness_mm: float = Field(
        default=0.167, gt=0.0, description="Nominal ply thickness per layer t_f (mm)"
    )


class SteelJacketSpec(BaseModel):
    """Specification for welded structural steel plate encasement jacketing on a story's columns."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    plate_thickness_mm: float = Field(
        default=8.0, gt=0.0, le=50.0, description="Structural steel plate thickness (mm)"
    )
    fy_mpa: float = Field(
        default=250.0, gt=0.0, description="Steel jacket yield strength f_y (MPa)"
    )


class ShearWallSpec(BaseModel):
    """Specification for a cast-in-place RC infill shear wall installed in a frame bay."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    axis: Literal["X", "Y"] = Field(
        ..., description="In-plane orientation axis of the infill RC shear wall"
    )
    bay_index: int = Field(
        ..., ge=0, description="0-indexed bay index along the wall axis"
    )
    grid_line: int = Field(
        ..., ge=0, description="0-indexed frame grid line along perpendicular axis"
    )
    thickness_m: float = Field(
        default=0.20, gt=0.05, le=1.0, description="RC infill wall thickness t_w (m)"
    )
    concrete_fc_kpa: float = Field(
        default=28000.0, gt=1000.0, description="Wall concrete compressive strength f'c (kPa)"
    )
    rebar_ratio: float = Field(
        default=0.005, gt=0.0, le=0.08, description="Web reinforcement ratio rho_v = rho_h"
    )


class BRBSpec(BaseModel):
    """Specification for a Buckling-Restrained Brace (BRB) with symmetric tension/compression yielding."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    axis: Literal["X", "Y"] = Field(..., description="In-plane orientation axis")
    bay_index: int = Field(
        ..., ge=0, description="0-indexed bay index along the braced axis"
    )
    grid_line: int = Field(
        ..., ge=0, description="0-indexed frame grid line along perpendicular axis"
    )
    pattern: Literal["DIAGONAL", "CHEVRON"] = Field(
        default="DIAGONAL", description="BRB configuration"
    )
    core_area_cm2: float = Field(
        default=20.0, gt=0.0, description="Yielding steel core cross-sectional area (cm^2)"
    )
    fy_mpa: float = Field(
        default=290.0, gt=0.0, description="Steel core yield strength f_ysc (MPa)"
    )


class FerrocementSpec(BaseModel):
    """Specification for double-sided welded wire mesh + high-strength mortar infill strengthening."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    mesh_layers: int = Field(
        default=2, ge=1, le=12, description="Wire mesh layers per face"
    )
    mortar_thickness_mm: float = Field(
        default=25.0, gt=5.0, le=100.0, description="Mortar jacket thickness per face (mm)"
    )
    mortar_fc_mpa: float = Field(
        default=30.0, gt=5.0, le=100.0, description="Mortar compressive strength f'm (MPa)"
    )


class FoundationEnlargementSpec(BaseModel):
    """Specification for RC pad footing enlargement and optional micropile underpinning."""

    footing_width_m: float = Field(
        default=2.4, gt=0.5, le=10.0, description="Enlarged square pad footing width B (m)"
    )
    footing_depth_m: float = Field(
        default=0.6, gt=0.2, le=3.0, description="Enlarged footing depth/thickness D (m)"
    )
    micro_piles: int = Field(
        default=0, ge=0, le=16, description="Number of micropiles per column footing"
    )


class RetrofitConstraints(BaseModel):
    """Architectural, budget, foundation, and performance constraints for retrofit optimization."""

    forbid_story1_braces: bool = Field(
        default=False,
        description="If True, prohibits diagonal/X/chevron steel braces on Story 1 (open ground floor)",
    )
    max_budget_usd: float | None = Field(default=None, gt=0.0)
    max_base_shear_ratio: float | None = Field(
        default=None,
        gt=0.0,
        description="Optional foundation shear cap relative to baseline peak base shear",
    )
    target_drift_pct: float = Field(
        default=2.0,
        gt=0.0,
        description="Target interstory drift limit % (2.0% Life Safety, 1.0% Immediate Occupancy)",
    )


class RetrofitPlan(BaseModel):
    """Combined multi-technology seismic retrofit plan."""

    braces: list[BraceSpec] = Field(default_factory=list)
    dampers: list[DamperSpec] = Field(default_factory=list)
    jackets: list[ColumnJacketSpec] = Field(default_factory=list)
    base_isolation: BaseIsolationSpec | None = None
    frp_wraps: list[FRPWrapSpec] = Field(default_factory=list)
    steel_jackets: list[SteelJacketSpec] = Field(default_factory=list)
    shear_walls: list[ShearWallSpec] = Field(default_factory=list)
    brbs: list[BRBSpec] = Field(default_factory=list)
    ferrocement: list[FerrocementSpec] = Field(default_factory=list)
    footing_enlargements: list[FoundationEnlargementSpec] = Field(default_factory=list)


class GroundMotionSpec(BaseModel):
    """Synthetic non-stationary seismic ground motion specification."""

    id: str = Field(..., min_length=1, description="Ground motion identifier")
    name: str = Field(
        ..., min_length=1, description="Display name of the seismic scenario"
    )
    pga_g: float = Field(..., gt=0.0, description="Peak ground acceleration in g")
    dt: float = Field(default=0.02, gt=0.0, description="Time step (s)")
    duration_s: float = Field(
        default=8.0, gt=0.0, description="Total record duration (s)"
    )
    dominant_freq_hz: float = Field(
        ..., gt=0.0, description="Dominant excitation frequency (Hz)"
    )
    seed: int = Field(..., description="Deterministic RNG seed")


class SimulationResult(BaseModel):
    """Complete nonlinear time-history simulation output, BOQ, and Three.js telemetry."""

    archetype_id: str
    ground_motion_id: str
    converged: bool
    convergence_recoveries: int = Field(ge=0)
    runtime_sec: float = Field(ge=0.0)
    T1_sec: float = Field(gt=0.0)
    code_limit_drift_pct: float = Field(default=2.0, gt=0.0)
    max_drift_pct: float = Field(ge=0.0)
    passes_code: bool
    story_drifts_pct: dict[int, float]
    max_ductility_ratio: float = Field(ge=0.0)
    plastic_hinge_elements: list[dict[str, Any]] = Field(default_factory=list)
    retrofit_steel_mass_kg: float = Field(default=0.0, ge=0.0)
    estimated_retrofit_cost_usd: float = Field(default=0.0, ge=0.0)
    excitation_angle_deg: float = Field(default=0.0)
    bidirectional: bool = Field(default=True)
    peak_base_shear_kn: float = Field(default=0.0, ge=0.0)
    story_drifts_x_pct: dict[int, float] = Field(default_factory=dict)
    story_drifts_y_pct: dict[int, float] = Field(default_factory=dict)
    max_torsion_ratio: float = Field(default=1.0, ge=0.0)
    torsional_irregularity: bool = Field(default=False)
    damper_count: int = Field(default=0, ge=0)
    jacket_concrete_m3: float = Field(default=0.0, ge=0.0)
    embodied_carbon_kg_co2e: float = Field(default=0.0, ge=0.0)
    boq: dict[str, Any] = Field(default_factory=dict)
    telemetry: dict[str, Any] = Field(default_factory=dict)
    site_class: str = Field(default="D")
    aftershock_enabled: bool = Field(default=False)
    mainshock_max_drift_pct: float = Field(default=0.0, ge=0.0)
    residual_drift_pct: float = Field(default=0.0, ge=0.0)
    aftershock_max_drift_pct: float = Field(default=0.0, ge=0.0)
    sa_at_T1_g: float = Field(default=0.0, ge=0.0)
    response_spectrum: dict[str, Any] = Field(default_factory=dict)
    modal_periods_s: list[float] = Field(default_factory=list)
    modal_summary: list[dict[str, Any]] = Field(default_factory=list)
    base_isolated: bool = False
    isolator_count: int = 0
    peak_isolator_disp_mm: float = 0.0
    isolation_shear_reduction_pct: float = 0.0
    code_audit: dict[str, Any] = Field(default_factory=dict)
    city_id: str | None = None
    risk_category: str = "II"
    bcp_hazard: dict[str, Any] = Field(default_factory=dict)
    masonry_infill_enabled: bool = False
    infill_panel_count: int = 0
    crushed_infill_panels: int = 0
    phasing_schedule: dict[str, Any] = Field(default_factory=dict)
    shear_checks_enabled: bool = True
    max_shear_dcr: float = Field(default=0.0, ge=0.0)
    max_joint_dcr: float = Field(default=0.0, ge=0.0)
    brittle_shear_failures: list[dict[str, Any]] = Field(default_factory=list)
    joint_failures: list[dict[str, Any]] = Field(default_factory=list)
    ssi_enabled: bool = False
    ssi_period_elongation_ratio: float = Field(default=1.0, gt=0.0)
    peak_footing_rotation_rad: float = Field(default=0.0, ge=0.0)
    peak_footing_settlement_mm: float = Field(default=0.0, ge=0.0)
