"""Deterministic tests for ASCE 7-22 / BCP-2021 record selection & LHS/MC uncertainty quantification."""

from __future__ import annotations

import math

import numpy as np
import pytest

from engine.archetypes import CUSTOM_GROUND_MOTIONS, get_archetype
from engine.record_selection import (
    clear_uploaded_peer_records,
    list_candidate_records,
    register_peer_record,
    run_suite_evaluation,
    select_and_scale_suite,
)
from engine.schemas import BraceSpec, ColumnJacketSpec, RetrofitPlan
from engine.seismograph import ensure_sample_at2
from engine.uncertainty import (
    COV_COL_STIFFNESS,
    COV_CONCRETE_FC,
    COV_FLOOR_MASS,
    COV_PGA,
    COV_REBAR_FY,
    latin_hypercube_samples,
    norm_ppf,
    run_uncertainty_quantification,
    sample_uncertain_parameters,
)


@pytest.fixture(autouse=True)
def _cleanup_uploaded_records():
    clear_uploaded_peer_records()
    yield
    clear_uploaded_peer_records()


def _sample_retrofit_plan() -> RetrofitPlan:
    return RetrofitPlan(
        braces=[
            BraceSpec(story=1, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=32.0),
            BraceSpec(story=1, axis="X", bay_index=1, grid_line=1, pattern="X_BRACE", area_cm2=32.0),
            BraceSpec(story=1, axis="Y", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=32.0),
            BraceSpec(story=1, axis="Y", bay_index=0, grid_line=2, pattern="X_BRACE", area_cm2=32.0),
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=25.0),
            BraceSpec(story=2, axis="X", bay_index=1, grid_line=1, pattern="DIAGONAL", area_cm2=25.0),
        ],
        jackets=[
            ColumnJacketSpec(story=1, added_thickness_m=0.10, concrete_fc_kpa=32000.0, rebar_ratio_boost=1.5),
        ],
    )


def test_candidate_library_has_11_pakistani_tectonic_records_and_at2_support() -> None:
    records = list_candidate_records()
    assert len(records) == 11

    ids = {r["id"] for r in records}
    expected_ids = {
        "muzaffarabad_2005",
        "quetta_ziarat_crustal",
        "hindukush_2015",
        "awaran_2013",
        "margalla_crustal",
        "chaman_strike_slip",
        "makran_subduction",
        "taxila_shallow",
        "peshawar_basin",
        "northern_areas_thrust",
        "indus_alluvial_farfield",
    }
    assert ids == expected_ids
    assert sum(1 for r in records if r["has_pulse"]) >= 4
    assert sum(1 for r in records if not r["has_pulse"]) >= 4

    # Verify uploaded PEER .AT2 record registration & selection compatibility
    at2_path = ensure_sample_at2("samples/kashmir_2005_nearfault.at2")
    rid = register_peer_record(at2_path, record_id="peer_kashmir_sample")
    assert rid == "peer_kashmir_sample"
    assert len(list_candidate_records()) == 12

    building = get_archetype("lahore_soft_story_3f")
    suite = select_and_scale_suite(building, city_id="muzaffarabad", site_class="D", n_records=8, T1_est=0.69)
    assert suite["n_records"] == 8
    assert suite["meets_90pct_rule"] is True


@pytest.mark.parametrize(
    "city_id,site_class,risk_category,n_records",
    [
        ("islamabad", "D", "II", 7),
        ("muzaffarabad", "C", "IV", 9),
        ("quetta", "E", "III", 11),
        (None, "B", "II", 7),
    ],
)
def test_spectral_matching_above_90pct_bcp2021_target(
    city_id: str | None,
    site_class: str,
    risk_category: str,
    n_records: int,
) -> None:
    building = get_archetype("lahore_soft_story_3f")
    suite = select_and_scale_suite(
        building,
        city_id=city_id,  # type: ignore[arg-type]
        site_class=site_class,
        risk_category=risk_category,
        n_records=n_records,
        T1_est=0.70,
    )

    assert suite["n_records"] == n_records
    assert len(suite["records"]) == n_records
    assert suite["meets_90pct_rule"] is True
    assert suite["min_mean_to_target_ratio"] >= 0.90

    periods = np.asarray(suite["periods_s"], dtype=float)
    target = np.asarray(suite["target_sa_g"], dtype=float)
    suite_mean = np.asarray(suite["suite_mean_sa_g"], dtype=float)
    mask = np.asarray(suite["in_range_mask"], dtype=bool)

    lo, hi = suite["period_range_s"]
    assert math.isclose(lo, 0.14, abs_tol=1e-3)
    assert math.isclose(hi, 1.40, abs_tol=1e-3)
    assert int(np.sum(mask)) >= 50

    # Every period point inside [0.2*T1, 2.0*T1] must satisfy suite_mean >= 0.90 * target_sa
    assert np.all(suite_mean[mask] >= 0.90 * target[mask] - 1e-5)

    # Selected records must be ranked by non-decreasing log-spectral MSE
    mses = [r["log_spectral_mse"] for r in suite["records"]]
    assert mses == sorted(mses)


