"""Pydantic v2 schemas for SeismicGuard structural models, retrofits, ground motions, and results."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class BuildingSpec(BaseModel):
    """Parametric 3D reinforced concrete frame building specification (units: m, tonnes, kPa)."""

    id: str = Field(default="", description="Optional stable archetype identifier")
    name: str = Field(..., min_length=1, description="Human-readable building name")
    description: str = Field(..., description="Engineering description and vulnerability context")
    x_bays: list[float] = Field(..., min_length=1, description="Bay widths along global X axis (m)")
    y_bays: list[float] = Field(..., min_length=1, description="Bay widths along global Y axis (m)")
    story_heights: list[float] = Field(..., min_length=1, description="Story heights from ground upward (m)")
    col_size_m: float = Field(..., gt=0.1, description="Square RC column width/depth (m)")
    beam_w_m: float = Field(..., gt=0.1, description="RC beam web width (m)")
    beam_h_m: float = Field(..., gt=0.1, description="RC beam total depth (m)")
    soft_story_factor: float = Field(
        default=1.0,
        gt=0.05,
        le=2.0,
        description="Multiplier (<1.0 weakens ground-floor column stiffness and rebar for open-ground plazas)",
    )
    floor_mass_per_node_t: float = Field(..., gt=0.0, description="Lumped seismic mass per upper floor node (tonnes)")
    concrete_fc_kpa: float = Field(..., gt=1000.0, description="Concrete compressive strength f'c (kPa)")
    rebar_fy_kpa: float = Field(..., gt=50000.0, description="Reinforcing steel yield strength fy (kPa)")


class BraceSpec(BaseModel):
    """Specification for a steel concentric bracing retrofit placed in a building bay."""

    story: int = Field(..., ge=1, description="1-indexed target story")
    axis: Literal["X", "Y"] = Field(..., description="In-plane orientation axis of the braced bay")
    bay_index: int = Field(..., ge=0, description="0-indexed bay index along the braced axis")
    grid_line: int = Field(..., ge=0, description="0-indexed frame grid line along the perpendicular axis")
    pattern: Literal["X_BRACE", "DIAGONAL", "CHEVRON"] = Field(
        default="X_BRACE",
        description="Bracing configuration",
    )
    area_cm2: float = Field(default=25.0, gt=0.0, description="Cross-sectional area per brace member (cm^2)")


class GroundMotionSpec(BaseModel):
    """Synthetic non-stationary seismic ground motion specification."""

    id: str = Field(..., min_length=1, description="Ground motion identifier")
    name: str = Field(..., min_length=1, description="Display name of the seismic scenario")
    pga_g: float = Field(..., gt=0.0, description="Peak ground acceleration in g")
    dt: float = Field(default=0.02, gt=0.0, description="Time step (s)")
    duration_s: float = Field(default=8.0, gt=0.0, description="Total record duration (s)")
    dominant_freq_hz: float = Field(..., gt=0.0, description="Dominant excitation frequency (Hz)")
    seed: int = Field(..., description="Deterministic RNG seed")


class SimulationResult(BaseModel):
    """Complete nonlinear time-history simulation output and Three.js telemetry."""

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
    telemetry: dict[str, Any] = Field(default_factory=dict)
