"""Post-earthquake ATC-20-1 / ATC-20-2 safety evaluation, vision crack/damage tagging, and triage.

Supports both multimodal Gemini Vision damage extraction from post-earthquake building photos
(following the `google.genai` pattern in `engine/vision_twin.py` when `GOOGLE_API_KEY` is set)
and deterministic offline physics/observation-driven evaluation from field damage metrics or
OpenSeesPy `SimulationResult` outputs, plus municipal life-safety inspection prioritization.
"""

from __future__ import annotations

import io
import math
import os
from typing import Any, Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

from engine.schemas import BuildingSpec, SimulationResult


class ATC20VisionDamageSchema(BaseModel):
    """Structured multimodal post-earthquake visual damage extraction per ATC-20."""

    crack_width_mm: float = Field(
        default=0.8, ge=0.0, le=50.0, description="Estimated maximum structural crack width (mm)"
    )
    residual_drift_pct: float = Field(
        default=0.2, ge=0.0, le=15.0, description="Estimated permanent story lean / out-of-plumb (%)"
    )
    column_spalling: Literal["none", "minor", "moderate", "severe"] = Field(
        default="minor", description="Concrete cover spalling severity on primary RC columns"
    )
    rebar_buckling: bool = Field(
        default=False, description="Visible longitudinal rebar buckling or tie fracture"
    )
    shear_x_cracking: bool = Field(
        default=False, description="Diagonal shear X-cracking in columns, piers, or infill panels"
    )
    infill_out_of_plane: bool = Field(
        default=False, description="Out-of-plane bulging or partial collapse of masonry infill walls"
    )
    falling_hazard: bool = Field(
        default=False, description="Loose parapet, canopy, glazing, or cladding overhead hazard"
    )
    partial_collapse: bool = Field(
        default=False, description="Partial or soft-story collapse observed"
    )
    settlement_mm: float = Field(
        default=0.0, ge=0.0, le=500.0, description="Visible foundation settlement or ground fissure (mm)"
    )
    confidence_pct: int = Field(default=80, ge=0, le=100)
    inspector_notes: str = Field(
        default="Visual post-earthquake screening completed.",
        description="Concise structural damage summary",
    )


DEFAULT_MUNICIPAL_BUILDINGS: list[dict[str, Any]] = [
    {
        "id": "bldg_hosp_01",
        "name": "District Headquarters Trauma Hospital (Block B)",
        "occupancy_type": "hospital",
        "stories": 5,
        "floor_area_m2": 4800.0,
        "occupants": 340,
        "soft_story": True,
        "structural_system": "Non-Ductile RC Frame",
        "year_built": 1994,
        "site_class": "D",
        "distance_km": 6.5,
    },
    {
        "id": "bldg_sch_02",
        "name": "Govt. Girls Higher Secondary School",
        "occupancy_type": "school",
        "stories": 3,
        "floor_area_m2": 2100.0,
        "occupants": 520,
        "soft_story": False,
        "structural_system": "Unreinforced Masonry",
        "year_built": 1988,
        "site_class": "D",
        "distance_km": 8.0,
    },
    {
        "id": "bldg_plz_03",
        "name": "Blue Area Soft-Story Commercial Plaza",
        "occupancy_type": "commercial",
        "stories": 4,
        "floor_area_m2": 1800.0,
        "occupants": 145,
        "soft_story": True,
        "structural_system": "RC Frame",
        "year_built": 2001,
        "site_class": "E",
        "distance_km": 5.0,
    },
    {
        "id": "bldg_apt_04",
        "name": "Margalla View Residential Apartments",
        "occupancy_type": "residential",
        "stories": 6,
        "floor_area_m2": 3600.0,
        "occupants": 210,
        "soft_story": True,
        "structural_system": "RC Frame",
        "year_built": 2012,
        "site_class": "C",
        "distance_km": 12.0,
    },
    {
        "id": "bldg_wh_05",
        "name": "Industrial Estate Storage Facility",
        "occupancy_type": "industrial",
        "stories": 1,
        "floor_area_m2": 1500.0,
        "occupants": 22,
        "soft_story": False,
        "structural_system": "Steel Portal Frame",
        "year_built": 2018,
        "site_class": "D",
        "distance_km": 18.5,
    },
]


