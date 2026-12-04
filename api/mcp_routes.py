"""FastAPI HTTP JSON-RPC 2.0 router for the SeismicGuard MCP Server (#17)."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Body, Response

from mcp_server import handle_mcp_request, list_mcp_tools

router = APIRouter(tags=["mcp"])


@router.get("/api/mcp/tools")
def api_mcp_tools_list() -> dict[str, Any]:
    """Convenience GET endpoint listing available MCP tools and JSON schemas."""
    tools = list_mcp_tools()
    return {"count": len(tools), "tools": tools}


@router.post("/api/mcp")
async def api_mcp_rpc(payload: dict[str, Any] = Body(...)) -> Any:
    """Handle JSON-RPC 2.0 Model Context Protocol calls (`initialize`, `tools/list`, `tools/call`)."""
    result = await asyncio.to_thread(handle_mcp_request, payload)
    if result is None:
        return Response(status_code=204)
    return result
