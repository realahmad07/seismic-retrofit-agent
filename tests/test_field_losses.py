"""Comprehensive deterministic tests for Features #10, #11, #12, and #13 (`field-losses`).

Covers:
1. `engine/fema_p58.py` — Component-level FEMA P-58 DS1..DS4 fragilities, EAL, REDi recovery,
   time-of-day indoor casualties, and Baseline vs. Retrofit Benefit-Cost analysis.
2. `engine/atc20_vision.py` — ATC-20 GREEN / YELLOW / RED safety placards from physics,
   observations, and offline vision fallback + municipal post-EQ inspection prioritization.
3. `engine/shm_calibration.py` — 3-axis smartphone accelerometer CSV/JSON parsing, Welch PSD +
   Hanning FDD modal peak picking (`f1`, `f2`, `zeta`), and OpenSeesPy model calibration (`< 2%` T1 error).
4. `engine/pk_boq.py` — Pakistani Provincial CSR / MRS (Punjab, KP, Sindh, Balochistan, Federal)
   BOQ across all baseline & expanded retrofit items, PEC licensing, and Tender Notice outputs.
"""

from __future__ import annotations

import io
import json
from PIL import Image, ImageDraw
import pytest

from engine.archetypes import get_archetype, get_ground_motion
from engine.atc20_vision import evaluate_atc20_inspection, prioritize_post_eq_inspections
from engine.fema_p58 import COMPONENT_FRAGILITY_CATALOG, evaluate_fema_p58
from engine.pk_boq import generate_pakistani_boq
from engine.schemas import (
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    RetrofitPlan,
)
from engine.shm_calibration import (
    calibrate_building_from_shm,
    extract_modal_frequencies,
    generate_sample_phone_recording,
    parse_phone_accelerometer,
)
from engine.solver import run_simulation


# ---------------------------------------------------------------------------
# Shared OpenSeesPy Fixture (Real Nonlinear Time-History Baseline vs Retrofit)
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def lahore_sim_pair():
    bldg = get_archetype("lahore_soft_story_3f")
    gm = get_ground_motion("muzaffarabad_2005_z4")
    base_res = run_simulation(
        building=bldg,
        ground_motion=gm,
        site_class="D",
        record_telemetry=True,
    )
    plan = RetrofitPlan(
        jackets=[ColumnJacketSpec(story=1, added_thickness_m=0.12, concrete_fc_kpa=35000.0)],
        braces=[
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="X_BRACE", area_cm2=28.0),
            BraceSpec(story=2, axis="X", bay_index=1, grid_line=1, pattern="X_BRACE", area_cm2=28.0),
        ],
        dampers=[
            DamperSpec(story=1, axis="Y", bay_index=0, grid_line=0, damping_coeff_kns_m=750.0),
            DamperSpec(story=1, axis="Y", bay_index=0, grid_line=2, damping_coeff_kns_m=750.0),
        ],
    )
    retro_res = run_simulation(
        building=bldg,
        ground_motion=gm,
        retrofit_plan=plan,
        site_class="D",
        record_telemetry=True,
    )
    return bldg, plan, base_res, retro_res


