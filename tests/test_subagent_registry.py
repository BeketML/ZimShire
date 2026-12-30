"""Unit tests for the subagent strategy registry."""

from __future__ import annotations

import pytest

from app.modules.agents.pipeline.research.registry import SUBAGENT_REGISTRY


def test_registry_has_all_three_agents():
    assert "rag" in SUBAGENT_REGISTRY
    assert "market" in SUBAGENT_REGISTRY
    assert "web" in SUBAGENT_REGISTRY


def test_registry_strategies_have_run_method():
    for name, strategy in SUBAGENT_REGISTRY.items():
        assert callable(getattr(strategy, "run", None)), f"{name} strategy missing .run()"


def test_unknown_agent_not_in_registry():
    assert SUBAGENT_REGISTRY.get("unknown") is None


@pytest.mark.asyncio
async def test_subagent_runner_empty_plan_returns_empty():
    """An empty subagent plan returns the empty-result dict."""
    from app.modules.agents.pipeline.research.runner import run_subagents

    state = {"subagent_plan": {"subagents": [], "direct_answer_possible": True}}
    result = await run_subagents(state, {"configurable": {}})
    assert result["subagent_results"] == []
    assert result["rag_invoked"] is False
    assert result["collected_context"] == {}


@pytest.mark.asyncio
async def test_rag_without_results_still_counts_as_invoked(monkeypatch):
    """The faithfulness check needs this to answer "grounded: false" and not "not checked"."""
    from app.modules.agents.graph.schemas import SubagentResult
    from app.modules.agents.pipeline.research.runner import run_subagents

    class _EmptyRag:
        async def run(self, item, config):
            return SubagentResult(agent_name="rag", sub_query=item.query, formatted_context="Nothing found")

    monkeypatch.setitem(SUBAGENT_REGISTRY, "rag", _EmptyRag())
    plan = {"subagents": [{"name": "rag", "enabled": True, "query": "bitcoin"}]}
    result = await run_subagents({"subagent_plan": plan}, {"configurable": {}})

    assert result["rag_invoked"] is True
    assert result["rag_agent_chunks"] == []
