"""Message ids of the current turn, shared by the pipeline nodes."""

from __future__ import annotations

from uuid import UUID

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import RunnableConfig


def human_message_id(config: RunnableConfig) -> UUID | None:
    raw = config.get("configurable", {}).get("human_message_id")
    if not raw:
        return None
    return UUID(raw) if isinstance(raw, str) else raw


def _answer_id(config: RunnableConfig) -> str | None:
    mid = human_message_id(config)
    return f"answer-{mid}" if mid else None


def answer_message(config: RunnableConfig, text: str) -> AIMessage:
    """The answer of this turn. The id is stable, so a new draft replaces the old one in the history."""
    return AIMessage(content=text, id=_answer_id(config))


def without_current_answer(messages: list[BaseMessage], config: RunnableConfig) -> list[BaseMessage]:
    answer_id = _answer_id(config)
    return [m for m in messages if answer_id is None or m.id != answer_id]
