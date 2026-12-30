# ZimShire Database Schema Reference

All tables live in a single Postgres database. The schema divides into two groups: **Custom tables** (your business logic) and **LangGraph built-in tables** (managed by `langgraph-checkpoint-postgres` and `langgraph.store.postgres` from the `langgraph` package).

---

## Custom Tables

### `users`

The root identity table. Every chat and memory object traces back to a `user_id`.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `user_id` | `uuid` | PK | Unique identifier for the user |
| `name`, `surname` | `text` | | Optional |
| `created_at` | `timestamp` | | Account creation time |

---

### `chats`

Represents a single named conversation session. Each chat maps 1-to-1 with a LangGraph checkpointer thread: pass `str(chat_id)` as `config["configurable"]["thread_id"]` — no separate column in Postgres.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `chat_id` | `uuid` | PK | Also used as LangGraph `thread_id` (`str(chat_id)`) for checkpoint restore |
| `user_id` | `uuid` | FK → `users.user_id` | Owner of the conversation |
| `chat_title` | `text` | | Human-readable name for the conversation |
| `model` | `text` | | `DEFAULT_CHAT_MODEL` at chat creation. Information only: the pipeline uses the models per role from the settings |
| `provider` | `text` | | `DEFAULT_PROVIDER` at chat creation |
| `created_at` | `timestamp` | | |
| `updated_at` | `timestamp` | | |

---

### `messages`

Individual turns in a conversation. Every `assistant` message links to its Langfuse trace for observability.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `message_id` | `uuid` | PK | |
| `chat_id` | `uuid` | FK → `chats.chat_id` | |
| `role` | `text` | | `"human"` or `"assistant"` |
| `content` | `text` | | Raw message body |
| `grounded` | `bool` | | For assistant messages: `true` if the answer was grounded in retrieved Buffett letter context; `false` when the letters do not support it; `NULL` when there was nothing to check, and for human messages |
| `langfuse_trace_id` | `text` | | Langfuse trace ID of this turn, or `local-<uuid>` without tracing; `NULL` for human messages |
| `created_at` | `timestamp` | | |

---

### `rag_retrievals`

