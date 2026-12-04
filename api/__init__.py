"""Modular FastAPI APIRouter package for SeismicGuard (#18)."""

from __future__ import annotations

from api.advanced_routes import router as advanced_router
from api.auth_routes import router as auth_router
from api.jobs_routes import router as jobs_router
from api.mcp_routes import router as mcp_router
from api.portfolio_routes import router as portfolio_router

__all__ = [
    "auth_router",
    "jobs_router",
    "advanced_router",
    "mcp_router",
    "portfolio_router",
]
