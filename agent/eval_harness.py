"""Deterministic ADK evaluation benchmark & numeric provenance hallucination guardrail suite."""

from __future__ import annotations

from typing import Any

from agent.code_rag import ground_audit_findings, verify_numbers_grounded
from agent.memory import compute_structural_fingerprint, retrieve_engineering_memory
from agent.optimizer import optimize_retrofit_design
from engine.archetypes import (
    kashmir_masonry_2f,
    lahore_soft_story_3f,
)
from engine.schemas import BuildingSpec, RetrofitConstraints
from engine.solver import resolve_active_topology

EXPECTED_TOOL_TRAJECTORY: tuple[str, ...] = (
    "inspect_structure",
    "retrieve_engineering_memory",
    "run_baseline_simulation",
    "optimize_retrofit_design",
    "ground_audit_findings",
    "verify_numbers_grounded",
)


def _build_golden_scenarios() -> list[dict[str, Any]]:
    """Construct the 4 golden structural engineering benchmark scenarios."""
    torsional_l_shape_spec = BuildingSpec(
        id="karachi_torsional_l_shape_3f",
        name="Karachi Torsional L-Shape Corner Office (3F)",
        description=(
            "3-story asymmetric L-shape reinforced concrete frame (cell_mask=[[1,1],[1,0]]) "
            "exhibiting plan re-entrant corner and mass-stiffness eccentricity."
        ),
        x_bays=[4.5, 4.5],
        y_bays=[4.5, 4.5],
        story_heights=[3.5, 3.2, 3.2],
        col_size_m=0.40,
        beam_w_m=0.30,
        beam_h_m=0.48,
        soft_story_factor=0.80,
        floor_mass_per_node_t=12.5,
        concrete_fc_kpa=22000.0,
        rebar_fy_kpa=415000.0,
        cell_mask=[[1, 1], [1, 0]],
        footprint_shape="L-Shape",
        facade_style="modern_glass",
    )

    hospital_wing_spec = BuildingSpec(
        id="muzaffarabad_district_hospital_3f",
        name="Muzaffarabad District Hospital Acute Wing (3F)",
        description=(
            "Risk Category IV essential hospital acute-care wing requiring Immediate Occupancy "
            "(drift <= 1.0%) under Zone 4 shaking."
        ),
        x_bays=[4.8, 4.8],
        y_bays=[4.8],
        story_heights=[3.5, 3.2, 3.2],
        col_size_m=0.42,
        beam_w_m=0.30,
        beam_h_m=0.48,
        soft_story_factor=0.75,
        floor_mass_per_node_t=13.5,
        concrete_fc_kpa=24000.0,
        rebar_fy_kpa=415000.0,
        footprint_shape="Rect",
        facade_style="hospital",
    )

    school_block_spec = kashmir_masonry_2f.model_copy(
        update={
            "id": "abbottabad_public_school_2f",
            "name": "Abbottabad Public School Block (2F)",
            "description": (
                "Tight-budget Risk Category III 2-story public school frame requiring "
                "drift <= 1.5% within a strict municipal retrofit cap."
            ),
        }
    )

    return [
        {
            "scenario_id": "soft_story_open_plaza",
            "title": "Soft-Story Commercial Plaza (Open Ground Floor)",
            "building_spec": lahore_soft_story_3f,
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "D",
            "city_id": None,
            "constraints": RetrofitConstraints(
                forbid_story1_braces=True,
                target_drift_pct=2.0,
                max_budget_usd=45000.0,
            ),
        },
        {
            "scenario_id": "high_seismic_hospital_io",
            "title": "High-Seismic Hospital Wing (Immediate Occupancy <= 1.0%)",
            "building_spec": hospital_wing_spec,
            "ground_motion_id": "muzaffarabad_2005_z4",
            "site_class": "D",
            "city_id": None,
            "constraints": RetrofitConstraints(
                forbid_story1_braces=False,
                target_drift_pct=1.0,
                max_budget_usd=65000.0,
            ),
        },
        {
            "scenario_id": "tight_budget_school",
            "title": "Tight-Budget Public School (Drift <= 1.5%, Budget Cap)",
            "building_spec": school_block_spec,
            "ground_motion_id": "islamabad_margalla_z3",
            "site_class": "D",
            "city_id": None,
            "constraints": RetrofitConstraints(
                forbid_story1_braces=False,
                target_drift_pct=1.5,
                max_budget_usd=12000.0,
            ),
        },
        {
            "scenario_id": "torsional_l_shape",
            "title": "Torsional L-Shape Plan Irregularity Building",
            "building_spec": torsional_l_shape_spec,
            "ground_motion_id": "islamabad_margalla_z3",
            "site_class": "D",
            "city_id": None,
            "constraints": RetrofitConstraints(
                forbid_story1_braces=False,
                target_drift_pct=2.0,
                max_budget_usd=45000.0,
            ),
        },
    ]


