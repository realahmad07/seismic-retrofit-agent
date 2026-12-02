"""FastAPI SSE server and 3D OpenBIM/OpenSeesPy API for SeismicGuard."""

from __future__ import annotations

import asyncio
import json
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any, AsyncGenerator, Literal, Sequence
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent.seismic_agent import run_retrofit_session_stream
from agent.store import run_store
from agent.tools import compute_pareto_frontier
from engine.archetypes import (
    ARCHETYPES,
    GROUND_MOTIONS,
    SITE_CLASSES,
    SiteClass,
    get_archetype,
    get_ground_motion,
    list_all_ground_motions,
    register_custom_ground_motion,
)
from engine.bcp_hazard import (
    PAKISTAN_CITIES,
    RISK_CATEGORIES,
    compute_bcp2021_hazard,
)
from engine.city_map import (
    building_footprint_to_spec,
    evaluate_city_triage,
    fetch_air_uni_kharian_osm,
    fetch_osm_neighborhood,
    get_city_map_preset,
    list_city_map_presets,
    sanitize_city_layout,
)
from engine.dxf_exporter import export_retrofit_dxf
from engine.ifc_exporter import export_retrofitted_ifc
from engine.ifc_generator import generate_ifc_from_spec, generate_sample_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.pdf_report import (
    generate_engineering_dossier_pdf,
    generate_portfolio_triage_pdf,
)
from engine.portfolio import (
    MUNICIPAL_PORTFOLIO_PRESETS,
    USD_TO_PKR,
    run_municipal_portfolio_triage,
    solve_municipal_knapsack,
)
from engine.schemas import (
    BaseIsolationSpec,
    BraceSpec,
    BuildingSpec,
    ColumnJacketSpec,
    DamperSpec,
    RetrofitConstraints,
    RetrofitPlan,
    SimulationResult,
)
from engine.seismograph import ensure_sample_at2, parse_seismograph_bytes
from engine.solver import resolve_active_topology, run_simulation
from engine.spectrum import compute_response_spectrum
from engine.vision_twin import analyze_building_photo, ensure_sample_building_photo
from engine.vv_benchmark import run_vv_benchmark

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOADS_DIR = BASE_DIR / "uploads"
SAMPLES_DIR = BASE_DIR / "samples"
EXPORTS_DIR = BASE_DIR / "exports"
STATIC_DIR.mkdir(exist_ok=True)
UPLOADS_DIR.mkdir(exist_ok=True)
SAMPLES_DIR.mkdir(exist_ok=True)
EXPORTS_DIR.mkdir(exist_ok=True)

SAMPLE_IFC_PATH = SAMPLES_DIR / "lahore_plaza_3f.ifc"
if not SAMPLE_IFC_PATH.is_file():
    generate_sample_ifc(str(SAMPLE_IFC_PATH))
SAMPLE_PHOTO_PATH = Path(
    ensure_sample_building_photo(str(SAMPLES_DIR / "lahore_plaza_photo.png"))
)
SAMPLE_AT2_PATH = Path(
    ensure_sample_at2(str(SAMPLES_DIR / "kashmir_2005_nearfault.at2"))
)

app = FastAPI(
    title="SeismicGuard API",
    description="Autonomous 3D nonlinear seismic retrofit optimization platform (OpenSeesPy + OpenBIM + Google ADK).",
    version="1.0.0",
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class QuickSimulateRequest(BaseModel):
    source_type: Literal["archetype", "ifc"] = "archetype"
    source_id_or_path: str = "lahore_soft_story_3f"
    ground_motion_id: str = "muzaffarabad_2005_z4"
    session_id: str | None = None
    forbid_story1_braces: bool = False
    target_drift_pct: float = 2.0
    max_budget_usd: float | None = None
    max_base_shear_ratio: float | None = None
    site_class: SiteClass = "D"
    aftershock: bool = False
    city_id: str | None = None
    risk_category: str = "II"
    masonry_infill: bool = False


class CustomSimulateRequest(BaseModel):
    braces: list[BraceSpec] = Field(default_factory=list)
    dampers: list[DamperSpec] = Field(default_factory=list)
    jackets: list[ColumnJacketSpec] = Field(default_factory=list)
    base_isolation: BaseIsolationSpec | None = None
    label: str = "Manual 3D Edit"
    run_red_team: bool = False
    base_run_id: str | None = None
    city_id: str | None = None
    risk_category: str | None = None
    masonry_infill: bool | None = None


class CopilotRequest(BaseModel):
    message: str = Field(..., min_length=1)
    active_run_id: str | None = None


class PortfolioTriageRequest(BaseModel):
    budget_usd: float | None = None
    budget_pkr: float | None = None
    ground_motion_id: str = "muzaffarabad_2005_z4"
    objective: Literal["lives_and_value", "lives_only", "max_roi"] = "lives_and_value"
    include_active_session_id: str | None = None
    forbid_story1_braces: bool = False


class PortfolioReallocateRequest(BaseModel):
    budget_usd: float = Field(..., ge=0.0)
    objective: Literal["lives_and_value", "lives_only", "max_roi"] = "lives_and_value"


class CityMapFetchOsmRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    radius_m: int = Field(default=280, ge=100, le=600)
    pga_g: float | None = Field(default=None, ge=0.05, le=1.5)
    site_class: SiteClass | None = None
    budget_usd: float = Field(default=55000.0, ge=0.0)


class CityMapTriageRequest(BaseModel):
    buildings: list[dict[str, Any]]
    pga_g: float = Field(..., ge=0.05, le=1.5)
    site_class: SiteClass = "D"
    budget_usd: float = Field(default=55000.0, ge=0.0)


class CityMapEnterTier2Request(BaseModel):
    building: dict[str, Any]
    ground_motion_id: str | None = None
    site_class: SiteClass = "D"
    city_id: str | None = None
    masonry_infill: bool = True
    forbid_story1_braces: bool | None = None


def _validate_retrofit_grid_bounds(
    building: BuildingSpec,
    braces: Sequence[BraceSpec],
    dampers: Sequence[DamperSpec],
    jackets: Sequence[ColumnJacketSpec],
) -> None:
    """Validate that all brace, damper, and column jacket indices lie within active BuildingSpec bounds."""
    n_stories = len(building.story_heights)
    n_x_bays = len(building.x_bays)
    n_y_bays = len(building.y_bays)
    topo = resolve_active_topology(building)
    active_x_bays = topo["active_x_bays"]
    active_y_bays = topo["active_y_bays"]

    def _check_bay_element(kind: str, idx: int, item: BraceSpec | DamperSpec) -> None:
        if not (1 <= item.story <= n_stories):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{kind}[{idx}] story={item.story} is out of bounds "
                    f"(valid: 1..{n_stories})."
                ),
            )
        if item.axis == "X":
            if not (0 <= item.bay_index < n_x_bays):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{kind}[{idx}] bay_index={item.bay_index} is out of bounds "
                        f"for axis='X' (valid: 0..{n_x_bays - 1})."
                    ),
                )
            if not (0 <= item.grid_line <= n_y_bays):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{kind}[{idx}] grid_line={item.grid_line} is out of bounds "
                        f"for axis='X' (valid: 0..{n_y_bays})."
                    ),
                )
            if (item.grid_line, item.bay_index) not in active_x_bays:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{kind}[{idx}] X bay (grid_line={item.grid_line}, bay_index={item.bay_index}) "
                        f"is inactive/void for footprint '{building.footprint_shape}'."
                    ),
                )
        else:
            if not (0 <= item.bay_index < n_y_bays):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{kind}[{idx}] bay_index={item.bay_index} is out of bounds "
                        f"for axis='Y' (valid: 0..{n_y_bays - 1})."
                    ),
                )
            if not (0 <= item.grid_line <= n_x_bays):
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{kind}[{idx}] grid_line={item.grid_line} is out of bounds "
                        f"for axis='Y' (valid: 0..{n_x_bays})."
                    ),
                )
            if (item.grid_line, item.bay_index) not in active_y_bays:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{kind}[{idx}] Y bay (grid_line={item.grid_line}, bay_index={item.bay_index}) "
                        f"is inactive/void for footprint '{building.footprint_shape}'."
                    ),
                )

    for idx, brace in enumerate(braces):
        _check_bay_element("braces", idx, brace)
    for idx, damper in enumerate(dampers):
        _check_bay_element("dampers", idx, damper)
    for idx, jacket in enumerate(jackets):
        if not (1 <= jacket.story <= n_stories):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"jackets[{idx}] story={jacket.story} is out of bounds "
                    f"(valid: 1..{n_stories})."
                ),
            )


