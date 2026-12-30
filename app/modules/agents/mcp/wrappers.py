"""Tool selection per agent, and the cache-first wrapper for market tools."""

from __future__ import annotations

import json
import logging
from typing import Any

from langchain_core.tools import BaseTool, StructuredTool

from app.modules.agents.mcp.allowlists import MARKET_TOOL_MAP, AgentName
from app.modules.agents.mcp.registry import get_all_tools, matches_agent
from app.modules.cache.gateways import lookup_market, store_market

logger = logging.getLogger(__name__)


def _filter_market_by_data_type(names: set[str], data_type: str | None) -> set[str]:
    if not data_type:
        return names
    allowed = set(MARKET_TOOL_MAP.get(data_type, ["get_stock_info"]))
    allowed.add("lookup_ticker")
    return names & allowed


def _cache_key(tool_name: str, kwargs: dict[str, Any]) -> str:
    """One entry per tool and arguments: a balance sheet is not an income statement."""
    args = {k: v for k, v in kwargs.items() if k != "ticker"}
    return f"{tool_name}:{json.dumps(args, sort_keys=True, default=str)}"


def _has_data(result: Any) -> bool:
    """True for non-empty JSON. A tool error comes back as plain text and must not be cached."""
    if isinstance(result, list):
        result = "".join(block.get("text", "") for block in result if isinstance(block, dict))
    try:
        return bool(json.loads(result))
    except (TypeError, ValueError):
        return False


def _wrap_market_tool(tool: BaseTool) -> BaseTool:
    async def _cached_invoke(**kwargs: Any) -> Any:
        ticker = kwargs.get("ticker")
        if not isinstance(ticker, str) or not ticker.strip():
            return await tool.ainvoke(kwargs)

        ticker = ticker.strip().upper()
        key = _cache_key(tool.name, kwargs)
        cached = await lookup_market(ticker, key)
        if cached is not None:
            return cached["content"]

        result = await tool.ainvoke(kwargs)
        if _has_data(result):
            # Store the tool output as it is, so the agent sees the same content on a cache hit.
            await store_market(ticker, key, {"content": result})
        return result

    if isinstance(tool, StructuredTool):
        return StructuredTool(
            name=tool.name,
            description=tool.description or "",
            args_schema=tool.args_schema,
            coroutine=_cached_invoke,
            metadata=getattr(tool, "metadata", None),
        )
    return tool


def get_agent_tools(
    agent: AgentName,
    *,
    data_type: str | None = None,
) -> list[BaseTool]:
    tools = get_all_tools()
    matched = [t for name, t in tools.items() if matches_agent(name, t, agent)]

    if agent == "market":
        allowed_names = _filter_market_by_data_type({t.name for t in matched}, data_type)
        matched = [t for t in matched if t.name in allowed_names]
        matched = [_wrap_market_tool(t) for t in matched]

    if not matched:
        logger.warning("No MCP tools matched agent=%s data_type=%s", agent, data_type)

    return matched


def format_tool_names_for_prompt(tools: list[BaseTool]) -> str:
    lines = []
    for t in tools:
        desc = (t.description or "").split("\n")[0].strip()
        lines.append(f"- {t.name}: {desc}" if desc else f"- {t.name}")
    return "\n".join(lines) if lines else "(no tools available)"
