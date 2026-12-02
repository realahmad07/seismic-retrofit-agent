"""SeismicGuard structural simulation engine package."""

from engine.archetypes import (
    ARCHETYPES,
    GROUND_MOTIONS,
    generate_ground_motion,
    get_archetype,
    get_ground_motion,
)
from engine.bcp_hazard import (
    PAKISTAN_CITIES,
    RISK_CATEGORIES,
    compute_bcp2021_hazard,
)
from engine.city_map import (
    CITY_MAP_PRESETS,
    building_footprint_to_spec,
    evaluate_city_triage,
    fetch_osm_neighborhood,
    get_city_map_preset,
    list_city_map_presets,
)
from engine.fragility import run_parallel_fragility_analysis
from engine.pushover import run_comparative_pushover, run_pushover_analysis
from engine.ifc_exporter import export_retrofitted_ifc
from engine.ifc_generator import generate_ifc_from_spec, generate_sample_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.vision_twin import analyze_building_photo
from engine.pdf_report import generate_engineering_dossier_pdf
from engine.phasing import compute_construction_phasing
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
    "CITY_MAP_PRESETS",
    "GROUND_MOTIONS",
    "PAKISTAN_CITIES",
    "RISK_CATEGORIES",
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
    "analyze_building_photo",
    "building_footprint_to_spec",
    "compute_bcp2021_hazard",
    "compute_construction_phasing",
    "evaluate_city_triage",
    "export_retrofitted_ifc",
    "fetch_osm_neighborhood",
    "generate_engineering_dossier_pdf",
    "generate_ground_motion",
    "generate_ifc_from_spec",
    "generate_sample_ifc",
    "get_archetype",
    "get_city_map_preset",
    "get_ground_motion",
    "list_city_map_presets",
    "parse_ifc_to_building_spec",
    "run_comparative_pushover",
    "run_parallel_fragility_analysis",
    "run_pushover_analysis",
    "run_simulation",
]
