"""Step 6 Verification: Multi-tech retrofits, bi-directional 100%/30% shaking, hysteresis, and IFC4 write-back."""

from __future__ import annotations

import ifcopenshell
import ifcopenshell.util.element

from engine.archetypes import lahore_soft_story_3f, muzaffarabad_2005_z4
from engine.ifc_exporter import export_retrofitted_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.schemas import BraceSpec, ColumnJacketSpec, DamperSpec, RetrofitPlan
from engine.solver import run_simulation


def main() -> None:
    print("=== 1. Bi-Directional Baseline (100% X + 30% Y) ===")
    base = run_simulation(
        lahore_soft_story_3f,
        muzaffarabad_2005_z4,
        bidirectional=True,
        excitation_angle_deg=0.0,
    )
    hyst = base.telemetry["hysteresis"]
    print(
        f"Baseline: drift={base.max_drift_pct:.2f}% (X={base.story_drifts_x_pct}, Y={base.story_drifts_y_pct}), "
        f"base_shear={base.peak_base_shear_kn:.1f} kN, torsion={base.max_torsion_ratio:.3f}, "
        f"hysteresis_pts={len(hyst)}, passes={base.passes_code}, t={base.runtime_sec:.3f}s"
    )
    assert base.converged is True
    assert base.passes_code is False
    assert base.peak_base_shear_kn > 0.0
    assert len(hyst) > 100
    assert base.max_torsion_ratio >= 1.0

    print(
        "\n=== 2. Open-Ground-Floor Retrofit (Zero Story 1 Braces: S1 Jacket + S1/S2 Viscous Dampers) ==="
    )
    open_plan = RetrofitPlan(
        jackets=[
            ColumnJacketSpec(
                story=1,
                added_thickness_m=0.12,
                concrete_fc_kpa=32000.0,
                rebar_ratio_boost=1.5,
            )
        ],
        dampers=[
            DamperSpec(
                story=1,
                axis="X",
                bay_index=0,
                grid_line=0,
                pattern="DIAGONAL",
                damping_coeff_kns_m=650.0,
            ),
            DamperSpec(
                story=1,
                axis="X",
                bay_index=0,
                grid_line=1,
                pattern="DIAGONAL",
                damping_coeff_kns_m=650.0,
            ),
            DamperSpec(
                story=2,
                axis="X",
                bay_index=0,
                grid_line=0,
                pattern="DIAGONAL",
                damping_coeff_kns_m=650.0,
            ),
            DamperSpec(
                story=2,
                axis="X",
                bay_index=0,
                grid_line=1,
                pattern="DIAGONAL",
                damping_coeff_kns_m=650.0,
            ),
        ],
    )
    open_res = run_simulation(
        lahore_soft_story_3f,
        muzaffarabad_2005_z4,
        retrofit_plan=open_plan,
        bidirectional=True,
    )
    assert open_res.converged is True
    assert (
        open_res.passes_code is True and open_res.max_drift_pct <= 2.0
    ), f"Open-ground failed: {open_res.max_drift_pct}%"
    assert open_res.damper_count == 4
    assert open_res.jacket_concrete_m3 > 0.0
    assert open_res.embodied_carbon_kg_co2e > 0.0
    assert open_res.runtime_sec < 5.0

    # Pure Story 1+2 Steel X-Brace comparison
    brace_plan = RetrofitPlan(
        braces=[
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
            BraceSpec(
                story=2,
                axis="X",
                bay_index=0,
                grid_line=0,
                pattern="X_BRACE",
                area_cm2=25.0,
            ),
            BraceSpec(
                story=2,
                axis="X",
                bay_index=0,
                grid_line=1,
                pattern="X_BRACE",
                area_cm2=25.0,
            ),
        ]
    )
    brace_res = run_simulation(
        lahore_soft_story_3f,
        muzaffarabad_2005_z4,
        retrofit_plan=brace_plan,
        bidirectional=True,
    )
    assert brace_res.converged is True

    rows = [
        (
            "Max Drift (%)",
            f"{base.max_drift_pct:.2f}%",
            f"{open_res.max_drift_pct:.2f}%",
            f"{brace_res.max_drift_pct:.2f}%",
        ),
        (
            "Peak Base Shear (kN)",
            f"{base.peak_base_shear_kn:.1f}",
            f"{open_res.peak_base_shear_kn:.1f}",
            f"{brace_res.peak_base_shear_kn:.1f}",
        ),
        (
            "Torsion Ratio",
            f"{base.max_torsion_ratio:.3f}",
            f"{open_res.max_torsion_ratio:.3f}",
            f"{brace_res.max_torsion_ratio:.3f}",
        ),
        (
            "Cost ($)",
            f"${base.estimated_retrofit_cost_usd:,.2f}",
            f"${open_res.estimated_retrofit_cost_usd:,.2f}",
            f"${brace_res.estimated_retrofit_cost_usd:,.2f}",
        ),
        (
            "Embodied Carbon (kg CO2e)",
            f"{base.embodied_carbon_kg_co2e:.1f}",
            f"{open_res.embodied_carbon_kg_co2e:.1f}",
            f"{brace_res.embodied_carbon_kg_co2e:.1f}",
        ),
        (
            "Runtime (s)",
            f"{base.runtime_sec:.3f}",
            f"{open_res.runtime_sec:.3f}",
            f"{brace_res.runtime_sec:.3f}",
        ),
        (
            "Passes BCP-2021",
            str(base.passes_code),
            str(open_res.passes_code),
            str(brace_res.passes_code),
        ),
    ]
    print(f"+{'-' * 27}+{'-' * 16}+{'-' * 20}+{'-' * 18}+")
    print(
        f"| {'Metric':<25} | {'Baseline':<14} | {'Jacket + Dampers':<18} | {'S1+S2 X-Braces':<16} |"
    )
    print(f"+{'-' * 27}+{'-' * 16}+{'-' * 20}+{'-' * 18}+")
    for m, v0, v1, v2 in rows:
        print(f"| {m:<25} | {v0:<14} | {v1:<18} | {v2:<16} |")
    print(f"+{'-' * 27}+{'-' * 16}+{'-' * 20}+{'-' * 18}+")

    print("\n=== 3. 90-Degree Rotated Shaking (30% X + 100% Y) ===")
    rot90 = run_simulation(
        lahore_soft_story_3f,
        muzaffarabad_2005_z4,
        bidirectional=True,
        excitation_angle_deg=90.0,
    )
    max_x = max(rot90.story_drifts_x_pct.values())
    max_y = max(rot90.story_drifts_y_pct.values())
    print(
        f"90-deg Shaking: converged={rot90.converged}, max_X={max_x:.2f}%, max_Y={max_y:.2f}%, t={rot90.runtime_sec:.3f}s"
    )
    assert rot90.converged is True
    assert (
        max_y > max_x
    ), f"Expected Y-axis drift to dominate at 90 deg, got X={max_x}% vs Y={max_y}%"

    print("\n=== 4. Bidirectional OpenBIM IFC4 Write-Back Export ===")
    src_ifc = "samples/lahore_plaza_3f.ifc"
    src_model = ifcopenshell.open(src_ifc)
    initial_member_count = len(src_model.by_type("IfcMember"))

    plaza_spec, _ = parse_ifc_to_building_spec(src_ifc)
    export_plan = RetrofitPlan(
        braces=[
            BraceSpec(
                story=2,
                axis="X",
                bay_index=0,
                grid_line=0,
                pattern="DIAGONAL",
                area_cm2=25.0,
            ),
            BraceSpec(
                story=2,
                axis="X",
                bay_index=0,
                grid_line=1,
                pattern="DIAGONAL",
                area_cm2=25.0,
            ),
        ],
        dampers=[
            DamperSpec(
                story=1,
                axis="X",
                bay_index=0,
                grid_line=0,
                pattern="DIAGONAL",
                damping_coeff_kns_m=650.0,
            ),
            DamperSpec(
                story=1,
                axis="X",
                bay_index=0,
                grid_line=1,
                pattern="DIAGONAL",
                damping_coeff_kns_m=650.0,
            ),
        ],
        jackets=[ColumnJacketSpec(story=1, added_thickness_m=0.12)],
    )
    export_sim = run_simulation(
        plaza_spec, muzaffarabad_2005_z4, retrofit_plan=export_plan, bidirectional=True
    )
    export_meta = export_retrofitted_ifc(
        building_spec=plaza_spec,
        retrofit_plan=export_plan,
        sim_result=export_sim,
        output_path="exports/test_retrofitted_plaza.ifc",
        source_ifc_path=src_ifc,
    )
    print("Export summary:", export_meta)
    assert (
        export_meta["validation_errors"] == 0
    ), f"IFC4 validation failed: {export_meta}"

    exported_model = ifcopenshell.open(export_meta["output_path"])
    final_member_count = len(exported_model.by_type("IfcMember"))
    expected_added = (
        export_meta["added_brace_members"] + export_meta["added_damper_members"]
    )
    assert final_member_count == initial_member_count + expected_added
    bldg = exported_model.by_type("IfcBuilding")[0]
    psets = ifcopenshell.util.element.get_psets(bldg)
    assert "Pset_SeismicGuardRetrofit" in psets
    print("Pset_SeismicGuardRetrofit:", psets["Pset_SeismicGuardRetrofit"])

    print(
        "\nALL STEP 6 MULTI-TECH, BI-DIRECTIONAL, HYSTERESIS & IFC4 EXPORT ASSERTIONS PASSED"
    )


def test_step6() -> None:
    main()


if __name__ == "__main__":
    main()
