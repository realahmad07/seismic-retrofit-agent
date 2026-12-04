"""Cross-session episodic engineering memory and 12-D structural physics vector similarity retrieval."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import numpy as np

from agent.store import run_store
from engine.archetypes import SITE_CLASSES
from engine.bcp_hazard import PAKISTAN_CITIES, compute_bcp2021_hazard
from engine.schemas import BuildingSpec
from engine.solver import resolve_active_topology

FINGERPRINT_FEATURE_NAMES: tuple[str, ...] = (
    "story_count_norm",
    "total_height_norm",
    "aspect_ratio_h_bmin_norm",
    "plan_area_norm",
    "torsional_irregularity_index",
    "soft_story_stiffness_ratio",
    "column_volumetric_ratio",
    "beam_to_column_stiffness_ratio",
    "fundamental_period_proxy_norm",
    "concrete_fc_norm",
    "site_amplification_norm",
    "ground_floor_openness_constraint",
)

_SHAPE_IRREGULARITY_BASE: dict[str, float] = {
    "rect": 0.05,
    "rectangular": 0.05,
    "square": 0.05,
    "stepped": 0.45,
    "t-shape": 0.65,
    "t_shape": 0.65,
    "u-shape": 0.75,
    "u_shape": 0.75,
    "c-shape": 0.75,
    "l-shape": 0.85,
    "l_shape": 0.85,
    "irregular": 0.80,
}


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return float(max(lo, min(hi, val)))


def _compute_plan_metrics(building_spec: BuildingSpec) -> tuple[float, float, float]:
    """Compute active plan area (m^2), B_min (m), and torsional/shape irregularity index in [0, 1]."""
    topo = resolve_active_topology(building_spec)
    active_cells: set[tuple[int, int]] = topo["active_cells"]

    xs = [0.0]
    for dx in building_spec.x_bays:
        xs.append(xs[-1] + float(dx))
    ys = [0.0]
    for dy in building_spec.y_bays:
        ys.append(ys[-1] + float(dy))

    full_lx = max(xs[-1], 1e-3)
    full_ly = max(ys[-1], 1e-3)
    b_min = max(min(full_lx, full_ly), 1e-3)

    active_area = 0.0
    cx_mass_num = 0.0
    cy_mass_num = 0.0
    for iy, ix in active_cells:
        cell_a = float(building_spec.x_bays[ix]) * float(building_spec.y_bays[iy])
        cell_cx = 0.5 * (xs[ix] + xs[ix + 1])
        cell_cy = 0.5 * (ys[iy] + ys[iy + 1])
        active_area += cell_a
        cx_mass_num += cell_a * cell_cx
        cy_mass_num += cell_a * cell_cy

    active_area = max(active_area, 1e-3)
    cm_x = cx_mass_num / active_area
    cm_y = cy_mass_num / active_area

    # Geometric bounding-box center & perimeter column stiffness center
    active_nodes = topo["active_grid_nodes"]
    node_xs = [xs[ix] for ix, _ in active_nodes]
    node_ys = [ys[iy] for _, iy in active_nodes]
    bbox_cx = 0.5 * (min(node_xs) + max(node_xs))
    bbox_cy = 0.5 * (min(node_ys) + max(node_ys))
    cr_x = float(np.mean(node_xs)) if node_xs else bbox_cx
    cr_y = float(np.mean(node_ys)) if node_ys else bbox_cy

    ecc_x = abs(cm_x - 0.5 * (bbox_cx + cr_x)) / full_lx
    ecc_y = abs(cm_y - 0.5 * (bbox_cy + cr_y)) / full_ly
    ecc_norm = math.hypot(ecc_x, ecc_y)

    fill_ratio = active_area / max(full_lx * full_ly, 1e-3)
    void_index = _clamp(1.0 - fill_ratio, 0.0, 1.0)
    plan_elongation = _clamp((max(full_lx, full_ly) / b_min - 1.0) / 3.0, 0.0, 1.0)

    shape_key = (building_spec.footprint_shape or "Rect").strip().lower()
    shape_prior = _SHAPE_IRREGULARITY_BASE.get(shape_key, 0.50 if "shape" in shape_key else 0.10)

    irregularity_idx = _clamp(
        max(shape_prior, 0.45 * void_index + 0.35 * _clamp(ecc_norm * 4.0) + 0.20 * plan_elongation),
        0.0,
        1.0,
    )
    return active_area, b_min, irregularity_idx


def _compute_site_amplification(site_class: str = "D", city_id: str | None = None) -> float:
    """Compute effective site amplification factor combining soil Fa/Fv and regional seismic demand."""
    sc = (site_class or "D").strip().upper()
    if city_id and city_id.strip().lower() in PAKISTAN_CITIES:
        try:
            sc_bcp = sc if sc in ("A", "B", "C", "D", "E") else "D"
            haz = compute_bcp2021_hazard(city_id.strip().lower(), site_class=sc_bcp)
            # Combine soil site factor (0.5*(Fa + Fv)) and spectral SDS intensity
            amp = 0.5 * (float(haz["fa"]) + float(haz["fv"])) * (0.7 + 0.3 * min(float(haz["sds_g"]), 1.8))
            return _clamp((amp - 0.6) / 2.4, 0.05, 1.0)
        except Exception:
            pass

    site_info = SITE_CLASSES.get(sc, SITE_CLASSES["D"])
    fa = float(site_info.get("Fa", 1.25))
    fv = float(site_info.get("Fv", 1.65))
    raw_amp = 0.5 * (fa + fv)
    return _clamp((raw_amp - 0.8) / 1.4, 0.05, 1.0)


def compute_structural_fingerprint(
    building_spec: BuildingSpec | dict[str, Any],
    site_class: str = "D",
    city_id: str | None = None,
    forbid_story1_braces: bool = False,
) -> list[float]:
    """Compute a normalized 12-D structural physics feature vector for homologous project retrieval.

    Dimensions (all scaled smoothly into [0.0, 1.0]):
      0. story_count_norm: N_stories / 12
      1. total_height_norm: H_total / 45 m
      2. aspect_ratio_h_bmin_norm: (H_total / B_min) / 4.0
      3. plan_area_norm: log-scaled active floor plan area
      4. torsional_irregularity_index: shape/cell_mask eccentricity & re-entrant corner index
      5. soft_story_stiffness_ratio: effective ground-story lateral stiffness ratio vs upper stories
      6. column_volumetric_ratio: N_cols * b_c^2 / A_plan scaled by typical 0.04 reference
      7. beam_to_column_stiffness_ratio: (I_b / L_b) / (I_c / h_c) scaled
      8. fundamental_period_proxy_norm: Rayleigh/BCP empirical T1 proxy scaled to 2.0 s
      9. concrete_fc_norm: f'c (MPa) scaled across [10, 50] MPa
     10. site_amplification_norm: soil Fa/Fv & city hazard amplification factor
     11. ground_floor_openness_constraint: architectural openness & soft-story constraint indicator
    """
    if not isinstance(building_spec, BuildingSpec):
        building_spec = BuildingSpec.model_validate(building_spec)
    n_stories = len(building_spec.story_heights)
    h_total = float(sum(building_spec.story_heights))
    h_1 = float(building_spec.story_heights[0])
    h_typ = (
        float(np.mean(building_spec.story_heights[1:]))
        if n_stories > 1
        else h_1
    )

    plan_area, b_min, irregularity_idx = _compute_plan_metrics(building_spec)
    topo = resolve_active_topology(building_spec)
    n_cols = max(1, len(topo["active_grid_nodes"]))

    # 0. Story count normalized (1..12 stories)
    f0_stories = _clamp(n_stories / 12.0, 0.05, 1.0)

    # 1. Total height normalized (3..45 m)
    f1_height = _clamp(h_total / 45.0, 0.05, 1.0)

    # 2. Slenderness / aspect ratio H / B_min (0..4.0)
    aspect_ratio = h_total / max(b_min, 1.0)
    f2_aspect = _clamp(aspect_ratio / 4.0, 0.05, 1.0)

    # 3. Plan area log-normalized (25 m^2 .. 2500 m^2)
    f3_area = _clamp(math.log10(max(plan_area, 10.0) / 10.0) / math.log10(250.0), 0.05, 1.0)

    # 4. Torsional / plan shape irregularity index
    f4_torsion = _clamp(irregularity_idx, 0.02, 1.0)

    # 5. Soft-story lateral stiffness ratio: k1 / k_typ = soft_story_factor * (h_typ / h_1)^3
    height_stiff_ratio = (h_typ / max(h_1, 0.5)) ** 3
    soft_stiff_ratio = float(building_spec.soft_story_factor) * height_stiff_ratio
    f5_soft_story = _clamp(soft_stiff_ratio / 1.2, 0.05, 1.0)

    # 6. Column volumetric / plan density ratio: (n_cols * col_size^2) / plan_area
    col_area_ratio = (n_cols * (float(building_spec.col_size_m) ** 2)) / max(plan_area, 1.0)
    f6_col_vol = _clamp(col_area_ratio / 0.05, 0.05, 1.0)

    # 7. Beam-to-column flexural stiffness ratio: (I_b / L_avg) / (I_c / h_avg)
    i_col = (float(building_spec.col_size_m) ** 4) / 12.0
    i_beam = (float(building_spec.beam_w_m) * (float(building_spec.beam_h_m) ** 3)) / 12.0
    l_avg = float(np.mean(list(building_spec.x_bays) + list(building_spec.y_bays)))
    h_avg = h_total / max(n_stories, 1)
    k_beam_col = (i_beam / max(l_avg, 0.5)) / max(i_col / max(h_avg, 0.5), 1e-8)
    f7_beam_col = _clamp(k_beam_col / 2.0, 0.05, 1.0)

    # 8. Fundamental period physics proxy T1_approx (Rayleigh mass-stiffness scaling + BCP Ct*H^0.75)
    fc_mpa = float(building_spec.concrete_fc_kpa) / 1000.0
    ec_kpa = 4700.0 * math.sqrt(max(fc_mpa, 5.0)) * 1000.0
    k_story1 = max(
        1e2,
        n_cols * (12.0 * ec_kpa * i_col / (max(h_1, 1.0) ** 3)) * float(building_spec.soft_story_factor),
    )
    m_total_t = n_stories * n_cols * float(building_spec.floor_mass_per_node_t)
    t1_code = 0.075 * (max(h_total, 1.0) ** 0.75)
    t1_sdof = 2.0 * math.pi * math.sqrt(max(m_total_t, 1.0) / k_story1) * math.sqrt(max(n_stories, 1) * 0.55)
    t1_proxy = 0.5 * t1_code + 0.5 * t1_sdof
    f8_period = _clamp(t1_proxy / 2.0, 0.05, 1.0)

    # 9. Concrete compressive strength f'c normalized across [10 MPa, 50 MPa]
    f9_fc = _clamp((fc_mpa - 10.0) / 40.0, 0.05, 1.0)

    # 10. Site amplification factor
    f10_site = _compute_site_amplification(site_class=site_class, city_id=city_id)

    # 11. Ground-floor openness constraint (combines explicit forbid_story1_braces + soft plaza vulnerability)
    open_ground = 0.75 if forbid_story1_braces else 0.15
    if float(building_spec.soft_story_factor) < 0.85:
        open_ground += 0.25 * (1.0 - float(building_spec.soft_story_factor))
    f11_openness = _clamp(open_ground, 0.05, 1.0)

    vec = [
        round(f0_stories, 6),
        round(f1_height, 6),
        round(f2_aspect, 6),
        round(f3_area, 6),
        round(f4_torsion, 6),
        round(f5_soft_story, 6),
        round(f6_col_vol, 6),
        round(f7_beam_col, 6),
        round(f8_period, 6),
        round(f9_fc, 6),
        round(f10_site, 6),
        round(f11_openness, 6),
    ]
    return vec


def _fallback_fingerprint_from_legacy_item(item: dict[str, Any]) -> list[float]:
    """Synthesize a compatible 12-D fingerprint for legacy memory records lacking payload.structural_fingerprint."""
    stories = max(1, int(item.get("stories") or 3))
    h_est = stories * 3.3
    shape_key = str(item.get("footprint_shape") or "Rect").strip().lower()
    irreg = _SHAPE_IRREGULARITY_BASE.get(shape_key, 0.10)
    has_soft = bool(item.get("has_soft_story"))
    forbid_s1 = bool(item.get("forbid_story1_braces"))
    site_amp = _compute_site_amplification(
        site_class=str(item.get("site_class") or "D"),
        city_id=item.get("city_id"),
    )
    return [
        round(_clamp(stories / 12.0, 0.05, 1.0), 6),
        round(_clamp(h_est / 45.0, 0.05, 1.0), 6),
        round(_clamp((h_est / 9.0) / 4.0, 0.05, 1.0), 6),
        0.35,
        round(_clamp(irreg, 0.02, 1.0), 6),
        0.42 if has_soft else 0.83,
        0.35,
        0.45,
        round(_clamp((0.075 * (h_est**0.75)) / 2.0, 0.05, 1.0), 6),
        0.28,
        round(site_amp, 6),
        round(_clamp((0.75 if forbid_s1 else 0.15) + (0.10 if has_soft else 0.0), 0.05, 1.0), 6),
    ]


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """Compute bounded cosine similarity combined with RBF feature proximity in [0, 1]."""
    a = np.asarray(vec_a, dtype=float)
    b = np.asarray(vec_b, dtype=float)
    if a.shape != b.shape or a.size == 0:
        return 0.0
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a <= 1e-12 or norm_b <= 1e-12:
        return 0.0
    cos_raw = float(np.dot(a, b) / (norm_a * norm_b))
    # Since all 12 physics features are positive in [0.02, 1.0], raw cosine is high for positive vectors;
    # mean-centered / L2-sensitive sharpening ensures distinct buildings separate cleanly while identical = 1.0.
    l2_dist = float(np.linalg.norm(a - b)) / math.sqrt(float(a.size))
    proximity = math.exp(-2.2 * l2_dist)
    blended = 0.55 * max(0.0, min(1.0, cos_raw)) + 0.45 * proximity
    return round(float(max(0.0, min(1.0, blended))), 4)


def _classify_winning_tech(winning_run: dict[str, Any]) -> str:
    summary = winning_run.get("summary") or {}
    plan = winning_run.get("plan") or {}
    if summary.get("base_isolated") or (
        isinstance(plan.get("base_isolation"), dict) and plan["base_isolation"].get("enabled")
    ) or (
        isinstance(winning_run.get("base_isolation"), dict)
        and winning_run["base_isolation"].get("enabled")
    ):
        return "BASE_ISOLATION"
    braces = plan.get("braces") or winning_run.get("braces") or []
    dampers = plan.get("dampers") or winning_run.get("dampers") or []
    jackets = plan.get("jackets") or winning_run.get("jackets") or []
    if jackets and dampers and not braces:
        return "JACKET_AND_DAMPER"
    if braces and not dampers and not jackets:
        return "STEEL_BRACING"
    return "HYBRID"


def retrieve_engineering_memory(
    building_spec: BuildingSpec | dict[str, Any],
    site_class: str,
    city_id: str | None = None,
    forbid_story1_braces: bool = False,
    top_k: int = 3,
) -> dict[str, Any]:
    """Retrieve top-k verified structural engineering lessons via hybrid 12-D fingerprint cosine + rule similarity."""
    if not isinstance(building_spec, BuildingSpec):
        building_spec = BuildingSpec.model_validate(building_spec)
    all_lessons = run_store.list_memory_lessons(limit=50)
    query_fp = compute_structural_fingerprint(
        building_spec=building_spec,
        site_class=site_class,
        city_id=city_id,
        forbid_story1_braces=forbid_story1_braces,
    )

    n_stories = len(building_spec.story_heights)
    has_soft = building_spec.soft_story_factor < 0.85
    shape = building_spec.footprint_shape or "Rect"
    site = (site_class or "D").upper()

    scored: list[dict[str, Any]] = []
    for item in all_lessons:
        rule_score = 0.0
        if (item.get("footprint_shape") or "Rect") == shape:
            rule_score += 0.20
        item_stories = int(item.get("stories") or 0)
        if item_stories == n_stories:
            rule_score += 0.25
        elif abs(item_stories - n_stories) == 1:
            rule_score += 0.15
        if (item.get("site_class") or "D").upper() == site:
            rule_score += 0.15
        if bool(item.get("has_soft_story")) == has_soft:
            rule_score += 0.15
        if bool(item.get("forbid_story1_braces")) == bool(forbid_story1_braces):
            rule_score += 0.15
        if city_id and item.get("city_id") and item.get("city_id") == city_id:
            rule_score += 0.10
        rule_score = min(1.0, rule_score)

        payload = item.get("payload") or {}
        stored_fp = payload.get("structural_fingerprint")
        if isinstance(stored_fp, list) and len(stored_fp) == 12:
            item_fp = [float(v) for v in stored_fp]
        else:
            item_fp = _fallback_fingerprint_from_legacy_item(item)

        fp_cosine = _cosine_similarity(query_fp, item_fp)
        combined_score = round(min(1.0, 0.50 * rule_score + 0.50 * fp_cosine), 3)

        if combined_score >= 0.45:
            scored.append(
                {
                    "memory_id": item["memory_id"],
                    "similarity_score": round(combined_score, 2),
                    "rule_similarity": round(rule_score, 3),
                    "fingerprint_cosine": fp_cosine,
                    "winning_tech": item.get("winning_tech", "HYBRID"),
                    "max_drift_pct": round(float(item.get("max_drift_pct") or 0.0), 3),
                    "cost_usd": round(float(item.get("cost_usd") or 0.0), 2),
                    "lesson_text": str(item.get("lesson_text") or "")[:240],
                    "retrofit_hint": str(payload.get("retrofit_hint") or item.get("winning_tech", ""))[:120],
                    "structural_fingerprint": item_fp,
                }
            )

    scored.sort(key=lambda x: (x["similarity_score"], x["fingerprint_cosine"]), reverse=True)
    top_lessons = scored[:top_k]
    return {
        "memory_hits": len(top_lessons),
        "backend": run_store.db_backend,
        "query_fingerprint": query_fp,
        "feature_names": list(FINGERPRINT_FEATURE_NAMES),
        "lessons": top_lessons,
    }


def record_engineering_lesson(
    session_id: str,
    building_spec: BuildingSpec | dict[str, Any],
    winning_run: dict[str, Any],
    rejected_runs: list[dict[str, Any]] | None = None,
    site_class: str = "D",
    city_id: str | None = None,
    constraints: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Distill and persist a verified physical engineering lesson (< 240 chars) with 12-D fingerprint."""
    if not isinstance(building_spec, BuildingSpec):
        building_spec = BuildingSpec.model_validate(building_spec)
    summary = winning_run.get("summary") or {}
    if not summary.get("passes_code"):
        return {"saved": False, "reason": "Winning run did not pass code."}

    tech = _classify_winning_tech(winning_run)
    drift = float(summary.get("max_drift_pct") or 0.0)
    cost = float(summary.get("estimated_retrofit_cost_usd") or summary.get("total_cost_usd") or 0.0)
    n_stories = len(building_spec.story_heights)
    forbid_s1 = bool((constraints or {}).get("forbid_story1_braces", False))

    fingerprint = compute_structural_fingerprint(
        building_spec=building_spec,
        site_class=site_class,
        city_id=city_id,
        forbid_story1_braces=forbid_s1,
    )

    rejected_note = ""
    if rejected_runs:
        rejected_note = f" Rejected {len(rejected_runs)} trap(s)."

    lesson_text = (
        f"{n_stories}F {building_spec.footprint_shape} (Site {site_class}): "
        f"{tech} achieved {drift:.2f}% drift at ${cost:,.0f}.{rejected_note}"
    )[:240]

    memory_id = f"mem_{uuid4().hex[:10]}"
    record = {
        "memory_id": memory_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "session_id": session_id,
        "footprint_shape": building_spec.footprint_shape or "Rect",
        "stories": n_stories,
        "site_class": (site_class or "D").upper(),
        "city_id": city_id,
        "has_soft_story": building_spec.soft_story_factor < 0.85,
        "forbid_story1_braces": forbid_s1,
        "winning_tech": tech,
        "max_drift_pct": round(drift, 4),
        "cost_usd": round(cost, 2),
        "lesson_text": lesson_text,
        "payload": {
            "retrofit_hint": f"Prefer {tech} (~${cost:,.0f})",
            "run_id": winning_run.get("run_id"),
            "structural_fingerprint": fingerprint,
            "feature_names": list(FINGERPRINT_FEATURE_NAMES),
        },
    }
    run_store.save_memory_lesson(record)
    return {
        "saved": True,
        "memory_id": memory_id,
        "lesson_text": lesson_text,
        "winning_tech": tech,
        "structural_fingerprint": fingerprint,
    }
