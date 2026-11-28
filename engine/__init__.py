"""SeismicGuard structural simulation engine package."""

from engine.archetypes import (
    ARCHETYPES,
    GROUND_MOTIONS,
    generate_ground_motion,
    get_archetype,
    get_ground_motion,
)
from engine.ifc_generator import generate_sample_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.schemas import BraceSpec, BuildingSpec, GroundMotionSpec, SimulationResult
from engine.solver import add_steel_braces, run_simulation

__all__ = [
    "ARCHETYPES",
    "GROUND_MOTIONS",
    "BraceSpec",
    "BuildingSpec",
    "GroundMotionSpec",
    "SimulationResult",
    "add_steel_braces",
    "generate_ground_motion",
    "generate_sample_ifc",
    "get_archetype",
    "get_ground_motion",
    "parse_ifc_to_building_spec",
    "run_simulation",
]
