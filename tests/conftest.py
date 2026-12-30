"""Settings for tests. This file runs before the app is imported.

Environment variables win over .env, so tests never use a developer's database or keys.
"""

import os

os.environ.update(
    DATABASE_URL="postgresql+asyncpg://test:test@localhost:1/test",
    QDRANT_URL="http://localhost:1",
    MCP_BASE_URL="http://localhost:1",
    LITELLM_BASE_URL="http://localhost:1",
    LITELLM_API_KEY="test",
    ENABLE_DEBUG_ENDPOINTS="false",
    LANGFUSE_PUBLIC_KEY="",
    LANGFUSE_SECRET_KEY="",
)
