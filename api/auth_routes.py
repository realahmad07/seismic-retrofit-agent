"""FastAPI router for Multi-User Auth, RBAC, Design Versions, and PEC Sign-Off (#15)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from engine.auth_rbac import (
    _public_user,
    approve_session_review,
    authenticate_user,
    create_access_token,
    create_design_version,
    diff_design_versions,
    get_optional_user,
    list_session_versions,
    register_user,
    require_roles,
    submit_session_for_review,
)
from agent.store import run_store

router = APIRouter(tags=["auth-rbac-workflow"])


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=4)
    password: str = Field(..., min_length=4)
    full_name: str = Field(default="")
    role: str = Field(default="engineer")
    pec_license: str | None = None


class LoginRequest(BaseModel):
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)


class GoogleSignInRequest(BaseModel):
    email: str = Field(default="google.engineer@gmail.com")
    full_name: str = Field(default="Google Verified Engineer")
    role: str = Field(default="engineer")


class CreateVersionRequest(BaseModel):
    run_id: str | None = None
    label: str | None = None
    notes: str = ""


class SubmitReviewRequest(BaseModel):
    run_id: str | None = None
    version_id: str | None = None
    comments: str = ""


class ApproveReviewRequest(BaseModel):
    run_id: str | None = None
    decision: str = "APPROVED"
    pec_license: str | None = None
    comments: str = ""


@router.post("/api/auth/register")
def api_auth_register(req: RegisterRequest) -> dict[str, Any]:
    """Register a new engineer, PEC reviewer, municipality planner, or admin."""
    try:
        return register_user(
            email=req.email,
            password=req.password,
            full_name=req.full_name,
            role=req.role,
            pec_license=req.pec_license,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/api/auth/login")
def api_auth_login(req: LoginRequest) -> dict[str, Any]:
    """Authenticate an existing account and return a signed HS256 JWT bearer token."""
    try:
        return authenticate_user(email=req.email, password=req.password)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc


@router.post("/api/auth/google")
def api_auth_google(req: GoogleSignInRequest | None = None) -> dict[str, Any]:
    """Simulated Google SSO sign-in backed by SQLite user persistence & HS256 JWT token."""
    payload = req or GoogleSignInRequest()
    norm_email = (payload.email or "google.engineer@gmail.com").strip().lower()
    existing = run_store.get_user_by_email(norm_email)
    if existing is not None:
        pub = _public_user(existing)
        tok = create_access_token(pub)
        return {
            "token": tok,
            "access_token": tok,
            "token_type": "bearer",
            "provider": "google",
            "user": pub,
        }
    res = register_user(
        email=norm_email,
        password="google-sso-verified-session",
        full_name=payload.full_name or "Google Verified Engineer",
        role=payload.role if payload.role in {"engineer", "reviewer", "municipality", "admin"} else "engineer",
        pec_license="PEC-CIVIL-GSSO",
    )
    res["provider"] = "google"
    return res


@router.get("/api/auth/me")
def api_auth_me(
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """Return the authenticated user profile (or unauthenticated guest indicator)."""
    if user is None:
        return {"authenticated": False, "user": None}
    return {"authenticated": True, "user": user}


@router.get("/api/sessions/{session_id}/versions")
def api_list_versions(session_id: str) -> dict[str, Any]:
    """List immutable design versions and PEC review status for session_id."""
    return list_session_versions(session_id)


@router.post("/api/sessions/{session_id}/versions")
def api_create_version(
    session_id: str,
    req: CreateVersionRequest,
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """Create a SHA-256 hashed version snapshot of a run in session_id."""
    try:
        ver = create_design_version(
            session_id=session_id,
            run_id=req.run_id,
            label=req.label,
            notes=req.notes,
            user=user,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    listing = list_session_versions(session_id)
    return {
        "session_id": session_id,
        "version": ver,
        "versions": listing["versions"],
        "review_status": listing["review_status"],
    }


@router.get("/api/sessions/{session_id}/versions/diff")
def api_diff_versions(
    session_id: str,
    v1: str = Query(..., description="First version ID or version_number"),
    v2: str = Query(..., description="Second version ID or version_number"),
) -> dict[str, Any]:
    """Compare performance metrics and retrofit plan deltas between two saved design versions."""
    try:
        return diff_design_versions(session_id, v1, v2)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/sessions/{session_id}/submit-review")
def api_submit_review(
    session_id: str,
    req: SubmitReviewRequest,
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    """Submit a session retrofit design for Senior PE / PEC Reviewer approval."""
    try:
        return submit_session_for_review(
            session_id=session_id,
            run_id=req.run_id,
            version_id=req.version_id,
            comments=req.comments,
            user=user,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/api/sessions/{session_id}/approve")
def api_approve_review(
    session_id: str,
    req: ApproveReviewRequest,
    reviewer: dict[str, Any] = Depends(require_roles("reviewer", "admin")),
) -> dict[str, Any]:
    """Cryptographically stamp PEC Reviewer approval or change request (reviewer/admin only)."""
    try:
        return approve_session_review(
            session_id=session_id,
            reviewer=reviewer,
            run_id=req.run_id,
            decision=req.decision,
            pec_license=req.pec_license,
            comments=req.comments,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
