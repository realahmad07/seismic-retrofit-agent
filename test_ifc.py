"""Step 3 Verification: Generate IFC4 plaza model, parse to BuildingSpec, and run OpenSeesPy simulation."""

import json
from pathlib import Path

from engine.archetypes import muzaffarabad_2005_z4
from engine.ifc_generator import generate_sample_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.solver import run_simulation


def main() -> None:
    sample_path = Path("samples/lahore_plaza_3f.ifc")
    if not sample_path.is_file():
        generate_sample_ifc(str(sample_path))

    # Generate into gitignored exports/ so running tests does not mutate tracked sample GUIDs
    ifc_path = generate_sample_ifc("exports/lahore_plaza_3f_test.ifc")
    print(f"Generated IFC4 model: {ifc_path}")

    building_spec, metadata = parse_ifc_to_building_spec(ifc_path)

    print("\n--- Extracted IFC Metadata ---")
    print(json.dumps(metadata, indent=2))

    print("\n--- Parsed BuildingSpec ---")
    print(building_spec.model_dump_json(indent=2))

    result = run_simulation(building_spec, muzaffarabad_2005_z4, braces=None)

    print(
        "\n--- OpenSeesPy Simulation Summary (Unretrofitted @ muzaffarabad_2005_z4) ---"
    )
    print(
        f"  Converged     : {result.converged} (recoveries={result.convergence_recoveries})"
    )
    print(f"  T1            : {result.T1_sec:.4f} s")
    print(
        f"  Max Drift     : {result.max_drift_pct:.2f}% (BCP-2021 limit: {result.code_limit_drift_pct:.2f}%)"
    )
    print(f"  Story Drifts  : {result.story_drifts_pct}")
    print(f"  Passes Code   : {result.passes_code}")
    print(f"  Runtime       : {result.runtime_sec:.3f} s")

    assert (
        len(building_spec.x_bays) == 2
    ), f"Expected 2 X bays, got {building_spec.x_bays}"
    assert (
        len(building_spec.y_bays) == 1
    ), f"Expected 1 Y bay, got {building_spec.y_bays}"
    assert (
        len(building_spec.story_heights) == 3
    ), f"Expected 3 stories, got {building_spec.story_heights}"
    assert (
        building_spec.soft_story_factor < 1.0
    ), f"Expected detected soft_story_factor < 1.0, got {building_spec.soft_story_factor}"
    assert result.converged is True, "OpenSeesPy simulation failed to converge"
    assert (
        result.passes_code is False
    ), f"Expected unretrofitted plaza to fail BCP-2021, got {result.max_drift_pct}%"
    assert (
        result.runtime_sec < 5.0
    ), f"Expected runtime < 5.0s, got {result.runtime_sec}s"
    print("\nALL IFC INGESTION & SIMULATION ASSERTIONS PASSED")


if __name__ == "__main__":
    main()
