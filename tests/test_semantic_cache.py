"""The semantic cache is shared by all users, so only context-free, letters-only answers may enter it."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.modules.agents.pipeline import preflight
from app.modules.cache.policy import is_cacheable

_FIRST_TURN = [HumanMessage(content="What is a moat?"), AIMessage(content="answer")]
_SOURCE = {"letter_year": 1986, "passage": "moat", "similarity_score": 0.5, "qdrant_point_id": "p1"}


def _final_state(**changes) -> dict:
    return {
        "messages": _FIRST_TURN,
        "draft_answer": "A moat protects a business.",
        "user_profile": {"tracked_companies": [], "research_interests": []},
        "subagent_results": [{"agent_name": "rag"}],
        "grounded": True,
        "sources": [_SOURCE],
        **changes,
    }


def test_grounded_letters_only_answer_is_cached():
    assert is_cacheable(_final_state())


@pytest.mark.parametrize(
    "changes",
    [
        {"draft_answer": ""},
        {"cache_hit": True},
        {"messages": [*_FIRST_TURN, HumanMessage(content="And Apple?"), AIMessage(content="answer")]},
        {"subagent_results": [{"agent_name": "rag"}, {"agent_name": "market"}]},
        {"subagent_results": [{"agent_name": "web"}]},
        {"subagent_results": []},
        {"user_profile": {"tracked_companies": ["AAPL"]}},
        {"user_profile": {"research_interests": ["banks"]}},
        {"grounded": False, "sources": []},
        {"grounded": None, "sources": []},
        {"answer_is_fallback": True},
        {"checks_skipped": True},
    ],
)
def test_other_answers_are_not_cached(changes):
    assert not is_cacheable(_final_state(**changes))


@pytest.fixture
def lookup(monkeypatch) -> AsyncMock:
    row = SimpleNamespace(cached_response="stored", sources={"items": [_SOURCE]})
    mock = AsyncMock(return_value=(row, 0.95))
    monkeypatch.setattr(preflight, "embed_text", AsyncMock(return_value=[0.1]))
    monkeypatch.setattr(preflight, "lookup_semantic", mock)
    return mock


@pytest.mark.asyncio
async def test_first_question_can_hit_the_cache(lookup):
    state = {"messages": [HumanMessage(content="What is a moat?")], "query": "What is a moat?"}
    result = await preflight.semantic_cache_check(state, {"configurable": {}})

    assert result["cache_hit"] is True
    assert result["draft_answer"] == "stored"
    assert result["sources"] == [_SOURCE]
    assert result["rag_agent_chunks"][0]["passage_snippet"] == "moat"


@pytest.mark.asyncio
async def test_follow_up_question_never_uses_the_cache(lookup):
    state = {"messages": [*_FIRST_TURN, HumanMessage(content="What about its debt?")], "query": "What about its debt?"}

    assert await preflight.semantic_cache_check(state, {"configurable": {}}) == {"cache_hit": False}
    lookup.assert_not_awaited()
