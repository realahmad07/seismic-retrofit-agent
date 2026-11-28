"""Step 2 Verification: Compare unretrofitted vs X-braced Lahore soft-story 3F under Muzaffarabad 2005 Z4."""

from engine.archetypes import lahore_soft_story_3f, muzaffarabad_2005_z4
from engine.schemas import BraceSpec
from engine.solver import run_simulation


def main() -> None:
    baseline = run_simulation(lahore_soft_story_3f, muzaffarabad_2005_z4, braces=None)

    # Story 1 X-braces along X-axis perimeter grid lines (y grid_line=0 and y grid_line=1)
    retrofit_braces = [
        BraceSpec(
            story=1,
            axis="X",
            bay_index=0,
            grid_line=0,
            pattern="X_BRACE",
            area_cm2=30.0,
        ),
        BraceSpec(
            story=1,
            axis="X",
            bay_index=0,
            grid_line=1,
            pattern="X_BRACE",
            area_cm2=30.0,
        ),
    ]
    retrofitted = run_simulation(
        lahore_soft_story_3f, muzaffarabad_2005_z4, braces=retrofit_braces
    )

    rows = [
        ("T1 (s)", f"{baseline.T1_sec:.3f}", f"{retrofitted.T1_sec:.3f}"),
        ("Converged", str(baseline.converged), str(retrofitted.converged)),
        (
            "Recoveries",
            str(baseline.convergence_recoveries),
            str(retrofitted.convergence_recoveries),
        ),
        (
            "Runtime (s)",
            f"{baseline.runtime_sec:.3f}",
            f"{retrofitted.runtime_sec:.3f}",
        ),
        (
            "Peak Drift (%)",
            f"{baseline.max_drift_pct:.2f}%",
            f"{retrofitted.max_drift_pct:.2f}%",
        ),
        (
            "Per-Story Drifts",
            ", ".join(
                f"S{s}:{d:.2f}%" for s, d in sorted(baseline.story_drifts_pct.items())
            ),
            ", ".join(
                f"S{s}:{d:.2f}%"
                for s, d in sorted(retrofitted.story_drifts_pct.items())
            ),
        ),
        (
            "Plastic Hinges Count",
            str(len(baseline.plastic_hinge_elements)),
            str(len(retrofitted.plastic_hinge_elements)),
        ),
        (
            "Steel Mass (kg)",
            f"{baseline.retrofit_steel_mass_kg:.1f}",
            f"{retrofitted.retrofit_steel_mass_kg:.1f}",
        ),
        (
            "Estimated Cost ($)",
            f"${baseline.estimated_retrofit_cost_usd:,.2f}",
            f"${retrofitted.estimated_retrofit_cost_usd:,.2f}",
        ),
        (
            "Passes BCP-2021 (<=2.0%)",
            str(baseline.passes_code),
            str(retrofitted.passes_code),
        ),
        (
            "Telemetry Frame Count",
            str(len(baseline.telemetry["frames"])),
            str(len(retrofitted.telemetry["frames"])),
        ),
    ]

    w_metric = max(len(r[0]) for r in rows) + 2
    w_base = max(len("Unretrofitted"), *(len(r[1]) for r in rows)) + 2
    w_ret = max(len("Retrofitted (X-Brace)"), *(len(r[2]) for r in rows)) + 2

    sep = f"+{'-' * w_metric}+{'-' * w_base}+{'-' * w_ret}+"
    print(
        "SeismicGuard Step 2 Verification: lahore_soft_story_3f @ muzaffarabad_2005_z4"
    )
    print(sep)
    print(
        f"| {'Metric':<{w_metric - 2}} | {'Unretrofitted':<{w_base - 2}} | {'Retrofitted (X-Brace)':<{w_ret - 2}} |"
    )
    print(sep)
    for metric, b_val, r_val in rows:
        print(
            f"| {metric:<{w_metric - 2}} | {b_val:<{w_base - 2}} | {r_val:<{w_ret - 2}} |"
        )
    print(sep)

    assert baseline.converged, "Baseline simulation did not converge"
    assert retrofitted.converged, "Retrofitted simulation did not converge"
    assert (
        baseline.passes_code is False
    ), f"Expected baseline to FAIL, got drift={baseline.max_drift_pct}%"
    assert (
        baseline.max_drift_pct > 2.0
    ), f"Expected baseline drift > 2.0%, got {baseline.max_drift_pct}%"
    assert (
        retrofitted.passes_code is True
    ), f"Expected retrofitted to PASS, got drift={retrofitted.max_drift_pct}%"
    assert (
        retrofitted.max_drift_pct <= 2.0
    ), f"Expected retrofitted drift <= 2.0%, got {retrofitted.max_drift_pct}%"
    assert (
        retrofitted.max_drift_pct < baseline.max_drift_pct
    ), "Expected retrofit to reduce drift"
    print("ALL ASSERTIONS PASSED")


if __name__ == "__main__":
    main()
