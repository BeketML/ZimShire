"""Langfuse observability — one trace per user request.

The user id, session id and trace name go into config["metadata"] as langfuse_* keys (see turn_service).
"""

from __future__ import annotations

import logging
import uuid
from functools import lru_cache

from langfuse import Langfuse
from langfuse.langchain import CallbackHandler

from app.core.config import settings

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def _get_client() -> Langfuse | None:
    """Create the client from the app settings. The SDK alone reads os.environ and does not see .env."""
    if not (settings.langfuse_public_key and settings.langfuse_secret_key):
        logger.info("Langfuse keys are not set, tracing is off")
        return None
    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        base_url=settings.langfuse_base_url or None,
    )


def make_callback_handler() -> CallbackHandler | None:
    """Return a LangChain callback handler for one request, or None if Langfuse is not configured."""
    try:
        return CallbackHandler() if _get_client() else None
    except Exception as exc:
        logger.warning("Langfuse CallbackHandler creation failed: %s", exc)
        return None


def get_trace_id(handler: CallbackHandler | None) -> str:
    """Return the trace id after a run, or a local UUID if there is no trace."""
    return getattr(handler, "last_trace_id", None) or f"local-{uuid.uuid4()}"


def flush() -> None:
    """Send the pending events at shutdown. While the app runs, the SDK sends them in the background."""
    try:
        if client := _get_client():
            client.flush()
    except Exception as exc:
        logger.warning("Langfuse flush failed: %s", exc)
