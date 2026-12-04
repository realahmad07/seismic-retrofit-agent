"""Proactive infeasibility detection and clickable constraint negotiation."""

from __future__ import annotations

from typing import Any

from engine.schemas import BuildingSpec


def _has_story1_braces(run: dict[str, Any]) -> bool:
    plan = run.get("plan") or {}
    return any(int(b.get("story", 0)) == 1 for b in (plan.get("braces") or []))


def _evaluate_run_feasibility(
    run: dict[str, Any],
    constraints: dict[str, Any],
    baseline_shear: float,
) -> dict[str, bool]:
    summary = run.get("summary") or {}
    drift = float(summary.get("max_drift_pct") or 999.0)
    cost = float(summary.get("estimated_retrofit_cost_usd") or summary.get("total_cost_usd") or 0.0)
    shear = float(summary.get("peak_base_shear_kn") or 0.0)

    target_drift = float(constraints.get("target_drift_pct") or 2.0)
    max_budget = constraints.get("max_budget_usd")
    forbid_s1 = bool(constraints.get("forbid_story1_braces", False))
    max_shear_ratio = constraints.get("max_base_shear_ratio")

    passes_drift = bool(summary.get("converged", False)) and drift <= target_drift
    passes_budget = max_budget is None or float(max_budget) <= 0.0 or cost <= float(max_budget)
    passes_open_floor = (not forbid_s1) or (not _has_story1_braces(run))
    passes_shear = (
        max_shear_ratio is None
        or baseline_shear <= 0.0
        or shear <= baseline_shear * float(max_shear_ratio)
    )
    return {
        "passes_drift": passes_drift,
        "passes_budget": passes_budget,
        "passes_open_floor": passes_open_floor,
        "passes_shear": passes_shear,
        "feasible": passes_drift and passes_budget and passes_open_floor and passes_shear,
    }


def analyze_infeasibility(
    runs: list[dict[str, Any]],
    constraints: dict[str, Any],
    building_spec: BuildingSpec,
) -> dict[str, Any]:
    """Detect physical constraint infeasibility and generate 3 clickable relaxation options."""
    if not runs:
        return {"infeasible": False, "feasible_count": 0, "proof_summary": "", "options": []}

    baseline_run = next((r for r in runs if int(r.get("iteration", 0)) == 0), runs[0])
    baseline_shear = float((baseline_run.get("summary") or {}).get("peak_base_shear_kn") or 0.0)
    candidates = [r for r in runs if int(r.get("iteration", 0)) > 0]
    if not candidates:
        return {"infeasible": False, "feasible_count": 0, "proof_summary": "", "options": []}

    feasible_runs = [
        r for r in candidates if _evaluate_run_feasibility(r, constraints, baseline_shear)["feasible"]
    ]
    if feasible_runs:
        return {
            "infeasible": False,
            "feasible_count": len(feasible_runs),
            "proof_summary": "",
            "options": [],
        }

    # Find best specialist representatives
    def _cost(r: dict[str, Any]) -> float:
        s = r.get("summary") or {}
        return float(s.get("estimated_retrofit_cost_usd") or s.get("total_cost_usd") or 0.0)

    def _drift(r: dict[str, Any]) -> float:
        return float((r.get("summary") or {}).get("max_drift_pct") or 99.0)

    passing_drift = [r for r in candidates if (r.get("summary") or {}).get("converged") and _drift(r) <= 2.0]
    pool = passing_drift if passing_drift else candidates

    cost_hawk = next((r for r in pool if (r.get("summary") or {}).get("specialist_tag") == "COST_HAWK"), None)
    if cost_hawk is None:
        cost_hawk = min(pool, key=_cost)

    open_bay = next(
        (r for r in pool if (r.get("summary") or {}).get("specialist_tag") == "OPEN_BAY"),
        None,
    )
    if open_bay is None:
        open_candidates = [r for r in pool if not _has_story1_braces(r)]
        open_bay = min(open_candidates, key=_cost) if open_candidates else min(pool, key=_cost)

    resilience = next(
        (r for r in pool if (r.get("summary") or {}).get("specialist_tag") == "RESILIENCE"),
        None,
    )
    if resilience is None:
        resilience = min(pool, key=_drift)

    budget_str = (
        f"${float(constraints['max_budget_usd']):,.0f}"
        if constraints.get("max_budget_usd")
        else "unconstrained"
    )
    proof_summary = (
        f"Zero designs satisfy all constraints simultaneously (Budget={budget_str}, "
        f"Target Drift<={float(constraints.get('target_drift_pct') or 2.0):.1f}%, "
        f"Open Ground={bool(constraints.get('forbid_story1_braces', False))}). "
        f"Lowest-cost passing steel bracing is ${_cost(cost_hawk):,.0f} ({_drift(cost_hawk):.2f}% drift); "
        f"open-ground Jacket+Damper is ${_cost(open_bay):,.0f} ({_drift(open_bay):.2f}% drift); "
        f"Base Isolation is ${_cost(resilience):,.0f} ({_drift(resilience):.2f}% drift)."
    )

    options = [
        {
            "id": "opt_preserve_budget",
            "title": "Preserve Minimum Budget",
            "badge": "COST HAWK",
            "rationale": "Allow Story 1 perimeter bracing or 2.0% Life Safety drift to minimize capital cost.",
            "relaxed_constraints": {
                "forbid_story1_braces": False,
                "target_drift_pct": max(2.0, float(constraints.get("target_drift_pct") or 2.0)),
                "max_budget_usd": round(max(float(constraints.get("max_budget_usd") or 0.0), _cost(cost_hawk) * 1.10), 2),
            },
            "projected_drift_pct": round(_drift(cost_hawk), 3),
            "projected_cost_usd": round(_cost(cost_hawk), 2),
            "recommended_run_id": cost_hawk.get("run_id"),
        },
        {
            "id": "opt_preserve_open_floor",
            "title": "Preserve Open Ground Floor",
            "badge": "OPEN BAY",
            "rationale": "Keep ground-floor shops unobstructed via Story 1 RC Jacketing + Viscous Dampers (+10% budget buffer).",
            "relaxed_constraints": {
                "forbid_story1_braces": True,
                "max_budget_usd": round(_cost(open_bay) * 1.10, 2),
                "target_drift_pct": max(float(constraints.get("target_drift_pct") or 2.0), round(_drift(open_bay) + 0.1, 2)),
            },
            "projected_drift_pct": round(_drift(open_bay), 3),
            "projected_cost_usd": round(_cost(open_bay), 2),
            "recommended_run_id": open_bay.get("run_id"),
        },
        {
            "id": "opt_max_resilience",
            "title": "Approve Base Isolation (IO <= 1.0%)",
            "badge": "RESILIENCE",
            "rationale": "Approve Lead-Rubber Base Isolation budget for Immediate Occupancy (<= 1.0% drift) & minimal uplift.",
            "relaxed_constraints": {
                "forbid_story1_braces": True,
                "target_drift_pct": 1.0,
                "max_budget_usd": round(_cost(resilience) * 1.10, 2),
            },
            "projected_drift_pct": round(_drift(resilience), 3),
            "projected_cost_usd": round(_cost(resilience), 2),
            "recommended_run_id": resilience.get("run_id"),
        },
    ]

    return {
        "infeasible": True,
        "feasible_count": 0,
        "proof_summary": proof_summary,
        "options": options,
    }