# ---------------------------------------------------------------------------
# 1. FEMA P-58 & REDi Loss Engine Tests
# ---------------------------------------------------------------------------
def test_fema_p58_catalog_and_baseline_vs_retrofit(lahore_sim_pair):
    bldg, _, base_res, retro_res = lahore_sim_pair

    # Verify catalog covers all 3 component groups
    categories = {c["category"] for c in COMPONENT_FRAGILITY_CATALOG.values()}
    assert categories == {"structural", "nonstructural_drift", "nonstructural_accel"}
    assert len(COMPONENT_FRAGILITY_CATALOG) >= 12

    report = evaluate_fema_p58(
        building_spec=bldg,
        baseline_result=base_res,
        retrofit_result=retro_res,
        occupancy_type="commercial",
        pkr_rate=278.5,
    )

    base = report["baseline"]
    retro = report["retrofit"]
    comp = report["comparison"]

    assert base["expected_repair_cost_usd"] > retro["expected_repair_cost_usd"] > 0.0
    assert base["expected_repair_cost_pkr"] == pytest.approx(
        base["expected_repair_cost_usd"] * 278.5, rel=1e-3
    )
    assert base["eal_usd"] > retro["eal_usd"] > 0.0

    # DS probabilities on every component on every story must sum to 1.0
    for story_item in base["story_losses"]:
        assert story_item["pidr_pct"] > 0.0
        assert story_item["pfa_g"] > 0.0
        for c in story_item["components"]:
            assert sum(c["ds_probabilities"]) == pytest.approx(1.0, abs=1e-3)

    # REDi milestones must obey physical recovery ordering
    for state in (base, retro):
        redi = state["redi_recovery"]
        assert 0.0 <= redi["reoccupancy_days"] <= redi["functional_recovery_days"] <= redi["full_recovery_days"]
        imp = redi["impediment_factors_days"]
        assert set(imp.keys()) >= {
            "inspection",
            "engineering_mobilization",
            "financing",
            "contractor_mobilization",
            "utility_restoration",
        }

    # Retrofit reduces downtime, casualties, and delivers positive avoided losses
    assert comp["scenario_repair_cost_saved_usd"] > 0.0
    assert comp["eal_saved_usd"] > 0.0
    assert comp["downtime_days_avoided"] > 0.0
    assert comp["net_lives_saved"] > 0.0
    assert comp["benefit_cost_ratio"] > 0.0


def test_fema_p58_occupancy_time_of_day_and_hospital_equipment(lahore_sim_pair):
    bldg, _, base_res, _ = lahore_sim_pair

    school_rep = evaluate_fema_p58(bldg, base_res, occupancy_type="school", time_of_day="daytime")
    res_rep = evaluate_fema_p58(bldg, base_res, occupancy_type="residential", time_of_day="nighttime")
    hosp_rep = evaluate_fema_p58(bldg, base_res, occupancy_type="hospital", time_of_day="peak")

    # School daytime exposure >> nighttime exposure; Residential nighttime >> daytime
    s_cas = school_rep["baseline"]["casualties"]
    assert s_cas["daytime_fatalities"] > s_cas["nighttime_fatalities"] * 10.0

    r_cas = res_rep["baseline"]["casualties"]
    assert r_cas["nighttime_fatalities"] > r_cas["daytime_fatalities"] * 2.0

    # Hospital includes medical/lab equipment fragility E2022.101
    hosp_comp_ids = {c["id"] for c in hosp_rep["baseline"]["component_losses"]}
    assert "E2022.101" in hosp_comp_ids


