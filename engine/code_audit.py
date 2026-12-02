"""Engineering code audit checks (SCWB, axial ratio, shear DCR, footing uplift, AISC brace)."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any

from engine.steel_catalog import match_aisc_section

STATUS_NOTICE = "PRELIMINARY DESIGN — REQUIRES LICENSED PEC/PE REVIEW"


def compute_code_audit(
    building: Any,
    braces: list[Any],
    jackets: list[Any],
    base_isolation: Any,
    peak_base_shear_kn: float,
    peak_footing_uplift_kn: float,
    max_drift_pct: float,
    record_members: list[Any],
    bcp_hazard: dict[str, Any] | None = None,
    max_torsion_ratio: float = 1.0,
    allowable_drift_pct: float = 2.0,
    base_isolated: bool = False,
    peak_isolator_disp_mm: float = 0.0,
) -> dict[str, Any]:
    """Compute preliminary ACI 318 / BCP-2021 / AISC 360 code audit metrics."""
    stories = int(getattr(building, "stories", 1))
    bay_widths_x = list(getattr(building, "x_bays", getattr(building, "bay_widths_x", [4.5])))
    bay_widths_y = list(getattr(building, "y_bays", getattr(building, "bay_widths_y", [4.5])))
    bays_x = len(bay_widths_x)
    bays_y = len(bay_widths_y)
    num_cols = max(1, (bays_x + 1) * (bays_y + 1))

    col_size = float(getattr(building, "col_size_m", 0.35))
    col_w = float(getattr(building, "col_width_m", col_size))
    col_d = float(getattr(building, "col_depth_m", col_size))
    beam_w = float(getattr(building, "beam_w_m", getattr(building, "beam_width_m", 0.30)))
    beam_h = float(getattr(building, "beam_h_m", getattr(building, "beam_depth_m", 0.45)))
    fc_kpa = float(getattr(building, "concrete_fc_kpa", getattr(building, "fc_kpa", 21000.0)))
    fy_kpa = float(getattr(building, "rebar_fy_kpa", getattr(building, "fy_kpa", 415000.0)))
    story_heights = list(getattr(building, "story_heights", [3.2] * stories))

    # 1. Strong-Column / Weak-Beam (SCWB) Ratio: sum(M_nc) / sum(M_nb) >= 1.20
    # Approximate nominal flexural capacities using Whitney stress block & reinforcement ratio
    rho_col = 0.015
    rho_beam = 0.010
    d_col = 0.88 * col_d
    d_beam = 0.88 * beam_h

    # Account for column jacketing if present
    jacket_map = {
        (int(getattr(j, "story", 0)), int(getattr(j, "col_index", -1))): j
        for j in (jackets or [])
    }
    sum_m_nc = 0.0
    sum_m_nb = 0.0

    # Evaluate at typical interior/exterior joint per story
    for s in range(1, stories + 1):
        j_spec = jacket_map.get((s, 0))
        if j_spec is not None:
            t_j = float(getattr(j_spec, "thickness_mm", 75.0)) / 1000.0
            eff_w = col_w + 2.0 * t_j
            eff_d = col_d + 2.0 * t_j
        else:
            eff_w = col_w
            eff_d = col_d
        m_nc_single = rho_col * eff_w * (0.88 * eff_d) ** 2 * fy_kpa * 0.90
        m_nb_single = rho_beam * beam_w * (d_beam**2) * fy_kpa * 0.90
        # 2 columns framing into joint vs 2 beams framing into joint
        sum_m_nc += 2.0 * m_nc_single
        sum_m_nb += 2.0 * m_nb_single

    scwb_ratio = sum_m_nc / max(sum_m_nb, 1e-6)
    scwb_ok = scwb_ratio >= 1.20

    # 2. Column Axial Load Ratio: P_u / (A_g * f_c) <= 0.40
    # Gravity load estimate: ~10 kN/m^2 per floor tributary area
    floor_area_m2 = sum(bay_widths_x) * sum(bay_widths_y)
    trib_area_per_col = floor_area_m2 / num_cols
    p_u_kn = stories * trib_area_per_col * 10.0
    a_g_m2 = col_w * col_d
    max_axial_ratio = p_u_kn / max(a_g_m2 * fc_kpa, 1e-6)
    axial_ok = max_axial_ratio <= 0.40

    # 3. Column Shear Check: V_u / (phi * V_n) <= 1.00
    v_u_kn = float(peak_base_shear_kn) / num_cols
    phi_shear = 0.75
    fc_mpa = fc_kpa / 1000.0
    # ACI 318 V_c = 0.17 * sqrt(f'c) * b_w * d (in N -> /1000 for kN), plus nominal stirrups V_s ~ 0.5 * V_c
    v_c_kn = 0.17 * math.sqrt(max(fc_mpa, 1.0)) * (col_w * 1000.0) * (d_col * 1000.0) / 1000.0
    v_n_kn = v_c_kn * 1.5
    max_shear_dcr = v_u_kn / max(phi_shear * v_n_kn, 1e-6)
    shear_ok = max_shear_dcr <= 1.00

    # 4. Foundation Footing Uplift
    uplift_kn = round(max(0.0, float(peak_footing_uplift_kn)), 2)
    uplift_warning = uplift_kn > 5.0

    # 5. AISC Brace Audit
    brace_matches: list[dict[str, Any]] = []
    max_kl_r = 0.0
    slenderness_ok = True
    for b in braces or []:
        story_idx = max(0, min(stories - 1, int(getattr(b, "story", 1)) - 1))
        h_s = story_heights[story_idx] if story_idx < len(story_heights) else 3.2
        axis = getattr(b, "axis", "X")
        bay_idx = int(getattr(b, "bay_index", 0))
        if axis == "X":
            w_b = bay_widths_x[bay_idx] if bay_idx < len(bay_widths_x) else 4.5
        else:
            w_b = bay_widths_y[bay_idx] if bay_idx < len(bay_widths_y) else 4.5
        pattern = getattr(b, "pattern", "X_BRACE")
        eff_w = w_b * 0.5 if pattern == "CHEVRON" else w_b
        length_m = math.hypot(eff_w, h_s)
        area_cm2 = float(getattr(b, "area_cm2", 25.0))
        matched = match_aisc_section(area_cm2=area_cm2, length_m=length_m)
        brace_matches.append(
            {
                "story": int(getattr(b, "story", 1)),
                "axis": axis,
                "bay_index": bay_idx,
                **matched,
            }
        )
        if matched["kl_r"] > max_kl_r:
            max_kl_r = matched["kl_r"]
        if not matched["slenderness_ok"]:
            slenderness_ok = False

    # 6. Deterministic SHA-256 audit_hash (first 16 hex chars)
    hash_payload = {
        "building_id": getattr(building, "id", None) or getattr(building, "name", "unknown"),
        "stories": stories,
        "peak_base_shear_kn": round(float(peak_base_shear_kn), 2),
        "peak_footing_uplift_kn": uplift_kn,
        "max_drift_pct": round(float(max_drift_pct), 4),
        "scwb_ratio": round(scwb_ratio, 4),
        "max_axial_ratio": round(max_axial_ratio, 4),
        "max_shear_dcr": round(max_shear_dcr, 4),
        "max_kl_r": round(max_kl_r, 2),
        "base_isolated": base_isolation is not None,
    }
    canonical = json.dumps(hash_payload, sort_keys=True, separators=(",", ":"))
    audit_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]

    # 7. Structured Code Clauses
    is_isolated = bool(base_isolated or (base_isolation is not None and getattr(base_isolation, "enabled", True)))
    sdc = (bcp_hazard or {}).get("seismic_design_category", "D")
    sds = (bcp_hazard or {}).get("sds_g", None)
    sds_str = f"Sds={sds:.3f}g, SDC {sdc}" if isinstance(sds, (int, float)) else f"SDC {sdc}"

    clauses: list[dict[str, Any]] = [
        {
            "code_ref": "BCP-2021 §1613.2",
            "standard": "BCP-2021",
            "title": "Seismic Hazard & Design Category",
            "formula_summary": "Sds = (2/3) * Fa * Ss; Sd1 = (2/3) * Fv * S1",
            "measured_value": sds_str,
            "limit_value": "Site-specific hazard spectrum",
            "status": "PASS",
            "engineer_note": "Design spectral parameters established per BCP-2021.",
        },
        {
            "code_ref": "ASCE 7 §12.12.1",
            "standard": "ASCE 7",
            "title": "Story Drift Limit",
            "formula_summary": "Delta_max <= Delta_a (allowable interstory drift)",
            "measured_value": f"{round(float(max_drift_pct), 3)}%",
            "limit_value": f"<= {round(float(allowable_drift_pct), 2)}%",
            "status": "PASS" if float(max_drift_pct) <= float(allowable_drift_pct) else "FAIL",
            "engineer_note": "Peak interstory drift ratio across all stories.",
        },
        {
            "code_ref": "ASCE 7 Table 12.3-1",
            "standard": "ASCE 7",
            "title": "Torsional Irregularity",
            "formula_summary": "delta_max / delta_avg <= 1.20 (regular) / 1.40 (extreme)",
            "measured_value": f"{round(float(max_torsion_ratio), 3)}",
            "limit_value": "<= 1.20",
            "status": "PASS" if float(max_torsion_ratio) <= 1.20 else ("WARN" if float(max_torsion_ratio) <= 1.40 else "FAIL"),
            "engineer_note": "Plan torsional amplification check.",
        },
        {
            "code_ref": "ACI 318 §18.7.3",
            "standard": "ACI 318",
            "title": "Strong-Column / Weak-Beam (SCWB)",
            "formula_summary": "sum(M_nc) / sum(M_nb) >= 1.20",
            "measured_value": f"{round(scwb_ratio, 3)}",
            "limit_value": ">= 1.20",
            "status": "PASS" if scwb_ok else "FAIL",
            "engineer_note": "Prevents soft-story column hinging mechanism.",
        },
        {
            "code_ref": "ACI 318 §18.7.5",
            "standard": "ACI 318",
            "title": "Column Axial Load Ratio",
            "formula_summary": "P_u / (A_g * f'c) <= 0.40",
            "measured_value": f"{round(max_axial_ratio, 3)}",
            "limit_value": "<= 0.40",
            "status": "PASS" if axial_ok else "FAIL",
            "engineer_note": "Limits gravity axial compression for ductile behavior.",
        },
        {
            "code_ref": "ACI 318 §18.7.6",
            "standard": "ACI 318",
            "title": "Column Shear Capacity",
            "formula_summary": "V_u / (phi * V_n) <= 1.00",
            "measured_value": f"{round(max_shear_dcr, 3)}",
            "limit_value": "<= 1.00",
            "status": "PASS" if shear_ok else "FAIL",
            "engineer_note": "Checks column shear demand-to-capacity ratio.",
        },
        {
            "code_ref": "ASCE 7 §12.13",
            "standard": "ASCE 7",
            "title": "Foundation Footing Uplift",
            "formula_summary": "T_uplift <= 5.0 kN (unanchored threshold)",
            "measured_value": f"{uplift_kn} kN",
            "limit_value": "<= 5.0 kN",
            "status": "WARN" if uplift_warning else "PASS",
            "engineer_note": "Tension anchors or grade beams required if uplift > 5 kN.",
        },
    ]

    if braces:
        clauses.append(
            {
                "code_ref": "AISC 341 §F2",
                "standard": "AISC 341",
                "title": "Braced Frame Slenderness",
                "formula_summary": "KL / r <= 200",
                "measured_value": f"{round(max_kl_r, 2)}",
                "limit_value": "<= 200",
                "status": "PASS" if slenderness_ok else "FAIL",
                "engineer_note": f"Evaluated across {len(brace_matches)} steel brace(s).",
            }
        )

    if is_isolated:
        clauses.append(
            {
                "code_ref": "ASCE 7 §17.5",
                "standard": "ASCE 7",
                "title": "Base Isolator Displacement Capacity",
                "formula_summary": "D_M <= 300 mm (typical LRB/FPS moat clearance)",
                "measured_value": f"{round(float(peak_isolator_disp_mm), 2)} mm",
                "limit_value": "<= 300.0 mm",
                "status": "PASS" if float(peak_isolator_disp_mm) <= 300.0 else "FAIL",
                "engineer_note": "Maximum horizontal isolator displacement demand.",
            }
        )

    return {
        "scwb_ratio": round(scwb_ratio, 3),
        "scwb_ok": scwb_ok,
        "max_axial_ratio": round(max_axial_ratio, 3),
        "axial_ok": axial_ok,
        "max_shear_dcr": round(max_shear_dcr, 3),
        "shear_ok": shear_ok,
        "peak_footing_uplift_kn": uplift_kn,
        "uplift_warning": uplift_warning,
        "brace_profiles": brace_matches,
        "max_kl_r": round(max_kl_r, 2),
        "slenderness_ok": slenderness_ok,
        "audit_hash": audit_hash,
        "status_notice": STATUS_NOTICE,
        "clauses": clauses,
    }
