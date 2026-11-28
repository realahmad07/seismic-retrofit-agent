import os
import ifcopenshell
import ifcopenshell.validate
from fastapi.testclient import TestClient

from app import app
from engine import (
    GROUND_MOTIONS,
    BuildingSpec,
    generate_ifc_from_spec,
    parse_ifc_to_building_spec,
    run_simulation,
)


def _validate_ifc(ifc_path: str) -> int:
    logger = ifcopenshell.validate.json_logger()
    model = ifcopenshell.open(ifc_path)
    ifcopenshell.validate.validate(model, logger)
    return len(logger.statements)


def test_generalized_ifc_round_trip():
    os.makedirs("exports", exist_ok=True)
    spec = BuildingSpec(
        id="test_custom_4f",
        name="Custom 4-Story 3x2 Bay Frame",
        description="Custom 4-story 3x2 bay RC frame with soft ground story",
        x_bays=[4.5, 4.5, 4.5],
        y_bays=[4.0, 4.0],
        story_heights=[4.0, 3.2, 3.2, 3.2],
        col_size_m=0.38,
        beam_w_m=0.30,
        beam_h_m=0.45,
        floor_mass_per_node_t=12.0,
        concrete_fc_kpa=24000.0,
        rebar_fy_kpa=415000.0,
        soft_story_factor=0.62,
    )
    out_path = generate_ifc_from_spec(spec, "exports/test_custom_4f.ifc")
    assert os.path.exists(out_path), f"Missing IFC file: {out_path}"

    err_count = _validate_ifc(out_path)
    assert err_count == 0, f"Expected 0 IFC validation errors, got {err_count}"

    parsed, _ = parse_ifc_to_building_spec(out_path)
    assert len(parsed.x_bays) == 3, f"Expected 3 x_bays, got {len(parsed.x_bays)}"
    assert len(parsed.y_bays) == 2, f"Expected 2 y_bays, got {len(parsed.y_bays)}"
    assert len(parsed.story_heights) == 4, f"Expected 4 story_heights, got {len(parsed.story_heights)}"
    assert parsed.soft_story_factor < 1.0, f"Expected soft_story_factor < 1.0, got {parsed.soft_story_factor}"
    print(
        f"[PASS] Generalized IFC4 round-trip: {len(parsed.story_heights)}F "
        f"{len(parsed.x_bays)}x{len(parsed.y_bays)} bays, "
        f"soft_story_factor={parsed.soft_story_factor:.2f}, validation_errors={err_count}"
    )


def test_vision_endpoints_and_e2e_physics():
    client = TestClient(app)

    # 1. Sample photo image
    res_img = client.get("/api/vision/sample-photo/image")
    assert res_img.status_code == 200, f"Expected 200, got {res_img.status_code}"
    assert res_img.headers.get("content-type", "").startswith("image/png"), (
        f"Expected image/png, got {res_img.headers.get('content-type')}"
    )

    # 2. Invalid upload returns HTTP 400
    res_bad = client.post(
        "/api/vision/analyze-photo",
        files={"file": ("not_an_image.png", b"hello world text bytes", "image/png")},
    )
    assert res_bad.status_code == 400, f"Expected 400 for invalid bytes, got {res_bad.status_code}"

    # 3. Sample photo analysis
    res_sample = client.post("/api/vision/sample-photo")
    assert res_sample.status_code == 200, f"Expected 200, got {res_sample.status_code}: {res_sample.text}"
    payload = res_sample.json()

    assert "building_spec" in payload and isinstance(payload["building_spec"], dict)
    assert "vision_analysis" in payload and isinstance(payload["vision_analysis"], dict)
    assert payload.get("ifc_validation_errors") == 0, (
        f"Expected ifc_validation_errors == 0, got {payload.get('ifc_validation_errors')}"
    )
    ifc_path = payload.get("ifc_path")
    assert ifc_path and os.path.exists(ifc_path), f"Missing vision IFC file: {ifc_path}"

    # 4. End-to-End Photo -> IFC4 -> OpenSeesPy Physics
    parsed_spec, _ = parse_ifc_to_building_spec(ifc_path)
    sim = run_simulation(
        parsed_spec,
        ground_motion=GROUND_MOTIONS["muzaffarabad_2005_z4"],
        site_class="E",
    )
    assert sim.converged is True, "Expected OpenSeesPy simulation to converge"
    assert sim.runtime_sec < 5.0, f"Expected runtime_sec < 5.0, got {sim.runtime_sec:.2f}s"

    vulns = payload["vision_analysis"].get("vulnerabilities", [])
    print(
        f"[PASS] Vision -> IFC4 -> OpenSeesPy E2E:\n"
        f"  vision_mode={payload.get('vision_mode')}, ifc_validation_errors={payload.get('ifc_validation_errors')}\n"
        f"  vulnerabilities={vulns}\n"
        f"  T1={sim.T1_sec:.3f}s, peak_drift={sim.max_drift_pct:.3f}%, runtime={sim.runtime_sec:.2f}s"
    )


if __name__ == "__main__":
    test_generalized_ifc_round_trip()
    test_vision_endpoints_and_e2e_physics()
    print("ALL STEP 9B TESTS PASSED")
