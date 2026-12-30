"""ZimShireState — canonical source: docs/agent_architecture.md §3."""

from __future__ import annotations

from typing import Annotated, NotRequired, TypedDict

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages


class ZimShireState(TypedDict):
    # Core
    messages: Annotated[list[BaseMessage], add_messages]
    query: NotRequired[str]

    # Long-term memory
    user_profile: NotRequired[dict]

    # Collected context from subagent tools (closure accumulator)
    collected_context: NotRequired[dict]
    # Keys: "rag" | "market" | "web" — each a formatted string

    # Raw artifacts for faithfulness + audit
    rag_agent_chunks: NotRequired[list[dict]]
    rag_invoked: NotRequired[bool]
    web_agent_sources: NotRequired[list[dict]]

    # Orchestrator result
    draft_answer: NotRequired[str]
    answer_is_fallback: NotRequired[bool]  # a fixed text: synthesis failed or no retries left
    grounded: NotRequired[bool | None]
    sources: NotRequired[list[dict]]

    # Output guardrail feedback loop
    feedback_message: NotRequired[str | None]
    retry_count: NotRequired[int]

    # Orchestrator planner output (Etap C)
    subagent_plan: NotRequired[dict]  # serialised OrchestratorPlan
    subagent_results: NotRequired[list[dict]]  # serialised SubagentResult[]
    direct_answer_possible: NotRequired[bool]

    # Guardrail / cache flags
    cache_hit: NotRequired[bool]
    input_blocked: NotRequired[bool]
    input_blocked_reason: NotRequired[str | None]
    output_blocked: NotRequired[bool]
    output_blocked_reason: NotRequired[str | None]
    output_rewritten: NotRequired[bool]
    checks_skipped: NotRequired[bool]  # a guardrail call failed, so the answer is not fully checked


# The checkpointer keeps the state of a chat between turns. These values go into the graph
# input, so a turn never sees the plan, chunks, flags or retry counter of the previous one.
TURN_DEFAULTS: dict = {
    "user_profile": {},
    "collected_context": {},
    "rag_agent_chunks": [],
    "rag_invoked": False,
    "web_agent_sources": [],
    "draft_answer": "",
    "answer_is_fallback": False,
    "grounded": None,
    "sources": [],
    "feedback_message": None,
    "retry_count": 0,
    "subagent_plan": {},
    "subagent_results": [],
    "direct_answer_possible": False,
    "cache_hit": False,
    "input_blocked": False,
    "input_blocked_reason": None,
    "output_blocked": False,
    "output_blocked_reason": None,
    "output_rewritten": False,
    "checks_skipped": False,
}
