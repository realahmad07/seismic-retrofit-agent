"""Deterministic unit and OpenSeesPy physics tests for Features #1 (Shear/Joint), #4 (SSI), and #9 (Expanded Retrofits)."""

from __future__ import annotations

import math

import pytest

from engine.archetypes import (
    kashmir_masonry_2f,
    lahore_soft_story_3f,
    muzaffarabad_2005_z4,
)
from engine.schemas import (
    BRBSpec,
    BuildingSpec,
    ColumnJacketSpec,
    FRPWrapSpec,
    FerrocementSpec,
    FoundationEnlargementSpec,
    RetrofitPlan,
    ShearWallSpec,
    SteelJacketSpec,
)
from engine.shear_joint import (
    column_shear_capacity,
    ductility_degradation_k,
    frp_shear_contribution_kn,
    joint_shear_capacity,
    lam_teng_frp_confinement,
    steel_jacket_confinement,
    steel_jacket_shear_kn,
)
from engine.solver import run_simulation
from engine.ssi import auto_footing_width_m, gazetas_footing_springs


# ---------------------------------------------------------------------------
# 1. Unit tests for ASCE 41-17 / ACI 318-19 / ACI 440.2R shear & joint models
# ---------------------------------------------------------------------------
def test_column_shear_and_joint_capacity_equations() -> None:
    # Ductility degradation factor k(mu): 1.0 for mu <= 2, linear to 0.7 for mu >= 6
    assert math.isclose(ductility_degradation_k(1.0), 1.0)
    assert math.isclose(ductility_degradation_k(2.0), 1.0)
    assert math.isclose(ductility_degradation_k(4.0), 0.85)
    assert math.isclose(ductility_degradation_k(6.0), 0.7)
    assert math.isclose(ductility_degradation_k(9.0), 0.7)

    # Axial compression boosts Vc; ductility degrades Vn; seismic ties boost Vs
    cap_zero_p = column_shear_capacity(
        fc_kpa=21000.0, width_m=0.40, depth_m=0.40, height_m=3.5, axial_kn=0.0, mu_demand=1.0
    )
    cap_comp = column_shear_capacity(
        fc_kpa=21000.0, width_m=0.40, depth_m=0.40, height_m=3.5, axial_kn=400.0, mu_demand=1.0
    )
    cap_duct = column_shear_capacity(
        fc_kpa=21000.0, width_m=0.40, depth_m=0.40, height_m=3.5, axial_kn=400.0, mu_demand=5.0
    )
    cap_tight_ties = column_shear_capacity(
        fc_kpa=21000.0,
        width_m=0.40,
        depth_m=0.40,
        height_m=3.5,
        axial_kn=400.0,
        tie_spacing_m=0.10,
        tie_diameter_mm=10.0,
        tie_legs=4,
        mu_demand=1.0,
    )
    assert cap_comp["Vc_kn"] > cap_zero_p["Vc_kn"] > 0.0
    assert cap_duct["Vn_kn"] < cap_comp["Vn_kn"]
    assert cap_tight_ties["Vs_kn"] > cap_comp["Vs_kn"]
    assert math.isclose(cap_comp["phi_Vn_kn"], 0.75 * cap_comp["Vn_kn"], rel_tol=1e-6)

    # FRP Lam-Teng confinement & ACI 440.2R shear contribution
    conf = lam_teng_frp_confinement(
        fc_mpa=21.0, dim_m=0.42, layers=3, thickness_mm=0.167, modulus_gpa=230.0, strength_mpa=3800.0
    )
    assert conf["fcc_mpa"] > 21.0
    assert conf["ecu_ratio"] > 1.5
    vf = frp_shear_contribution_kn(
        layers=3, thickness_mm=0.167, modulus_gpa=230.0, d_m=0.88 * 0.42, strength_mpa=3800.0
    )
    assert vf > 100.0

    # Steel jacket confinement & shear contribution
    sj_conf = steel_jacket_confinement(fc_mpa=21.0, dim_m=0.42, plate_t_mm=8.0, fy_mpa=250.0)
    assert sj_conf["fcc_mpa"] > 21.0
    vsj = steel_jacket_shear_kn(plate_t_mm=8.0, fy_mpa=250.0, dim_m=0.42)
    assert vsj > 500.0

    # Joint shear capacity ordering: interior > edge > corner, confined > unconfined
    vn_int = joint_shear_capacity(21000.0, 0.42, 0.30, position="interior", confined=True)
    vn_edge = joint_shear_capacity(21000.0, 0.42, 0.30, position="edge", confined=True)
    vn_cor = joint_shear_capacity(21000.0, 0.42, 0.30, position="corner", confined=True)
    vn_int_unconf = joint_shear_capacity(21000.0, 0.42, 0.30, position="interior", confined=False)
    assert vn_int > vn_edge > vn_cor > 0.0
    assert vn_int > vn_int_unconf


