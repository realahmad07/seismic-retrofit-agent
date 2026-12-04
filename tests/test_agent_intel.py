"""Comprehensive unit & OpenSeesPy integration tests for Agent Intelligence (#5, #6, #7, #8)."""

from __future__ import annotations

import json
import numpy as np

from agent.code_rag import (
    CODE_CORPUS,
    ground_audit_findings,
    retrieve_code_clauses,
    verify_numbers_grounded,
)
from agent.eval_harness import GOLDEN_EVAL_SCENARIOS, run_agent_eval_suite
from agent.memory import (
    FINGERPRINT_FEATURE_NAMES,
    compute_structural_fingerprint,
    record_engineering_lesson,
    retrieve_engineering_memory,
)
from agent.optimizer import GaussianProcessSurrogate, optimize_retrofit_design
from engine.archetypes import (
    islamabad_midrise_4f,
    kashmir_masonry_2f,
    lahore_soft_story_3f,
)
from engine.schemas import (
    BraceSpec,
    BuildingSpec,
    RetrofitConstraints,
    RetrofitPlan,
)


def test_gp_surrogate_interpolation_and_expected_improvement() -> None:
    """Verify pure-NumPy GP/RBF surrogate posterior mean, uncertainty, and Expected Improvement."""
    x_train = np.array(
        [
            [0.0, 0.0],
            [0.5, 0.5],
            [1.0, 1.0],
        ],
        dtype=float,
    )
    y_train = np.array([2.5, 0.8, 1.9], dtype=float)
    gp = GaussianProcessSurrogate(length_scale=0.45, signal_var=1.0, noise_var=1e-4)
    gp.fit(x_train, y_train)

    mu, sigma = gp.predict(np.array([[0.5, 0.5], [0.25, 0.75]], dtype=float))
    assert abs(mu[0] - 0.8) < 0.05
    # Unobserved point should have higher posterior epistemic uncertainty than training point
    assert sigma[1] > sigma[0]

    ei = gp.expected_improvement(
        np.array([[0.48, 0.52], [0.0, 0.0]], dtype=float),
        y_best=0.8,
    )
    assert ei.shape == (2,)
    assert ei[0] >= ei[1]
    assert np.all(ei >= 0.0)


def test_nsga2_optimizer_pareto_improvement_constraints_and_caching() -> None:
    """Verify NSGA-II + surrogate optimizer improves Pareto front over baseline & enforces constraints."""
    constraints = RetrofitConstraints(
        forbid_story1_braces=True,
        max_budget_usd=45000.0,
        target_drift_pct=2.0,
    )
    # Duplicate warm-start plans to explicitly verify 0ms plan-hash cache hits
    warm_plan = RetrofitPlan(
        braces=[
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=0, pattern="DIAGONAL", area_cm2=24.0),
            BraceSpec(story=2, axis="X", bay_index=1, grid_line=1, pattern="DIAGONAL", area_cm2=24.0),
        ]
    )

    res = optimize_retrofit_design(
        building_spec=lahore_soft_story_3f,
        ground_motion_id="muzaffarabad_2005",  # tests alias resolution too
        constraints=constraints,
        site_class="D",
        pop_size=6,
        generations=2,
        seed=42,
        llm_warm_starts=[warm_plan, warm_plan],
    )

    # Strict JSON compliance check (no NaN / Infinity)
    serialized = json.dumps(res, allow_nan=False)
    assert len(serialized) > 100

    assert res["evaluations_count"] >= 4
    assert res["cache_hits"] >= 1
    assert res["surrogate_screened_count"] > 0
    assert len(res["generations_history"]) == 3  # gen 0 + 2 evolutionary generations
    assert len(res["pareto_solutions"]) >= 1

    baseline_drift = res["baseline"]["max_drift_pct"]
    best_cheapest = res["best_cheapest_passing"]
    best_lowest = res["best_lowest_drift"]
    best_balanced = res["best_balanced"]

    assert best_cheapest is not None
    assert best_lowest is not None
    assert best_balanced is not None

    # Pareto front must strictly improve drift over unretrofitted soft-story baseline
    assert best_lowest["max_drift_pct"] < baseline_drift
    assert best_cheapest["max_drift_pct"] <= constraints.target_drift_pct
    assert best_cheapest["cost_usd"] <= constraints.max_budget_usd

    # Architectural constraint forbid_story1_braces must hold across every feasible Pareto design
    for sol in res["pareto_solutions"]:
        if sol["feasible"]:
            s1_braces = [b for b in sol["plan"]["braces"] if b["story"] == 1]
            assert len(s1_braces) == 0