def test_suite_evaluation_7_and_11_records_and_retrofit_improvement() -> None:
    building = get_archetype("lahore_soft_story_3f")
    custom_before = dict(CUSTOM_GROUND_MOTIONS)

    # 7-record baseline suite (parallel)
    base_eval = run_suite_evaluation(
        building,
        retrofit_plan=None,
        city_id="muzaffarabad",
        site_class="D",
        risk_category="II",
        n_records=7,
        parallel=True,
    )
    assert base_eval["n_records"] == 7
    assert len(base_eval["per_record"]) == 7
    assert base_eval["meets_90pct_rule"] is True
    assert base_eval["min_mean_to_target_ratio"] >= 0.90
    assert base_eval["mean_drift_pct"] > 0.0
    assert base_eval["p84_drift_pct"] >= base_eval["median_drift_pct"] > 0.0
    assert base_eval["beta"] >= 0.0
    assert len(base_eval["periods_s"]) == len(base_eval["target_sa_g"]) == len(base_eval["suite_mean_sa_g"])

    # 7-record retrofitted suite
    retro_eval = run_suite_evaluation(
        building,
        retrofit_plan=_sample_retrofit_plan(),
        city_id="muzaffarabad",
        site_class="D",
        risk_category="II",
        n_records=7,
        parallel=True,
    )
    assert retro_eval["mean_drift_pct"] < base_eval["mean_drift_pct"]
    assert retro_eval["p84_drift_pct"] < base_eval["p84_drift_pct"]

    # 11-record suite execution (sequential fallback path check)
    full_11 = run_suite_evaluation(
        get_archetype("kashmir_masonry_2f"),
        retrofit_plan=None,
        city_id="islamabad",
        site_class="D",
        risk_category="II",
        n_records=11,
        parallel=False,
        bidirectional=False,
    )
    assert full_11["n_records"] == 11
    assert len(full_11["per_record_drifts_pct"]) == 11
    assert full_11["meets_90pct_rule"] is True

    # Ensure global CUSTOM_GROUND_MOTIONS was not polluted by temporary suite records
    assert CUSTOM_GROUND_MOTIONS == custom_before


def test_suite_evaluation_site_class_a_runs_real_opensees() -> None:
    res = run_suite_evaluation(
        get_archetype("kashmir_masonry_2f"),
        city_id="islamabad",
        site_class="A",
        n_records=1,
        parallel=False,
        bidirectional=False,
    )
    assert res["site_class"] == "A"
    assert res["converged_count"] == 1
    assert res["mean_base_shear_kn"] > 0.0
    assert 0.0 < res["max_drift_pct"] < 10.0
    assert res["meets_90pct_rule"] is True