def _is_gemini_configured() -> bool:
    key = (os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip()
    return bool(key and key != "your_gemini_api_key_here")


def _load_building(source_type: str, source_id_or_path: str) -> BuildingSpec:
    kind = source_type.strip().lower()
    if kind == "archetype":
        return get_archetype(source_id_or_path.strip())
    if kind == "ifc":
        target = Path(source_id_or_path.strip())
        if not target.is_absolute():
            target = BASE_DIR / target
        spec, _ = parse_ifc_to_building_spec(str(target))
        return spec
    raise ValueError(f"Unsupported source_type '{source_type}'")


def _summarize_result(
    res: SimulationResult,
    *,
    iteration: int,
    label: str,
    rationale: str = "",
    baseline_drift_pct: float | None = None,
) -> dict[str, Any]:
    hinge_counts = Counter(int(item["story"]) for item in res.plastic_hinge_elements)
    critical_story = (
        max(res.story_drifts_pct, key=lambda s: res.story_drifts_pct[s])
        if res.story_drifts_pct
        else 1
    )
    summary: dict[str, Any] = {
        "iteration": iteration,
        "label": label,
        "converged": res.converged,
        "convergence_recoveries": res.convergence_recoveries,
        "T1_sec": res.T1_sec,
        "site_class": res.site_class,
        "aftershock_enabled": res.aftershock_enabled,
        "mainshock_max_drift_pct": res.mainshock_max_drift_pct,
        "residual_drift_pct": res.residual_drift_pct,
        "aftershock_max_drift_pct": res.aftershock_max_drift_pct,
        "sa_at_T1_g": res.sa_at_T1_g,
        "response_spectrum": res.response_spectrum,
        "max_drift_pct": res.max_drift_pct,
        "code_limit_drift_pct": res.code_limit_drift_pct,
        "passes_code": res.passes_code,
        "story_drifts_pct": res.story_drifts_pct,
        "story_drifts_x_pct": res.story_drifts_x_pct,
        "story_drifts_y_pct": res.story_drifts_y_pct,
        "peak_base_shear_kn": res.peak_base_shear_kn,
        "max_torsion_ratio": res.max_torsion_ratio,
        "torsional_irregularity": res.torsional_irregularity,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": len(res.plastic_hinge_elements),
        "plastic_hinges_by_story": dict(sorted(hinge_counts.items())),
        "critical_story": critical_story,
        "retrofit_steel_mass_kg": res.retrofit_steel_mass_kg,
        "damper_count": res.damper_count,
        "jacket_concrete_m3": res.jacket_concrete_m3,
        "estimated_retrofit_cost_usd": res.estimated_retrofit_cost_usd,
        "total_cost_usd": res.estimated_retrofit_cost_usd,
        "embodied_carbon_kg_co2e": res.embodied_carbon_kg_co2e,
        "boq": res.boq,
        "code_audit": res.code_audit,
        "phasing_schedule": getattr(res, "phasing_schedule", {}),
        "city_id": getattr(res, "city_id", None),
        "risk_category": getattr(res, "risk_category", "II"),
        "bcp_hazard": getattr(res, "bcp_hazard", None),
        "masonry_infill_enabled": getattr(res, "masonry_infill_enabled", False),
        "infill_panel_count": getattr(res, "infill_panel_count", 0),
        "crushed_infill_panels": getattr(res, "crushed_infill_panels", 0),
        "base_isolated": getattr(res, "base_isolated", False),
        "isolator_count": getattr(res, "isolator_count", 0),
        "peak_isolator_disp_mm": getattr(res, "peak_isolator_disp_mm", 0.0),
        "isolation_shear_reduction_pct": getattr(res, "isolation_shear_reduction_pct", 0.0),
        "runtime_sec": res.runtime_sec,
    }
    if rationale:
        summary["rationale"] = rationale
    if baseline_drift_pct is not None:
        summary["drift_reduction_pct"] = round(
            baseline_drift_pct - res.max_drift_pct, 4
        )
    return summary


def _select_balanced_perimeter_bays(
    building: BuildingSpec,
) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Select balanced active perimeter (grid_line, bay_index) pairs along X and Y axes."""
    topo = resolve_active_topology(building)
    active_x = topo["active_x_bays"]
    active_y = topo["active_y_bays"]

    if building.cell_mask is None:
        x_lines = [0] if len(building.y_bays) == 0 else [0, len(building.y_bays)]
        y_lines = [0] if len(building.x_bays) == 0 else [0, len(building.x_bays)]
        x_sel = [(g, 0) for g in x_lines if (g, 0) in active_x]
        y_sel = [(g, 0) for g in y_lines if (g, 0) in active_y]
        return x_sel, y_sel

    def _pick_axis_bays(
        bays_map: dict[tuple[int, int], bool], n_bays_along_axis: int
    ) -> list[tuple[int, int]]:
        perim = sorted(k for k, is_p in bays_map.items() if is_p)
        if not perim:
            perim = sorted(bays_map.keys())
        if not perim:
            return []

        by_grid: dict[int, list[int]] = {}
        for g, b in perim:
            by_grid.setdefault(g, []).append(b)

        g_min = min(by_grid)
        g_max = max(by_grid)
        mid_idx = (n_bays_along_axis - 1) / 2.0
        center_bay = round(mid_idx)
        chosen: list[tuple[int, int]] = []

        target_lines = [g_min] if g_min == g_max else [g_min, g_max]
        for g in target_lines:
            bays = sorted(by_grid[g])
            if len(bays) >= 2 and center_bay not in bays and bays[0] < center_bay < bays[-1]:
                chosen.append((g, bays[0]))
                chosen.append((g, bays[-1]))
            else:
                best_b = min(bays, key=lambda b: (abs(b - mid_idx), b))
                chosen.append((g, best_b))
        return chosen

    return (
        _pick_axis_bays(active_x, len(building.x_bays)),
        _pick_axis_bays(active_y, len(building.y_bays)),
    )


def _build_xy_braces(
    building: BuildingSpec,
    stories: Sequence[int],
    pattern: Literal["X_BRACE", "DIAGONAL"] = "DIAGONAL",
    area_cm2: float = 25.0,
) -> list[BraceSpec]:
    x_sel, y_sel = _select_balanced_perimeter_bays(building)
    braces: list[BraceSpec] = []
    for s in stories:
        for g, b in x_sel:
            braces.append(
                BraceSpec(
                    story=s,
                    axis="X",
                    bay_index=b,
                    grid_line=g,
                    pattern=pattern,
                    area_cm2=area_cm2,
                )
            )
        for g, b in y_sel:
            braces.append(
                BraceSpec(
                    story=s,
                    axis="Y",
                    bay_index=b,
                    grid_line=g,
                    pattern=pattern,
                    area_cm2=area_cm2,
                )
            )
    return braces


def _run_quick_red_team(
    building: BuildingSpec,
    plan: RetrofitPlan,
    target_drift_pct: float,
    baseline_shear: float,
    max_base_shear_ratio: float | None,
    site_class: str = "D",
    aftershock: bool = False,
) -> dict[str, Any]:
    matrix = [
        ("muzaffarabad_2005_z4_0deg", "muzaffarabad_2005_z4", 0.0),
        ("muzaffarabad_2005_z4_90deg", "muzaffarabad_2005_z4", 90.0),
        ("quetta_chaman_z4_0deg", "quetta_chaman_z4", 0.0),
        ("islamabad_margalla_z3_0deg", "islamabad_margalla_z3", 0.0),
    ]
    scenarios: list[dict[str, Any]] = []
    failure_reasons: list[str] = []
    for name, gm_id, angle in matrix:
        gm = get_ground_motion(gm_id)
        res = run_simulation(
            building,
            gm,
            retrofit_plan=plan,
            bidirectional=True,
            excitation_angle_deg=angle,
            site_class=site_class,
            aftershock=aftershock,
        )
        ok_d = res.converged and res.max_drift_pct <= target_drift_pct
        ok_t = res.max_torsion_ratio <= 1.25
        ok_s = (
            max_base_shear_ratio is None
            or baseline_shear <= 0.0
            or res.peak_base_shear_kn <= baseline_shear * max_base_shear_ratio
        )
        passed = ok_d and ok_t and ok_s
        if not ok_d:
            failure_reasons.append(
                f"{name}: drift {res.max_drift_pct:.2f}% > {target_drift_pct:.2f}%"
            )
        if not ok_t:
            failure_reasons.append(
                f"{name}: torsion {res.max_torsion_ratio:.3f} > 1.25"
            )
        if not ok_s:
            failure_reasons.append(
                f"{name}: shear {res.peak_base_shear_kn:.1f} kN exceeded cap"
            )
        scenarios.append(
            {
                "name": name,
                "max_drift_pct": res.max_drift_pct,
                "max_torsion_ratio": res.max_torsion_ratio,
                "peak_base_shear_kn": res.peak_base_shear_kn,
                "passed": passed,
            }
        )
    worst = max(scenarios, key=lambda sc: sc["max_drift_pct"])
    return {
        "red_team_passed": all(sc["passed"] for sc in scenarios),
        "scenarios": scenarios,
        "worst_case_scenario": worst["name"],
        "failure_reasons": failure_reasons,
    }


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the dark-mode Three.js HUD application."""
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(
            status_code=404, detail="Frontend static/index.html not found."
        )
    return FileResponse(str(index_file))


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    """Report solver, Gemini API key, and database backend status."""
    opensees_ready = False
    try:
        import openseespy.opensees as _ops  # noqa: F401

        opensees_ready = True
    except Exception:
        opensees_ready = False

    return {
        "status": "ok",
        "opensees_ready": opensees_ready,
        "gemini_configured": _is_gemini_configured(),
        "db_backend": run_store.db_backend,
    }


@app.get("/api/vv-benchmark")
def api_vv_benchmark() -> dict[str, Any]:
    """Run OpenSeesPy V&V benchmarks against exact analytical formulas."""
    return run_vv_benchmark()


@app.get("/api/bcp-hazard")
def api_bcp_hazard(
    city_id: str = Query(...),
    site_class: SiteClass = Query(default="D"),
    risk_category: str = Query(default="II"),
) -> dict[str, Any]:
    """Return BCP-2021 / ASCE 7-16 site-specific seismic hazard and design spectrum for a Pakistani city."""
    try:
        return compute_bcp2021_hazard(
            city_id=city_id,
            site_class=site_class,
            risk_category=risk_category,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/catalog")
def api_catalog() -> dict[str, Any]:
    """Return available Pakistani building archetypes, ground motions, site classes, and sample IFC4 model."""
    return {
        "archetypes": [spec.model_dump() for spec in ARCHETYPES.values()],
        "ground_motions": list_all_ground_motions(),
        "site_classes": SITE_CLASSES,
        "pakistan_cities": PAKISTAN_CITIES,
        "cities": PAKISTAN_CITIES,
        "risk_categories": RISK_CATEGORIES,
        "sample_ifc": {
            "path": "samples/lahore_plaza_3f.ifc",
            "name": "Lahore Soft-Story Commercial Plaza (3F IFC4)",
            "available": SAMPLE_IFC_PATH.is_file(),
        },
        "sample_photo_url": "/api/vision/sample-photo/image",
        "sample_at2_available": SAMPLE_AT2_PATH.is_file(),
    }


def _register_parsed_seismograph(parsed: dict[str, Any], gm_id: str) -> dict[str, Any]:
    """Register a parsed seismograph into the custom registry and return API payload."""
    spec = register_custom_ground_motion(
        gm_id=gm_id,
        name=parsed["name"],
        acc_g=parsed["acc_g"],
        dt=parsed["dt"],
        pga_g=parsed["pga_g"],
        duration_s=parsed["duration_s"],
        dominant_freq_hz=parsed["dominant_freq_hz"],
        source_format=parsed["format"],
        filename=parsed["filename"],
    )
    spectrum = compute_response_spectrum(parsed["acc_g"], parsed["dt"])
    return {
        "id": spec.id,
        "name": spec.name,
        "pga_g": spec.pga_g,
        "dt": spec.dt,
        "duration_s": spec.duration_s,
        "dominant_freq_hz": spec.dominant_freq_hz,
        "format": parsed["format"],
        "points_count": parsed["points_count"],
        "response_spectrum": spectrum,
    }


@app.post("/api/ground-motions/upload")
async def api_upload_ground_motion(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload and parse a real PEER NGA .AT2 or .CSV seismograph record (max 5 MB)."""
    filename = file.filename or "record.at2"
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(
            status_code=400, detail="Seismograph file exceeds 5 MB limit."
        )
    try:
        parsed = parse_seismograph_bytes(content, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Failed to parse seismograph: {exc}"
        ) from exc

    gm_id = f"custom_{uuid4().hex[:8]}"
    return _register_parsed_seismograph(parsed, gm_id)


@app.post("/api/ground-motions/sample-at2")
def api_sample_at2_ground_motion() -> dict[str, Any]:
    """Parse and register the built-in Kashmir 2005 Near-Fault PEER .AT2 sample record."""
    if not SAMPLE_AT2_PATH.is_file():
        ensure_sample_at2(str(SAMPLE_AT2_PATH))
    try:
        content = SAMPLE_AT2_PATH.read_bytes()
        parsed = parse_seismograph_bytes(content, SAMPLE_AT2_PATH.name)
    except Exception as exc:
        raise HTTPException(
            status_code=500, detail=f"Failed to load sample .AT2 record: {exc}"
        ) from exc

    return _register_parsed_seismograph(parsed, "custom_kashmir_2005_at2")


@app.post("/api/upload-ifc")
async def api_upload_ifc(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload and parse an OpenBIM .ifc file into a SeismicGuard BuildingSpec."""
    filename = file.filename or ""
    if not filename.lower().endswith(".ifc"):
        raise HTTPException(
            status_code=400, detail="Only .ifc OpenBIM files are supported."
        )

    saved_path = UPLOADS_DIR / f"{uuid4().hex}.ifc"
    try:
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail="Uploaded IFC file is empty.")
        saved_path.write_bytes(content)
        building_spec, metadata = parse_ifc_to_building_spec(str(saved_path))
    except HTTPException:
        saved_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        saved_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Invalid IFC file: {exc}") from exc

    rel_path = saved_path.relative_to(BASE_DIR).as_posix()
    return {
        "ifc_path": rel_path,
        "metadata": metadata,
        "building_spec": building_spec.model_dump(),
    }


ALLOWED_VISION_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_VISION_UPLOAD_BYTES = 10 * 1024 * 1024


@app.get("/api/vision/sample-photo/image")
def api_vision_sample_photo_image() -> FileResponse:
    """Serve the synthesized sample building photo for the Vision-to-Twin demo."""
    photo_path = Path(ensure_sample_building_photo(str(SAMPLE_PHOTO_PATH)))
    return FileResponse(path=str(photo_path), media_type="image/png")


@app.post("/api/vision/analyze-photo")
async def api_vision_analyze_photo(file: UploadFile = File(...)) -> dict[str, Any]:
    """Analyze an uploaded building photo and synthesize a validated IFC4 digital twin."""
    filename = file.filename or ""
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_VISION_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Unsupported image format. Allowed formats: .jpg, .jpeg, .png, .webp.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(content) > MAX_VISION_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail="Uploaded image exceeds the 10 MB maximum file size.",
        )

    try:
        return analyze_building_photo(
            content,
            filename=filename,
            output_dir=str(UPLOADS_DIR),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=400, detail=f"Failed to analyze building photo: {exc}"
        ) from exc


@app.post("/api/vision/sample-photo")
def api_vision_sample_photo() -> dict[str, Any]:
    """Analyze the built-in sample building photo and synthesize a validated IFC4 digital twin."""
    photo_path = Path(ensure_sample_building_photo(str(SAMPLE_PHOTO_PATH)))
    image_bytes = photo_path.read_bytes()
    return analyze_building_photo(
        image_bytes,
        filename=photo_path.name,
        output_dir=str(UPLOADS_DIR),
    )


@app.get("/api/agent/stream")
async def api_agent_stream(
    source_type: Literal["archetype", "ifc"] = Query(...),
    source_id_or_path: str = Query(...),
    ground_motion_id: str = Query(...),
    session_id: str | None = Query(default=None),
    forbid_story1_braces: bool = Query(default=False),
    target_drift_pct: float = Query(default=2.0, gt=0.0),
    max_budget_usd: float | None = Query(default=None, gt=0.0),
    max_base_shear_ratio: float | None = Query(default=None, gt=0.0),
    site_class: SiteClass = Query(default="D"),
    aftershock: bool = Query(default=False),
    city_id: str | None = Query(default=None),
    risk_category: str = Query(default="II"),
    masonry_infill: bool = Query(default=False),
) -> StreamingResponse:
    """Stream live Google ADK 4-agent adversarial events over Server-Sent Events (SSE)."""
    constraints = RetrofitConstraints(
        forbid_story1_braces=forbid_story1_braces,
        target_drift_pct=target_drift_pct,
        max_budget_usd=max_budget_usd,
        max_base_shear_ratio=max_base_shear_ratio,
    )

    async def event_generator() -> AsyncGenerator[str, None]:
        if not _is_gemini_configured():
            err_payload = {
                "type": "error",
                "message": (
                    "GOOGLE_API_KEY is not configured. Add it to .env for the live ADK agent, "
                    "or use Quick Physics Compare for deterministic OpenSeesPy evaluation."
                ),
            }
            yield f"data: {json.dumps(err_payload)}\n\n"
            return

        stream = run_retrofit_session_stream(
            source_type=source_type,
            source_id_or_path=source_id_or_path,
            ground_motion_id=ground_motion_id,
            session_id=session_id,
            constraints=constraints,
            site_class=site_class,
            aftershock=aftershock,
            city_id=city_id,
            risk_category=risk_category,
            masonry_infill=masonry_infill,
        )
        iterator = stream.__aiter__()
        try:
            while True:
                task = asyncio.create_task(iterator.__anext__())
                while not task.done():
                    try:
                        event = await asyncio.wait_for(
                            asyncio.shield(task), timeout=10.0
                        )
                        yield f"data: {json.dumps(event)}\n\n"
                        break
                    except asyncio.TimeoutError:
                        yield ": heartbeat\n\n"
                else:
                    event = await task
                    yield f"data: {json.dumps(event)}\n\n"
        except StopAsyncIteration:
            return
        except Exception as exc:
            yield f"data: {json.dumps({'type': 'error', 'message': str(exc)})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _execute_quick_compare(
    *,
    building: BuildingSpec,
    gm: Any,
    session_id: str,
    source_ifc_path: str | None = None,
    forbid_story1_braces: bool = False,
    target_drift_pct: float = 2.0,
    max_base_shear_ratio: float | None = None,
    site_class: str = "D",
    aftershock: bool = False,
    city_id: str | None = None,
    risk_category: str = "II",
    masonry_infill: bool = False,
    bcp_hazard: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run deterministic multi-tech OpenSeesPy Quick Compare, Red-Team, Pareto, and persist to run_store."""
    building_dict = building.model_dump()
    n_stories = len(building.story_heights)

    # 0. Bi-directional Baseline
    base_res = run_simulation(
        building,
        gm,
        braces=None,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
        city_id=city_id,
        risk_category=risk_category,
        masonry_infill=masonry_infill,
    )
    base_summary = _summarize_result(
        base_res, iteration=0, label="Unretrofitted Baseline"
    )
    if bcp_hazard is not None:
        if not base_summary.get("bcp_hazard"):
            base_summary["bcp_hazard"] = bcp_hazard
        bcp_design_sa_g = (bcp_hazard.get("design_spectrum") or {}).get("sa_g")
        if bcp_design_sa_g is not None:
            base_summary["bcp_design_sa_g"] = bcp_design_sa_g
            if isinstance(base_summary.get("response_spectrum"), dict):
                base_summary["response_spectrum"]["bcp_design_sa_g"] = bcp_design_sa_g
    base_run_id = run_store.save_run(
        session_id=session_id,
        iteration=0,
        label="Unretrofitted Baseline",
        building_spec=building_dict,
        ground_motion_id=gm.id,
        braces=[],
        source_ifc_path=source_ifc_path,
        boq=base_res.boq,
        summary=base_summary,
        telemetry=base_res.telemetry,
    )

    # 1. Candidate 1: Symmetric X+Y Steel Bracing (or S1 RC Jacket + Upper Braces if forbid_story1_braces)
    if forbid_story1_braces:
        upper_stories = list(range(2, n_stories + 1)) if n_stories >= 2 else []
        c1_braces = (
            _build_xy_braces(building, upper_stories, pattern="DIAGONAL", area_cm2=25.0)
            if upper_stories
            else []
        )
        c1_jackets = [ColumnJacketSpec(story=1, added_thickness_m=0.12)]
        c1_label = "Iteration 1: S1 RC Jacket + Upper X/Y Bracing"
        c1_rationale = "Open-ground-floor compliant: Story 1 RC jacketing paired with symmetric upper X+Y steel bracing."
    else:
        c1_braces = _build_xy_braces(
            building, list(range(1, n_stories + 1)), pattern="DIAGONAL", area_cm2=25.0
        )
        c1_jackets = []
        c1_label = "Iteration 1: Symmetric X+Y Steel Bracing"
        c1_rationale = "Symmetric bi-directional X+Y steel diagonal bracing eliminating soft-story & torsional drift."

    c1_plan = RetrofitPlan(braces=c1_braces, jackets=c1_jackets)
    c1_res = run_simulation(
        building,
        gm,
        retrofit_plan=c1_plan,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
        city_id=city_id,
        risk_category=risk_category,
        masonry_infill=masonry_infill,
    )
    c1_summary = _summarize_result(
        c1_res,
        iteration=1,
        label=c1_label,
        rationale=c1_rationale,
        baseline_drift_pct=base_res.max_drift_pct,
    )
    c1_run_id = run_store.save_run(
        session_id=session_id,
        iteration=1,
        label=c1_label,
        building_spec=building_dict,
        ground_motion_id=gm.id,
        braces=[b.model_dump() for b in c1_braces],
        jackets=[j.model_dump() for j in c1_jackets],
        source_ifc_path=source_ifc_path,
        boq=c1_res.boq,
        summary=c1_summary,
        telemetry=c1_res.telemetry,
    )

    # 2. Candidate 2: Open-Ground-Floor Hybrid (S1 RC Column Jacket + S1/S2 Viscous Dampers)
    x_sel, y_sel = _select_balanced_perimeter_bays(building)
    damper_stories = [1, 2] if n_stories >= 2 else [1]
    c2_dampers = [
        DamperSpec(
            story=s,
            axis="X",
            bay_index=b,
            grid_line=g,
            pattern="DIAGONAL",
            damping_coeff_kns_m=650.0,
        )
        for s in damper_stories
        for g, b in x_sel
    ] + [
        DamperSpec(
            story=1,
            axis="Y",
            bay_index=b,
            grid_line=g,
            pattern="DIAGONAL",
            damping_coeff_kns_m=650.0,
        )
        for g, b in y_sel
    ]
    c2_jackets = [ColumnJacketSpec(story=1, added_thickness_m=0.12)]
    c2_plan = RetrofitPlan(dampers=c2_dampers, jackets=c2_jackets)
    c2_res = run_simulation(
        building,
        gm,
        retrofit_plan=c2_plan,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
        city_id=city_id,
        risk_category=risk_category,
        masonry_infill=masonry_infill,
    )
    c2_label = "Iteration 2: Open-Ground Hybrid (S1 Jacket + Viscous Dampers)"
    c2_summary = _summarize_result(
        c2_res,
        iteration=2,
        label=c2_label,
        rationale="Story 1 RC column jacketing + Maxwell viscous fluid dampers preserving open ground floor.",
        baseline_drift_pct=base_res.max_drift_pct,
    )
    c2_run_id = run_store.save_run(
        session_id=session_id,
        iteration=2,
        label=c2_label,
        building_spec=building_dict,
        ground_motion_id=gm.id,
        braces=[],
        dampers=[d.model_dump() for d in c2_dampers],
        jackets=[j.model_dump() for j in c2_jackets],
        source_ifc_path=source_ifc_path,
        boq=c2_res.boq,
        summary=c2_summary,
        telemetry=c2_res.telemetry,
    )

    runs_out = [
        {
            "run_id": base_run_id,
            "iteration": 0,
            "label": "Unretrofitted Baseline",
            "braces": [],
            "dampers": [],
            "jackets": [],
            "summary": base_summary,
        },
        {
            "run_id": c1_run_id,
            "iteration": 1,
            "label": c1_label,
            "braces": [b.model_dump() for b in c1_braces],
            "dampers": [],
            "jackets": [j.model_dump() for j in c1_jackets],
            "summary": c1_summary,
        },
        {
            "run_id": c2_run_id,
            "iteration": 2,
            "label": c2_label,
            "braces": [],
            "dampers": [d.model_dump() for d in c2_dampers],
            "jackets": [j.model_dump() for j in c2_jackets],
            "summary": c2_summary,
        },
    ]

    # 3. Red-Team 4-scenario stress test on top passing candidate (add LRB Base Isolation if needed)
    candidates = [(c1_run_id, c1_plan, c1_res), (c2_run_id, c2_plan, c2_res)]
    if (
        forbid_story1_braces
        or target_drift_pct <= 1.0
        or (not c1_res.passes_code and not c2_res.passes_code)
    ):
        c3_iso = BaseIsolationSpec(enabled=True, target_period_s=2.2)
        c3_plan = RetrofitPlan(base_isolation=c3_iso)
        c3_res = run_simulation(
            building,
            gm,
            retrofit_plan=c3_plan,
            bidirectional=True,
            excitation_angle_deg=0.0,
            site_class=site_class,
            aftershock=aftershock,
            city_id=city_id,
            risk_category=risk_category,
            masonry_infill=masonry_infill,
        )
        c3_label = "Iteration 3: Lead-Rubber Base Isolation (T=2.2s)"
        c3_summary = _summarize_result(
            c3_res,
            iteration=3,
            label=c3_label,
            rationale="Lead-rubber elastomeric base isolation decoupling superstructure from ground shaking while preserving open ground floor.",
            baseline_drift_pct=base_res.max_drift_pct,
        )
        c3_run_id = run_store.save_run(
            session_id=session_id,
            iteration=3,
            label=c3_label,
            building_spec=building_dict,
            ground_motion_id=gm.id,
            braces=[],
            dampers=[],
            jackets=[],
            base_isolation=c3_iso.model_dump(),
            source_ifc_path=source_ifc_path,
            boq=c3_res.boq,
            summary=c3_summary,
            telemetry=c3_res.telemetry,
        )
        candidates.append((c3_run_id, c3_plan, c3_res))
        runs_out.append(
            {
                "run_id": c3_run_id,
                "iteration": 3,
                "label": c3_label,
                "braces": [],
                "dampers": [],
                "jackets": [],
                "base_isolation": c3_iso.model_dump(),
                "summary": c3_summary,
            }
        )

    passing_cands = [c for c in candidates if c[2].passes_code]
    target_id, target_plan, _ = (
        min(passing_cands, key=lambda c: c[2].estimated_retrofit_cost_usd)
        if passing_cands
        else candidates[0]
    )
    red_team_report = _run_quick_red_team(
        building,
        target_plan,
        target_drift_pct,
        base_res.peak_base_shear_kn,
        max_base_shear_ratio,
        site_class=site_class,
        aftershock=aftershock,
    )
    red_team_report["run_id"] = target_id
    run_store.update_run_red_team(target_id, red_team_report)

    pareto = compute_pareto_frontier(session_id)
    best = _select_best_retrofit_run(session_id)

    return {
        "session_id": session_id,
        "building_spec": building_dict,
        "ground_motion_id": gm.id,
        "site_class": site_class,
        "city_id": city_id,
        "risk_category": risk_category,
        "bcp_hazard": bcp_hazard,
        "bcp_design_sa_g": (bcp_hazard.get("design_spectrum") or {}).get("sa_g") if bcp_hazard else None,
        "masonry_infill": masonry_infill,
        "aftershock": aftershock,
        "aftershock_enabled": aftershock,
        "baseline_run_id": base_run_id,
        "retrofit_run_id": c1_run_id,
        "best_passing_run_id": best["run_id"] if best else None,
        "winning_run_id": (best["run_id"] if best else c1_run_id),
        "response_spectrum": base_summary.get("response_spectrum", {}),
        "runs": runs_out,
        "pareto": pareto,
        "red_team_report": red_team_report,
    }


def _select_best_retrofit_run(session_id: str) -> dict[str, Any] | None:
    """Prefer the lowest-cost passing retrofit run (iteration >= 1) so Split Compare shows Baseline vs Retrofit."""
    runs = run_store.list_session_runs(session_id)
    passing_retrofits = [
        r
        for r in runs
        if int(r.get("iteration", 0)) >= 1
        and (r.get("summary") or {}).get("passes_code") is True
    ]
    if passing_retrofits:
        return min(
            passing_retrofits,
            key=lambda r: (
                float((r.get("summary") or {}).get("estimated_retrofit_cost_usd", float("inf"))),
                float((r.get("summary") or {}).get("max_drift_pct", float("inf"))),
                int(r.get("iteration", 0)),
            ),
        )
    return run_store.get_best_passing_run(session_id)


@app.post("/api/simulate/quick")
def api_simulate_quick(req: QuickSimulateRequest) -> dict[str, Any]:
    """Run deterministic multi-tech showcase (Baseline, Bracing/Jacket, Hybrid Damper+Jacket, Red-Team, Pareto)."""
    try:
        building = _load_building(req.source_type, req.source_id_or_path)
        gm = get_ground_motion(req.ground_motion_id.strip())
        bcp_hazard = (
            compute_bcp2021_hazard(
                city_id=req.city_id,
                site_class=req.site_class,
                risk_category=req.risk_category,
            )
            if req.city_id
            else None
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session_id = req.session_id or f"quick_{uuid4().hex[:8]}"
    source_ifc_path = (
        req.source_id_or_path.strip() if req.source_type == "ifc" else None
    )
    return _execute_quick_compare(
        building=building,
        gm=gm,
        session_id=session_id,
        source_ifc_path=source_ifc_path,
        forbid_story1_braces=req.forbid_story1_braces,
        target_drift_pct=req.target_drift_pct,
        max_base_shear_ratio=req.max_base_shear_ratio,
        site_class=req.site_class,
        aftershock=req.aftershock,
        city_id=req.city_id,
        risk_category=req.risk_category,
        masonry_infill=req.masonry_infill,
        bcp_hazard=bcp_hazard,
    )


@app.get("/api/sessions")
def api_sessions() -> dict[str, Any]:
    """List persisted audit sessions from SQLite/Firestore."""
    return {
        "db_backend": run_store.db_backend,
        "sessions": run_store.list_sessions(),
    }


@app.get("/api/sessions/{session_id}")
def api_session_detail(session_id: str) -> dict[str, Any]:
    """Return compact run summaries and Pareto frontier for a persisted session."""
    runs = run_store.list_session_runs(session_id)
    if not runs:
        raise HTTPException(
            status_code=404, detail=f"Session '{session_id}' not found."
        )
    best = _select_best_retrofit_run(session_id)
    pareto = compute_pareto_frontier(session_id)
    return {
        "session_id": session_id,
        "building_spec": runs[0]["building_spec"],
        "ground_motion_id": runs[0]["ground_motion_id"],
        "best_passing_run_id": best["run_id"] if best else None,
        "pareto": pareto,
        "runs": [
            {
                "run_id": r["run_id"],
                "iteration": r["iteration"],
                "label": r["label"],
                "braces": r["braces"],
                "dampers": r.get("dampers", []),
                "jackets": r.get("jackets", []),
                "boq": r.get("boq", {}),
                "red_team_report": r.get("red_team_report"),
                "summary": r["summary"],
            }
            for r in runs
        ],
    }


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: str) -> dict[str, Any]:
    """Return full run payload including the 3D Three.js telemetry frames."""
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    return run


@app.get("/api/runs/{run_id}/audit-clauses")
def api_get_run_audit_clauses(run_id: str) -> dict[str, Any]:
    """Return clause-by-clause BCP-2021 / ACI 318 verification matrix and construction phasing."""
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")
    summary = run.get("summary") or {}
    code_audit = summary.get("code_audit") or {}
    clauses = code_audit.get("clauses") or []
    passed = sum(1 for c in clauses if str(c.get("status", "")).upper() == "PASS")
    warned = sum(1 for c in clauses if str(c.get("status", "")).upper() == "WARN")
    failed = sum(1 for c in clauses if str(c.get("status", "")).upper() == "FAIL")
    phasing_schedule = run.get("phasing_schedule") or summary.get("phasing_schedule") or {}
    return {
        "run_id": run_id,
        "audit_hash": code_audit.get("audit_hash", ""),
        "status_notice": code_audit.get(
            "status_notice",
            "PRELIMINARY DESIGN — REQUIRES LICENSED PEC/PE REVIEW",
        ),
        "clauses": clauses,
        "summary_counts": {
            "passed": passed,
            "warned": warned,
            "failed": failed,
        },
        "phasing_schedule": phasing_schedule,
    }


@app.get("/api/runs/{run_id}/export-ifc")
def api_export_run_ifc(run_id: str) -> FileResponse:
    """Export a retrofitted run as a schema-validated IFC4 model for download."""
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")

    building_spec = BuildingSpec.model_validate(run["building_spec"])
    plan = RetrofitPlan(
        braces=[BraceSpec.model_validate(b) for b in run.get("braces", [])],
        dampers=[DamperSpec.model_validate(d) for d in run.get("dampers", [])],
        jackets=[ColumnJacketSpec.model_validate(j) for j in run.get("jackets", [])],
    )
    summary = run.get("summary") or {}
    sim_result = SimulationResult(
        archetype_id=building_spec.id or building_spec.name,
        ground_motion_id=run["ground_motion_id"],
        converged=bool(summary.get("converged", True)),
        convergence_recoveries=int(summary.get("convergence_recoveries", 0)),
        runtime_sec=float(summary.get("runtime_sec", 0.0)),
        T1_sec=max(1e-4, float(summary.get("T1_sec", 0.5))),
        max_drift_pct=float(summary.get("max_drift_pct", 0.0)),
        passes_code=bool(summary.get("passes_code", False)),
        story_drifts_pct={
            int(k): float(v) for k, v in (summary.get("story_drifts_pct") or {}).items()
        },
        max_ductility_ratio=float(summary.get("max_ductility_ratio", 0.0)),
        retrofit_steel_mass_kg=float(summary.get("retrofit_steel_mass_kg", 0.0)),
        estimated_retrofit_cost_usd=float(
            summary.get("estimated_retrofit_cost_usd", 0.0)
        ),
        peak_base_shear_kn=float(summary.get("peak_base_shear_kn", 0.0)),
        max_torsion_ratio=float(summary.get("max_torsion_ratio", 1.0)),
        embodied_carbon_kg_co2e=float(summary.get("embodied_carbon_kg_co2e", 0.0)),
    )

    out_path = EXPORTS_DIR / f"{run_id}_retrofitted.ifc"
    export_retrofitted_ifc(
        building_spec=building_spec,
        retrofit_plan=plan,
        sim_result=sim_result,
        output_path=str(out_path),
        source_ifc_path=run.get("source_ifc_path"),
    )
    return FileResponse(
        path=str(out_path),
        media_type="application/x-step",
        filename=f"seismicguard_{run_id}_retrofitted.ifc",
    )


@app.get("/api/runs/{run_id}/export-dxf")
def api_export_run_dxf(run_id: str) -> FileResponse:
    """Export a retrofitted run as an audited AutoCAD R2010 DXF shop drawing."""
    run = run_store.get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run '{run_id}' not found.")

    building_spec = BuildingSpec.model_validate(run["building_spec"])
    plan = RetrofitPlan(
        braces=[BraceSpec.model_validate(b) for b in run.get("braces", [])],
        dampers=[DamperSpec.model_validate(d) for d in run.get("dampers", [])],
        jackets=[ColumnJacketSpec.model_validate(j) for j in run.get("jackets", [])],
        base_isolation=(
            BaseIsolationSpec.model_validate(run["base_isolation"])
            if run.get("base_isolation")
            else None
        ),
    )
    summary = run.get("summary") or {}
    sim_result = SimulationResult(
        archetype_id=building_spec.id or building_spec.name,
        ground_motion_id=run["ground_motion_id"],
        converged=bool(summary.get("converged", True)),
        convergence_recoveries=int(summary.get("convergence_recoveries", 0)),
        runtime_sec=float(summary.get("runtime_sec", 0.0)),
        T1_sec=max(1e-4, float(summary.get("T1_sec", 0.5))),
        max_drift_pct=float(summary.get("max_drift_pct", 0.0)),
        passes_code=bool(summary.get("passes_code", False)),
        story_drifts_pct={
            int(k): float(v) for k, v in (summary.get("story_drifts_pct") or {}).items()
        },
        max_ductility_ratio=float(summary.get("max_ductility_ratio", 0.0)),
        retrofit_steel_mass_kg=float(summary.get("retrofit_steel_mass_kg", 0.0)),
        estimated_retrofit_cost_usd=float(
            summary.get("estimated_retrofit_cost_usd", 0.0)
        ),
        peak_base_shear_kn=float(summary.get("peak_base_shear_kn", 0.0)),
        max_torsion_ratio=float(summary.get("max_torsion_ratio", 1.0)),
        damper_count=int(summary.get("damper_count", 0)),
        jacket_concrete_m3=float(summary.get("jacket_concrete_m3", 0.0)),
        embodied_carbon_kg_co2e=float(summary.get("embodied_carbon_kg_co2e", 0.0)),
        base_isolated=bool(summary.get("base_isolated", False)),
        isolator_count=int(summary.get("isolator_count", 0)),
    )

    out_path = EXPORTS_DIR / f"{run_id}_shop_drawing.dxf"
    export_retrofit_dxf(
        building_spec=building_spec,
        retrofit_plan=plan,
        sim_result=sim_result,
        output_path=str(out_path),
    )
    return FileResponse(
        path=str(out_path),
        media_type="application/dxf",
        filename=f"SeismicGuard_ShopDrawing_{run_id}.dxf",
    )


@app.post("/api/sessions/{session_id}/fragility")
async def api_session_fragility_compute(
    session_id: str,
    run_id: str | None = Query(default=None),
    site_class: str | None = Query(default=None),
) -> dict[str, Any]:
    """Compute FEMA P-58 Incremental Dynamic Analysis (IDA) collapse fragility curves and economic ROI."""
    runs = run_store.list_session_runs(session_id)
    if not runs:
        raise HTTPException(status_code=404, detail="Session not found")

    baseline_run = next((r for r in runs if int(r.get("iteration", -1)) == 0), None)
    if baseline_run is None:
        raise HTTPException(status_code=404, detail="Baseline run not found")

    if run_id:
        winning_run = run_store.get_run(run_id)
        if winning_run is None or winning_run.get("session_id") != session_id:
            raise HTTPException(
                status_code=404,
                detail=f"Run '{run_id}' not found in session '{session_id}'.",
            )
    else:
        winning_run = run_store.get_best_passing_run(session_id) or min(
            runs,
            key=lambda r: float(
                (r.get("summary") or {}).get("max_drift_pct", float("inf"))
            ),
        )

    building_spec = BuildingSpec(**baseline_run["building_spec"])
    retrofit_plan = RetrofitPlan(
        braces=winning_run.get("braces", []),
        dampers=winning_run.get("dampers", []),
        jackets=winning_run.get("jackets", []),
    )
    ground_motion_id = winning_run.get("ground_motion_id") or baseline_run.get(
        "ground_motion_id"
    )
    resolved_site_class = (
        site_class
        or (winning_run.get("summary") or {}).get("site_class")
        or "D"
    )
    cost = float(
        (winning_run.get("summary") or {}).get("estimated_retrofit_cost_usd", 0.0)
    )

    from engine.fragility import run_parallel_fragility_analysis

    result = await asyncio.to_thread(
        run_parallel_fragility_analysis,
        building_spec,
        retrofit_plan,
        ground_motion_id,
        site_class=resolved_site_class,
        retrofit_cost_usd=cost,
    )
    run_store.save_session_fragility(session_id, result)
    return result


@app.get("/api/sessions/{session_id}/fragility")
def api_session_fragility_get(session_id: str) -> Any:
    """Retrieve persisted fragility and economic ROI analysis for session_id."""
    frag = run_store.get_session_fragility(session_id)
    if frag is not None:
        return JSONResponse(content=frag)
    return {"available": False}


@app.post("/api/sessions/{session_id}/pushover")
async def api_session_pushover_post(
    session_id: str,
    run_id: str | None = Query(default=None),
    direction: str = Query(default="X", pattern="^(X|Y)$"),
) -> dict[str, Any]:
    """Compute ASCE 41 nonlinear static pushover capacity curves (Baseline vs Active Retrofit)."""
    runs = run_store.list_session_runs(session_id)
    if not runs:
        raise HTTPException(status_code=404, detail="Session not found")

    baseline_run = next((r for r in runs if int(r.get("iteration", -1)) == 0), None)
    if baseline_run is None:
        raise HTTPException(status_code=404, detail="Baseline run not found")

    if run_id:
        winning_run = run_store.get_run(run_id)
        if winning_run is None or winning_run.get("session_id") != session_id:
            raise HTTPException(
                status_code=404,
                detail=f"Run '{run_id}' not found in session '{session_id}'.",
            )
    else:
        winning_run = run_store.get_best_passing_run(session_id) or min(
            runs,
            key=lambda r: float(
                (r.get("summary") or {}).get("max_drift_pct", float("inf"))
            ),
        )

    building_spec = BuildingSpec(**baseline_run["building_spec"])
    retrofit_plan = RetrofitPlan(
        braces=winning_run.get("braces", []),
        dampers=winning_run.get("dampers", []),
        jackets=winning_run.get("jackets", []),
        base_isolation=winning_run.get("base_isolation"),
    )

    from engine.pushover import run_comparative_pushover

    result = await asyncio.to_thread(
        run_comparative_pushover,
        building_spec,
        retrofit_plan,
        direction,
    )
    run_store.save_session_pushover(session_id, result)
    return result


@app.get("/api/sessions/{session_id}/pushover")
def api_session_pushover_get(session_id: str) -> Any:
    """Retrieve persisted ASCE 41 pushover analysis for session_id."""
    pushover = run_store.get_session_pushover(session_id)
    if pushover is not None:
        return JSONResponse(content=pushover)
    return {"available": False}


@app.get("/api/sessions/{session_id}/export-pdf")
def api_export_session_pdf(
    session_id: str,
    run_id: str | None = Query(default=None),
) -> FileResponse:
    """Generate and download a stamped BCP-2021 PDF Engineering Dossier for session_id."""
    runs = run_store.list_session_runs(session_id)
    if not runs:
        raise HTTPException(
            status_code=404, detail=f"Session '{session_id}' not found."
        )

    baseline_run = next((r for r in runs if int(r.get("iteration", -1)) == 0), None)
    if run_id:
        winning_run = run_store.get_run(run_id)
        if winning_run is None or winning_run.get("session_id") != session_id:
            raise HTTPException(
                status_code=404,
                detail=f"Run '{run_id}' not found in session '{session_id}'.",
            )
    else:
        winning_run = run_store.get_best_passing_run(session_id) or min(
            runs,
            key=lambda r: float(
                (r.get("summary") or {}).get("max_drift_pct", float("inf"))
            ),
        )

    fragility_data = run_store.get_session_fragility(session_id)
    pushover_data = run_store.get_session_pushover(session_id)

    out_pdf = EXPORTS_DIR / f"SeismicGuard_BCP2021_Dossier_{session_id}.pdf"
    try:
        generate_engineering_dossier_pdf(
            session_runs=runs,
            winning_run=winning_run,
            baseline_run=baseline_run,
            output_path=str(out_pdf),
            fragility_data=fragility_data,
            pushover_data=pushover_data,
        )
    except TypeError:
        generate_engineering_dossier_pdf(
            session_runs=runs,
            winning_run=winning_run,
            baseline_run=baseline_run,
            output_path=str(out_pdf),
        )
    return FileResponse(
        path=str(out_pdf),
        media_type="application/pdf",
        filename=f"SeismicGuard_BCP2021_Dossier_{session_id}.pdf",
    )


@app.post("/api/sessions/{session_id}/simulate-custom")
async def api_session_simulate_custom(
    session_id: str, req: CustomSimulateRequest
) -> dict[str, Any]:
    """Run a custom 3D manual retrofit edit in OpenSeesPy, persist it, and recompute Pareto."""
    ctx = run_store.get_session_context(session_id)
    if ctx is None:
        raise HTTPException(
            status_code=404, detail=f"Session '{session_id}' not found."
        )

    building = BuildingSpec(**ctx["building_spec"])
    _validate_retrofit_grid_bounds(building, req.braces, req.dampers, req.jackets)

    gm_id = ctx["ground_motion_id"]
    site_class = ctx["site_class"]
    aftershock = ctx["aftershock"]
    if req.base_run_id:
        base_override = run_store.get_run(req.base_run_id)
        if base_override is not None and base_override.get("session_id") == session_id:
            gm_id = base_override.get("ground_motion_id") or gm_id
            override_sum = base_override.get("summary") or {}
            if override_sum.get("site_class"):
                site_class = str(override_sum["site_class"])
            if "aftershock_enabled" in override_sum:
                aftershock = bool(override_sum["aftershock_enabled"])

    try:
        gm = get_ground_motion(str(gm_id))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    plan = RetrofitPlan(
        braces=req.braces,
        dampers=req.dampers,
        jackets=req.jackets,
        base_isolation=req.base_isolation,
    )
    res = await asyncio.to_thread(
        run_simulation,
        building,
        gm,
        retrofit_plan=plan,
        bidirectional=True,
        excitation_angle_deg=0.0,
        site_class=site_class,
        aftershock=aftershock,
        city_id=req.city_id,
        risk_category=req.risk_category or "II",
        masonry_infill=bool(req.masonry_infill) if req.masonry_infill is not None else False,
    )

    iteration = int(ctx["next_iteration"])
    label = (
        req.label.strip()
        if req.label and req.label.strip()
        else f"Manual Edit #{iteration}"
    )
    base_summary = ctx["baseline_run"].get("summary") or {}
    baseline_drift_pct = (
        float(base_summary["max_drift_pct"])
        if "max_drift_pct" in base_summary
        else None
    )
    summary = _summarize_result(
        res,
        iteration=iteration,
        label=label,
        rationale="Interactive 3D bay-sandbox manual retrofit edit.",
        baseline_drift_pct=baseline_drift_pct,
    )

    braces_dump = [b.model_dump() for b in req.braces]
    dampers_dump = [d.model_dump() for d in req.dampers]
    jackets_dump = [j.model_dump() for j in req.jackets]
    iso_dump = req.base_isolation.model_dump() if req.base_isolation else None
    run_id = run_store.save_run(
        session_id=session_id,
        iteration=iteration,
        label=label,
        building_spec=ctx["building_spec"],
        ground_motion_id=gm.id,
        braces=braces_dump,
        dampers=dampers_dump,
        jackets=jackets_dump,
        base_isolation=iso_dump,
        source_ifc_path=ctx["source_ifc_path"],
        boq=res.boq,
        summary=summary,
        telemetry=res.telemetry,
    )

    red_team_report: dict[str, Any] | None = None
    if req.run_red_team:
        constraints = ctx["constraints"]
        target_drift_pct = float(constraints.get("target_drift_pct", 2.0))
        baseline_shear = float(base_summary.get("peak_base_shear_kn", 0.0))
        max_base_shear_ratio = constraints.get("max_base_shear_ratio")
        red_team_report = await asyncio.to_thread(
            _run_quick_red_team,
            building,
            plan,
            target_drift_pct,
            baseline_shear,
            max_base_shear_ratio,
            site_class=site_class,
            aftershock=aftershock,
        )
        red_team_report["run_id"] = run_id
        run_store.update_run_red_team(run_id, red_team_report)

    pareto = compute_pareto_frontier(session_id)
    saved_run = run_store.get_run(run_id)
    return {
        "session_id": session_id,
        "run": saved_run,
        "pareto": pareto,
        "red_team_report": red_team_report,
    }


@app.post("/api/sessions/{session_id}/copilot")
async def api_session_copilot(
    session_id: str, req: CopilotRequest
) -> dict[str, Any]:
    """Run a conversational Structural Copilot turn for an existing session."""
    if not run_store.list_session_runs(session_id):
        raise HTTPException(
            status_code=404, detail=f"Session '{session_id}' not found."
        )
    from agent.copilot import run_copilot_turn

    try:
        return await run_copilot_turn(session_id, req.message, req.active_run_id)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/portfolio/presets")
def api_portfolio_presets() -> dict[str, Any]:
    """Return municipal portfolio building presets and USD->PKR conversion rate."""
    presets = {
        k: {
            **v,
            "building_spec": (
                v["building_spec"].model_dump()
                if hasattr(v.get("building_spec"), "model_dump")
                else v.get("building_spec")
            ),
        }
        for k, v in MUNICIPAL_PORTFOLIO_PRESETS.items()
    }
    return {"presets": presets, "usd_to_pkr": USD_TO_PKR}


@app.post("/api/portfolio/triage")
async def api_portfolio_triage(req: PortfolioTriageRequest) -> dict[str, Any]:
    """Run parallel OpenSeesPy evaluation + exact 0/1 Knapsack municipal grant triage."""
    if req.budget_usd is not None:
        resolved_budget_usd = float(req.budget_usd)
    elif req.budget_pkr is not None:
        resolved_budget_usd = round(float(req.budget_pkr) / USD_TO_PKR, 2)
    else:
        resolved_budget_usd = 15000.0

    custom_building_spec: dict[str, Any] | None = None
    custom_building_name: str | None = None
    if req.include_active_session_id:
        ctx = run_store.get_session_context(req.include_active_session_id)
        if ctx is not None:
            custom_building_spec = ctx["building_spec"]
            custom_building_name = str(
                custom_building_spec.get("name")
                or custom_building_spec.get("id")
                or "Active Custom Building"
            )

    try:
        result = await asyncio.to_thread(
            run_municipal_portfolio_triage,
            budget_usd=resolved_budget_usd,
            ground_motion_id=req.ground_motion_id,
            objective=req.objective,
            custom_building_spec=custom_building_spec,
            custom_building_name=custom_building_name,
            forbid_story1_braces=req.forbid_story1_braces,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    run_store.save_portfolio(result)
    return result


@app.get("/api/portfolio/{portfolio_id}")
def api_portfolio_get(portfolio_id: str) -> dict[str, Any]:
    """Return a persisted municipal portfolio triage result by portfolio_id."""
    data = run_store.get_portfolio(portfolio_id)
    if data is None:
        raise HTTPException(
            status_code=404, detail=f"Portfolio '{portfolio_id}' not found."
        )
    return data


@app.post("/api/portfolio/{portfolio_id}/reallocate")
def api_portfolio_reallocate(
    portfolio_id: str, req: PortfolioReallocateRequest
) -> dict[str, Any]:
    """Re-solve exact 0/1 Knapsack live on persisted buildings without re-running OpenSeesPy."""
    data = run_store.get_portfolio(portfolio_id)
    if data is None:
        raise HTTPException(
            status_code=404, detail=f"Portfolio '{portfolio_id}' not found."
        )

    knapsack_out = solve_municipal_knapsack(
        data.get("buildings", []),
        req.budget_usd,
        req.objective,
    )
    data["objective"] = req.objective
    data["summary"] = knapsack_out["summary"]
    data["buildings"] = knapsack_out["buildings"]
    run_store.save_portfolio(data)
    return data


@app.get("/api/portfolio/{portfolio_id}/export-pdf")
def api_portfolio_export_pdf(
    portfolio_id: str,
    currency: Literal["PKR", "USD"] = Query(default="PKR"),
) -> FileResponse:
    """Generate and download a stamped Municipal Seismic Triage PDF brief."""
    data = run_store.get_portfolio(portfolio_id)
    if data is None:
        raise HTTPException(
            status_code=404, detail=f"Portfolio '{portfolio_id}' not found."
        )

    out_pdf = EXPORTS_DIR / f"SeismicGuard_District_Triage_{portfolio_id}.pdf"
    generate_portfolio_triage_pdf(data, str(out_pdf), currency=currency)
    return FileResponse(
        path=str(out_pdf),
        media_type="application/pdf",
        filename=f"SeismicGuard_District_Triage_{portfolio_id}.pdf",
    )


# ---------------------------------------------------------------------------
# Step 14: Tier 1 Sunlit City Map + Tier 2 OpenSeesPy Deep Twin Handoff
# ---------------------------------------------------------------------------

_GROUND_TILE_CACHE: dict[tuple[float, float, int, str], bytes] = {}


def _merge_preset_with_live_osm(
    preset: dict[str, Any], osm_data: dict[str, Any]
) -> dict[str, Any]:
    """Merge live Overpass OSM footprints and roads onto a curated preset without overlapping landmarks."""
    if osm_data.get("source_mode") != "live_overpass_osm":
        return preset

    preset_id = str(preset.get("id") or "").strip() or None
    merged_buildings = [dict(b) for b in preset.get("buildings", [])]
    existing_ids = {str(b.get("id")) for b in merged_buildings}
    existing_centers = [
        b.get("centroid_m") or [0.0, 0.0] for b in merged_buildings
    ]
    added_osm = 0
    for ob in osm_data.get("buildings", []):
        if len(merged_buildings) >= 60:
            break
        if str(ob.get("id")) in existing_ids:
            continue
        oc = ob.get("centroid_m") or [0.0, 0.0]
        overlaps = any(
            math.hypot(float(oc[0]) - float(ec[0]), float(oc[1]) - float(ec[1])) < 16.0
            for ec in existing_centers
        )
        if overlaps:
            continue
        b_copy = dict(ob)
        b_copy["landmark"] = False
        if preset_id and not b_copy.get("preset_id"):
            b_copy["preset_id"] = preset_id
        merged_buildings.append(b_copy)
        existing_ids.add(str(b_copy.get("id")))
        existing_centers.append(oc)
        added_osm += 1

    preset_roads = [dict(r) for r in preset.get("roads_m", [])]
    extra_roads = [dict(r) for r in osm_data.get("roads_m", [])[:12]]
    all_roads = preset_roads + extra_roads
    merged_buildings = sanitize_city_layout(merged_buildings, all_roads)
    road_names = list(preset.get("road_names", []))
    for rname in osm_data.get("road_names", []):
        if rname not in road_names:
            road_names.append(rname)

    return {
        **preset,
        "buildings": merged_buildings,
        "roads_m": all_roads,
        "road_names": road_names[:8],
        "source_mode": "merged_preset_plus_live_osm",
        "live_osm_added": added_osm,
    }


def _evaluate_city_map_payload(
    scene: dict[str, Any],
    *,
    pga_g: float | None,
    site_class: str | None,
    budget_usd: float,
) -> dict[str, Any]:
    """Run Tier 1 SDOF + BCP-2021 triage + hazard enrichment on a city map scene."""
    resolved_pga = (
        float(pga_g) if pga_g is not None else float(scene["default_pga_g"])
    )
    resolved_site = (
        (site_class or str(scene["default_site_class"])).strip().upper()
    )
    if resolved_site not in SITE_CLASSES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported site_class '{resolved_site}'. Valid: {sorted(SITE_CLASSES)}",
        )

    triage = evaluate_city_triage(
        scene.get("buildings", []),
        pga_g=resolved_pga,
        site_class=resolved_site,
        budget_usd=budget_usd,
    )
    city_id = str(scene.get("city_id") or "").strip().lower()
    bcp_hazard = (
        compute_bcp2021_hazard(city_id=city_id, site_class=resolved_site)
        if city_id in PAKISTAN_CITIES
        else None
    )
    return {
        **scene,
        "pga_g": resolved_pga,
        "site_class": resolved_site,
        "budget_usd": float(budget_usd),
        "buildings": triage["buildings"],
        "summary": triage["summary"],
        "bcp_hazard": bcp_hazard,
        "usd_to_pkr": USD_TO_PKR,
    }


def _fetch_ground_tile_bytes(lat: float, lon: float, zoom: int, style: str) -> bytes | None:
    """Fetch satellite or street map tile bytes from Google Static Maps, ESRI, or CartoDB."""
    google_key = (os.getenv("GOOGLE_MAPS_API_KEY") or "").strip()
    if google_key and not google_key.lower().startswith("your_"):
        maptype = "roadmap" if style == "street" else "satellite"
        url = (
            "https://maps.googleapis.com/maps/api/staticmap"
            f"?center={lat:.6f},{lon:.6f}&zoom={zoom}&size=512x512&scale=2"
            f"&maptype={maptype}&format=png&key={urllib.parse.quote(google_key)}"
        )
    else:
        n = 1 << zoom
        xtile = max(0, min(n - 1, int((lon + 180.0) / 360.0 * n)))
        lat_clamped = max(-85.05112878, min(85.05112878, lat))
        lat_rad = math.radians(lat_clamped)
        ytile = max(
            0,
            min(
                n - 1,
                int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n),
            ),
        )
        if style == "street":
            url = f"https://basemaps.cartocdn.com/rastertiles/voyager/{zoom}/{xtile}/{ytile}@2x.png"
        else:
            url = f"https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{zoom}/{ytile}/{xtile}"

    req = urllib.request.Request(
        url,
        headers={"User-Agent": "SeismicGuard-Tier1-CityMap/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            data = resp.read()
            return data if data else None
    except (urllib.error.URLError, TimeoutError, ValueError, OSError):
        return None


@app.get("/api/city-map/presets")
def api_city_map_presets() -> dict[str, Any]:
    """Return metadata for all 6 Pakistani Tier 1 City Map presets."""
    return {
        "presets": list_city_map_presets(),
        "usd_to_pkr": USD_TO_PKR,
    }


@app.get("/api/city-map/preset/{preset_id}")
async def api_city_map_preset_detail(
    preset_id: str,
    pga_g: float | None = Query(default=None, ge=0.05, le=1.5),
    site_class: SiteClass | None = Query(default=None),
    budget_usd: float = Query(default=55000.0, ge=0.0),
    live_osm: bool = Query(default=False),
) -> dict[str, Any]:
    """Return high-detail urban preset + Tier 1 triage (<30 ms), optionally merged with live Overpass OSM."""
    try:
        preset = get_city_map_preset(preset_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    if live_osm:
        if preset["id"] == "air_uni_kharian":
            osm_data = await asyncio.to_thread(fetch_air_uni_kharian_osm, 420)
        else:
            osm_data = await asyncio.to_thread(
                fetch_osm_neighborhood,
                float(preset["lat"]),
                float(preset["lon"]),
                280,
            )
        preset = _merge_preset_with_live_osm(preset, osm_data)

    return _evaluate_city_map_payload(
        preset,
        pga_g=pga_g,
        site_class=site_class,
        budget_usd=budget_usd,
    )


@app.post("/api/city-map/fetch-osm")
async def api_city_map_fetch_osm(req: CityMapFetchOsmRequest) -> dict[str, Any]:
    """Fetch Overpass OSM neighborhood (with deterministic offline fallback) and run Tier 1 triage."""
    neighborhood = await asyncio.to_thread(
        fetch_osm_neighborhood,
        req.lat,
        req.lon,
        req.radius_m,
    )
    return _evaluate_city_map_payload(
        neighborhood,
        pga_g=req.pga_g,
        site_class=req.site_class,
        budget_usd=req.budget_usd,
    )


@app.post("/api/city-map/triage")
def api_city_map_triage(req: CityMapTriageRequest) -> dict[str, Any]:
    """Run ultra-fast (<15 ms) Tier 1 SDOF fragility + density knapsack recalculation."""
    triage = evaluate_city_triage(
        req.buildings,
        pga_g=req.pga_g,
        site_class=req.site_class,
        budget_usd=req.budget_usd,
    )
    return {
        **triage,
        "pga_g": float(req.pga_g),
        "site_class": req.site_class,
        "budget_usd": float(req.budget_usd),
        "usd_to_pkr": USD_TO_PKR,
    }


@app.get("/api/city-map/ground-tile")
async def api_city_map_ground_tile(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lon: float = Query(..., ge=-180.0, le=180.0),
    zoom: int = Query(default=16, ge=1, le=20),
    style: Literal["satellite", "street"] = Query(default="satellite"),
) -> Response:
    """Fetch and cache a satellite or street ground tile (returns 204 if offline)."""
    clean_style = "street" if style == "street" else "satellite"
    cache_key = (round(float(lat), 4), round(float(lon), 4), int(zoom), clean_style)
    cached = _GROUND_TILE_CACHE.get(cache_key)
    if cached is not None:
        return Response(
            content=cached,
            media_type="image/png",
            headers={"Cache-Control": "public, max-age=3600"},
        )

    tile_bytes = await asyncio.to_thread(
        _fetch_ground_tile_bytes, float(lat), float(lon), int(zoom), clean_style
    )
    if not tile_bytes:
        return Response(status_code=204)

    if len(_GROUND_TILE_CACHE) >= 256:
        _GROUND_TILE_CACHE.clear()
    _GROUND_TILE_CACHE[cache_key] = tile_bytes
    return Response(
        content=tile_bytes,
        media_type="image/png",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@app.post("/api/city-map/enter-tier2")
async def api_city_map_enter_tier2(req: CityMapEnterTier2Request) -> dict[str, Any]:
    """Convert any Tier 1 building footprint into an IFC4 digital twin and run full Tier 2 OpenSeesPy audit."""
    if not req.building:
        raise HTTPException(status_code=400, detail="building payload must not be empty.")

    building_spec = building_footprint_to_spec(req.building)
    resolved_city_id = (
        req.city_id.strip().lower()
        if req.city_id and req.city_id.strip().lower() in PAKISTAN_CITIES
        else None
    )
    resolved_site = req.site_class.strip().upper()
    if resolved_site not in SITE_CLASSES:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported site_class '{req.site_class}'.",
        )

    gm_id = (
        req.ground_motion_id.strip()
        if req.ground_motion_id and req.ground_motion_id.strip()
        else (
            str(req.building.get("default_ground_motion_id") or "").strip()
            or (
                str(PAKISTAN_CITIES[resolved_city_id]["default_ground_motion_id"])
                if resolved_city_id
                else "islamabad_margalla_z3"
            )
        )
    )
    try:
        gm = get_ground_motion(gm_id)
        bcp_hazard = (
            compute_bcp2021_hazard(
                city_id=resolved_city_id,
                site_class=resolved_site,
                risk_category="II",
            )
            if resolved_city_id
            else None
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    safe_bid = building_spec.id or f"bldg_{uuid4().hex[:6]}"
    ifc_path = UPLOADS_DIR / f"city_{safe_bid}.ifc"
    generate_ifc_from_spec(building_spec, str(ifc_path))
    ifc_rel_path = ifc_path.relative_to(BASE_DIR).as_posix()

    resolved_forbid_s1 = (
        bool(req.forbid_story1_braces)
        if req.forbid_story1_braces is not None
        else bool(
            req.building.get(
                "has_open_ground_floor", req.building.get("soft_story", False)
            )
        )
    )
    session_id = f"city_{safe_bid}_{uuid4().hex[:6]}"

    result = await asyncio.to_thread(
        _execute_quick_compare,
        building=building_spec,
        gm=gm,
        session_id=session_id,
        source_ifc_path=ifc_rel_path,
        forbid_story1_braces=resolved_forbid_s1,
        target_drift_pct=2.0,
        max_base_shear_ratio=None,
        site_class=resolved_site,
        aftershock=False,
        city_id=resolved_city_id,
        risk_category="II",
        masonry_infill=req.masonry_infill,
        bcp_hazard=bcp_hazard,
    )
    result["ifc_path"] = ifc_rel_path
    result["forbid_story1_braces"] = resolved_forbid_s1
    return result
