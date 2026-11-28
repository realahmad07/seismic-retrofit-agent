"""FastAPI SSE server and 3D OpenBIM/OpenSeesPy API for SeismicGuard."""

from __future__ import annotations

import asyncio
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any, AsyncGenerator, Literal
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from agent.seismic_agent import run_retrofit_session_stream
from agent.store import run_store
from engine.archetypes import (
    ARCHETYPES,
    GROUND_MOTIONS,
    get_archetype,
    get_ground_motion,
)
from engine.ifc_exporter import export_retrofitted_ifc
from engine.ifc_generator import generate_sample_ifc
from engine.ifc_parser import parse_ifc_to_building_spec
from engine.schemas import BraceSpec, BuildingSpec, ColumnJacketSpec, DamperSpec, RetrofitPlan, SimulationResult
from engine.solver import run_simulation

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
    critical_story = max(res.story_drifts_pct, key=lambda s: res.story_drifts_pct[s]) if res.story_drifts_pct else 1
    summary: dict[str, Any] = {
        "iteration": iteration,
        "label": label,
        "converged": res.converged,
        "convergence_recoveries": res.convergence_recoveries,
        "T1_sec": res.T1_sec,
        "max_drift_pct": res.max_drift_pct,
        "code_limit_drift_pct": res.code_limit_drift_pct,
        "passes_code": res.passes_code,
        "story_drifts_pct": res.story_drifts_pct,
        "max_ductility_ratio": res.max_ductility_ratio,
        "plastic_hinges_total": len(res.plastic_hinge_elements),
        "plastic_hinges_by_story": dict(sorted(hinge_counts.items())),
        "critical_story": critical_story,
        "retrofit_steel_mass_kg": res.retrofit_steel_mass_kg,
        "estimated_retrofit_cost_usd": res.estimated_retrofit_cost_usd,
        "runtime_sec": res.runtime_sec,
    }
    if rationale:
        summary["rationale"] = rationale
    if baseline_drift_pct is not None:
        summary["drift_reduction_pct"] = round(baseline_drift_pct - res.max_drift_pct, 4)
    return summary


def _select_quick_braces(building: BuildingSpec) -> list[BraceSpec]:
    """Build symmetric perimeter steel braces targeting soft-story and upper-story stability."""
    n_stories = len(building.story_heights)
    y_perimeter = [0] if len(building.y_bays) == 0 else [0, len(building.y_bays)]

    # Use Story 1+2 X-brace/DIAGONAL for taller stiffer frames, or full-height DIAGONAL for slim frames
    if building.col_size_m >= 0.40 and n_stories >= 3:
        target_stories = [1, 2]
        braces = [
            BraceSpec(story=1, axis="X", bay_index=0, grid_line=g, pattern="X_BRACE", area_cm2=30.0)
            for g in y_perimeter
        ] + [
            BraceSpec(story=2, axis="X", bay_index=0, grid_line=g, pattern="DIAGONAL", area_cm2=25.0)
            for g in y_perimeter
        ]
        return braces

    target_stories = list(range(1, n_stories + 1))
    return [
        BraceSpec(story=s, axis="X", bay_index=0, grid_line=g, pattern="DIAGONAL", area_cm2=25.0)
        for s in target_stories
        for g in y_perimeter
    ]


@app.get("/")
def serve_index() -> FileResponse:
    """Serve the dark-mode Three.js HUD application."""
    index_file = STATIC_DIR / "index.html"
    if not index_file.is_file():
        raise HTTPException(status_code=404, detail="Frontend static/index.html not found.")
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


@app.get("/api/catalog")
def api_catalog() -> dict[str, Any]:
    """Return available Pakistani building archetypes, ground motions, and sample IFC4 model."""
    return {
        "archetypes": [spec.model_dump() for spec in ARCHETYPES.values()],
        "ground_motions": [gm.model_dump() for gm in GROUND_MOTIONS.values()],
        "sample_ifc": {
            "path": "samples/lahore_plaza_3f.ifc",
            "name": "Lahore Soft-Story Commercial Plaza (3F IFC4)",
            "available": SAMPLE_IFC_PATH.is_file(),
        },
    }


@app.post("/api/upload-ifc")
async def api_upload_ifc(file: UploadFile = File(...)) -> dict[str, Any]:
    """Upload and parse an OpenBIM .ifc file into a SeismicGuard BuildingSpec."""
    filename = file.filename or ""
    if not filename.lower().endswith(".ifc"):
        raise HTTPException(status_code=400, detail="Only .ifc OpenBIM files are supported.")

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