def test_12d_structural_fingerprint_and_homologous_memory_retrieval() -> None:
    """Verify 12-D physics feature vector captures shape torsion, soft-story stiffness, and openness."""
    fp_lahore = compute_structural_fingerprint(
        lahore_soft_story_3f,
        site_class="E",
        city_id="lahore",
        forbid_story1_braces=True,
    )
    assert len(fp_lahore) == 12
    assert len(FINGERPRINT_FEATURE_NAMES) == 12
    assert all(0.0 <= v <= 1.0 for v in fp_lahore)

    l_shape = BuildingSpec(
        id="test_l_shape_3f",
        name="Test L-Shape 3F",
        description="Irregular L-shape plan",
        x_bays=[4.5, 4.5],
        y_bays=[4.5, 4.5],
        story_heights=[3.2, 3.2, 3.2],
        col_size_m=0.40,
        beam_w_m=0.30,
        beam_h_m=0.48,
        soft_story_factor=1.0,
        floor_mass_per_node_t=12.0,
        concrete_fc_kpa=25000.0,
        rebar_fy_kpa=415000.0,
        cell_mask=[[1, 1], [1, 0]],
        footprint_shape="L-Shape",
    )
    fp_l_shape = compute_structural_fingerprint(
        l_shape,
        site_class="C",
        forbid_story1_braces=False,
    )
    # Index 4 = torsional_irregularity_index: L-Shape > Rect
    assert fp_l_shape[4] > fp_lahore[4]
    # Index 5 = soft_story_stiffness_ratio: soft-story plaza (0.55 & 4.0m) < regular 3.2m (1.0)
    assert fp_lahore[5] < fp_l_shape[5]
    # Index 11 = ground_floor_openness_constraint: forbid_story1_braces=True > False
    assert fp_lahore[11] > fp_l_shape[11]

    # Record a verified lesson for the L-shape building and retrieve with a homologous L-shape query
    rec = record_engineering_lesson(
        session_id="sess_intel_fp_test",
        building_spec=l_shape,
        winning_run={
            "run_id": "run_fp_1",
            "summary": {
                "passes_code": True,
                "max_drift_pct": 1.24,
                "estimated_retrofit_cost_usd": 14800.0,
            },
            "plan": {
                "braces": [{"story": 1, "axis": "X", "bay_index": 0, "grid_line": 0}],
                "dampers": [],
                "jackets": [],
            },
        },
        site_class="C",
        constraints={"forbid_story1_braces": False},
    )
    assert rec["saved"] is True
    assert len(rec["structural_fingerprint"]) == 12

    retrieved = retrieve_engineering_memory(
        building_spec=l_shape,
        site_class="C",
        forbid_story1_braces=False,
        top_k=5,
    )
    assert retrieved["memory_hits"] >= 1
    matched = next(
        (item for item in retrieved["lessons"] if item["memory_id"] == rec["memory_id"]),
        None,
    )
    assert matched is not None
    assert matched["fingerprint_cosine"] >= 0.99
    assert matched["similarity_score"] >= 0.90
    assert len(matched["structural_fingerprint"]) == 12

    # Dissimilar building (2F masonry on Site E with open ground floor) should have lower cosine similarity
    fp_kashmir = compute_structural_fingerprint(
        kashmir_masonry_2f,
        site_class="E",
        forbid_story1_braces=True,
    )
    assert fp_kashmir != fp_l_shape