def _sim_attr(sim: SimulationResult | dict[str, Any] | None, key: str, default: Any = None) -> Any:
    if sim is None:
        return default
    if isinstance(sim, dict):
        return sim.get(key, default)
    return getattr(sim, key, default)


def _offline_photo_damage_heuristics(img: Image.Image) -> ATC20VisionDamageSchema:
    """Deterministic edge/contrast texture analysis for offline post-EQ photo screening."""
    gray = np.asarray(img.convert("L"), dtype=np.float32) / 255.0
    gx = np.abs(np.diff(gray, axis=1))
    gy = np.abs(np.diff(gray, axis=0))
    edge_density = float(np.mean(gx > 0.14) + np.mean(gy > 0.14)) * 0.5
    dark_void_ratio = float(np.mean(gray < 0.18))

    if edge_density > 0.22 and dark_void_ratio > 0.28:
        return ATC20VisionDamageSchema(
            crack_width_mm=3.6,
            residual_drift_pct=1.25,
            column_spalling="severe",
            rebar_buckling=True,
            shear_x_cracking=True,
            infill_out_of_plane=True,
            falling_hazard=True,
            partial_collapse=False,
            settlement_mm=22.0,
            confidence_pct=74,
            inspector_notes=(
                f"Offline texture heuristic (edge_density={edge_density:.2f}, dark_ratio={dark_void_ratio:.2f}): "
                "high-contrast fracture/spalling signatures detected."
            ),
        )
    if edge_density > 0.11 or dark_void_ratio > 0.16:
        return ATC20VisionDamageSchema(
            crack_width_mm=1.6,
            residual_drift_pct=0.45,
            column_spalling="minor",
            rebar_buckling=False,
            shear_x_cracking=True,
            infill_out_of_plane=False,
            falling_hazard=True,
            partial_collapse=False,
            settlement_mm=8.0,
            confidence_pct=76,
            inspector_notes=(
                f"Offline texture heuristic (edge_density={edge_density:.2f}): "
                "moderate diagonal infill cracking and localized cover distress."
            ),
        )
    return ATC20VisionDamageSchema(
        crack_width_mm=0.35,
        residual_drift_pct=0.10,
        column_spalling="none",
        rebar_buckling=False,
        shear_x_cracking=False,
        infill_out_of_plane=False,
        falling_hazard=False,
        partial_collapse=False,
        settlement_mm=0.0,
        confidence_pct=80,
        inspector_notes=(
            f"Offline texture heuristic (edge_density={edge_density:.2f}): "
            "no severe macro-cracking or story lean observed."
        ),
    )


def _extract_photo_damage(photo_bytes: bytes) -> tuple[ATC20VisionDamageSchema, str, list[str]]:
    """Run Gemini Vision ATC-20 damage extraction or deterministic offline fallback."""
    try:
        img = Image.open(io.BytesIO(photo_bytes))
        img.load()
    except Exception as exc:
        raise ValueError("Invalid or corrupted post-earthquake inspection image.") from exc

    img = img.convert("RGB")
    if img.width > 1280 or img.height > 1280:
        img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=90)
    jpeg_bytes = buf.getvalue()

    warnings: list[str] = []
    api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client()
            model_name = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
            prompt = (
                "Perform an ATC-20 post-earthquake structural safety inspection on this building photo. "
                "Estimate maximum crack width (mm), permanent story tilt / residual drift (%), column concrete "
                "spalling ('none','minor','moderate','severe'), rebar buckling, diagonal shear X-cracking, "
                "masonry infill out-of-plane instability, overhead falling hazards (parapets/glazing), "
                "partial/soft-story collapse, and foundation settlement (mm)."
            )
            resp = client.models.generate_content(
                model=model_name,
                contents=[
                    types.Part.from_bytes(data=jpeg_bytes, mime_type="image/jpeg"),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=ATC20VisionDamageSchema,
                    temperature=0.1,
                ),
            )
            parsed = ATC20VisionDamageSchema.model_validate_json(resp.text)
            return parsed, "gemini_vision", warnings
        except Exception as exc:
            warnings.append(f"Gemini Vision unavailable ({exc}); using deterministic offline heuristic.")
    else:
        warnings.append("No GOOGLE_API_KEY/GEMINI_API_KEY configured; using deterministic offline heuristic.")

    return _offline_photo_damage_heuristics(img), "offline_fallback", warnings


