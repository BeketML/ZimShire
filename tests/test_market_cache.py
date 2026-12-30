"""Market tool cache: one entry per tool and arguments, same content as a fresh call."""

from __future__ import annotations

import json

import pytest
from langchain_core.tools import StructuredTool

from app.modules.agents.mcp import wrappers

_SCHEMA = {
    "type": "object",
    "properties": {"ticker": {"type": "string"}, "quarterly": {"type": "boolean"}},
    "required": ["ticker"],
}


@pytest.fixture
def cache(monkeypatch) -> dict:
    rows: dict[tuple[str, str], str] = {}

    async def lookup(ticker, data_type):
        raw = rows.get((ticker, data_type))
        return json.loads(raw) if raw else None

    async def store(ticker, data_type, payload):
        rows[(ticker, data_type)] = json.dumps(payload)

    monkeypatch.setattr(wrappers, "lookup_market", lookup)
    monkeypatch.setattr(wrappers, "store_market", store)
    return rows


def _tool(name: str, calls: list, text: str | None = None) -> StructuredTool:
    """A tool with the same shape as the ones from langchain-mcp-adapters."""

    async def call(**kwargs):
        calls.append((name, kwargs))
        body = text if text is not None else json.dumps({"statement": name, **kwargs})
        return [{"type": "text", "text": body}], None

    return StructuredTool(
        name=name, description=name, args_schema=_SCHEMA, coroutine=call, response_format="content_and_artifact"
    )


@pytest.mark.asyncio
async def test_statements_and_arguments_do_not_share_an_entry(cache):
    calls: list = []
    income = wrappers._wrap_market_tool(_tool("get_income_statement", calls))
    balance = wrappers._wrap_market_tool(_tool("get_balance_sheet", calls))

    results = [
        await income.ainvoke({"ticker": "KO"}),
        await balance.ainvoke({"ticker": "KO"}),
        await balance.ainvoke({"ticker": "KO", "quarterly": True}),
    ]

    assert len(calls) == 3
    assert len({json.dumps(r) for r in results}) == 3


@pytest.mark.asyncio
async def test_cache_hit_returns_the_same_content_as_a_fresh_call(cache):
    calls: list = []
    tool = wrappers._wrap_market_tool(_tool("get_balance_sheet", calls))

    fresh = await tool.ainvoke({"ticker": "KO"})
    cached = await tool.ainvoke({"ticker": "ko"})

    assert len(calls) == 1
    assert cached == fresh


@pytest.mark.asyncio
async def test_tool_errors_and_empty_results_are_not_cached(cache):
    for text in ("Error calling tool: timeout", "{}", "[]"):
        await wrappers._wrap_market_tool(_tool("get_stock_info", [], text)).ainvoke({"ticker": "KO"})

    assert cache == {}
