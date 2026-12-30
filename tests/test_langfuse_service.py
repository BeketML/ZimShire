"""Langfuse must use the app settings: pydantic reads .env, the SDK does not."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from app.services import langfuse_service


@pytest.fixture(autouse=True)
def fresh_client(monkeypatch):
    monkeypatch.setattr(langfuse_service, "Langfuse", MagicMock())
    monkeypatch.setattr(langfuse_service, "CallbackHandler", MagicMock())
    langfuse_service._get_client.cache_clear()
    yield
    langfuse_service._get_client.cache_clear()


def test_no_keys_means_no_tracing():
    assert langfuse_service.make_callback_handler() is None
    langfuse_service.Langfuse.assert_not_called()
    assert langfuse_service.get_trace_id(None).startswith("local-")


def test_client_gets_the_keys_from_settings(monkeypatch):
    monkeypatch.setattr(langfuse_service.settings, "langfuse_public_key", "pk")
    monkeypatch.setattr(langfuse_service.settings, "langfuse_secret_key", "sk")
    monkeypatch.setattr(langfuse_service.settings, "langfuse_base_url", "http://langfuse")

    assert langfuse_service.make_callback_handler() is not None
    langfuse_service.Langfuse.assert_called_once_with(public_key="pk", secret_key="sk", base_url="http://langfuse")
