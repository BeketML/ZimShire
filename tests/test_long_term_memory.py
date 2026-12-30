"""Long-term profile updates."""

from __future__ import annotations

import pytest
from langgraph.store.memory import InMemoryStore

from app.modules.chat_history.long_term.schemas import MemoryExtraction
from app.modules.chat_history.long_term.service import LongTermMemoryService


@pytest.mark.asyncio
async def test_merge_keeps_the_name_and_the_earlier_preferences():
    svc = LongTermMemoryService(InMemoryStore())
    await svc.init_user("u1", name="Ann", surname="Lee")

    await svc.merge_extraction(
        user_id="u1",
        extraction=MemoryExtraction(
            should_update=True, preferences={"answer_style": "concise"}, explicit_memories=["likes banks"]
        ),
    )
    await svc.merge_extraction(
        user_id="u1",
        extraction=MemoryExtraction(
            should_update=True, preferences={"answer_style": None, "depth": "advanced"}, research_topics=["moats"]
        ),
    )

    profile = await svc.load_profile("u1")
    assert (profile.name, profile.surname) == ("Ann", "Lee")
    assert profile.preferences == {"answer_style": "concise", "depth": "advanced"}
    assert profile.explicit_memories == ["likes banks"]
    assert profile.topics == ["moats"]
