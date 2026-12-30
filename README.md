# ZimShire

**A research assistant that answers investment questions from Warren Buffett's shareholder letters, and tells you when the letters do not support the answer.**

[![CI](https://github.com/BeketML/ZimShire/actions/workflows/ci.yml/badge.svg)](https://github.com/BeketML/ZimShire/actions/workflows/ci.yml)
![Python 3.13](https://img.shields.io/badge/python-3.13-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?logo=langgraph&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-FastMCP-6E56CF)
![Qdrant](https://img.shields.io/badge/Qdrant-1.13-DC244C)
![React 18](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

![ZimShire start screen](docs/ui_screenshot.png)

> ZimShire is for research only. It is **not financial advice**. Guardrails block buy/sell recommendations, price targets and portfolio advice.

## What it does

- **Three sources.** A planner sends the question to the letters (1977–2024), live market data, web search, or none of them. The selected agents run in parallel.
- **Citations.** An answer from the letters shows the year and the passage. A separate check decides if the passages support the answer.
- **Streaming.** The client gets progress events and tokens over SSE while the model writes.
- **Guardrails.** One check before the research, two after it. A rejected draft goes back to the model with feedback.
- **Memory.** The chat history is in LangGraph checkpoints. Tracked companies and interests stay between chats.
- **Tools over MCP.** The same tool server works for the API and for IDE clients such as Cursor or Claude Code.

## Architecture

```mermaid
flowchart LR
    UI["React UI"] -- "REST + SSE" --> API

    subgraph API["FastAPI :8000"]
        Graph["LangGraph pipeline"]
    end

    subgraph MCP["MCP server :8001"]
        direction TB
        RAG["Letters search"]
        Market["Market data"]
        Web["Web search"]
    end

    IDE["IDE client"] -- "stdio" --> MCP
    Graph -- "MCP over HTTP" --> MCP
    API --> PG[("PostgreSQL + pgvector<br/>chats, checkpoints,<br/>memory, caches")]
    RAG --> QD[("Qdrant<br/>letters")]
    Market --> YF["Yahoo Finance"]
    Web --> SERP["SerpApi"]
    Graph --> LLM["LiteLLM gateway"]
    RAG -- "embeddings" --> LLM
    Graph -. "traces" .-> LF["Langfuse"]
```

`app/` never imports `mcp_server/`. All tools go through the MCP client.

### The pipeline

```mermaid
flowchart TB
    START([question]) --> IG["input_guardrail"]
    IG -- "blocked" --> END([end])
    IG --> SC["semantic_cache_check"]
    SC -- "hit" --> END
    SC -- "miss" --> LM["load_memory"]
    LM --> OR["orchestrator<br/>plan: which sources"]
    OR --> RS["run_subagents<br/>letters, market, web in parallel"]
    RS --> SY["synthesizer<br/>streams the answer"]
    SY --> OG["output_guardrail<br/>safety and facts"]
    OG -- "rejected: rewrite,<br/>at most 2 retries" --> SY
    OG -- "passed, or replaced<br/>by a safe text" --> FG["faithfulness_guardrail<br/>grounded + sources"]
    FG --> END
```

**Letters search** is hybrid. Qdrant takes 20 candidates from dense vectors (`text-embedding-3-small`) and 20 from BM25, then ColBERT vectors order them. All three run inside one Qdrant query.

## Grounding

Every answer has a `grounded` value with three states:

| Value | Meaning | `sources` |
|---|---|---|
| `true` | The letters were searched, and the passages support the answer | Up to 5 passages with year and score |
| `false` | The letters were searched, but nothing was found or the passages do not support the answer | Empty |
| `null` | There was nothing to check: the letters were not used, or the answer is a fixed fallback text | Empty |

A small model compares the final answer with the retrieved passages. If this call fails, the check uses similarity instead: at least two passages with a score of 0.40 or more.

`false` does not hide the answer, because its market or web part can still be useful. The UI shows a warning that the letters do not confirm it.

## Quick start

You need Docker, a LiteLLM proxy (or another OpenAI-compatible API) and, for web search, a [SerpApi](https://serpapi.com) key.

```bash
git clone https://github.com/BeketML/ZimShire.git
cd ZimShire
cp .env.example .env          # set LITELLM_BASE_URL, LITELLM_API_KEY and DUCKDUCKGO_API_KEY
docker compose up -d --build  # also runs the database migrations
```

Load the letters into Qdrant. This is necessary only once:

```bash
docker compose exec api python scripts/letters_ingestion.py       # download from berkshirehathaway.com
docker compose exec api python scripts/semantic_chunk_letters.py  # split by topic, with a local model
docker compose exec api python scripts/upload_to_qdrant.py --chunks-json data/semantic_chunks.json
```

Open <http://localhost:5173>. The API documentation is at <http://localhost:8000/docs>.

If the proxy runs on your computer, use `http://host.docker.internal:4000`. In a container, `localhost` is the container itself.

<details>
<summary>Use the tools in Cursor or Claude Code</summary>

```json
{
  "mcpServers": {
    "zimshire": {
      "command": "python",
      "args": ["-m", "mcp_server.main"],
      "cwd": "/path/to/ZimShire"
    }
  }
}
```

The server has 15 data tools and 15 UI versions of them. See the [tools reference](docs/mcp_tools_reference.md).

</details>

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `LITELLM_BASE_URL`, `LITELLM_API_KEY` | | Gateway for all model calls |
| `ORCHESTRATOR_MODEL` | `claude-sonnet-4-6` | Planner and synthesizer |
| `SUBAGENT_MODEL`, `MEMORY_MODEL` | `claude-haiku-4-5` | Research agents, memory extraction |
| `GUARDRAIL_MODEL` | `gpt-4o-mini` | All three guardrails |
| `EMBEDDING_MODEL` | `text-embedding-3-small` | The database expects 1536 dimensions |
| `DUCKDUCKGO_API_KEY` | | SerpApi key (DuckDuckGo engine) |
| `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` | | Tracing is off without them |
| `FAIL_OPEN_ON_GUARDRAIL_ERROR` | `true` | If the input check itself fails: `true` lets the question through, `false` blocks it |
| `ENABLE_DEBUG_ENDPOINTS` | `false` | `/debug/*` shows the queries of all users |

All settings: [`app/core/config.py`](app/core/config.py) and [`.env.example`](.env.example).

## API

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/users`, `/chats` | Create a user or a chat |
| `GET` | `/users/{user_id}`, `/chats/{chat_id}` | Read a user or a chat |
| `POST` | `/chats/{chat_id}/messages` | Ask a question. The response is an SSE stream |
| `GET` | `/chats/{chat_id}/messages?user_id=` | History with sources |
| `GET` | `/users/{user_id}/memory/long-term` | Tracked companies, interests, preferences |
| `GET` | `/users/{user_id}/chats/{chat_id}/memory/short-term` | The turns that the agent sees |
| `GET` | `/health` | PostgreSQL, Qdrant and MCP |

A stream looks like this:

```text
data: {"type": "progress", "stage": "rag", "message": "Searching Buffett letters…"}
data: {"type": "progress", "stage": "synthesizing", "message": "Composing answer…"}
data: {"type": "token", "content": "Buffett"}
data: {"type": "done", "message_id": "…", "grounded": true, "sources": […], "langfuse_trace_id": "…", "cache_hit": false}
```

Other events: `replace` (discard the tokens and show this text), `blocked` and `error`. `done` is always the last one. Details: [API reference](docs/api_endpoints.md).

## Observability

Each question is one Langfuse trace with every graph node, model call and tool call. The trace id is saved with the answer. In the example below, one question used 44,548 tokens, took 54 seconds and cost $0.16.

![Langfuse trace of one question](docs/traces_v2.png)

## Design decisions

| Decision | Reason | Cost |
|---|---|---|
| Planner, agents and synthesizer are separate steps | Each step has one task, and independent sources run in parallel | More model calls for each question |
| Tokens go to the client before the output check | The user does not wait for the full answer and its check | A rejected draft is visible until the `replace` event |
| `grounded: false` is a warning, not a block | Market and web facts stay available | The user must read the warning |
| The semantic cache accepts only checked, letters-only answers of a first question, from a user without a saved profile | The cache is shared, so an entry must be correct for everybody | Fewer hits |
| Market data is cached for one hour, by tool and arguments | Fewer calls to Yahoo Finance | Prices can be one hour old |
| Tools run in a separate MCP process | IDE clients use the same tools, and slow libraries do not block the API | One more network call |
| Citations need a similarity of 0.40 | Relevant passages score low with `text-embedding-3-small`. A higher limit removed all sources | The limit depends on the embedding model |

## Development

```bash
pip install -r requirements-dev.txt
pytest          # no database, models or keys necessary
ruff check . && ruff format --check .

docker compose up -d postgres qdrant
alembic upgrade head
python -m mcp_server.main --transport streamable-http --port 8001
uvicorn app.main:app --reload
cd frontend && npm ci && npm run dev
```

```text
app/modules/agents/     graph, pipeline nodes, MCP client
app/modules/messages/   one turn: run the graph, stream, save
app/modules/            users, chats, memory, caches, audit logs
mcp_server/             letters, market and web tools
scripts/                download, chunk and index the letters
frontend/               React UI
tests/                  run in CI
```

More details: [agent architecture](docs/agent_architecture.md), [life of a request](docs/assistant_flow.md), [database schema](docs/db_schema_reference.md).

## Limitations

- **There is no authentication.** The caller sends `user_id`, and the API trusts it. Do not make the service public without an access layer.
- The guardrails and the grounding check are language models, so they can be wrong. The output check lets the answer through if its model does not respond.
- There is no benchmark of retrieval or answer quality yet.
- The cleaning step removes `$`, `%` and most punctuation from the letters, so numbers in passages can be hard to read.
- Preferences and "remember that…" facts are saved, but the prompts use only companies and interests. My [Memory Service](https://github.com/BeketML/memory-service) is a more complete solution for this.
- Market data comes from Yahoo Finance through an unofficial library.

## License

[MIT](LICENSE). The project started as a take-home assignment.