# ---------------------------------------------------------------------------
# 2. ATC-20 Post-Earthquake Safety Tagging & Inspection Priority Tests
# ---------------------------------------------------------------------------
def test_atc20_green_yellow_red_placards(lahore_sim_pair):
    bldg, _, base_res, retro_res = lahore_sim_pair

    # 1) GREEN Placard: hairline cracks, negligible residual drift
    green = evaluate_atc20_inspection(
        damage_observations={
            "crack_width_mm": 0.25,
            "residual_drift_pct": 0.05,
            "column_spalling": "none",
            "rebar_buckling": False,
            "shear_x_cracking": False,
            "falling_hazard": False,
            "settlement_mm": 2.0,
        },
        building_spec=bldg,
    )
    assert green["tag_color"] == "GREEN"
    assert green["placard"] == "INSPECTED"
    assert green["official_placard"] == "INSPECTED (GREEN)"
    assert not green["shoring_required"]

    # 2) YELLOW Placard: moderate cracking & overhead falling hazard, no collapse/buckling
    yellow = evaluate_atc20_inspection(
        damage_observations={
            "crack_width_mm": 1.6,
            "residual_drift_pct": 0.42,
            "column_spalling": "minor",
            "rebar_buckling": False,
            "shear_x_cracking": False,
            "falling_hazard": True,
            "settlement_mm": 18.0,
        },
        building_spec=bldg,
    )
    assert yellow["tag_color"] == "YELLOW"
    assert yellow["placard"] == "RESTRICTED USE"
    assert yellow["official_placard"] == "RESTRICTED USE (YELLOW)"
    assert yellow["barricade_radius_m"] > 0.0

    # 3) RED Placard: severe spalling, rebar buckling, diagonal shear X-cracking, >1% residual drift
    red = evaluate_atc20_inspection(
        damage_observations={
            "crack_width_mm": 4.2,
            "residual_drift_pct": 1.35,
            "column_spalling": "severe",
            "rebar_buckling": True,
            "shear_x_cracking": True,
            "falling_hazard": True,
            "settlement_mm": 55.0,
        },
        building_spec=bldg,
    )
    assert red["tag_color"] == "RED"
    assert red["placard"] == "UNSAFE"
    assert red["official_placard"] == "UNSAFE (RED)"
    assert red["shoring_required"] is True
    assert len(red["criteria_checklist"]) == 6

    # Aftershock risk strictly increases GREEN < YELLOW < RED
    assert (
        green["aftershock_collapse_risk_score"]
        < yellow["aftershock_collapse_risk_score"]
        < red["aftershock_collapse_risk_score"]
    )

    # Simulation-driven evaluation: retrofitted building is safer than unretrofitted baseline
    sim_base_tag = evaluate_atc20_inspection(building_spec=bldg, simulation_result=base_res)
    sim_retro_tag = evaluate_atc20_inspection(building_spec=bldg, simulation_result=retro_res)
    assert sim_retro_tag["aftershock_collapse_risk_score"] <= sim_base_tag["aftershock_collapse_risk_score"]