def _normalize_spalling(val: Any) -> str:
    if isinstance(val, bool):
        return "severe" if val else "none"
    s = str(val or "none").strip().lower()
    if s in ("severe", "heavy", "core_crushing", "major", "high"):
        return "severe"
    if s in ("moderate", "medium"):
        return "moderate"
    if s in ("minor", "light", "hairline", "spalling"):
        return "minor"
    return "none"


def evaluate_atc20_inspection(
    photo_bytes: bytes | None = None,
    damage_observations: dict[str, Any] | None = None,
    building_spec: BuildingSpec | dict[str, Any] | None = None,
    simulation_result: SimulationResult | dict[str, Any] | None = None,
    aftershock_pga_g: float = 0.25,
) -> dict[str, Any]:
    """Perform an ATC-20-1 / ATC-20-2 Rapid & Detailed Post-Earthquake Safety Evaluation.

    Synthesizes multimodal photo inspection, field inspector observations, and/or nonlinear
    OpenSeesPy simulation demands into an official GREEN (`INSPECTED`), YELLOW (`RESTRICTED USE`),
    or RED (`UNSAFE`) placard, triggered ATC-20 checklist, urgent shoring/barricade actions,
    and damaged-state aftershock collapse risk score.
    """
    obs = dict(damage_observations or {})
    warnings: list[str] = []
    evaluation_mode = "physics_and_observations"
    vision_summary: dict[str, Any] | None = None

    if photo_bytes is not None:
        v_schema, v_mode, v_warn = _extract_photo_damage(photo_bytes)
        warnings.extend(v_warn)
        evaluation_mode = v_mode
        vision_summary = v_schema.model_dump()
        for k, v in vision_summary.items():
            if k not in obs or obs[k] is None:
                obs[k] = v

    # Extract physics indicators if simulation_result is supplied
    max_drift_pct = float(_sim_attr(simulation_result, "max_drift_pct", 0.0) or 0.0)
    sim_res_drift = float(_sim_attr(simulation_result, "residual_drift_pct", 0.0) or 0.0)
    if sim_res_drift <= 0.0 and max_drift_pct > 0.85:
        sim_res_drift = max(0.0, 0.28 * (max_drift_pct - 0.85))
    max_ductility = float(_sim_attr(simulation_result, "max_ductility_ratio", 0.0) or 0.0)
    max_shear_dcr = float(_sim_attr(simulation_result, "max_shear_dcr", 0.0) or 0.0)
    max_joint_dcr = float(_sim_attr(simulation_result, "max_joint_dcr", 0.0) or 0.0)
    crushed_infills = int(_sim_attr(simulation_result, "crushed_infill_panels", 0) or 0)
    sim_settlement_mm = float(_sim_attr(simulation_result, "peak_footing_settlement_mm", 0.0) or 0.0)
    converged = bool(_sim_attr(simulation_result, "converged", True))
    plastic_hinges = _sim_attr(simulation_result, "plastic_hinge_elements") or []

    # Merge observed + simulated quantities conservatively
    crack_width_mm = float(obs.get("crack_width_mm", 0.0) or 0.0)
    if crack_width_mm <= 0.0 and max_drift_pct > 0.0:
        # Empirical drift-to-crack-width relation for RC frame / masonry bays
        crack_width_mm = round(max(0.1, 0.95 * (max_drift_pct**1.25)), 2)

    residual_drift_pct = max(
        float(obs.get("residual_drift_pct", 0.0) or 0.0),
        float(obs.get("tilt_pct", 0.0) or 0.0),
        sim_res_drift,
    )
    spalling = _normalize_spalling(obs.get("column_spalling"))
    if spalling == "none" and simulation_result is not None:
        if max_drift_pct >= 3.2 or max_ductility >= 3.5:
            spalling = "severe"
        elif max_drift_pct >= 1.8 or len(plastic_hinges) >= 4:
            spalling = "moderate"
        elif max_drift_pct >= 1.1 or len(plastic_hinges) >= 1:
            spalling = "minor"

    rebar_buckling = bool(obs.get("rebar_buckling", False)) or (
        simulation_result is not None and (max_drift_pct >= 3.6 or not converged)
    )
    shear_x_cracking = bool(obs.get("shear_x_cracking", False)) or (
        max_shear_dcr > 1.0 or max_joint_dcr > 1.05 or crushed_infills >= 2
    )
    infill_oop = bool(obs.get("infill_out_of_plane", False)) or (crushed_infills >= 1 and max_drift_pct >= 1.8)
    falling_hazard = (
        bool(obs.get("falling_hazard", False))
        or bool(obs.get("parapet_hazard", False))
        or infill_oop
    )
    partial_collapse = bool(obs.get("partial_collapse", False)) or (
        simulation_result is not None and (not converged or max_drift_pct >= 4.2)
    )
    settlement_mm = max(float(obs.get("settlement_mm", 0.0) or 0.0), sim_settlement_mm)
    gas_utility_hazard = bool(obs.get("utility_hazard", False))

    bldg_obj: BuildingSpec | None = None
    if isinstance(building_spec, BuildingSpec):
        bldg_obj = building_spec
    elif isinstance(building_spec, dict) and "story_heights" in building_spec:
        try:
            bldg_obj = BuildingSpec(**building_spec)
        except Exception:
            bldg_obj = None

    soft_story_vuln = (bldg_obj is not None and bldg_obj.soft_story_factor < 0.72) or bool(
        obs.get("soft_story_mechanism", False)
    )
    total_height_m = sum(bldg_obj.story_heights) if bldg_obj is not None else 10.5

    # --- Official ATC-20-1 Six-Point Safety Evaluation Checklist ---
    checklist: list[dict[str, Any]] = []

    # Criterion 1: Collapse, partial collapse, or building off foundation
    c1_sev = "SEVERE" if partial_collapse else "MINOR_NONE"
    checklist.append(
        {
            "criterion_id": "ATC20-1",
            "title": "Collapse, partial collapse, or building off foundation",
            "severity": c1_sev,
            "triggered_tag": "RED" if c1_sev == "SEVERE" else "GREEN",
            "notes": (
                "Partial/story collapse or dynamic instability detected."
                if partial_collapse
                else "Primary gravity load path remains standing."
            ),
        }
    )

    # Criterion 2: Building or any story noticeably leaning (residual drift)
    if residual_drift_pct >= 1.0 or max_drift_pct >= 3.5:
        c2_sev, c2_tag = "SEVERE", "RED"
        c2_note = f"Residual story lean {residual_drift_pct:.2f}% (peak drift {max_drift_pct:.2f}%) exceeds ATC-20 1.0% P-Delta stability limit."
    elif residual_drift_pct >= 0.30 or max_drift_pct >= 1.6:
        c2_sev, c2_tag = "MODERATE", "YELLOW"
        c2_note = f"Measurable story drift/lean ({residual_drift_pct:.2f}% residual, {max_drift_pct:.2f}% peak) warrants Detailed Engineering Evaluation."
    else:
        c2_sev, c2_tag = "MINOR_NONE", "GREEN"
        c2_note = f"Negligible permanent lean ({residual_drift_pct:.2f}%)."
    checklist.append(
        {
            "criterion_id": "ATC20-2",
            "title": "Building or individual story noticeably leaning / residual drift",
            "severity": c2_sev,
            "triggered_tag": c2_tag,
            "notes": c2_note,
        }
    )

    # Criterion 3: Racking damage to primary structural RC columns, beams, joints, walls
    if (
        rebar_buckling
        or spalling == "severe"
        or crack_width_mm >= 3.0
        or (shear_x_cracking and crack_width_mm >= 2.0)
        or max_shear_dcr >= 1.15
    ):
        c3_sev, c3_tag = "SEVERE", "RED"
        c3_note = (
            f"Severe primary member distress: crack_width={crack_width_mm:.2f}mm, "
            f"spalling={spalling}, rebar_buckling={rebar_buckling}, shear_X={shear_x_cracking}."
        )
    elif (
        spalling in ("minor", "moderate")
        or crack_width_mm >= 1.0
        or shear_x_cracking
        or max_shear_dcr >= 0.85
        or len(plastic_hinges) >= 2
    ):
        c3_sev, c3_tag = "MODERATE", "YELLOW"
        c3_note = (
            f"Localized structural cracking/yielding: crack_width={crack_width_mm:.2f}mm, "
            f"spalling={spalling}, plastic_hinges={len(plastic_hinges)}."
        )
    else:
        c3_sev, c3_tag = "MINOR_NONE", "GREEN"
        c3_note = f"Hairline or no structural cracking ({crack_width_mm:.2f}mm)."
    checklist.append(
        {
            "criterion_id": "ATC20-3",
            "title": "Racking damage to columns, beams, beam-column joints, or shear walls",
            "severity": c3_sev,
            "triggered_tag": c3_tag,
            "notes": c3_note,
        }
    )

    # Criterion 4: Parapet, chimney, glazing, or masonry infill falling hazard
    if infill_oop and soft_story_vuln and crack_width_mm >= 2.5:
        c4_sev, c4_tag = "SEVERE", "RED"
        c4_note = "Unstable out-of-plane masonry panels combined with soft-story mechanism threaten main egress."
    elif falling_hazard or infill_oop or crushed_infills >= 1:
        c4_sev, c4_tag = "MODERATE", "YELLOW"
        c4_note = "Overhead parapet/glazing/infill falling hazard; area barricade required around perimeter."
    else:
        c4_sev, c4_tag = "MINOR_NONE", "GREEN"
        c4_note = "No loose overhead non-structural falling hazards observed."
    checklist.append(
        {
            "criterion_id": "ATC20-4",
            "title": "Parapet, curtain wall glazing, or out-of-plane infill falling hazard",
            "severity": c4_sev,
            "triggered_tag": c4_tag,
            "notes": c4_note,
        }
    )

    # Criterion 5: Ground movement, slope instability, or foundation settlement
    if settlement_mm >= 50.0:
        c5_sev, c5_tag = "SEVERE", "RED"
        c5_note = f"Severe differential foundation settlement ({settlement_mm:.1f}mm >= 50mm)."
    elif settlement_mm >= 15.0:
        c5_sev, c5_tag = "MODERATE", "YELLOW"
        c5_note = f"Moderate foundation settlement ({settlement_mm:.1f}mm); monitor footing bearing."
    else:
        c5_sev, c5_tag = "MINOR_NONE", "GREEN"
        c5_note = f"Foundation stable (settlement {settlement_mm:.1f}mm)."
    checklist.append(
        {
            "criterion_id": "ATC20-5",
            "title": "Ground slope movement, liquefaction fissure, or foundation settlement",
            "severity": c5_sev,
            "triggered_tag": c5_tag,
            "notes": c5_note,
        }
    )

    # Criterion 6: Ruptured utilities / hazardous materials
    c6_sev = "MODERATE" if gas_utility_hazard else "MINOR_NONE"
    checklist.append(
        {
            "criterion_id": "ATC20-6",
            "title": "Gas leak, downed power lines, or ruptured pressurized water/sprinkler mains",
            "severity": c6_sev,
            "triggered_tag": "YELLOW" if gas_utility_hazard else "GREEN",
            "notes": (
                "Isolate gas/electrical mains immediately before entry."
                if gas_utility_hazard
                else "No acute utility hazard reported."
            ),
        }
    )

    tags = [c["triggered_tag"] for c in checklist]
    if "RED" in tags:
        tag_color = "RED"
        placard = "UNSAFE"
        official_placard = "UNSAFE (RED)"
        urdu_placard = "خطرناک — داخلہ سختی سے ممنوع (سرخ ٹیگ)"
        occupancy_permission = "DO NOT ENTER OR OCCUPY. Entry permitted only by authorized shoring crews under PE supervision."
    elif "YELLOW" in tags:
        tag_color = "YELLOW"
        placard = "RESTRICTED USE"
        official_placard = "RESTRICTED USE (YELLOW)"
        urdu_placard = "محدود استعمال — احتیاطی داخلہ (پیلا ٹیگ)"
        occupancy_permission = "Brief supervised entry only for essential retrieval/repairs; no continuous public occupancy until ATC-20-2 Detailed Evaluation."
    else:
        tag_color = "GREEN"
        placard = "INSPECTED"
        official_placard = "INSPECTED (GREEN)"
        urdu_placard = "محفوظ — معائنہ شدہ (سبز ٹیگ)"
        occupancy_permission = "Lawful occupancy permitted; monitor hairline cracks following strong aftershocks."

    # --- Damaged-State Aftershock Collapse Risk (Luco et al. residual capacity degradation) ---
    damage_degradation = 1.0
    if tag_color == "RED":
        damage_degradation = 0.42
    elif tag_color == "YELLOW":
        damage_degradation = 0.68
    if soft_story_vuln:
        damage_degradation *= 0.85

    theta_intact_g = 0.58 if not soft_story_vuln else 0.44
    theta_damaged_g = max(0.08, theta_intact_g * damage_degradation)
    z_after = math.log(max(aftershock_pga_g, 0.02) / theta_damaged_g) / (0.38 * math.sqrt(2.0))
    aftershock_collapse_prob = 0.5 * (1.0 + math.erf(z_after))
    if partial_collapse:
        aftershock_collapse_prob = max(aftershock_collapse_prob, 0.88)

    risk_score = min(
        100.0,
        round(
            100.0
            * (
                0.55 * aftershock_collapse_prob
                + (0.35 if tag_color == "RED" else (0.18 if tag_color == "YELLOW" else 0.03))
                + min(0.15, residual_drift_pct * 0.08)
            ),
            1,
        ),
    )

    # Urgent field engineering actions
    shoring_required = tag_color == "RED" or spalling in ("moderate", "severe") or shear_x_cracking
    barricade_radius_m = (
        round(1.5 * total_height_m, 1)
        if tag_color == "RED"
        else (round(0.6 * total_height_m, 1) if falling_hazard else 0.0)
    )
    urgent_actions: list[str] = []
    if tag_color == "RED":
        urgent_actions.append(
            f"Evacuate all occupants immediately and establish {barricade_radius_m}m exterior collapse cordon (1.5x building height)."
        )
        urgent_actions.append(
            "Shut off natural gas supply and main electrical transformer to prevent post-earthquake fire."
        )
    if shoring_required:
        urgent_actions.append(
            "Install emergency FEMA US&R heavy timber/steel tubular vertical post shores & raker bracing adjacent to damaged ground-story columns."
        )
    if falling_hazard:
        urgent_actions.append(
            "Barricade sidewalks beneath cracked parapets, storefront glazing, and out-of-plane masonry infills; remove loose masonry units."
        )
    if tag_color in ("RED", "YELLOW"):
        urgent_actions.append(
            "Commission PEC-registered Structural Engineer for ATC-20-2 Detailed Engineering Evaluation and ASCE 41 retrofit design."
        )
    if not urgent_actions:
        urgent_actions.append(
            "Document hairline plaster cracks with crack-width gauges and re-inspect if an M >= 5.0 aftershock occurs."
        )

    triggered_criteria = [c for c in checklist if c["triggered_tag"] != "GREEN"]

    return {
        "placard": placard,
        "placard_code": placard.replace(" ", "_"),
        "tag_color": tag_color,
        "official_placard": official_placard,
        "urdu_placard": urdu_placard,
        "occupancy_permission": occupancy_permission,
        "evaluation_mode": evaluation_mode,
        "synthesized_indicators": {
            "crack_width_mm": round(crack_width_mm, 2),
            "residual_drift_pct": round(residual_drift_pct, 3),
            "max_drift_pct": round(max_drift_pct, 3),
            "column_spalling": spalling,
            "rebar_buckling": rebar_buckling,
            "shear_x_cracking": shear_x_cracking,
            "infill_out_of_plane": infill_oop,
            "falling_hazard": falling_hazard,
            "partial_collapse": partial_collapse,
            "settlement_mm": round(settlement_mm, 1),
        },
        "criteria_checklist": checklist,
        "triggered_criteria_count": len(triggered_criteria),
        "shoring_required": shoring_required,
        "barricade_radius_m": barricade_radius_m,
        "urgent_actions": urgent_actions,
        "aftershock_pga_g": aftershock_pga_g,
        "aftershock_collapse_prob_pct": round(100.0 * aftershock_collapse_prob, 2),
        "aftershock_collapse_risk_score": risk_score,
        "vision_analysis": vision_summary,
        "warnings": warnings,
    }