def test_code_rag_hybrid_retrieval_and_audit_grounding() -> None:
    """Verify 40+ clause corpus, hybrid BM25+TFIDF retrieval, and simulation audit grounding."""
    assert len(CODE_CORPUS) >= 40
    standards = {c["standard"] for c in CODE_CORPUS}
    assert "BCP-2021" in standards
    assert "ACI 318-19" in standards
    assert "ASCE 41-17" in standards
    assert "AISC 341-22" in standards
    assert "FEMA P-58" in standards
    assert "ATC-20" in standards

    hits_torsion = retrieve_code_clauses("torsional irregularity delta_max delta_avg 1.2", top_k=3)
    assert len(hits_torsion) >= 1
    assert any("1629.6" in h["clause_id"] for h in hits_torsion)
    assert hits_torsion[0]["relevance_score"] > 0.2

    hits_scwb = retrieve_code_clauses(
        "strong column weak beam flexural strength ratio 1.20",
        top_k=3,
        standard_filter="ACI 318",
    )
    assert len(hits_scwb) >= 1
    assert all("ACI 318" in h["standard"] for h in hits_scwb)
    assert hits_scwb[0]["clause_id"] == "18.7.3.2"

    hits_brace = retrieve_code_clauses(
        "SCBF brace slenderness KL/r 200",
        top_k=3,
        standard_filter="AISC",
    )
    assert len(hits_brace) >= 1
    assert "F2.5b" in hits_brace[0]["clause_id"]

    grounded = ground_audit_findings(
        {
            "max_drift_pct": 2.45,
            "code_limit_drift_pct": 2.0,
            "max_torsion_ratio": 1.28,
            "story_drifts_pct": {1: 2.45, 2: 1.10, 3: 0.75},
            "base_isolated": True,
            "peak_isolator_disp_mm": 185.0,
            "damper_count": 4,
            "code_audit": {
                "scwb_ratio": 1.05,
                "max_shear_dcr": 1.12,
                "max_kl_r": 142.0,
            },
        }
    )
    assert len(grounded["findings"]) >= 6
    assert grounded["grounded_clauses"] == grounded["findings"]
    assert grounded["all_pass"] is False
    citations = " | ".join(grounded["clause_ids"])
    assert "BCP-2021 §1630.10" in citations
    assert "BCP-2021 Table 1629.6" in citations
    assert "ACI 318-19 18.7.3.2" in citations


def test_numeric_provenance_verifier() -> None:
    """Verify verify_numbers_grounded accepts solver outputs + code citations and flags hallucinations."""
    allowed = [3.42, 1.38, 2.0, 14250.0, 485.6, 0.58]
    valid_text = (
        "Per BCP-2021 §1630.10 and ACI 318-19 18.7.3.2, Story 1 drift dropped from 3.42% to 1.38% "
        "(<= 2.00% limit) for the 3F building at $14,250.00 USD with peak base shear 485.6 kN and T1 = 0.58 s."
    )
    check_ok = verify_numbers_grounded(valid_text, allowed, rel_tol=0.02)
    assert check_ok["grounded"] is True
    assert check_ok["ungrounded_numbers"] == []
    assert check_ok["grounding_rate"] == 1.0

    hallucinated_text = (
        "Per BCP-2021 §1630.10, drift improved to 0.74% at only $6,100 USD with base shear 210.5 kN."
    )
    check_bad = verify_numbers_grounded(hallucinated_text, allowed, rel_tol=0.02)
    assert check_bad["grounded"] is False
    assert 0.74 in check_bad["ungrounded_numbers"]
    assert 6100.0 in check_bad["ungrounded_numbers"]
    assert 210.5 in check_bad["ungrounded_numbers"]


def test_adk_eval_harness_golden_scenarios() -> None:
    """Run all 4 golden scenarios in run_agent_eval_suite and verify convergence, compliance, & guardrails."""
    assert len(GOLDEN_EVAL_SCENARIOS) == 4
    report = run_agent_eval_suite(pop_size=5, generations=1, seed=42)

    assert report["scenarios_count"] == 4
    assert report["physics_convergence_rate_pct"] == 100.0
    assert report["trajectory_score_pct"] == 100.0
    assert report["numeric_grounding_rate_pct"] == 100.0
    assert report["hallucination_guardrail_catch_rate_pct"] == 100.0
    assert report["code_compliance_rate_pct"] >= 75.0
    assert report["overall_score_pct"] >= 85.0

    scen_by_id = {s["scenario_id"]: s for s in report["scenarios"]}
    assert set(scen_by_id.keys()) == {
        "soft_story_open_plaza",
        "high_seismic_hospital_io",
        "tight_budget_school",
        "torsional_l_shape",
    }
    assert scen_by_id["soft_story_open_plaza"]["constraint_checks"]["story1_brace_rule"] is True
    assert scen_by_id["high_seismic_hospital_io"]["winning_drift_pct"] <= 1.0
    assert scen_by_id["tight_budget_school"]["winning_cost_usd"] <= 12000.0
    assert scen_by_id["torsional_l_shape"]["converged"] is True