# ---------------------------------------------------------------------------
# 2. Unit tests for Gazetas (1991) / NIST GCR 12-917 SSI springs
# ---------------------------------------------------------------------------
def test_gazetas_ssi_springs_ordering_and_enlargement() -> None:
    s_b = gazetas_footing_springs("B", footing_width_m=1.8, embedment_m=0.5)
    s_c = gazetas_footing_springs("C", footing_width_m=1.8, embedment_m=0.5)
    s_d = gazetas_footing_springs("D", footing_width_m=1.8, embedment_m=0.5)
    s_e = gazetas_footing_springs("E", footing_width_m=1.8, embedment_m=0.5)

    assert (s_b["Vs_mps"], s_c["Vs_mps"], s_d["Vs_mps"], s_e["Vs_mps"]) == (900.0, 500.0, 250.0, 140.0)
    for key in ("Kx", "Ky", "Kz", "Krx", "Kry", "Ktz", "Cx", "Cz"):
        assert s_b[key] > s_c[key] > s_d[key] > s_e[key] > 0.0

    # Square footing symmetry
    assert math.isclose(s_d["Kx"], s_d["Ky"], rel_tol=1e-9)
    assert math.isclose(s_d["Krx"], s_d["Kry"], rel_tol=1e-9)

    # Enlarged footing + micropiles boosts stiffness and bearing capacity
    s_enlarged = gazetas_footing_springs("E", footing_width_m=3.0, embedment_m=0.8, micro_piles=4)
    for key in ("Kx", "Kz", "Krx", "Kry", "bearing_capacity_kpa"):
        assert s_enlarged[key] > s_e[key]

    assert auto_footing_width_m(500.0, "E") > auto_footing_width_m(500.0, "B")


# ---------------------------------------------------------------------------
# 3. OpenSeesPy Column Shear & Joint Failure Detection + Enforcement
# ---------------------------------------------------------------------------
def test_openseespy_column_shear_and_joint_dcr_enforcement() -> None:
    gm = muzaffarabad_2005_z4

    # Unretrofitted soft-story building triggers brittle column shear & joint failures
    base = run_simulation(lahore_soft_story_3f, gm, shear_checks_enabled=True)
    assert base.converged is True
    assert base.shear_checks_enabled is True
    assert base.max_shear_dcr > 1.0
    assert len(base.brittle_shear_failures) > 0
    assert base.max_joint_dcr > 1.0
    assert len(base.joint_failures) > 0
    assert base.telemetry["shear_joint_summary"]["brittle_shear_failure_count"] == len(
        base.brittle_shear_failures
    )

    # Disabling shear checks returns zeroed shear/joint failure lists
    no_chk = run_simulation(lahore_soft_story_3f, gm, shear_checks_enabled=False)
    assert no_chk.max_shear_dcr == 0.0
    assert no_chk.max_joint_dcr == 0.0
    assert no_chk.brittle_shear_failures == []
    assert no_chk.joint_failures == []

    # Captive short-story frame: passes drift limit (<= 2.0%), but FAILS when enforce_shear_limit=True
    short_col_bldg = BuildingSpec(
        id="short_col_test",
        name="Short-Column Captive Frame",
        description="Low-height stiff ground story prone to brittle column shear failure",
        x_bays=[4.5],
        y_bays=[4.5],
        story_heights=[1.7, 3.0],
        col_size_m=0.35,
        beam_w_m=0.30,
        beam_h_m=0.50,
        soft_story_factor=1.0,
        floor_mass_per_node_t=16.0,
        concrete_fc_kpa=18000.0,
        rebar_fy_kpa=415000.0,
    )
    sc_drift_only = run_simulation(short_col_bldg, gm, enforce_shear_limit=False)
    sc_enforced = run_simulation(short_col_bldg, gm, enforce_shear_limit=True)
    assert sc_enforced.converged is True
    assert sc_enforced.max_shear_dcr > 1.0
    assert sc_drift_only.max_drift_pct <= 2.0
    assert sc_drift_only.passes_code is True
    assert sc_enforced.passes_code is False

    # Full-height RC column jacketing eliminates both column shear and joint shear failures
    rcj_all = run_simulation(
        lahore_soft_story_3f,
        gm,
        retrofit_plan=RetrofitPlan(
            jackets=[ColumnJacketSpec(story=s, added_thickness_m=0.10) for s in (1, 2, 3)]
        ),
        enforce_shear_limit=True,
    )
    assert rcj_all.converged is True
    assert rcj_all.max_shear_dcr < 1.0
    assert rcj_all.max_joint_dcr < 1.0
    assert rcj_all.brittle_shear_failures == []
    assert rcj_all.joint_failures == []
    assert rcj_all.passes_code is True


