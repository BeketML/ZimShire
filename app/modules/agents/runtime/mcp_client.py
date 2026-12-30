"""LangGraph → MCP via langchain-mcp-adapters (streamable HTTP).

Single MCP server (mcp_server.main) — tools are filtered per agent in mcp/registry.
The adapter opens a new MCP session for each tool call, so there is nothing to close.
"""

from __future__ import annotations

import asyncio

from langchain_mcp_adapters.client import MultiServerMCPClient

from app.modules.agents.mcp import set_all_tools


async def init_mcp_client(base_url: str = "http://localhost:8001", retries: int = 5) -> None:
    client = MultiServerMCPClient(
        {
            "zimshire": {
                "url": f"{base_url.rstrip('/')}/mcp",
                "transport": "streamable_http",
            }
        }
    )
    last_error: Exception | None = None
    for attempt in range(retries):
        try:
            set_all_tools({t.name: t for t in await client.get_tools()})
            return
        except Exception as exc:
            last_error = exc
            if attempt < retries - 1:
                await asyncio.sleep(2)
    raise RuntimeError(f"MCP client failed to connect to {base_url}") from last_error
