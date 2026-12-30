"""persist_assistant_turn: what goes to the shared cache, and the background memory update."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from app.modules.messages import service


@pytest.fixture
def handlers(monkeypatch) -> SimpleNamespace:
    mocks = SimpleNamespace(
        create=AsyncMock(return_value=SimpleNamespace(message_id=uuid4())),
        rag=AsyncMock(),
        cache=AsyncMock(),
        memory=AsyncMock(),
        touch=AsyncMock(),
    )
    monkeypatch.setattr(service, "handle_create_assistant_message", mocks.create)
    monkeypatch.setattr(service, "handle_insert_rag_retrievals", mocks.rag)
    monkeypatch.setattr(service, "handle_write_semantic_cache", mocks.cache)
    monkeypatch.setattr(service, "handle_update_long_term_memory", mocks.memory)
    monkeypatch.setattr(service, "handle_touch_chat", mocks.touch)
    monkeypatch.setattr(service, "embed_text", AsyncMock(return_value=[0.1]))
    return mocks


async def _persist(store=None, **changes) -> None:
    final_state = {
        "messages": [HumanMessage(content="What is a moat?"), AIMessage(content="answer")],
        "draft_answer": "answer",
        "grounded": True,
        "sources": [{"letter_year": 1986, "passage": "moat", "similarity_score": 0.5, "qdrant_point_id": "p1"}],
        "subagent_results": [{"agent_name": "rag"}],
        **changes,
    }
    await service.persist_assistant_turn(
        None,
        chat_id=uuid4(),
        user_id=uuid4(),
        user_query="What is a moat?",
        final_state=final_state,
        langfuse_trace_id="trace",
        store=store,
    )


@pytest.mark.asyncio
async def test_only_cacheable_answers_are_written_to_the_shared_cache(handlers):
    await _persist(grounded=False, sources=[])
    handlers.cache.assert_not_awaited()

    await _persist()
    handlers.cache.assert_awaited_once()


@pytest.mark.asyncio
async def test_memory_update_is_referenced_until_it_ends(handlers):
    await _persist(store=object())

    assert len(service._background_tasks) == 1
    await asyncio.gather(*service._background_tasks)
    await asyncio.sleep(0)  # let the done callback run
    handlers.memory.assert_awaited_once()
    assert service._background_tasks == set()
