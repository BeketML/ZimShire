from __future__ import annotations

from app.modules.agents.graph.state import ZimShireState


def route_after_input(state: ZimShireState) -> str:
    return "blocked" if state.get("input_blocked") else "continue"


def route_after_cache(state: ZimShireState) -> str:
    return "hit" if state.get("cache_hit") else "miss"


def route_after_output_guardrail(state: ZimShireState) -> str:
    # The guardrail counts the retries. When none is left, it replaces the draft with a safe text.
    if state.get("output_blocked") and not state.get("output_rewritten"):
        return "retry"
    return "proceed"