# ---------------------------------------------------------------------------
# 4. OpenSeesPy Soil-Structure Interaction (Site B vs D vs E) + Footing Enlargement
# ---------------------------------------------------------------------------
def test_openseespy_ssi_period_elongation_and_footing_enlargement() -> None:
    gm = muzaffarabad_2005_z4

    fixed_d = run_simulation(lahore_soft_story_3f, gm, site_class="D", ssi_enabled=False)
    assert fixed_d.ssi_enabled is False
    assert fixed_d.ssi_period_elongation_ratio == 1.0
    assert fixed_d.peak_footing_rotation_rad == 0.0
    assert fixed_d.peak_footing_settlement_mm == 0.0

    ssi_b = run_simulation(lahore_soft_story_3f, gm, site_class="B", ssi_enabled=True)
    ssi_d = run_simulation(lahore_soft_story_3f, gm, site_class="D", ssi_enabled=True)
    ssi_e = run_simulation(lahore_soft_story_3f, gm, site_class="E", ssi_enabled=True)

    for res in (ssi_b, ssi_d, ssi_e):
        assert res.converged is True
        assert res.ssi_enabled is True
        assert res.ssi_period_elongation_ratio > 1.0
        assert res.peak_footing_rotation_rad > 0.0
        assert res.peak_footing_settlement_mm > 0.0

    # Softer soils cause progressively larger period elongation, rocking, and settlement
    assert ssi_e.ssi_period_elongation_ratio > ssi_d.ssi_period_elongation_ratio > ssi_b.ssi_period_elongation_ratio
    assert ssi_e.T1_sec > ssi_d.T1_sec > ssi_b.T1_sec > fixed_d.T1_sec
    assert ssi_e.peak_footing_settlement_mm > ssi_d.peak_footing_settlement_mm > ssi_b.peak_footing_settlement_mm
    assert ssi_e.peak_footing_rotation_rad > ssi_b.peak_footing_rotation_rad

    # Foundation enlargement + micropiles auto-enables SSI and reduces rocking & settlement on Site E
    enlarged_e = run_simulation(
        lahore_soft_story_3f,
        gm,
        site_class="E",
        retrofit_plan=RetrofitPlan(
            footing_enlargements=[
                FoundationEnlargementSpec(footing_width_m=3.2, footing_depth_m=0.8, micro_piles=4)
            ]
        ),
    )
    assert enlarged_e.converged is True
    assert enlarged_e.ssi_enabled is True
    assert enlarged_e.peak_footing_rotation_rad < 0.4 * ssi_e.peak_footing_rotation_rad
    assert enlarged_e.peak_footing_settlement_mm < 0.4 * ssi_e.peak_footing_settlement_mm
    assert enlarged_e.ssi_period_elongation_ratio < ssi_e.ssi_period_elongation_ratio
    assert enlarged_e.boq["footing_concrete_m3"] > 0.0
    assert enlarged_e.boq["micropile_count"] == 4 * 6
    assert enlarged_e.estimated_retrofit_cost_usd > 0.0
    assert len(enlarged_e.telemetry["footing_enlargements"]) == 1

    # Verify frontend convenience payload {"story": 1} validates cleanly using defaults
    fe_default = FoundationEnlargementSpec.model_validate({"story": 1})
    assert fe_default.footing_width_m == 2.4
    assert fe_default.footing_depth_m == 0.6
    assert fe_default.micro_piles == 0