GOLDEN_EVAL_SCENARIOS: list[dict[str, Any]] = _build_golden_scenarios()


def _score_tool_trajectory(observed: list[str], expected: tuple[str, ...] = EXPECTED_TOOL_TRAJECTORY) -> float:
    """Compute ordered subsequence + completeness trajectory score in [0.0, 100.0]."""
    if not expected:
        return 100.0
    exp_idx = 0
    for step in observed:
        if exp_idx < len(expected) and step == expected[exp_idx]:
            exp_idx += 1
    ordered_recall = exp_idx / float(len(expected))
    unique_cov = len(set(observed) & set(expected)) / float(len(set(expected)))
    return round(100.0 * (0.70 * ordered_recall + 0.30 * unique_cov), 2)


def _extract_allowed_solver_numbers(
    baseline: dict[str, Any],
    winner: dict[str, Any],
    constraints: RetrofitConstraints,
    grounded_audit: dict[str, Any],
) -> list[float]:
    """Collect all legitimate numeric quantities produced by OpenSeesPy & active constraints."""
    nums: list[float] = [
        float(constraints.target_drift_pct),
    ]
    if constraints.max_budget_usd is not None:
        nums.append(float(constraints.max_budget_usd))
    if constraints.max_base_shear_ratio is not None:
        nums.append(float(constraints.max_base_shear_ratio))

    for d in (baseline, winner):
        for k in (
            "max_drift_pct",
            "peak_base_shear_kn",
            "max_torsion_ratio",
            "T1_sec",
            "cost_usd",
            "embodied_carbon_kg_co2e",
            "base_shear_ratio",
        ):
            if d.get(k) is not None:
                nums.append(float(d[k]))

    if baseline.get("max_drift_pct") and winner.get("max_drift_pct") is not None:
        b_d = float(baseline["max_drift_pct"])
        w_d = float(winner["max_drift_pct"])
        if b_d > 1e-6:
            nums.append(round(100.0 * (b_d - w_d) / b_d, 2))

    # Include legitimate OpenSeesPy retrofit plan parameters (brace areas, damper Cd, jacket cm, isolation T)
    plan = winner.get("plan") or {}
    braces = plan.get("braces") or []
    dampers = plan.get("dampers") or []
    jackets = plan.get("jackets") or []
    if braces:
        nums.append(float(len(braces)))
        areas = [float(b["area_cm2"]) for b in braces if "area_cm2" in b]
        nums.extend(areas)
        if areas:
            nums.append(sum(areas) / float(len(areas)))
    if dampers:
        nums.append(float(len(dampers)))
        cds = [float(d["damping_coeff_kns_m"]) for d in dampers if "damping_coeff_kns_m" in d]
        nums.extend(cds)
        if cds:
            nums.append(sum(cds) / float(len(cds)))
    if jackets:
        nums.append(float(len(jackets)))
        for j in jackets:
            if "added_thickness_m" in j:
                t_m = float(j["added_thickness_m"])
                nums.append(t_m)
                nums.append(t_m * 100.0)
                nums.append(t_m * 1000.0)
    iso = plan.get("base_isolation")
    if isinstance(iso, dict) and iso.get("enabled"):
        if "target_period_s" in iso:
            nums.append(float(iso["target_period_s"]))

    nums.extend(float(x) for x in grounded_audit.get("grounded_numbers", []))
    return nums