def test_lhs_stratification_and_parameter_distributions() -> None:
    # 1. Inverse standard normal accuracy check
    u_grid = np.linspace(1e-5, 1.0 - 1e-5, 200)
    z_grid = norm_ppf(u_grid)
    u_back = np.array([0.5 * (1.0 + math.erf(float(z) / math.sqrt(2.0))) for z in z_grid])
    assert np.max(np.abs(u_back - u_grid)) < 1e-8

    # 2. Exact LHS 1-per-stratum verification across all 5 dimensions
    n_samples = 32
    u_lhs_1 = latin_hypercube_samples(n_samples=n_samples, n_dims=5, seed=123)
    u_lhs_2 = latin_hypercube_samples(n_samples=n_samples, n_dims=5, seed=123)
    assert np.array_equal(u_lhs_1, u_lhs_2)
    assert u_lhs_1.shape == (n_samples, 5)

    for col in range(5):
        sorted_col = np.sort(u_lhs_1[:, col])
        strata_indices = np.floor(sorted_col * n_samples).astype(int)
        assert np.array_equal(strata_indices, np.arange(n_samples))

    # 3. Large-sample mean & COV accuracy check on physical parameters
    building = get_archetype("lahore_soft_story_3f")
    samples = sample_uncertain_parameters(building, nominal_pga_g=0.45, n_samples=512, seed=99)

    fc = np.array([s["concrete_fc_kpa"] for s in samples])
    fy = np.array([s["rebar_fy_kpa"] for s in samples])
    mass = np.array([s["floor_mass_per_node_t"] for s in samples])
    stiff = np.array([s["col_stiffness_factor"] for s in samples])
    pga = np.array([s["pga_g"] for s in samples])

    assert abs(np.mean(fc) / building.concrete_fc_kpa - 1.0) < 0.015
    assert abs((np.std(fc, ddof=1) / np.mean(fc)) - COV_CONCRETE_FC) < 0.015

    assert abs(np.mean(fy) / building.rebar_fy_kpa - 1.0) < 0.01
    assert abs((np.std(fy, ddof=1) / np.mean(fy)) - COV_REBAR_FY) < 0.01

    assert abs(np.mean(mass) / building.floor_mass_per_node_t - 1.0) < 0.01
    assert abs((np.std(mass, ddof=1) / np.mean(mass)) - COV_FLOOR_MASS) < 0.01

    assert abs(np.mean(stiff) - 1.0) < 0.01
    assert abs((np.std(stiff, ddof=1) / np.mean(stiff)) - COV_COL_STIFFNESS) < 0.01

    assert abs(np.mean(pga) / 0.45 - 1.0) < 0.015
    assert abs((np.std(pga, ddof=1) / np.mean(pga)) - COV_PGA) < 0.015


def test_uncertainty_quantification_monotonicity_sensitivity_and_retrofit_effect() -> None:
    building = get_archetype("lahore_soft_story_3f")

    uq_base = run_uncertainty_quantification(
        building_spec=building,
        ground_motion_id="muzaffarabad_2005",
        retrofit_plan=None,
        n_samples=16,
        site_class="D",
        city_id=None,
        seed=42,
        parallel=True,
    )

    # Strict P16 < P50 < P84 monotonicity
    assert 0.0 < uq_base["p16_drift_pct"] < uq_base["p50_drift_pct"] < uq_base["p84_drift_pct"]
    assert uq_base["mean_drift_pct"] > 0.0
    assert uq_base["std_drift_pct"] > 0.0

    # Performance threshold ordering (IO 1% >= LS 2% >= CP 4%)
    assert (
        100.0
        >= uq_base["prob_exceed_io_pct"]
        >= uq_base["prob_exceed_ls_pct"]
        >= uq_base["prob_exceed_cp_pct"]
        >= 0.0
    )
    assert math.isclose(
        uq_base["confidence_pass_pct"] + uq_base["prob_exceed_ls_pct"],
        100.0,
        abs_tol=0.05,
    )

    # Tornado sensitivity checks
    sens = uq_base["parameter_sensitivities"]
    assert len(sens) == 5
    param_names = {item["parameter"] for item in sens}
    assert {"f'c", "fy", "mass", "col_stiffness", "pga"} == param_names
    assert math.isclose(sum(item["contribution_pct"] for item in sens), 100.0, abs_tol=0.1)
    assert uq_base["sensitivity_by_parameter"]["pga"]["rank_correlation"] > 0.3
    assert len(uq_base["sample_cloud"]) == 16

    # Retrofitted UQ must reduce exceedance probabilities and raise pass confidence
    uq_retro = run_uncertainty_quantification(
        building_spec=building,
        ground_motion_id="muzaffarabad_2005",
        retrofit_plan=_sample_retrofit_plan(),
        n_samples=16,
        site_class="D",
        city_id=None,
        seed=42,
        parallel=True,
    )
    assert 0.0 < uq_retro["p16_drift_pct"] < uq_retro["p50_drift_pct"] < uq_retro["p84_drift_pct"]
    assert uq_retro["p50_drift_pct"] < uq_base["p50_drift_pct"]
    assert uq_retro["p84_drift_pct"] < uq_base["p84_drift_pct"]
    assert uq_retro["prob_exceed_ls_pct"] < uq_base["prob_exceed_ls_pct"]
    assert uq_retro["prob_exceed_cp_pct"] < uq_base["prob_exceed_cp_pct"]
    assert uq_retro["confidence_pass_pct"] > uq_base["confidence_pass_pct"]
