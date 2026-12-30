"""TurnOrchestrationService with a fake graph: which SSE events a client gets, and what is saved."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk

from app.modules.agents.graph.state import TURN_DEFAULTS
from app.modules.messages import turn_service
from tests.helpers.sse_parser import parse_sse_lines

_PLAN = {"subagents": [{"name": "rag", "enabled": True}, {"name": "web", "enabled": False}]}


class FakeGraph:
    def __init__(self, *events, error: Exception | None = None) -> None:
        self._events = events
        self._error = error
        self.inputs: dict = {}

    async def astream(self, inputs, config, stream_mode):
        self.inputs = inputs
        for event in self._events:
            yield event
        if self._error:
            raise self._error


class FakeSession:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def commit(self):
        return None


def _token(text: str, node: str = "synthesizer"):
    return "messages", (AIMessageChunk(content=text), {"langgraph_node": node})


def _state(**fields):
    return "values", {**TURN_DEFAULTS, **fields}


@pytest.fixture
def saved(monkeypatch) -> list[dict]:
    """Final states that were passed to the persistence step."""
    states: list[dict] = []

    async def create_human_message(session, *, chat_id, content):
        return SimpleNamespace(message_id=uuid4())

    async def persist(session, *, final_state, **kwargs):
        states.append(final_state)
        return SimpleNamespace(message_id=uuid4())

    monkeypatch.setattr(turn_service, "AsyncSessionLocal", FakeSession)
    monkeypatch.setattr(turn_service.msg_repo, "create_human_message", create_human_message)
    monkeypatch.setattr(turn_service, "persist_assistant_turn", persist)
    return states


async def _run(graph: FakeGraph) -> list[dict]:
    service = turn_service.TurnOrchestrationService(graph, store=None)
    lines = [line async for line in service.stream_turn(uuid4(), uuid4(), "What is a moat?")]
    return parse_sse_lines("".join(lines))


def _text(events: list[dict]) -> str:
    """The text that a client shows after it applies every event."""
    text = ""
    for event in events:
        if event["type"] == "token":
            text += event["content"]
        elif event["type"] == "replace":
            text = event["content"]
    return text


@pytest.mark.asyncio
async def test_normal_turn_streams_progress_tokens_and_done(saved):
    graph = FakeGraph(
        _state(),
        _state(subagent_plan=_PLAN),
        _state(subagent_plan=_PLAN, collected_context={"rag": "passages"}),
        _token("planner output", node="orchestrator"),
        _token("A moat "),
        _token("protects."),
        # LangGraph emits the message that the node returns. It repeats the whole answer.
        ("messages", (AIMessage(content="A moat protects."), {"langgraph_node": "synthesizer"})),
        _state(draft_answer="A moat protects.", grounded=True, sources=[{"letter_year": 1986}]),
    )

    events = await _run(graph)

    assert [e["type"] for e in events] == ["progress", "progress", "token", "token", "done"]
    assert [e["stage"] for e in events if e["type"] == "progress"] == ["rag", "synthesizing"]
    assert _text(events) == "A moat protects."
    assert events[-1]["grounded"] is True
    assert events[-1]["sources"] == [{"letter_year": 1986}]
    assert len(saved) == 1


@pytest.mark.asyncio
async def test_turn_starts_with_clean_per_turn_state(saved):
    graph = FakeGraph(_state(draft_answer="answer"))
    await _run(graph)
    assert {key: graph.inputs[key] for key in TURN_DEFAULTS} == TURN_DEFAULTS


@pytest.mark.asyncio
async def test_retry_replaces_the_rejected_draft(saved):
    graph = FakeGraph(
        _token("Buy KO now."),
        _state(draft_answer="Buy KO now.", output_blocked=True, retry_count=1),
        _token("KO has a strong brand."),
        _state(draft_answer="KO has a strong brand.", retry_count=1),
    )

    events = await _run(graph)

    assert [e["type"] for e in events] == ["token", "token", "replace", "done"]
    assert _text(events) == "KO has a strong brand."


@pytest.mark.asyncio
async def test_cache_hit_streams_the_stored_text_without_progress(saved):
    events = await _run(FakeGraph(_state(draft_answer="Stored answer text", cache_hit=True, grounded=True)))

    assert {e["type"] for e in events} == {"token", "done"}
    assert _text(events).strip() == "Stored answer text"
    assert events[-1]["cache_hit"] is True


@pytest.mark.asyncio
async def test_blocked_query_is_not_saved_as_an_answer(saved):
    events = await _run(FakeGraph(_state(input_blocked=True, input_blocked_reason="off-topic")))

    assert [e["type"] for e in events] == ["blocked", "done"]
    assert events[0]["reason"] == "off-topic"
    assert events[-1]["message_id"] is None
    assert saved == []


@pytest.mark.asyncio
async def test_graph_error_text_is_not_sent_to_the_client(saved):
    events = await _run(FakeGraph(_token("Partial"), error=RuntimeError("password=secret host=db")))

    assert [e["type"] for e in events] == ["token", "error", "done"]
    assert "secret" not in str(events)
    assert saved == []


@pytest.mark.asyncio
async def test_stream_ends_with_done_when_saving_fails(saved, monkeypatch):
    async def persist(session, **kwargs):
        raise RuntimeError("database is down")

    monkeypatch.setattr(turn_service, "persist_assistant_turn", persist)
    events = await _run(FakeGraph(_token("Answer"), _state(draft_answer="Answer")))

    assert [e["type"] for e in events] == ["token", "error", "done"]
    assert events[-1]["message_id"] is None
    assert "database" not in str(events)
