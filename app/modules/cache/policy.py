"""Rules for the semantic cache.

The cache is shared by all users, and a lookup compares only the query text. So an entry must be
correct for everybody who asks the same question at the start of a chat.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from langchain_core.messages import BaseMessage


def is_first_turn(messages: Sequence[BaseMessage]) -> bool:
    """Later questions, such as "what about its debt?", depend on the conversation."""
    return sum(m.type == "human" for m in messages) <= 1


def is_cacheable(state: Mapping[str, Any]) -> bool:
    """True for a checked and grounded answer that depends only on the query and the letters."""
    profile = state.get("user_profile") or {}
    used_agents = {r.get("agent_name") for r in state.get("subagent_results") or []}
    return bool(
        state.get("draft_answer")
        and not state.get("cache_hit")
        and is_first_turn(state.get("messages") or [])
        # Market and web data become old much faster than a cache entry
        and used_agents == {"rag"}
        # The planner and the synthesizer see these two profile fields
        and not profile.get("tracked_companies")
        and not profile.get("research_interests")
        and state.get("grounded") is True
        and state.get("sources")
        and not state.get("answer_is_fallback")
        and not state.get("checks_skipped")
    )
