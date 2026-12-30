"""Health check helpers — one async function per backend.

The endpoint is public, so it returns only "ok" or "error". The reason is in the log.
"""

from __future__ import annotations

import logging

import httpx
from sqlalchemy import text

from app.core.config import settings
from app.core.database import engine

logger = logging.getLogger(__name__)


async def check_postgres() -> str:
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:
        logger.warning("health check: postgres failed: %s", exc)
        return "error"


async def check_qdrant() -> str:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.qdrant_url.rstrip('/')}/healthz")
            resp.raise_for_status()
        return "ok"
    except Exception as exc:
        logger.warning("health check: qdrant failed: %s", exc)
        return "error"


async def check_mcp() -> str:
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(f"{settings.mcp_base_url.rstrip('/')}/mcp")
        # A plain GET is not a valid MCP request, so 4xx means that the server is up.
        if resp.status_code < 500:
            return "ok"
        logger.warning("health check: MCP returned %d", resp.status_code)
    except Exception as exc:
        logger.warning("health check: MCP failed: %s", exc)
    return "error"
