"""FastAPI router for SQLite-backed Async Background Job Queue (#14)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from engine.auth_rbac import get_optional_user
from engine.job_queue import SUPPORTED_JOB_TYPES, job_queue

router = APIRouter(tags=["background-jobs"])


class SubmitJobRequest(BaseModel):
    job_type: str = Field(..., description=f"One of {SUPPORTED_JOB_TYPES}")
    payload: dict[str, Any] = Field(default_factory=dict)


@router.post("/api/jobs")
def api_submit_job(
    req: SubmitJobRequest,
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """Submit a heavy seismic computation to the SQLite-backed background job queue."""
    owner_id = user.get("user_id") if user else None
    try:
        job_id = job_queue.submit_job(
            job_type=req.job_type,
            payload=req.payload,
            owner_id=owner_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    job = job_queue.get_job(job_id)
    assert job is not None
    return job


@router.get("/api/jobs")
def api_list_jobs(
    limit: int = Query(default=50, ge=1, le=200),
    mine_only: bool = Query(default=False),
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """List background jobs persisted in SQLite."""
    owner_id = user.get("user_id") if (mine_only and user) else None
    jobs = job_queue.list_jobs(limit=limit, owner_id=owner_id)
    return {
        "count": len(jobs),
        "supported_job_types": list(SUPPORTED_JOB_TYPES),
        "jobs": jobs,
    }


@router.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    """Poll status, progress %, and result payload of a background job."""
    job = job_queue.get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job


@router.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(job_id: str) -> dict[str, Any]:
    """Request cancellation of a pending or running background job."""
    job = job_queue.cancel_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' not found.")
    return job