@app.get("/api/agent/stream")
async def api_agent_stream(
    source_type: Literal["archetype", "ifc"] = Query(...),
    source_id_or_path: str = Query(...),
    ground_motion_id: str = Query(...),
    session_id: str | None = Query(default=None),
) -> StreamingResponse:
    """Stream live Google ADK retrofit agent events over Server-Sent Events (SSE)."""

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
        )
        iterator = stream.__aiter__()
        try:
            while True:
                task = asyncio.create_task(iterator.__anext__())
                while not task.done():
                    try:
                        event = await asyncio.wait_for(asyncio.shield(task), timeout=10.0)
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


@app.post("/api/simulate/quick")
def api_simulate_quick(req: QuickSimulateRequest) -> dict[str, Any]:
    """Run deterministic OpenSeesPy baseline + multi-story perimeter brace retrofit without LLM."""
    try:
        building = _load_building(req.source_type, req.source_id_or_path)
        gm = get_ground_motion(req.ground_motion_id.strip())
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    session_id = req.session_id or f"quick_{uuid4().hex[:8]}"
    building_dict = building.model_dump()

    base_res = run_simulation(building, gm, braces=None)
    base_summary = _summarize_result(base_res, iteration=0, label="Unretrofitted Baseline")
    base_run_id = run_store.save_run(
        session_id=session_id,
        iteration=0,
        label="Unretrofitted Baseline",
        building_spec=building_dict,
        ground_motion_id=gm.id,
        braces=[],
        summary=base_summary,
        telemetry=base_res.telemetry,
    )

    braces = _select_quick_braces(building)
    ret_res = run_simulation(building, gm, braces=braces)
    if not ret_res.passes_code and len(building.story_heights) >= 3:
        # Escalate to full-height perimeter DIAGONAL bracing if partial-height leaves upper drift > 2.0%
        y_perimeter = [0] if len(building.y_bays) == 0 else [0, len(building.y_bays)]
        braces = [
            BraceSpec(story=s, axis="X", bay_index=0, grid_line=g, pattern="DIAGONAL", area_cm2=25.0)
            for s in range(1, len(building.story_heights) + 1)
            for g in y_perimeter
        ]
        ret_res = run_simulation(building, gm, braces=braces)

    ret_label = "Iteration 1: Optimal Symmetric Perimeter Bracing"
    ret_summary = _summarize_result(
        ret_res,
        iteration=1,
        label=ret_label,
        rationale="Deterministic symmetric perimeter bracing suppressing soft-story and upper-story drift.",
        baseline_drift_pct=base_res.max_drift_pct,
    )
    ret_run_id = run_store.save_run(
        session_id=session_id,
        iteration=1,
        label=ret_label,
        building_spec=building_dict,
        ground_motion_id=gm.id,
        braces=[b.model_dump() for b in braces],
        summary=ret_summary,
        telemetry=ret_res.telemetry,
    )

    best = run_store.get_best_passing_run(session_id)
    return {
        "session_id": session_id,
        "building_spec": building_dict,
        "ground_motion_id": gm.id,
        "baseline_run_id": base_run_id,
        "retrofit_run_id": ret_run_id,
        "best_passing_run_id": best["run_id"] if best else None,
        "runs": [
            {"run_id": base_run_id, "iteration": 0, "label": "Unretrofitted Baseline", "braces": [], "summary": base_summary},
            {
                "run_id": ret_run_id,
                "iteration": 1,
                "label": ret_label,
                "braces": [b.model_dump() for b in braces],
                "summary": ret_summary,
            },
        ],
    }


@app.get("/api/sessions")
def api_sessions() -> dict[str, Any]:
    """List persisted audit sessions from SQLite/Firestore."""
    return {
        "db_backend": run_store.db_backend,
        "sessions": run_store.list_sessions(),
    }


@app.get("/api/sessions/{session_id}")
def api_session_detail(session_id: str) -> dict[str, Any]:
    """Return compact run summaries for a persisted session without heavy telemetry payloads."""
    runs = run_store.list_session_runs(session_id)
    if not runs:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found.")
    best = run_store.get_best_passing_run(session_id)
    return {
        "session_id": session_id,
        "building_spec": runs[0]["building_spec"],
        "ground_motion_id": runs[0]["ground_motion_id"],
        "best_passing_run_id": best["run_id"] if best else None,
        "runs": [
            {
                "run_id": r["run_id"],
                "iteration": r["iteration"],
                "label": r["label"],
                "braces": r["braces"],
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
        story_drifts_pct={int(k): float(v) for k, v in (summary.get("story_drifts_pct") or {}).items()},
        max_ductility_ratio=float(summary.get("max_ductility_ratio", 0.0)),
        retrofit_steel_mass_kg=float(summary.get("retrofit_steel_mass_kg", 0.0)),
        estimated_retrofit_cost_usd=float(summary.get("estimated_retrofit_cost_usd", 0.0)),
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