def test_atc20_offline_photo_and_municipal_prioritization(monkeypatch):
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    # Clean smooth wall photo -> offline heuristic runs cleanly
    img = Image.new("RGB", (320, 240), color=(215, 210, 202))
    draw = ImageDraw.Draw(img)
    draw.rectangle([40, 40, 280, 200], outline=(180, 175, 168), width=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")

    res = evaluate_atc20_inspection(photo_bytes=buf.getvalue())
    assert res["evaluation_mode"] == "offline_fallback"
    assert res["tag_color"] in ("GREEN", "YELLOW", "RED")
    assert res["vision_analysis"] is not None

    # Municipal post-earthquake inspection triage
    buildings = [
        {
            "id": "wh_low",
            "name": "Far-Field Steel Warehouse",
            "occupancy_type": "warehouse",
            "stories": 1,
            "occupants": 12,
            "soft_story": False,
            "structural_system": "Steel Frame",
            "year_built": 2020,
            "site_class": "B",
            "distance_km": 28.0,
        },
        {
            "id": "hosp_crit",
            "name": "Near-Fault District General Hospital",
            "occupancy_type": "hospital",
            "stories": 5,
            "occupants": 420,
            "soft_story": True,
            "structural_system": "Non-Ductile RC Frame",
            "year_built": 1992,
            "site_class": "E",
            "distance_km": 4.0,
        },
        {
            "id": "sch_med",
            "name": "Municipal High School",
            "occupancy_type": "school",
            "stories": 3,
            "occupants": 380,
            "soft_story": False,
            "structural_system": "Unreinforced Masonry",
            "year_built": 1998,
            "site_class": "D",
            "distance_km": 9.0,
        },
    ]
    triage = prioritize_post_eq_inspections(buildings, epicenter_pga_g=0.40, available_teams=2)
    ranked = triage["prioritized_buildings"]
    assert len(ranked) == 3
    assert ranked[0]["id"] == "hosp_crit"
    assert ranked[0]["urgency_tier"] == "IMMEDIATE_TIER_1"
    assert ranked[-1]["id"] == "wh_low"
    assert len(triage["team_dispatch_plan"]) == 2
    assert triage["fleet_completion_hours"] > 0.0


# ---------------------------------------------------------------------------
# 3. Smartphone Ambient Vibration SHM FFT & OpenSeesPy Calibration Tests
# ---------------------------------------------------------------------------
def test_shm_fft_modal_extraction_csv_and_json():
    rec = generate_sample_phone_recording(
        true_f1_hz=2.35,
        true_f2_hz=6.80,
        duration_s=30.0,
        fs_hz=100.0,
        true_damping_ratio=0.04,
        seed=42,
    )
    assert rec["n_samples"] == 3000
    assert "t,ax,ay,az" in rec["csv_text"]

    # 1) Extract from CSV string
    modal_csv = extract_modal_frequencies(rec["csv_text"])
    assert abs(modal_csv["f1_measured_hz"] - 2.35) / 2.35 < 0.02
    assert abs(modal_csv["f2_measured_hz"] - 6.80) / 6.80 < 0.03
    assert 0.01 <= modal_csv["zeta_est"] <= 0.09
    assert len(modal_csv["psd_spectrum"]["freqs_hz"]) > 30
    assert len(modal_csv["psd_spectrum"]["fdd_sv1"]) == len(modal_csv["psd_spectrum"]["freqs_hz"])

    # 2) Extract from JSON payload string
    json_payload = json.dumps(
        {"t": rec["t"], "ax": rec["ax"], "ay": rec["ay"], "az": rec["az"]}
    )
    parsed = parse_phone_accelerometer(json_payload)
    # Static 9.81 m/s^2 gravity bias on az must be detrended to ~0 mean
    assert abs(float(parsed["az"].mean())) < 1e-4
    modal_json = extract_modal_frequencies(json_payload)
    assert modal_json["T1_measured_s"] == pytest.approx(1.0 / 2.35, rel=0.02)


def test_shm_opensees_model_updating_under_2pct_error():
    bldg = get_archetype("lahore_soft_story_3f")
    probe_gm = get_ground_motion("islamabad_margalla_z3").model_copy(
        update={"duration_s": 0.06, "pga_g": 0.005}
    )
    nom_res = run_simulation(
        building=bldg, ground_motion=probe_gm, bidirectional=False, record_telemetry=False
    )
    t1_nom = nom_res.T1_sec

    # Case A: Degraded/cracked field building with 32% elongated fundamental period
    target_elongated = round(t1_nom * 1.32, 4)
    cal_a = calibrate_building_from_shm(
        building_spec=bldg,
        target_T1_s=target_elongated,
        site_class="D",
    )
    assert cal_a["converged"] is True
    assert cal_a["relative_error"] < 0.02
    assert cal_a["stiffness_degradation_ratio"] < 0.70
    assert cal_a["parameter_updates"]["calibrated_concrete_fc_kpa"] < bldg.concrete_fc_kpa

    # Independently verify calibrated BuildingSpec in OpenSeesPy
    cal_spec_a = BuildingSpec(**cal_a["calibrated_building_spec"])
    verify_res_a = run_simulation(
        building=cal_spec_a, ground_motion=probe_gm, bidirectional=False, record_telemetry=False
    )
    assert abs(verify_res_a.T1_sec - target_elongated) / target_elongated < 0.02

    # Case B: End-to-end calibration directly from synthetic phone recording (stiffened f1)
    target_f1 = round(1.0 / (t1_nom * 0.84), 3)
    phone_rec = generate_sample_phone_recording(
        true_f1_hz=target_f1,
        true_f2_hz=target_f1 * 2.8,
        duration_s=25.0,
        fs_hz=100.0,
    )
    cal_b = calibrate_building_from_shm(
        building_spec=bldg,
        signal_data=phone_rec["csv_text"],
        site_class="D",
    )
    assert cal_b["converged"] is True
    assert cal_b["relative_error"] < 0.02
    assert cal_b["stiffness_ratio"] > 1.15


# ---------------------------------------------------------------------------
# 4. Pakistani Provincial CSR / MRS BOQ & Tender Generator Tests
# ---------------------------------------------------------------------------
def test_pakistani_boq_all_provinces_and_all_retrofit_items():
    bldg = get_archetype("islamabad_midrise_4f")

    # Comprehensive multi-technology retrofit dict covering ALL old & new retrofit items
    full_plan_dict = {
        "jackets": [{"story": 1, "added_thickness_m": 0.10, "concrete_fc_kpa": 32000.0, "rebar_ratio_boost": 1.5}],
        "braces": [{"story": 2, "axis": "X", "bay_index": 0, "grid_line": 0, "pattern": "X_BRACE", "area_cm2": 25.0}],
        "dampers": [{"story": 2, "axis": "Y", "bay_index": 0, "grid_line": 0, "pattern": "DIAGONAL", "damping_coeff_kns_m": 650.0}],
        "base_isolation": {"enabled": True, "bearing_type": "LEAD_RUBBER", "target_period_s": 2.2},
        "frp_wraps": [
            {"story": 3, "layers": 2, "fiber_type": "CFRP"},
            {"story": 4, "layers": 2, "fiber_type": "GFRP"},
        ],
        "steel_jackets": [{"story": 2, "plate_thickness_mm": 8.0, "fy_mpa": 250.0}],
        "shear_walls": [{"story": 1, "axis": "Y", "bay_index": 1, "grid_line": 0, "thickness_m": 0.20, "rebar_ratio": 0.006}],
        "brbs": [{"story": 3, "axis": "X", "bay_index": 1, "grid_line": 0, "pattern": "CHEVRON", "core_area_cm2": 20.0}],
        "ferrocement": [{"story": 3, "mesh_layers": 2, "mortar_thickness_mm": 25.0}],
        "footing_enlargements": [{"footing_width_m": 2.4, "footing_depth_m": 0.65, "micro_piles": 2}],
    }

    allowed_units = {"cum", "kg", "sqm", "rmt", "no."}
    provinces = ["Punjab", "KP", "Sindh", "Balochistan", "Federal"]
    totals_by_prov: dict[str, float] = {}

    for prov in provinces:
        boq = generate_pakistani_boq(
            building_spec=bldg,
            retrofit_plan=full_plan_dict,
            province=prov,
            pkr_per_usd=278.5,
        )
        assert boq["province"] == prov
        items = boq["items"]
        # All 17 CSR item types should be triggered by full_plan_dict
        assert len(items) == 17

        for it in items:
            assert it["unit"] in allowed_units
            assert it["quantity"] > 0
            assert it["composite_rate_pkr"] == pytest.approx(
                it["material_rate_pkr"] + it["labor_rate_pkr"], abs=0.05
            )
            assert it["total_amount_pkr"] == pytest.approx(
                it["quantity"] * it["composite_rate_pkr"], rel=1e-4
            )

        s = boq["summary"]
        assert s["contractor_overhead_profit_pct"] == 15.0
        assert s["grand_total_pkr"] > s["subtotal_before_tax_pkr"] > s["prime_cost_pkr"] > 0.0
        assert s["grand_total_usd"] == pytest.approx(s["grand_total_pkr"] / 278.5, abs=0.05)
        assert boq["pec_licensing"]["category_code"] in {"C6", "C5", "C4", "C3", "C2", "C1", "CA"}
        assert "NOTICE INVITING TENDER" in boq["tender_notice_markdown"]
        assert "<table class='pec-boq-table'" in boq["tender_notice_html"]

        totals_by_prov[prov] = s["grand_total_pkr"]

    # Provincial schedules must reflect distinct regional material/labor/tax multipliers
    assert len(set(totals_by_prov.values())) == 5
    # Balochistan remote haulage + 7.5% escalation exceeds Punjab baseline
    assert totals_by_prov["Balochistan"] > totals_by_prov["Punjab"]
