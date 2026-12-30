"""The compiled graph with fake models: several turns of one chat, from the query to the SSE events."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

from app.core.prompts import GUARDRAIL_FAITHFULNESS_PROMPT, GUARDRAIL_INPUT_PROMPT
from app.modules.agents.graph.builder import build_graph
from app.modules.agents.graph.schemas import OrchestratorPlan, SubagentResult
from app.modules.agents.pipeline import planning, preflight, safety, synthesis
from app.modules.agents.pipeline.research.registry import SUBAGENT_REGISTRY
from app.modules.messages import turn_service
from tests.helpers.sse_parser import parse_sse_lines

_CHUNK = {"letter_year": 1986, "passage_snippet": "a moat", "similarity_score": 0.5, "qdrant_point_id": "p1"}


class _FakeGuardrail:
    """Allows every query, blocks drafts that contain "BUY", and finds every checked answer grounded."""

    async def ainvoke(self, messages, config=None):
        system, human = messages[0].content, messages[1].content
        if system == GUARDRAIL_INPUT_PROMPT:
            reply = {"blocked": False, "reason": None}
        elif system == GUARDRAIL_FAITHFULNESS_PROMPT:
            reply = {"grounded": True, "score": 0.9}
        else:
            is_bad = "BUY" in human.partition("DRAFT ANSWER:")[2]
            reply = {"factual_consistent": True, "safety_violation": is_bad, "feedback": "Remove the advice."}
        return SimpleNamespace(content=json.dumps(reply))


class _FakePlanner:
    """Sends every query to the letters."""

    def with_structured_output(self, schema):
        return self

    async def ainvoke(self, messages, config=None):
        return OrchestratorPlan(subagents=[{"name": "rag", "enabled": True, "query": "moat"}])


class _FakeRag:
    async def run(self, item, config):
        return SubagentResult(
            agent_name="rag", sub_query=item.query, formatted_context="a moat", raw_artifacts={"rag_chunks": [_CHUNK]}
        )


class _FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def commit(self):
        return None


@pytest.fixture
def lookup(monkeypatch) -> AsyncMock:
    """Replace the models, the tools and the database. Returns the semantic cache lookup, always a miss."""
    miss = AsyncMock(return_value=None)
    monkeypatch.setattr(preflight, "lookup_semantic", miss)
    monkeypatch.setattr(preflight, "embed_text", AsyncMock(return_value=[0.1]))
    for module in (preflight, safety):
        monkeypatch.setattr(module, "get_guardrail_model", _FakeGuardrail)
        monkeypatch.setattr(module, "write_guardrail_log", AsyncMock())
    monkeypatch.setattr(planning, "get_orchestrator_model", _FakePlanner)
    monkeypatch.setitem(SUBAGENT_REGISTRY, "rag", _FakeRag())

    async def new_message(*args, **kwargs):
        return SimpleNamespace(message_id=uuid4())

    monkeypatch.setattr(turn_service, "AsyncSessionLocal", _FakeSession)
    monkeypatch.setattr(turn_service.msg_repo, "create_human_message", new_message)
    monkeypatch.setattr(turn_service, "persist_assistant_turn", new_message)
    return miss


@pytest.mark.asyncio
async def test_retries_history_and_grounding_over_two_turns(lookup, monkeypatch):
    drafts = iter(
        [
            # Turn 1: the first draft is rejected, the second one passes
            "BUY it now",
            "A moat protects a business.",
            # Turn 2: all three drafts are rejected
            "BUY one",
            "BUY two",
            "BUY three",
        ]
    )
    model = GenericFakeChatModel(messages=drafts)
    monkeypatch.setattr(synthesis, "get_orchestrator_model", lambda: model)

    graph = build_graph(InMemorySaver(), InMemoryStore())
    service = turn_service.TurnOrchestrationService(graph, store=None)
    chat_id, user_id = uuid4(), uuid4()

    async def ask(query: str) -> list[dict]:
        return parse_sse_lines("".join([line async for line in service.stream_turn(chat_id, user_id, query)]))

    first = await ask("What is a moat?")
    # Each draft is streamed exactly once, then the final text replaces them
    assert "".join(e["content"] for e in first if e["type"] == "token") == "BUY it nowA moat protects a business."
    assert [e["content"] for e in first if e["type"] == "replace"] == ["A moat protects a business."]
    assert first[-1]["grounded"] is True
    assert [s["letter_year"] for s in first[-1]["sources"]] == [1986]

    second = await ask("And what about its price?")
    safe_text = next(e["content"] for e in second if e["type"] == "replace")
    assert "BUY" not in safe_text
    assert next(drafts, None) is None  # the retry counter started again from zero
    assert second[-1]["grounded"] is None
    assert lookup.await_count == 1  # a follow-up question does not use the shared cache

    state = await graph.aget_state({"configurable": {"thread_id": str(chat_id)}})
    assert [m.content for m in state.values["messages"]] == [
        "What is a moat?",
        "A moat protects a business.",
        "And what about its price?",
        safe_text,
    ]
