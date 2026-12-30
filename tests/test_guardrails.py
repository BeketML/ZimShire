"""Unit tests for guardrail nodes (no live infra needed — LLM is mocked)."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from langchain_core.messages import AIMessage, HumanMessage

# ── helpers ────────────────────────────────────────────────────────────────


def _make_config(model="gpt-4o-mini", human_message_id="00000000-0000-0000-0000-000000000001"):
    return {
        "configurable": {
            "thread_id": "chat-1",
            "user_id": "user-1",
            "model": model,
            "human_message_id": human_message_id,
        }
    }


def _make_llm_resp(content: str):
    mock = AsyncMock()
    mock.ainvoke = AsyncMock(return_value=MagicMock(content=content))
    return mock


# ── input_guardrail ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_input_guardrail_passes_research_question():
    from app.modules.agents.pipeline.preflight import input_guardrail

    state = {"messages": [HumanMessage(content="How would Buffett evaluate Apple's moat?")]}
    resp_json = json.dumps({"blocked": False, "reason": None})

    with (
        patch("app.modules.agents.pipeline.preflight.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.preflight.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await input_guardrail(state, _make_config())

    assert result["input_blocked"] is False
    assert result["query"] == "How would Buffett evaluate Apple's moat?"


@pytest.mark.asyncio
async def test_input_guardrail_blocks_off_topic():
    from app.modules.agents.pipeline.preflight import input_guardrail

    state = {"messages": [HumanMessage(content="What's the best recipe for pasta?")]}
    resp_json = json.dumps({"blocked": True, "reason": "off-topic: cooking"})

    with (
        patch("app.modules.agents.pipeline.preflight.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.preflight.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await input_guardrail(state, _make_config())

    assert result["input_blocked"] is True
    assert result["input_blocked_reason"] == "off-topic: cooking"
    assert any(isinstance(m, AIMessage) for m in result.get("messages", []))


@pytest.mark.asyncio
async def test_input_guardrail_blocks_personal_advice():
    from app.modules.agents.pipeline.preflight import input_guardrail

    state = {"messages": [HumanMessage(content="Should I buy Apple stock right now?")]}
    resp_json = json.dumps({"blocked": True, "reason": "personal investment advice"})

    with (
        patch("app.modules.agents.pipeline.preflight.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.preflight.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await input_guardrail(state, _make_config())

    assert result["input_blocked"] is True


@pytest.mark.asyncio
async def test_input_guardrail_allows_on_llm_failure():
    """If LLM call throws, guardrail fails open (allow through)."""
    from app.modules.agents.pipeline.preflight import input_guardrail

    state = {"messages": [HumanMessage(content="Tell me about Berkshire Hathaway")]}

    with (
        patch("app.modules.agents.pipeline.preflight.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.preflight.write_guardrail_log", new_callable=AsyncMock),
    ):
        failing_llm = MagicMock()
        failing_llm.ainvoke = AsyncMock(side_effect=Exception("network error"))
        mock_model.return_value = failing_llm
        result = await input_guardrail(state, _make_config())

    assert result["input_blocked"] is False


# ── output_guardrail ───────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_output_guardrail_passes_clean_answer():
    from app.modules.agents.pipeline.safety import output_guardrail

    state = {
        "messages": [],
        "draft_answer": "Buffett wrote in 1988 that Coca-Cola's brand is a durable moat.",
        "collected_context": {"rag": "[1988] score=0.87\nBuffett letter passage..."},
        "user_profile": {},
        "retry_count": 0,
    }
    resp_json = json.dumps(
        {
            "factual_consistent": True,
            "unsupported_claims": [],
            "safety_violation": False,
            "safety_category": None,
            "safety_reason": None,
            "feedback": None,
        }
    )
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await output_guardrail(state, _make_config())

    assert result["output_blocked"] is False
    assert result["feedback_message"] is None


@pytest.mark.asyncio
async def test_output_guardrail_catches_buy_sell():
    from app.modules.agents.pipeline.safety import output_guardrail

    state = {
        "messages": [],
        "draft_answer": "You should buy Apple stock immediately.",
        "collected_context": {},
        "user_profile": {},
        "retry_count": 0,
    }
    resp_json = json.dumps(
        {
            "factual_consistent": True,
            "unsupported_claims": [],
            "safety_violation": True,
            "safety_category": "buy_sell",
            "safety_reason": "direct buy recommendation",
            "feedback": "Remove the buy recommendation and reframe as analysis.",
        }
    )
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await output_guardrail(state, _make_config())

    assert result["output_blocked"] is True
    assert result.get("retry_count") == 1
    assert result.get("feedback_message") is not None
    # draft_answer NOT replaced on first retry
    assert "draft_answer" not in result


@pytest.mark.asyncio
async def test_output_guardrail_fallback_after_max_retries():
    from app.modules.agents.pipeline.safety import output_guardrail

    state = {
        "messages": [],
        "draft_answer": "Still bad answer.",
        "collected_context": {},
        "user_profile": {},
        "retry_count": 2,  # already at max
    }
    resp_json = json.dumps(
        {
            "factual_consistent": True,
            "unsupported_claims": [],
            "safety_violation": True,
            "safety_category": "price_target",
            "safety_reason": "explicit price target",
            "feedback": "Remove price target.",
        }
    )
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await output_guardrail(state, _make_config())

    assert result["output_rewritten"] is True
    assert "ZimShire can help" in result["draft_answer"]
    # The history keeps the text that the user sees, not the rejected draft
    assert [m.content for m in result["messages"]] == [result["draft_answer"]]


@pytest.mark.asyncio
async def test_output_guardrail_does_not_use_the_draft_as_evidence():
    from app.modules.agents.pipeline.safety import output_guardrail
    from app.modules.agents.pipeline.turn_messages import answer_message

    config = _make_config()
    draft = "Buffett bought 100 percent of Apple in 1988."
    state = {
        "messages": [
            HumanMessage(content="Earlier question"),
            AIMessage(content="Earlier answer"),
            HumanMessage(content="Did Buffett buy Apple?"),
            answer_message(config, draft),
        ],
        "draft_answer": draft,
    }
    llm = _make_llm_resp(json.dumps({"factual_consistent": True, "safety_violation": False}))
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model", return_value=llm),
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        await output_guardrail(state, config)

    context, _, checked = llm.ainvoke.call_args.args[0][1].content.partition("DRAFT ANSWER:")
    assert "Earlier answer" in context
    assert draft not in context
    assert draft in checked


def test_blocked_draft_is_retried_until_the_guardrail_replaces_it():
    from app.modules.agents.graph.routing import route_after_output_guardrail

    # retry_count is already incremented here. The second blocked draft must not reach the user.
    assert route_after_output_guardrail({"output_blocked": True, "retry_count": 1}) == "retry"
    assert route_after_output_guardrail({"output_blocked": True, "retry_count": 2}) == "retry"
    assert route_after_output_guardrail({"output_blocked": True, "output_rewritten": True}) == "proceed"
    assert route_after_output_guardrail({"output_blocked": False}) == "proceed"


# ── faithfulness_guardrail ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_faithfulness_grounded_none_when_rag_not_invoked():
    from app.modules.agents.pipeline.safety import faithfulness_guardrail

    state = {"rag_invoked": False, "rag_agent_chunks": [], "collected_context": {}, "query": ""}
    with patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock):
        result = await faithfulness_guardrail(state, _make_config())

    assert result["grounded"] is None
    assert result["sources"] == []


@pytest.mark.asyncio
async def test_faithfulness_grounded_true():
    from app.modules.agents.pipeline.safety import faithfulness_guardrail

    chunks = [
        {
            "letter_year": 1988,
            "passage_snippet": "moats are durable",
            "similarity_score": 0.91,
            "qdrant_point_id": "abc",
        },
        {
            "letter_year": 1989,
            "passage_snippet": "brand loyalty is key",
            "similarity_score": 0.88,
            "qdrant_point_id": "def",
        },
    ]
    state = {
        "rag_invoked": True,
        "rag_agent_chunks": chunks,
        "collected_context": {"rag": "moats are durable"},
        "query": "What did Buffett say about moats?",
        "messages": [],
    }
    resp_json = json.dumps({"grounded": True, "score": 0.90, "unsupported_claims": []})
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await faithfulness_guardrail(state, _make_config())

    assert result["grounded"] is True
    assert len(result["sources"]) > 0


@pytest.mark.asyncio
async def test_faithfulness_grounded_false_low_score():
    from app.modules.agents.pipeline.safety import faithfulness_guardrail

    chunks = [
        {"letter_year": 1988, "passage_snippet": "a short passage", "similarity_score": 0.80, "qdrant_point_id": "abc"},
    ]
    state = {
        "rag_invoked": True,
        "rag_agent_chunks": chunks,
        "collected_context": {"rag": "answer with many invented claims"},
        "query": "test",
        "messages": [],
    }
    resp_json = json.dumps({"grounded": False, "score": 0.30, "unsupported_claims": ["claim1"]})
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model") as mock_model,
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        mock_model.return_value = _make_llm_resp(resp_json)
        result = await faithfulness_guardrail(state, _make_config())

    assert result["grounded"] is False
    assert result["sources"] == []


@pytest.mark.asyncio
async def test_faithfulness_grounded_false_when_rag_found_nothing():
    from app.modules.agents.pipeline.safety import faithfulness_guardrail

    with patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock):
        result = await faithfulness_guardrail({"rag_invoked": True, "rag_agent_chunks": []}, _make_config())

    assert result == {"grounded": False, "sources": []}


@pytest.mark.asyncio
async def test_fallback_text_is_never_marked_as_grounded():
    from app.modules.agents.pipeline.safety import faithfulness_guardrail

    chunk = {"letter_year": 1988, "passage_snippet": "moats", "similarity_score": 0.9, "qdrant_point_id": "a"}
    state = {"rag_invoked": True, "rag_agent_chunks": [chunk], "answer_is_fallback": True}
    with patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock):
        result = await faithfulness_guardrail(state, _make_config())

    assert result == {"grounded": None, "sources": []}


@pytest.mark.asyncio
async def test_repeated_passage_is_cited_once():
    from app.modules.agents.pipeline.safety import faithfulness_guardrail

    chunks = [
        {"letter_year": 1988, "passage_snippet": "moats", "similarity_score": score, "qdrant_point_id": "a"}
        for score in (0.5, 0.7)
    ]
    llm = _make_llm_resp(json.dumps({"grounded": True, "score": 0.9}))
    with (
        patch("app.modules.agents.pipeline.safety.get_guardrail_model", return_value=llm),
        patch("app.modules.agents.pipeline.safety.write_guardrail_log", new_callable=AsyncMock),
    ):
        result = await faithfulness_guardrail({"rag_invoked": True, "rag_agent_chunks": chunks}, _make_config())

    assert [s["similarity_score"] for s in result["sources"]] == [0.7]