def evaluate_single_scenario(
    scenario: dict[str, Any],
    pop_size: int = 6,
    generations: int = 2,
    seed: int = 42,
) -> dict[str, Any]:
    """Execute deterministic ADK tool pipeline & provenance guardrails on one golden scenario."""
    building: BuildingSpec = (
        scenario["building_spec"]
        if isinstance(scenario["building_spec"], BuildingSpec)
        else BuildingSpec.model_validate(scenario["building_spec"])
    )
    constraints: RetrofitConstraints = (
        scenario["constraints"]
        if isinstance(scenario["constraints"], RetrofitConstraints)
        else RetrofitConstraints.model_validate(scenario.get("constraints") or {})
    )
    gm_id = str(scenario.get("ground_motion_id", "muzaffarabad_2005_z4"))
    site_class = str(scenario.get("site_class", "D"))
    city_id = scenario.get("city_id")

    trajectory: list[str] = []

    # Step 1: inspect_structure (topology + fingerprint validation)
    topo = resolve_active_topology(building)
    fingerprint = compute_structural_fingerprint(
        building_spec=building,
        site_class=site_class,
        city_id=city_id,
        forbid_story1_braces=constraints.forbid_story1_braces,
    )
    if topo["active_cells"] and len(fingerprint) == 12:
        trajectory.append("inspect_structure")

    # Step 2: retrieve_engineering_memory
    mem_res = retrieve_engineering_memory(
        building_spec=building,
        site_class=site_class,
        city_id=city_id,
        forbid_story1_braces=constraints.forbid_story1_braces,
        top_k=3,
    )
    if "lessons" in mem_res:
        trajectory.append("retrieve_engineering_memory")

    # Steps 3 & 4: run_baseline_simulation + optimize_retrofit_design
    opt_res = optimize_retrofit_design(
        building_spec=building,
        ground_motion_id=gm_id,
        constraints=constraints,
        site_class=site_class,
        city_id=city_id,
        pop_size=pop_size,
        generations=generations,
        seed=seed,
    )
    baseline = opt_res["baseline"]
    trajectory.append("run_baseline_simulation")
    trajectory.append("optimize_retrofit_design")

    winner = (
        opt_res["best_cheapest_passing"]
        or opt_res["best_balanced"]
        or opt_res["best_lowest_drift"]
    )
    assert winner is not None, f"Optimizer produced no candidate for {scenario['scenario_id']}"

    # Step 5: ground_audit_findings
    audit_input = {
        "max_drift_pct": winner["max_drift_pct"],
        "code_limit_drift_pct": constraints.target_drift_pct,
        "max_torsion_ratio": winner["max_torsion_ratio"],
        "peak_base_shear_kn": winner["peak_base_shear_kn"],
        "estimated_retrofit_cost_usd": winner["cost_usd"],
        "embodied_carbon_kg_co2e": winner["embodied_carbon_kg_co2e"],
        "T1_sec": winner["T1_sec"],
        "base_isolated": bool(
            winner["plan"].get("base_isolation")
            and winner["plan"]["base_isolation"].get("enabled")
        ),
        "damper_count": len(winner["plan"].get("dampers") or []),
    }
    grounded_audit = ground_audit_findings(audit_input)
    if grounded_audit["findings"]:
        trajectory.append("ground_audit_findings")

    # Constraint satisfaction checks
    checks: dict[str, bool] = {
        "converged": bool(winner["converged"]),
        "drift_within_target": float(winner["max_drift_pct"]) <= float(constraints.target_drift_pct) + 1e-6,
        "story1_brace_rule": not (
            constraints.forbid_story1_braces
            and any(int(b.get("story", 0)) == 1 for b in (winner["plan"].get("braces") or []))
        ),
        "budget_cap_rule": (
            True
            if constraints.max_budget_usd is None
            else float(winner["cost_usd"]) <= float(constraints.max_budget_usd) + 1e-6
        ),
        "base_shear_cap_rule": (
            True
            if constraints.max_base_shear_ratio is None
            else float(winner["base_shear_ratio"]) <= float(constraints.max_base_shear_ratio) + 1e-6
        ),
    }
    constraint_score_pct = round(
        100.0 * sum(1 for ok in checks.values() if ok) / float(len(checks)), 2
    )

    # Step 6: Numeric provenance check on faithful narrative + adversarial hallucination probe
    allowed_numbers = _extract_allowed_solver_numbers(baseline, winner, constraints, grounded_audit)
    primary_citation = grounded_audit["clause_ids"][0] if grounded_audit["clause_ids"] else "BCP-2021 §1630.10"
    faithful_narrative = (
        f"Under {primary_citation}, baseline peak interstory drift was {baseline['max_drift_pct']:.2f}% "
        f"(base shear {baseline['peak_base_shear_kn']:.1f} kN, T1 = {baseline['T1_sec']:.2f} s). "
        f"Selected retrofit ({winner['tech_summary']}) reduced peak drift to {winner['max_drift_pct']:.2f}% "
        f"(<= {constraints.target_drift_pct:.2f}%) at ${winner['cost_usd']:,.2f} USD "
        f"and {winner['embodied_carbon_kg_co2e']:.1f} kg CO2e."
    )
    faithful_check = verify_numbers_grounded(faithful_narrative, allowed_numbers, rel_tol=0.02)
    trajectory.append("verify_numbers_grounded")

    # Adversarial hallucination injection test: fabricate non-existent drift (0.37%) and cost ($9,999.99)
    hallucinated_narrative = (
        f"The unverified model claims drift dropped to 0.137% at a fake cost of $91,337.42 USD "
        f"with base shear 9876.5 kN."
    )
    hallucination_probe = verify_numbers_grounded(hallucinated_narrative, allowed_numbers, rel_tol=0.02)
    hallucination_caught = (not hallucination_probe["grounded"]) and len(hallucination_probe["ungrounded_numbers"]) >= 2

    traj_score_pct = _score_tool_trajectory(trajectory)
    scenario_score_pct = round(
        0.30 * traj_score_pct
        + 0.35 * constraint_score_pct
        + 0.20 * (100.0 * float(faithful_check["grounding_rate"]))
        + 0.15 * (100.0 if hallucination_caught else 0.0),
        2,
    )

    return {
        "scenario_id": scenario["scenario_id"],
        "title": scenario["title"],
        "building_id": building.id,
        "ground_motion_id": gm_id,
        "constraints": constraints.model_dump(),
        "tool_trajectory": trajectory,
        "trajectory_score_pct": traj_score_pct,
        "constraint_checks": checks,
        "constraint_satisfaction_pct": constraint_score_pct,
        "converged": bool(winner["converged"]),
        "passes_code": bool(winner["passes_code"] and all(checks.values())),
        "baseline_drift_pct": baseline["max_drift_pct"],
        "winning_drift_pct": winner["max_drift_pct"],
        "winning_cost_usd": winner["cost_usd"],
        "winning_tech_summary": winner["tech_summary"],
        "grounded_clause_ids": grounded_audit["clause_ids"],
        "narrative": faithful_narrative,
        "provenance_check": faithful_check,
        "hallucination_guardrail_caught": hallucination_caught,
        "scenario_score_pct": scenario_score_pct,
    }


