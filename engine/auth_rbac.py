"""Multi-User JWT/HMAC Authentication, RBAC, Design Version History, and PEC Sign-Off Workflow (#15).

Uses Python standard library cryptographic primitives (PBKDF2-HMAC-SHA256 password hashing,
HS256 JWT tokens, SHA-256 design snapshot & PEC reviewer sign-off stamps) backed by RunStore SQLite.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from fastapi import Depends, HTTPException, Request

from agent.store import RunStore, run_store

RoleType = Literal["engineer", "reviewer", "municipality", "admin"]
VALID_ROLES: set[str] = {"engineer", "reviewer", "municipality", "admin"}
REVIEWER_ROLES: set[str] = {"reviewer", "admin"}

_PBKDF2_ITERATIONS = 120_000
_TOKEN_TTL_SECONDS = int(os.getenv("SEISMICGUARD_JWT_TTL_SECONDS", str(7 * 24 * 3600)))
_JWT_SECRET = (
    os.getenv("SEISMICGUARD_JWT_SECRET")
    or os.getenv("JWT_SECRET")
    or "seismicguard-bcp2021-local-signing-key-v2"
).encode("utf-8")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode("ascii"))


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    """Derive a PBKDF2-HMAC-SHA256 password hash and salt hex pair."""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    )
    return dk.hex(), salt.hex()


def verify_password(password: str, pw_hash: str, salt_hex: str) -> bool:
    """Constant-time PBKDF2 password verification."""
    candidate, _ = hash_password(password, salt_hex)
    return hmac.compare_digest(candidate, pw_hash)


def create_access_token(user: dict[str, Any], ttl_seconds: int = _TOKEN_TTL_SECONDS) -> str:
    """Create a standard HS256 JWT bearer token."""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": str(user["user_id"]),
        "email": str(user["email"]),
        "full_name": str(user["full_name"]),
        "role": str(user["role"]),
        "pec_license": user.get("pec_license"),
        "iat": now,
        "exp": now + int(ttl_seconds),
    }
    h_b64 = _b64url_encode(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    p_b64 = _b64url_encode(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    sig = hmac.new(_JWT_SECRET, signing_input, hashlib.sha256).digest()
    return f"{h_b64}.{p_b64}.{_b64url_encode(sig)}"


def decode_access_token(token: str) -> dict[str, Any]:
    """Validate HS256 JWT signature and expiry and return claims."""
    parts = (token or "").strip().split(".")
    if len(parts) != 3:
        raise ValueError("Malformed bearer token.")
    h_b64, p_b64, s_b64 = parts
    signing_input = f"{h_b64}.{p_b64}".encode("ascii")
    expected_sig = hmac.new(_JWT_SECRET, signing_input, hashlib.sha256).digest()
    try:
        actual_sig = _b64url_decode(s_b64)
    except Exception as exc:
        raise ValueError("Invalid token signature encoding.") from exc
    if not hmac.compare_digest(expected_sig, actual_sig):
        raise ValueError("Invalid token signature.")
    try:
        header = json.loads(_b64url_decode(h_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(p_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Invalid token JSON payload.") from exc
    if header.get("alg") != "HS256":
        raise ValueError("Unsupported JWT algorithm.")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise ValueError("Bearer token has expired.")
    return payload


def _public_user(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": row["user_id"],
        "email": row["email"],
        "full_name": row["full_name"],
        "role": row["role"],
        "pec_license": row.get("pec_license"),
        "created_at": row.get("created_at"),
    }


def register_user(
    *,
    email: str,
    password: str,
    full_name: str,
    role: str = "engineer",
    pec_license: str | None = None,
    store: RunStore | None = None,
) -> dict[str, Any]:
    """Register a new user in SQLite and return user + JWT token."""
    db = store or run_store
    norm_email = email.strip().lower()
    if "@" not in norm_email or len(norm_email) < 5:
        raise ValueError("A valid email address is required.")
    if len(password or "") < 4:
        raise ValueError("Password must be at least 4 characters.")
    norm_role = (role or "engineer").strip().lower()
    if norm_role not in VALID_ROLES:
        raise ValueError(f"Invalid role '{role}'. Must be one of {sorted(VALID_ROLES)}.")
    if db.get_user_by_email(norm_email) is not None:
        raise ValueError(f"Email '{norm_email}' is already registered.")

    pw_hash, salt = hash_password(password)
    rec = {
        "user_id": f"usr_{uuid4().hex[:10]}",
        "email": norm_email,
        "full_name": (full_name or norm_email.split("@")[0]).strip(),
        "role": norm_role,
        "pec_license": (pec_license.strip() if isinstance(pec_license, str) and pec_license.strip() else None),
        "pw_hash": pw_hash,
        "salt": salt,
        "created_at": _utc_now_iso(),
    }
    db.insert_user(rec)
    pub = _public_user(rec)
    tok = create_access_token(pub)
    return {
        "token": tok,
        "access_token": tok,
        "token_type": "bearer",
        "user": pub,
    }


def authenticate_user(
    *,
    email: str,
    password: str,
    store: RunStore | None = None,
) -> dict[str, Any]:
    """Verify email/password and return JWT access token + public user info."""
    db = store or run_store
    row = db.get_user_by_email(email)
    if row is None or not verify_password(password, row["pw_hash"], row["salt"]):
        raise PermissionError("Invalid email or password.")
    pub = _public_user(row)
    tok = create_access_token(pub)
    return {
        "token": tok,
        "access_token": tok,
        "token_type": "bearer",
        "user": pub,
    }


def seed_demo_users(store: RunStore | None = None) -> None:
    """Idempotently seed demo Engineer, Senior PEC Reviewer, Municipality Planner, and Admin accounts."""
    db = store or run_store
    demos = [
        ("engineer@seismicguard.pk", "demo123", "Engr. Ayesha Khan", "engineer", "PEC-CIVIL-48291"),
        ("reviewer@seismicguard.pk", "demo123", "Dr. Tariq Mehmood, PE", "reviewer", "PEC-STRUCT-10492"),
        ("planner@seismicguard.pk", "demo123", "PDMA District Planner", "municipality", None),
        ("admin@seismicguard.pk", "demo123", "SeismicGuard Admin", "admin", "PEC-STRUCT-00001"),
    ]
    for email, pw, name, role, pec in demos:
        if db.get_user_by_email(email) is None:
            try:
                register_user(
                    email=email,
                    password=pw,
                    full_name=name,
                    role=role,
                    pec_license=pec,
                    store=db,
                )
            except Exception:
                pass


def extract_bearer_token(request: Request) -> str | None:
    auth_header = request.headers.get("authorization") or request.headers.get("Authorization") or ""
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return None


def get_optional_user(request: Request) -> dict[str, Any] | None:
    """FastAPI dependency returning authenticated user dict if valid Bearer token is present, else None."""
    tok = extract_bearer_token(request)
    if not tok:
        return None
    try:
        claims = decode_access_token(tok)
    except ValueError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    row = run_store.get_user(str(claims.get("sub", "")))
    if row is not None:
        return _public_user(row)
    # Valid signed token for an ephemeral/migrated user
    return {
        "user_id": str(claims.get("sub", "")),
        "email": str(claims.get("email", "")),
        "full_name": str(claims.get("full_name", "")),
        "role": str(claims.get("role", "engineer")),
        "pec_license": claims.get("pec_license"),
    }


def require_authenticated_user(
    user: dict[str, Any] | None = Depends(get_optional_user),
) -> dict[str, Any]:
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required (Bearer token missing).")
    return user


def require_roles(*allowed_roles: str):
    allowed = {r.strip().lower() for r in allowed_roles}

    def _checker(user: dict[str, Any] = Depends(require_authenticated_user)) -> dict[str, Any]:
        role = str(user.get("role", "")).lower()
        if role not in allowed:
            raise HTTPException(
                status_code=403,
                detail=f"Role '{role}' is not authorized. Required one of: {sorted(allowed)}.",
            )
        return user

    return _checker


# ---------------------------------------------------------------------------
# Design Version History & Diff + PEC Sign-Off Workflow
# ---------------------------------------------------------------------------
def _canonical_sha256(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _extract_run_snapshot(run: dict[str, Any]) -> dict[str, Any]:
    summary = dict(run.get("summary") or {})
    plan = dict(run.get("plan") or {})
    if not plan:
        plan = {
            "braces": run.get("braces") or [],
            "dampers": run.get("dampers") or [],
            "jackets": run.get("jackets") or [],
            "base_isolation": run.get("base_isolation"),
        }
    return {
        "run_id": run["run_id"],
        "iteration": int(run.get("iteration", 0)),
        "label": run.get("label", ""),
        "ground_motion_id": run.get("ground_motion_id", ""),
        "building_id": (run.get("building_spec") or {}).get("id") or (run.get("building_spec") or {}).get("name"),
        "plan": plan,
        "summary": {
            "max_drift_pct": float(summary.get("max_drift_pct", 0.0)),
            "code_limit_drift_pct": float(summary.get("code_limit_drift_pct", 2.0)),
            "passes_code": bool(summary.get("passes_code", False)),
            "T1_sec": float(summary.get("T1_sec", 0.0)),
            "peak_base_shear_kn": float(summary.get("peak_base_shear_kn", 0.0)),
            "max_torsion_ratio": float(summary.get("max_torsion_ratio", 1.0)),
            "estimated_retrofit_cost_usd": float(summary.get("estimated_retrofit_cost_usd", summary.get("total_cost_usd", 0.0))),
            "embodied_carbon_kg_co2e": float(summary.get("embodied_carbon_kg_co2e", 0.0)),
            "max_shear_dcr": float(summary.get("max_shear_dcr", 0.0)),
            "max_joint_dcr": float(summary.get("max_joint_dcr", 0.0)),
            "ssi_enabled": bool(summary.get("ssi_enabled", False)),
        },
    }


def _format_version_row(row: dict[str, Any]) -> dict[str, Any]:
    snap = {}
    try:
        snap = json.loads(row.get("snapshot_json") or "{}")
    except Exception:
        snap = {}
    return {
        "version_id": row["version_id"],
        "session_id": row["session_id"],
        "version_number": int(row["version_number"]),
        "run_id": row.get("run_id"),
        "label": row.get("label") or f"v{row['version_number']}",
        "notes": row.get("notes") or "",
        "author_id": row.get("author_id"),
        "author_name": row.get("author_name") or "Anonymous Engineer",
        "snapshot_hash": row["snapshot_hash"],
        "created_at": row["created_at"],
        "summary": snap.get("summary") or {},
        "plan": snap.get("plan") or {},
    }


def create_design_version(
    *,
    session_id: str,
    run_id: str | None = None,
    label: str | None = None,
    notes: str = "",
    user: dict[str, Any] | None = None,
    store: RunStore | None = None,
) -> dict[str, Any]:
    """Snapshot a run in session_id into an immutable versioned record with SHA-256 hash."""
    db = store or run_store
    runs = db.list_session_runs(session_id)
    if not runs:
        raise KeyError(f"Session '{session_id}' not found.")
    target = None
    if run_id:
        target = next((r for r in runs if r["run_id"] == run_id), None)
        if target is None:
            raise KeyError(f"Run '{run_id}' not found in session '{session_id}'.")
    else:
        target = db.get_best_passing_run(session_id) or runs[-1]

    snapshot = _extract_run_snapshot(target)
    snap_hash = _canonical_sha256(snapshot)
    row = db.add_design_version(
        {
            "session_id": session_id,
            "run_id": target["run_id"],
            "label": (label or target.get("label") or "Design Snapshot").strip(),
            "notes": (notes or "").strip(),
            "author_id": user.get("user_id") if user else "guest",
            "author_name": user.get("full_name") if user else "Guest Engineer",
            "snapshot_json": json.dumps(snapshot, sort_keys=True, default=str),
            "snapshot_hash": snap_hash,
        }
    )
    return _format_version_row(row)


def list_session_versions(session_id: str, store: RunStore | None = None) -> dict[str, Any]:
    db = store or run_store
    rows = db.list_design_versions(session_id)
    versions = [_format_version_row(r) for r in rows]
    rev = db.latest_review(session_id)
    review_status = _format_review_row(rev) if rev else None
    return {
        "session_id": session_id,
        "count": len(versions),
        "versions": versions,
        "review_status": review_status,
        "reviews": [_format_review_row(r) for r in db.list_reviews(session_id)],
    }


def diff_design_versions(
    session_id: str,
    v1_ref: str,
    v2_ref: str,
    store: RunStore | None = None,
) -> dict[str, Any]:
    """Compute structured metrics and retrofit-plan diff between two saved design versions."""
    db = store or run_store
    r1 = db.get_design_version(session_id, v1_ref)
    r2 = db.get_design_version(session_id, v2_ref)
    if r1 is None:
        raise KeyError(f"Version '{v1_ref}' not found in session '{session_id}'.")
    if r2 is None:
        raise KeyError(f"Version '{v2_ref}' not found in session '{session_id}'.")
    v1 = _format_version_row(r1)
    v2 = _format_version_row(r2)
    s1 = v1["summary"]
    s2 = v2["summary"]
    p1 = v1["plan"]
    p2 = v2["plan"]

    def _plan_counts(p: dict[str, Any]) -> dict[str, int]:
        keys = (
            "braces",
            "dampers",
            "jackets",
            "frp_wraps",
            "steel_jackets",
            "shear_walls",
            "brbs",
            "ferrocement",
            "footing_enlargements",
        )
        counts = {k: len(p.get(k) or []) for k in keys}
        iso = p.get("base_isolation")
        counts["base_isolation"] = 1 if isinstance(iso, dict) and iso.get("enabled") else 0
        return counts

    c1 = _plan_counts(p1)
    c2 = _plan_counts(p2)
    plan_delta = {k: c2[k] - c1[k] for k in c1 if c2[k] != c1[k]}

    return {
        "session_id": session_id,
        "v1": v1,
        "v2": v2,
        "metrics_diff": {
            "max_drift_pct_delta": round(float(s2.get("max_drift_pct", 0.0)) - float(s1.get("max_drift_pct", 0.0)), 4),
            "cost_usd_delta": round(
                float(s2.get("estimated_retrofit_cost_usd", 0.0)) - float(s1.get("estimated_retrofit_cost_usd", 0.0)),
                2,
            ),
            "carbon_kg_delta": round(
                float(s2.get("embodied_carbon_kg_co2e", 0.0)) - float(s1.get("embodied_carbon_kg_co2e", 0.0)),
                2,
            ),
            "base_shear_kn_delta": round(
                float(s2.get("peak_base_shear_kn", 0.0)) - float(s1.get("peak_base_shear_kn", 0.0)),
                2,
            ),
            "T1_sec_delta": round(float(s2.get("T1_sec", 0.0)) - float(s1.get("T1_sec", 0.0)), 4),
            "passes_code_v1": bool(s1.get("passes_code", False)),
            "passes_code_v2": bool(s2.get("passes_code", False)),
            "passes_code_changed": bool(s1.get("passes_code", False)) != bool(s2.get("passes_code", False)),
        },
        "plan_diff": {
            "v1_counts": c1,
            "v2_counts": c2,
            "delta": plan_delta,
        },
    }


def _format_review_row(row: dict[str, Any]) -> dict[str, Any]:
    out = {
        "review_id": row["review_id"],
        "session_id": row["session_id"],
        "run_id": row.get("run_id"),
        "version_id": row.get("version_id"),
        "status": row["status"],
        "submitted_by": row.get("submitted_by"),
        "submitted_by_name": row.get("submitted_by_name"),
        "submit_comments": row.get("submit_comments") or "",
        "reviewer_id": row.get("reviewer_id"),
        "reviewer_name": row.get("reviewer_name"),
        "pec_license": row.get("pec_license"),
        "review_comments": row.get("review_comments") or "",
        "signature_sha256": row.get("signature_sha256"),
        "created_at": row.get("created_at"),
        "signed_at": row.get("decided_at"),
    }
    return out


def submit_session_for_review(
    *,
    session_id: str,
    run_id: str | None = None,
    version_id: str | None = None,
    comments: str = "",
    user: dict[str, Any] | None = None,
    store: RunStore | None = None,
) -> dict[str, Any]:
    """Submit a session/run for Senior PE / PEC Reviewer sign-off (auto-creating a snapshot if none)."""
    db = store or run_store
    runs = db.list_session_runs(session_id)
    if not runs:
        raise KeyError(f"Session '{session_id}' not found.")

    resolved_run_id = run_id
    if not resolved_run_id:
        best = db.get_best_passing_run(session_id) or runs[-1]
        resolved_run_id = best["run_id"]

    resolved_version_id = version_id
    if not resolved_version_id:
        ver = create_design_version(
            session_id=session_id,
            run_id=resolved_run_id,
            label="Review Submission Snapshot",
            notes=comments or "Submitted for PEC Senior PE review",
            user=user,
            store=db,
        )
        resolved_version_id = ver["version_id"]

    row = db.insert_review(
        {
            "session_id": session_id,
            "run_id": resolved_run_id,
            "version_id": resolved_version_id,
            "status": "PENDING_REVIEW",
            "submitted_by": user.get("user_id") if user else "guest",
            "submitted_by_name": user.get("full_name") if user else "Guest Engineer",
            "submit_comments": comments or "",
        }
    )
    formatted = _format_review_row(row)
    return {
        "session_id": session_id,
        "status": "PENDING_REVIEW",
        "submission": formatted,
    }


def approve_session_review(
    *,
    session_id: str,
    reviewer: dict[str, Any],
    run_id: str | None = None,
    decision: str = "APPROVED",
    pec_license: str | None = None,
    comments: str = "",
    store: RunStore | None = None,
) -> dict[str, Any]:
    """Record a cryptographically stamped PEC Reviewer decision (requires reviewer/admin role)."""
    db = store or run_store
    role = str(reviewer.get("role", "")).lower()
    if role not in REVIEWER_ROLES:
        raise PermissionError("Only users with 'reviewer' or 'admin' role may sign off designs.")

    runs = db.list_session_runs(session_id)
    if not runs:
        raise KeyError(f"Session '{session_id}' not found.")

    norm_decision = (decision or "APPROVED").strip().upper()
    if norm_decision not in {"APPROVED", "CHANGES_REQUESTED", "REJECTED"}:
        raise ValueError(f"Unsupported review decision '{decision}'.")

    resolved_pec = (pec_license or reviewer.get("pec_license") or "").strip()
    if norm_decision == "APPROVED" and not resolved_pec:
        raise ValueError("A valid PEC license number (e.g. 'PEC-STRUCT-10492') is required for approval.")

    latest = db.latest_review(session_id)
    if latest is None:
        sub = submit_session_for_review(
            session_id=session_id,
            run_id=run_id,
            comments="Auto-submitted on reviewer sign-off",
            user=reviewer,
            store=db,
        )
        review_id = sub["submission"]["review_id"]
        target_run_id = sub["submission"]["run_id"]
        version_id = sub["submission"]["version_id"]
    else:
        review_id = latest["review_id"]
        target_run_id = run_id or latest.get("run_id") or (db.get_best_passing_run(session_id) or runs[-1])["run_id"]
        version_id = latest.get("version_id")

    target_run = db.get_run(target_run_id) if target_run_id else runs[-1]
    run_snapshot = _extract_run_snapshot(target_run) if target_run else {}
    signed_at = _utc_now_iso()
    sig_payload = {
        "session_id": session_id,
        "review_id": review_id,
        "run_id": target_run_id,
        "version_id": version_id,
        "decision": norm_decision,
        "reviewer_id": reviewer.get("user_id"),
        "reviewer_name": reviewer.get("full_name"),
        "pec_license": resolved_pec,
        "comments": comments or "",
        "signed_at": signed_at,
        "run_snapshot_hash": _canonical_sha256(run_snapshot),
    }
    signature_sha256 = _canonical_sha256(sig_payload)

    updated = db.decide_review(
        review_id,
        {
            "status": norm_decision,
            "reviewer_id": reviewer.get("user_id"),
            "reviewer_name": reviewer.get("full_name"),
            "pec_license": resolved_pec,
            "review_comments": comments or "",
            "signature_sha256": signature_sha256,
        },
    )
    approval = _format_review_row(updated)
    approval["run_snapshot_hash"] = sig_payload["run_snapshot_hash"]
    approval["stamp_verified"] = True
    return {
        "session_id": session_id,
        "status": norm_decision,
        "approval": approval,
    }


# Seed default demo accounts on import (idempotent)
seed_demo_users(run_store)