def prioritize_post_eq_inspections(
    buildings: list[dict[str, Any]] | None = None,
    epicenter_pga_g: float = 0.35,
    available_teams: int = 3,
    inspection_hours_per_bldg: float = 1.5,
) -> dict[str, Any]:
    """Rank municipal buildings by Life-Safety Inspection Priority Index and dispatch ATC-20 teams.

    Priority Index = Shaken Intensity Factor * Structural Vulnerability * Occupancy Exposure * Critical Facility Weight.
    """
    bldg_list = list(buildings) if buildings else list(DEFAULT_MUNICIPAL_BUILDINGS)
    if epicenter_pga_g <= 0.0:
        raise ValueError("epicenter_pga_g must be positive.")
    n_teams = max(1, int(available_teams))

    site_amp_map = {"A": 0.80, "B": 0.90, "C": 1.15, "D": 1.30, "E": 1.60}
    facility_weight_map = {
        "hospital": 2.60,
        "emergency": 2.50,
        "school": 1.90,
        "university": 1.75,
        "shelter": 1.85,
        "commercial": 1.30,
        "assembly": 1.55,
        "residential": 1.15,
        "industrial": 0.85,
        "warehouse": 0.70,
    }

    scored: list[dict[str, Any]] = []
    for idx, b in enumerate(bldg_list):
        bid = str(b.get("id") or f"bldg_{idx + 1:02d}")
        name = str(b.get("name") or f"Building {idx + 1}")
        occ_type = str(b.get("occupancy_type", "commercial")).strip().lower()
        stories = max(1, int(b.get("stories", 3) or 3))
        area_m2 = max(80.0, float(b.get("floor_area_m2", stories * 350.0) or (stories * 350.0)))
        occupants = float(
            b.get("occupants")
            if b.get("occupants") is not None
            else (area_m2 / 28.0)
        )
        dist_km = max(0.5, float(b.get("distance_km", 8.0) or 8.0))
        site_cls = str(b.get("site_class", "D")).strip().upper()
        site_amp = site_amp_map.get(site_cls, 1.25)

        # Crustal attenuation from epicentral zone + site soil amplification
        if b.get("local_pga_g") is not None:
            local_pga_g = float(b["local_pga_g"])
        else:
            attenuation = 1.0 / math.sqrt(1.0 + (dist_km / 14.0) ** 2)
            local_pga_g = epicenter_pga_g * attenuation * site_amp

        # Structural vulnerability factor (1.0 = modern code, up to ~2.8 = unretrofitted URM/soft-story)
        vuln = 1.0
        sys_str = str(b.get("structural_system", "RC Frame")).lower()
        if "unreinforced" in sys_str or "urm" in sys_str:
            vuln += 0.75
        elif "non-ductile" in sys_str or "masonry" in sys_str:
            vuln += 0.45
        elif "steel" in sys_str:
            vuln -= 0.15

        soft_story = bool(b.get("soft_story", False)) or (
            float(b.get("soft_story_factor", 1.0) or 1.0) < 0.80
        )
        if soft_story:
            vuln += 0.55

        year_built = int(b.get("year_built", 2002) or 2002)
        if year_built < 2007:  # Pre-BCP-2007 seismic code era in Pakistan
            vuln += 0.30
        if stories >= 4:
            vuln += 0.15 * min(3, stories - 3)
        if bool(b.get("retrofitted", False)):
            vuln *= 0.52

        crit_weight = facility_weight_map.get(occ_type, 1.15)
        occ_factor = math.log10(max(10.0, occupants) + 5.0)  # smooth life-safety scaling
        shaken_factor = (local_pga_g / 0.25) ** 1.15

        raw_score = 22.0 * shaken_factor * vuln * occ_factor * crit_weight
        priority_index = round(min(100.0, max(1.0, raw_score)), 2)

        if priority_index >= 65.0 or (occ_type in ("hospital", "emergency") and local_pga_g >= 0.18):
            urgency_tier = "IMMEDIATE_TIER_1"
        elif priority_index >= 35.0:
            urgency_tier = "HIGH_TIER_2"
        else:
            urgency_tier = "ROUTINE_TIER_3"

        scored.append(
            {
                "id": bid,
                "name": name,
                "occupancy_type": occ_type,
                "stories": stories,
                "occupants": int(round(occupants)),
                "distance_km": round(dist_km, 2),
                "site_class": site_cls,
                "estimated_local_pga_g": round(local_pga_g, 3),
                "vulnerability_index": round(vuln, 2),
                "critical_facility_weight": crit_weight,
                "raw_priority_score": round(raw_score, 2),
                "priority_index": priority_index,
                "urgency_tier": urgency_tier,
            }
        )

    # Sort descending by raw_priority_score so ties near 100.0 still preserve exact physical order
    scored.sort(key=lambda item: item["raw_priority_score"], reverse=True)

    team_names = [
        f"ATC-20 Team {chr(65 + i)}" if i < 26 else f"ATC-20 Team {i + 1}"
        for i in range(n_teams)
    ]
    team_queues: list[dict[str, Any]] = [
        {"team_id": f"team_{i + 1}", "team_name": team_names[i], "total_hours": 0.0, "assigned_buildings": []}
        for i in range(n_teams)
    ]

    for rank_idx, item in enumerate(scored, start=1):
        item["rank"] = rank_idx
        # Assign to least-loaded field engineer team (greedy min-makespan dispatch)
        best_team = min(team_queues, key=lambda t: t["total_hours"])
        est_hrs = round(
            inspection_hours_per_bldg * (1.35 if item["stories"] >= 5 or item["occupancy_type"] == "hospital" else 1.0),
            2,
        )
        eta_start_hr = round(best_team["total_hours"], 2)
        best_team["total_hours"] = round(best_team["total_hours"] + est_hrs, 2)
        item["assigned_team"] = best_team["team_name"]
        item["eta_start_hours"] = eta_start_hr
        item["estimated_inspection_hours"] = est_hrs
        best_team["assigned_buildings"].append(
            {
                "rank": rank_idx,
                "id": item["id"],
                "name": item["name"],
                "urgency_tier": item["urgency_tier"],
                "eta_start_hours": eta_start_hr,
            }
        )

    makespan_hours = max((t["total_hours"] for t in team_queues), default=0.0)
    tier1_count = sum(1 for s in scored if s["urgency_tier"] == "IMMEDIATE_TIER_1")

    return {
        "epicenter_pga_g": epicenter_pga_g,
        "total_buildings": len(scored),
        "immediate_tier1_count": tier1_count,
        "available_teams": n_teams,
        "fleet_completion_hours": round(makespan_hours, 2),
        "prioritized_buildings": scored,
        "team_dispatch_plan": team_queues,
    }
