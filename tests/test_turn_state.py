"""State that must not leak from one turn of a chat to the next."""

from __future__ import annotations

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph

from app.modules.agents.graph.state import TURN_DEFAULTS, ZimShireState


def test_turn_defaults_cover_every_per_turn_field():
    # A new state field must get a default, or it leaks into the next turn.
    assert set(TURN_DEFAULTS) == set(ZimShireState.__annotations__) - {"messages", "query"}


def test_new_turn_clears_the_checkpointed_state_and_keeps_messages():
    seen: list[dict] = []

    def node(state: ZimShireState) -> dict:
        seen.append(dict(state))
        return {
            "retry_count": 2,
            "rag_agent_chunks": [{"letter_year": 1988}],
            "subagent_plan": {"subagents": []},
            "output_rewritten": True,
        }

    builder = StateGraph(ZimShireState)
    builder.add_node("node", node)
    builder.add_edge(START, "node")
    builder.add_edge("node", END)
    graph = builder.compile(checkpointer=InMemorySaver())

    config = {"configurable": {"thread_id": "chat-1"}}
    for query in ("first", "second"):
        graph.invoke({**TURN_DEFAULTS, "messages": [HumanMessage(content=query)], "query": query}, config)

    second_turn = seen[1]
    assert {key: second_turn[key] for key in TURN_DEFAULTS} == TURN_DEFAULTS
    assert [m.content for m in second_turn["messages"]] == ["first", "second"]
