"""SeismicGuard structural simulation engine package."""

from engine.archetypes import (
    ARCHETYPES,
    GROUND_MOTIONS,
    generate_ground_motion,
    get_archetype,
    get_ground_motion,
)
from engine.ifc_exporter import export_retrofitted_ifc
from engine.ifc_generator import generate_sample_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.pdf_report import generate_engineering_dossier_pdf
from engine.schemas import (
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    GroundMotionSpec,
    RetrofitConstraints,
    RetrofitPlan,
    SimulationResult,
)
from engine.solver import add_steel_braces, add_viscous_dampers, run_simulation

__all__ = [
    "ARCHETYPES",
    "GROUND_MOTIONS",
    "BraceSpec",
    "BuildingSpec",
    "ColumnJacketSpec",
    "DamperSpec",
    "GroundMotionSpec",
    "RetrofitConstraints",
    "RetrofitPlan",
    "SimulationResult",
    "add_steel_braces",
    "add_viscous_dampers",
    "export_retrofitted_ifc",
    "generate_engineering_dossier_pdf",
    "generate_ground_motion",
    "generate_sample_ifc",
    "get_archetype",
    "get_ground_motion",
    "parse_ifc_to_building_spec",
    "run_simulation",
]
