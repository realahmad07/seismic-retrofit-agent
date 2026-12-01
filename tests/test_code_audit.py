"""Unit tests for AISC steel_catalog and engineering code_audit."""

from __future__ import annotations

from engine.code_audit import STATUS_NOTICE, compute_code_audit
from engine.schemas import BraceSpec, BuildingSpec, ColumnJacketSpec
from engine.steel_catalog import match_aisc_section


def test_match_aisc_section_selects_profile_and_computes_buckling() -> None:
    res = match_aisc_section(area_cm2=25.0, length_m=5.0)
    assert res["profile"] == "HSS 125x125x8"
    assert res["area_cm2"] == 36.6
    assert res["kl_r"] > 0.0
    assert res["p_cr_kn"] > 0.0
    assert res["slenderness_ok"] is True


def test_match_aisc_section_slenderness_fail_for_long_member() -> None:
    res = match_aisc_section(area_cm2=20.0, length_m=10.0)
    assert res["profile"] == "HSS 100x100x6"
    assert res["kl_r"] > 200.0
    assert res["slenderness_ok"] is False


def test_compute_code_audit_fields_and_determinism() -> None:
    building = BuildingSpec(
        id="test-bldg",
        name="Test Building",
        description="3-story test frame",
        stories=3,
        x_bays=[4.5, 4.5],
        y_bays=[4.5, 4.5],
        story_heights=[3.2, 3.2, 3.2],
        col_size_m=0.40,
        beam_w_m=0.30,
        beam_h_m=0.45,
        floor_mass_per_node_t=12.0,
        concrete_fc_kpa=25000.0,
        rebar_fy_kpa=415000.0,
    )
    braces = [BraceSpec(story=1, axis="X", bay_index=0, grid_line=0, area_cm2=25.0)]
    jackets = [ColumnJacketSpec(story=1, col_index=0, thickness_mm=75.0)]

    audit1 = compute_code_audit(
        building=building,
        braces=braces,
        jackets=jackets,
        base_isolation=None,
        peak_base_shear_kn=450.0,
        peak_footing_uplift_kn=12.5,
        max_drift_pct=1.1,
        record_members=[],
    )
    audit2 = compute_code_audit(
        building=building,
        braces=braces,
        jackets=jackets,
        base_isolation=None,
        peak_base_shear_kn=450.0,
        peak_footing_uplift_kn=12.5,
        max_drift_pct=1.1,
        record_members=[],
    )

    assert audit1["audit_hash"] == audit2["audit_hash"]
    assert len(audit1["audit_hash"]) == 16
    assert audit1["status_notice"] == STATUS_NOTICE
    assert audit1["uplift_warning"] is True
    assert audit1["peak_footing_uplift_kn"] == 12.5
    assert "scwb_ratio" in audit1 and isinstance(audit1["scwb_ok"], bool)
    assert "max_axial_ratio" in audit1 and isinstance(audit1["axial_ok"], bool)
    assert "max_shear_dcr" in audit1 and isinstance(audit1["shear_ok"], bool)
    assert len(audit1["brace_profiles"]) == 1
    assert audit1["brace_profiles"][0]["profile"] == "HSS 125x125x8"