# ---------------------------------------------------------------------------
# 5. OpenSeesPy Physics Tests for All 6 Expanded Retrofit Technologies
# ---------------------------------------------------------------------------
def test_expanded_retrofit_catalog_all_six_technologies() -> None:
    gm = muzaffarabad_2005_z4
    base = run_simulation(lahore_soft_story_3f, gm)
    assert base.converged is True
    assert base.max_drift_pct > 2.5

    # 1) FRPWrapSpec (CFRP all stories -> reduces BOTH drift AND column shear DCR < 1.0)
    frp_res = run_simulation(
        lahore_soft_story_3f,
        gm,
        retrofit_plan=RetrofitPlan(
            frp_wraps=[FRPWrapSpec(story=s, layers=3, fiber_type="CFRP") for s in (1, 2, 3)]
        ),
    )
    assert frp_res.converged is True
    assert frp_res.max_drift_pct < base.max_drift_pct
    assert frp_res.max_shear_dcr < 1.0
    assert frp_res.max_shear_dcr < base.max_shear_dcr
    assert frp_res.boq["frp_area_m2"] > 0.0
    assert frp_res.boq["frp_cost_usd"] > 0.0
    assert len(frp_res.telemetry["frp_wraps"]) == 3

    # 2) SteelJacketSpec (8mm plates Stories 1-3 -> reduces drift <= 2.0% AND shear DCR < 0.5)
    sj_res = run_simulation(
        lahore_soft_story_3f,
        gm,
        retrofit_plan=RetrofitPlan(
            steel_jackets=[SteelJacketSpec(story=s, plate_thickness_mm=8.0, fy_mpa=250.0) for s in (1, 2, 3)]
        ),
    )
    assert sj_res.converged is True
    assert sj_res.max_drift_pct < base.max_drift_pct
    assert sj_res.max_drift_pct <= 2.0
    assert sj_res.max_shear_dcr < 0.5
    assert sj_res.boq["steel_jacket_kg"] > 0.0
    assert sj_res.retrofit_steel_mass_kg > 0.0
    assert len(sj_res.telemetry["steel_jackets"]) == 3

    # 3) ShearWallSpec (RC infill walls on Story 1 perimeter X bays -> reduces drift <= 2.0%)
    sw_res = run_simulation(
        lahore_soft_story_3f,
        gm,
        retrofit_plan=RetrofitPlan(
            shear_walls=[
                ShearWallSpec(story=1, axis="X", bay_index=0, grid_line=0, thickness_m=0.20),
                ShearWallSpec(story=1, axis="X", bay_index=0, grid_line=1, thickness_m=0.20),
            ]
        ),
    )
    assert sw_res.converged is True
    assert sw_res.max_drift_pct < 0.5 * base.max_drift_pct
    assert sw_res.max_drift_pct <= 2.0
    assert sw_res.boq["shear_wall_concrete_m3"] > 0.0
    assert sw_res.boq["shear_wall_rebar_kg"] > 0.0
    assert any(m["kind"] == "shear_wall" for m in sw_res.telemetry["members"])
    assert len(sw_res.telemetry["shear_walls"]) == 2

    # 4) BRBSpec (both DIAGONAL and CHEVRON patterns -> reduces drift <= 2.0%)
    brb_res = run_simulation(
        lahore_soft_story_3f,
        gm,
        retrofit_plan=RetrofitPlan(
            brbs=[
                BRBSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="CHEVRON", core_area_cm2=25.0),
                BRBSpec(story=1, axis="X", bay_index=0, grid_line=1, pattern="DIAGONAL", core_area_cm2=25.0),
            ]
        ),
    )
    assert brb_res.converged is True
    assert brb_res.max_drift_pct < 0.7 * base.max_drift_pct
    assert brb_res.max_drift_pct <= 2.0
    assert brb_res.boq["brb_units"] == 3  # 2 chevron legs + 1 diagonal
    assert brb_res.boq["brb_steel_kg"] > 0.0
    assert any(m["kind"] == "brb" for m in brb_res.telemetry["members"])
    assert len(brb_res.telemetry["brbs"]) == 2

    # 5) FerrocementSpec (standalone Story 1 AND strengthening masonry_infill=True on kashmir_masonry_2f)
    fc_res = run_simulation(
        lahore_soft_story_3f,
        gm,
        retrofit_plan=RetrofitPlan(
            ferrocement=[FerrocementSpec(story=1, mesh_layers=2, mortar_thickness_mm=25.0, mortar_fc_mpa=30.0)]
        ),
    )
    assert fc_res.converged is True
    assert fc_res.max_drift_pct < 0.5 * base.max_drift_pct
    assert fc_res.boq["ferrocement_area_m2"] > 0.0
    assert fc_res.boq["ferrocement_cost_usd"] > 0.0
    assert len(fc_res.telemetry["ferrocement"]) == 1

    # Also verify Ferrocement improves masonry_infill=True response on kashmir_masonry_2f
    km_base_inf = run_simulation(kashmir_masonry_2f, gm, masonry_infill=True)
    km_ferro = run_simulation(
        kashmir_masonry_2f,
        gm,
        masonry_infill=True,
        retrofit_plan=RetrofitPlan(ferrocement=[FerrocementSpec(story=1), FerrocementSpec(story=2)]),
    )
    assert km_ferro.converged is True
    assert km_ferro.max_drift_pct < km_base_inf.max_drift_pct
    assert km_ferro.T1_sec < km_base_inf.T1_sec

    # 6) FoundationEnlargementSpec also tested via direct kwargs on run_simulation
    fe_kw = run_simulation(
        lahore_soft_story_3f,
        gm,
        site_class="E",
        footing_enlargements=[FoundationEnlargementSpec(footing_width_m=2.8, footing_depth_m=0.7, micro_piles=2)],
    )
    assert fe_kw.converged is True
    assert fe_kw.ssi_enabled is True
    assert fe_kw.boq["footing_cost_usd"] > 0.0