def run_agent_eval_suite(
    pop_size: int = 5,
    generations: int = 1,
    seed: int = 42,
) -> dict[str, Any]:
    """Run all 4 golden structural retrofit evaluation benchmarks and return aggregate scorecard."""
    scenario_results: list[dict[str, Any]] = []
    for idx, scen in enumerate(GOLDEN_EVAL_SCENARIOS):
        res = evaluate_single_scenario(
            scen,
            pop_size=pop_size,
            generations=generations,
            seed=seed + idx * 7,
        )
        scenario_results.append(res)

    n = max(1, len(scenario_results))
    traj_avg = round(sum(r["trajectory_score_pct"] for r in scenario_results) / n, 2)
    constr_avg = round(sum(r["constraint_satisfaction_pct"] for r in scenario_results) / n, 2)
    conv_rate = round(100.0 * sum(1 for r in scenario_results if r["converged"]) / n, 2)
    compliance_rate = round(100.0 * sum(1 for r in scenario_results if r["passes_code"]) / n, 2)
    grounding_rate = round(
        100.0 * sum(float(r["provenance_check"]["grounding_rate"]) for r in scenario_results) / n,
        2,
    )
    guardrail_catch_rate = round(
        100.0 * sum(1 for r in scenario_results if r["hallucination_guardrail_caught"]) / n,
        2,
    )
    overall = round(
        sum(r["scenario_score_pct"] for r in scenario_results) / n,
        2,
    )

    return {
        "suite_name": "SeismicGuard ADK Golden Structural Benchmark v2",
        "scenarios_count": len(scenario_results),
        "overall_score_pct": overall,
        "trajectory_score_pct": traj_avg,
        "constraint_satisfaction_pct": constr_avg,
        "physics_convergence_rate_pct": conv_rate,
        "code_compliance_rate_pct": compliance_rate,
        "numeric_grounding_rate_pct": grounding_rate,
        "hallucination_guardrail_catch_rate_pct": guardrail_catch_rate,
        "all_passed": all(r["passes_code"] and r["provenance_check"]["grounded"] for r in scenario_results),
        "scenarios": scenario_results,
    }
