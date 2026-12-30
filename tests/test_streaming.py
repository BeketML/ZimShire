"""POST /chats/{chat_id}/messages: access check and SSE response. The turn itself is in test_turn_service.py."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.api.deps import get_turn_service
from app.core.dependencies import get_db
from app.main import app
from app.modules.messages import router as messages_router
from tests.helpers.sse_parser import parse_sse_lines

_OWNER = uuid4()


class _FakeTurnService:
    async def stream_turn(self, chat_id, user_id, query):
        yield f'data: {{"type": "token", "content": "{query}"}}\n\n'
        yield 'data: {"type": "done"}\n\n'


@pytest.fixture
def chats(monkeypatch):
    """One existing chat that belongs to _OWNER."""
    chat = SimpleNamespace(chat_id=uuid4(), user_id=_OWNER)

    async def get_chat(session, chat_id):
        return chat if chat_id == chat.chat_id else None

    monkeypatch.setattr(messages_router, "get_chat", get_chat)
    app.dependency_overrides[get_db] = lambda: None
    app.dependency_overrides[get_turn_service] = _FakeTurnService
    yield chat
    app.dependency_overrides.clear()


async def _post(chat_id, user_id, query="hello") -> httpx.Response:
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        return await client.post(f"/chats/{chat_id}/messages", json={"user_id": str(user_id), "query": query})


@pytest.mark.asyncio
async def test_owner_gets_an_event_stream(chats):
    resp = await _post(chats.chat_id, _OWNER)

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert parse_sse_lines(resp.text) == [{"type": "token", "content": "hello"}, {"type": "done"}]


@pytest.mark.asyncio
async def test_invalid_requests_are_rejected_before_the_stream(chats):
    assert (await _post(chats.chat_id, uuid4())).status_code == 403
    assert (await _post(uuid4(), _OWNER)).status_code == 404
    assert (await _post(chats.chat_id, _OWNER, query="")).status_code == 422
