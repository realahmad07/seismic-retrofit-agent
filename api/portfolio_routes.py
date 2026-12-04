"""FastAPI router for Municipal Portfolio Triage & PDF Exports (extracted from app.py for #18)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from agent.store import resolve_writable_dir, run_store
from engine.pdf_report import generate_portfolio_triage_pdf
from engine.portfolio import (
    MUNICIPAL_PORTFOLIO_PRESETS,
    USD_TO_PKR,
    run_municipal_portfolio_triage,
    solve_municipal_knapsack,
)

BASE_DIR = Path(__file__).resolve().parent.parent
EXPORTS_DIR = resolve_writable_dir(BASE_DIR / "exports", "exports")

router = APIRouter(tags=["portfolio"])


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


@router.get("/api/portfolio/presets")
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


@router.post("/api/portfolio/triage")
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


@router.get("/api/portfolio/{portfolio_id}")
def api_portfolio_get(portfolio_id: str) -> dict[str, Any]:
    """Return a persisted municipal portfolio triage result by portfolio_id."""
    data = run_store.get_portfolio(portfolio_id)
    if data is None:
        raise HTTPException(
            status_code=404, detail=f"Portfolio '{portfolio_id}' not found."
        )
    return data


@router.post("/api/portfolio/{portfolio_id}/reallocate")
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


@router.get("/api/portfolio/{portfolio_id}/export-pdf")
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