Audit log of every Qdrant **point** returned for one assistant message. One search returns top-k hits; you insert **k rows** here (same `message_id`, different `qdrant_point_id`). Postgres does not store the corpus — only a snapshot of what was retrieved for citations and faithfulness checks.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | `uuid` | PK | |
| `message_id` | `uuid` | FK → `messages.message_id` | Assistant message this retrieval belongs to |
| `qdrant_collection` | `text` | NOT NULL | Collection name, e.g. `"buffett_letters"` (point ids are unique only within a collection) |
| `qdrant_point_id` | `text` | NOT NULL | Qdrant point id as string — UUID or uint64 per [Qdrant point IDs](https://qdrant.tech/documentation/concepts/points/#point-ids) |
| `rank` | `smallint` | | Position in top-k results (`0` = best match) |
| `letter_year` | `int` | | Denormalized from Qdrant payload; Buffett letter year (e.g. `1988`) |
| `passage_snippet` | `text` | | Short excerpt for user-facing citation (not full chunk text) |
| `similarity_score` | `float` | | Cosine similarity of the dense vectors |
| `used_in_response` | `bool` | | `true` if this passage was cited or relied on in the final answer |
| `created_at` | `timestamp` | | |

**Unique constraint:** `(message_id, qdrant_collection, qdrant_point_id)` — prevents logging the same hit twice for one message.

---

### `guardrail_logs`

Records every guardrail evaluation against a message (input, output, and faithfulness). Allows offline analysis of block rates and confidence distributions.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | `uuid` | PK | |
| `message_id` | `uuid` | FK → `messages.message_id` | |
| `guardrail_type` | `text` | | One of `"input"`, `"output"`, `"faithfulness"` |
| `result` | `text` | | `"passed"` or `"blocked"` |
| `confidence` | `float` | | Classifier confidence score (0–1) |
| `blocked_reason` | `text` | | Human-readable explanation when `result = "blocked"`; `NULL` otherwise |
| `checked_at` | `timestamp` | | |

---

### `market_data_cache`

TTL cache for market tool results (one hour by default), shared by all users.

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | `uuid` | PK | |
| `ticker` | `text` | | Stock symbol, e.g. `"AAPL"` |
| `data_type` | `text` | | Tool name and its other arguments, e.g. `get_balance_sheet:{"quarterly": true}` |
| `payload` | `jsonb` | | `{"content": …}` with the tool output as the agent gets it |
| `fetched_at` | `timestamp` | | |
| `expires_at` | `timestamp` | | Cache is stale after this point; application checks before reading |

**Unique constraint:** `(ticker, data_type)`.

---

### `semantic_cache`

Stores embeddings of past queries and their full responses. For the first question of a chat, the system looks here for a similar query (cosine similarity of 0.92 or more). The table is shared by all users, so only grounded, letters-only answers get in (`app/modules/cache/policy.py`).

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `id` | `uuid` | PK | |
| `query_embedding` | `vector` | | pgvector embedding of `original_query` |
| `original_query` | `text` | | Exact user query string that was cached |
| `cached_response` | `text` | | Full assistant response text |
| `sources` | `jsonb` | | Source attribution metadata (letter years, snippets) from the original response |
| `hit_count` | `int` | | How many times this cache entry has been served |
| `expires_at` | `timestamp` | | Absolute expiry; `NULL` means it never expires |

---

## Qdrant integration (Buffett letters RAG)

Qdrant and Postgres serve different roles. Do not confuse **payload indexes** or the collection **HNSW index** with “one index per chunk.”

| Concept in Qdrant | What it is | Count for ZimShire |
|-------------------|------------|-------------------|
| **Collection** | Container for all letter chunks | One, e.g. `buffett_letters` |
| **HNSW index** | Vector search structure inside the collection | One per collection (shared by all chunks) |
| **Payload index** | Fast filter on a payload field | Optional per field (`letter_year`, etc.) |
| **Point** | One chunk = one `id` + vector + payload | Many (one per chunk) |

Full chunk text and embeddings live in Qdrant. `rag_retrievals` stores only retrieval-time metadata so citations work even if Qdrant is temporarily unavailable.

### Ingestion (offline, once)

`scripts/upload_to_qdrant.py` creates the collection with three vectors for each point:

| Vector | Model | Use |
|---|---|---|
| `dense` | `text-embedding-3-small`, 1536 dimensions, cosine | Candidates by meaning |
| `sparse` | BM25 with the IDF modifier | Candidates by exact words |
| `multi` | `answerdotai/answerai-colbert-small-v1`, 96 dimensions, MAX_SIM, no HNSW index | Order of the candidates |

The payload has `letter_year` (indexed), `chunk_index`, `total_chunks`, `source_file` and `text`. The point id is `uuid5(namespace, "{year}:{chunk_index}")`, so a second upload replaces the points and does not make duplicates.

### Search and `rag_retrievals`

`mcp_server/rag/qdrant.py` takes 20 candidates from `dense` and 20 from `sparse`, then orders them with `multi`. `similarity_score` is the cosine similarity of the dense vectors, not the ColBERT score, so it can be compared with the 0.40 limit for citations.

`persist_assistant_turn` saves one row for each hit. For an answer from the semantic cache, the rows are the sources of the cached answer.

---

## LangGraph Built-in Tables

These tables are created automatically by `langgraph-checkpoint-postgres` and `AsyncPostgresStore.setup()` (`langgraph.store.postgres`). You do **not** write SQL against them directly; use the LangGraph Python API.

### Short-term memory — checkpointer tables

Three tables managed by `AsyncPostgresSaver`:

| Table | Columns | Purpose |
|-------|---------|---------|
| `checkpoints` | `thread_id` PK, `checkpoint_ns` PK, `checkpoint_id` PK, `parent_checkpoint_id`, `checkpoint` jsonb, `metadata` jsonb | One row per graph snapshot |
| `checkpoint_blobs` | `thread_id` PK, `checkpoint_ns` PK, `channel` PK, `version` PK, `blob` bytea | Binary channel state |
| `checkpoint_writes` | `thread_id` PK, `checkpoint_ns` PK, `checkpoint_id` PK, `task_id` PK, `idx` PK, `channel`, `blob` bytea | Pending node outputs before a checkpoint is committed |

The graph reads and writes them through the checkpointer in `app/modules/agents/runtime/graph_factory.py`. The thread id is `str(chat_id)`.

---

### Long-term memory — store tables

Two tables managed by `AsyncPostgresStore` (requires `pgvector` extension):

| Table | Columns | Purpose |
|-------|---------|---------|
| `store` | `prefix` PK, `key` PK, `value` jsonb, `created_at`, `updated_at` | Key-value namespace store |
| `store_vectors` | `prefix` PK, `key` PK, `field_name` PK, `embedding` vector | Vector index over stored items for semantic search |

The `prefix` is the namespace joined with dots, for example `users.<user_id>.interests`.

| Namespace | Key | Value |
|---|---|---|
| `("users", user_id, "interests")` | Ticker | `company`, `interest`, `last_seen`. The first two are in the vector index |
| `("users", user_id, "profile")` | `meta` | `name`, `surname`, `preferences`, `topics`, `explicit_memories`, `updated_at` |

All access goes through `LongTermMemoryService` in `app/modules/chat_history/long_term/service.py`.

---

## Entity Relationships

```mermaid
erDiagram
    users ||--o{ chats : "has"
    chats ||--o{ messages : "contains"
    messages ||--o{ rag_retrievals : "has"
    messages ||--o{ guardrail_logs : "checked_by"
    chats {
        uuid chat_id PK
        uuid user_id FK
    }
    messages {
        uuid message_id PK
        uuid chat_id FK
        bool grounded
        text langfuse_trace_id
    }
    rag_retrievals {
        uuid id PK
        uuid message_id FK
        text qdrant_collection
        text qdrant_point_id
        smallint rank
        int letter_year
    }
    guardrail_logs {
        uuid id PK
        uuid message_id FK
        text guardrail_type
    }
    market_data_cache {
        uuid id PK
        text ticker
        timestamp expires_at
    }
    semantic_cache {
        uuid id PK
        vector query_embedding
        timestamp expires_at
    }
```
