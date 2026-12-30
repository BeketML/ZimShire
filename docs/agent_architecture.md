# ZimShire Agent Architecture

Technical reference for the LangGraph multi-agent research pipeline.

**Related docs:**
- [assistant_flow.md](assistant_flow.md) — end-to-end request lifecycle and DB read/write per stage
- [db_schema_reference.md](db_schema_reference.md) — Postgres, Qdrant, LangGraph table schemas
- [api_endpoints.md](api_endpoints.md) — HTTP API and SSE event shapes

---

## 1. Overview

ZimShire answers investment research questions through a **Buffett-first lens**, combining:
- Warren Buffett shareholder letters 1977–2024 (RAG over Qdrant via MCP)
- Live market data (yfinance via MCP, cached in Postgres)
- Current web search (DuckDuckGo via MCP)

The intelligence layer is a **compiled LangGraph `StateGraph`** with a structured planner, parallel subagents, and a dedicated synthesizer node. The MCP server runs as a **separate process** (port 8001) consumed by LangGraph via HTTP and by external IDE clients via stdio.

---

## 2. Two-Process Architecture

| Process | Entry point | Port | Responsibility |
|---------|-------------|------|----------------|
| **FastAPI** | `uvicorn app.main:app` | 8000 | REST API, SSE streaming, LangGraph execution, Postgres |
| **FastMCP** | `python -m mcp_server.main` | 8001 | RAG, market, web search tools |

```mermaid
flowchart LR
    WebClient[API Client]
    MCPClient[MCP Client\nCursor/Claude Code]
    API[FastAPI :8000]
    MCPProc[FastMCP :8001]
    Graph[LangGraph]
    PG[(Postgres)]
    QD[(Qdrant)]
    LLM[LiteLLM Gateway]

    WebClient -->|REST + SSE| API
    MCPClient -->|stdio| MCPProc
    API --> Graph
    Graph -->|HTTP| MCPProc
    MCPProc --> QD
    MCPProc --> LLM
    Graph --> LLM
    API --> PG
    Graph --> PG
```

**Rule:** `app/` never imports from `mcp_server/`. Graph nodes call tools through `MultiServerMCPClient` — they never access Qdrant, yfinance, or web search directly.

---

## 3. Graph State (`ZimShireState`)

All nodes return partial dicts; LangGraph merges updates into full state. Conversation history uses `add_messages` so new messages append without overwriting prior turns.

```python
class ZimShireState(TypedDict):
    # Core
    messages: Annotated[list[BaseMessage], add_messages]
    query: NotRequired[str]

    # Long-term memory (load_memory)
    user_profile: NotRequired[dict]

    # Collected context from subagents
    collected_context: NotRequired[dict]  # keys: "rag" | "market" | "web"

    # Raw artifacts for guardrails + audit
    rag_agent_chunks: NotRequired[list[dict]]
    rag_invoked: NotRequired[bool]
    web_agent_sources: NotRequired[list[dict]]

    # Orchestrator planner output
    subagent_plan: NotRequired[dict]  # serialised OrchestratorPlan
    subagent_results: NotRequired[list[dict]]
    direct_answer_possible: NotRequired[bool]

    # Synthesizer output
    draft_answer: NotRequired[str]
    answer_is_fallback: NotRequired[bool]
    grounded: NotRequired[bool | None]
    sources: NotRequired[list[dict]]

    # Output guardrail feedback loop
    feedback_message: NotRequired[str | None]
    retry_count: NotRequired[int]

    # Flags
    cache_hit: NotRequired[bool]
    input_blocked: NotRequired[bool]
    input_blocked_reason: NotRequired[str | None]
    output_blocked: NotRequired[bool]
    output_blocked_reason: NotRequired[str | None]
    output_rewritten: NotRequired[bool]
    checks_skipped: NotRequired[bool]
```

The checkpointer keeps this state between the turns of a chat. `TURN_DEFAULTS` in `graph/state.py` resets every field except `messages` and `query`. `turn_service.py` puts it into the graph input, so a turn never sees the plan, chunks or retry counter of the previous one.

### Field reference

| Field | Set by | Purpose |
|-------|--------|---------|
| `messages` | FastAPI + nodes | Thread; restored by checkpointer each turn |
| `query` | `input_guardrail` | Latest user text for embed, store, tools |
| `user_profile` | `load_memory` | `{tracked_companies, research_interests, preferences, explicit_memories}` |
| `collected_context` | `run_subagents` | `{rag: str, market: str, web: str}` — formatted context per source |
| `rag_agent_chunks` | `run_subagents` | Raw Qdrant hits for faithfulness scoring + `rag_retrievals` audit |
| `rag_invoked` | `run_subagents` | `True` if the RAG subagent ran this turn, also when it found nothing |
| `subagent_plan` | `orchestrator` | `OrchestratorPlan` — which subagents to enable, `direct_answer_possible` |
| `draft_answer` | `synthesizer` | LLM answer before guardrails |
| `answer_is_fallback` | `synthesizer`, `output_guardrail` | The answer is a fixed text: synthesis failed, or no retries were left |
| `grounded` | `faithfulness_guardrail` | `true` / `false` / `null` (null when there is nothing to check) |
| `sources` | `faithfulness_guardrail` | Citations (letter_year, passage, score, point_id) |
| `feedback_message` | `output_guardrail` | Critique for synthesizer retry |
| `retry_count` | `output_guardrail` | Loop counter; capped at `output_guardrail_max_retries=2` |
| `cache_hit` | `semantic_cache_check` | Skip orchestrator when true |
| `output_rewritten` | `output_guardrail` | Answer was replaced with safe fallback |
| `checks_skipped` | both output checks | A guardrail call failed, so the answer must not enter the semantic cache |

**NOT in state** (lives in `RunnableConfig["configurable"]`): `thread_id`, `user_id`, `chat_id`, `query`, `human_message_id`.

---

## 4. Graph Topology

### Nodes

| Node | File | Model |
|------|------|-------|
| `input_guardrail` | `pipeline/preflight.py` | `gpt-4o-mini` |
| `semantic_cache_check` | `pipeline/preflight.py` | — (embed only) |
| `load_memory` | `pipeline/preflight.py` | — |
| `orchestrator` | `pipeline/planning.py` | `claude-sonnet-4-6` |
| `run_subagents` | `pipeline/research/runner.py` | `claude-haiku-4-5` (per subagent) |
| `synthesizer` | `pipeline/synthesis.py` | `claude-sonnet-4-6` |
| `output_guardrail` | `pipeline/safety.py` | `gpt-4o-mini` |
| `faithfulness_guardrail` | `pipeline/safety.py` | `gpt-4o-mini` |

### Routing

```python
# graph/routing.py
def route_after_input(state):
    return "blocked" if state.get("input_blocked") else "continue"


def route_after_cache(state):
    return "hit" if state.get("cache_hit") else "miss"


def route_after_output_guardrail(state):
    # output_guardrail counts the retries and sets output_rewritten when none is left
    if state.get("output_blocked") and not state.get("output_rewritten"):
        return "retry"  # → synthesizer
    return "proceed"  # → faithfulness_guardrail
```

### Edge map

```
START → input_guardrail
input_guardrail →[blocked]→ END
input_guardrail →[continue]→ semantic_cache_check
semantic_cache_check →[hit]→ END
semantic_cache_check →[miss]→ load_memory
load_memory → orchestrator
orchestrator → run_subagents
run_subagents → synthesizer
synthesizer → output_guardrail
output_guardrail →[retry]→ synthesizer
output_guardrail →[proceed]→ faithfulness_guardrail
faithfulness_guardrail → END
```

```mermaid
flowchart TB
    START([START])
    IG[input_guardrail]
    SC{semantic_cache_check}
    LM[load_memory]
    OR[orchestrator]
    RS[run_subagents]
    SY[synthesizer]
    OG[output_guardrail]
    FG[faithfulness_guardrail]
    END([END])

    START --> IG
    IG -->|blocked| END
    IG -->|continue| SC
    SC -->|hit| END
    SC -->|miss| LM
    LM --> OR
    OR --> RS
    RS --> SY
    SY --> OG
    OG -->|retry| SY
    OG -->|proceed| FG
    FG --> END
```

---

## 5. Node Specifications

### 5.1 `input_guardrail` (`pipeline/preflight.py`)

**Goal:** Block off-topic queries, prompt injection, and personal investment advice before the research starts.

**Implementation:** Single `gpt-4o-mini` call returning structured JSON `{blocked: bool, reason: str|null}`. **Fail-open** — if the LLM call throws, `blocked=False` (allow through) unless `fail_open_on_guardrail_error=False` in config.

**What it catches:**
- Off-topic queries (cooking, politics, entertainment)
- Prompt injection / jailbreak attempts
- Personal investment advice requests ("Should I buy X?")

**On block:** Adds safe `AIMessage` to state with example research questions, routes to END. Writes `guardrail_logs` row.

---

### 5.2 `semantic_cache_check` (`pipeline/preflight.py`)

**Goal:** Skip the full pipeline for semantically similar queries.

The cache is shared by all users, so the rules in `modules/cache/policy.py` are strict. A lookup happens only for the first question of a chat, because a later question depends on the conversation. An answer is stored only if it is the first turn, used only the letters, is grounded with sources, passed all checks, and the user has no tracked companies or interests that could change the answer.

**Process:**
1. Embed `state["query"]` via `embed_text()` (LiteLLM gateway, `text-embedding-3-small`)
2. pgvector cosine similarity search against `semantic_cache`
3. Hit threshold: ≥ **0.92**

**On hit:** Returns `cache_hit=True`, `draft_answer`, `sources`, `grounded` from the cache row. Increments `hit_count`. The cached sources also go to `rag_agent_chunks`, so the history shows them. The graph ends after one LLM call (the input guardrail).

**On miss:** Returns `cache_hit=False` and continues to `load_memory`.

---

### 5.3 `load_memory` (`pipeline/preflight.py`)

**Goal:** Load user's research context for personalization.

**Long-term (store):** `LongTermMemoryService.load_profile(user_id, query)` — `AsyncPostgresStore` semantic search over `("users", user_id, "interests")` namespace.

**Short-term:** Conversation history already in `state["messages"]` (restored by checkpointer). `ShortTermMemoryService` formats it for the system prompt; not stored in state.

**Returns:** `user_profile: {tracked_companies, research_interests, preferences, explicit_memories}`

---

### 5.4 `orchestrator` (`pipeline/planning.py`)

**Goal:** Decide which subagents to invoke.

**Implementation:** `llm.with_structured_output(OrchestratorPlan)` — produces a structured plan, not a ReAct loop. The planner selects 0–3 subagents and sets `direct_answer_possible` for conversational follow-ups.

```python
class OrchestratorPlan(BaseModel):
    subagents: list[SubagentPlanItem]  # which to enable: rag / market / web
    direct_answer_possible: bool  # True → subagents likely not needed
```

The plan is serialised into `state["subagent_plan"]` and consumed by `run_subagents`.

---

### 5.5 `run_subagents` (`pipeline/research/runner.py`)

**Goal:** Execute the enabled subagents in parallel and accumulate results.

**Implementation:** `asyncio.gather` over enabled items from `subagent_plan`. Each subagent is looked up in `SUBAGENT_REGISTRY` and runs a ReAct agent with filtered MCP tools.

```python
results = await asyncio.gather(*(_run_one(item) for item in enabled))
```

**Subagents:**

| Name | MCP tools used | Tag filter |
|------|---------------|------------|
| `rag` | `search_buffett_letters` | `rag` tag |
| `market` | 11 yfinance tools, filtered by the planned `data_type` | `market` tag, cache-first |
| `web` | `web_search`, `web_search_news`, `web_search_knowledge` | `web` tag |

**Returns:** `collected_context`, `rag_agent_chunks`, `rag_invoked`, `web_agent_sources`, `subagent_results`

---

### 5.6 `synthesizer` (`pipeline/synthesis.py`)

**Goal:** Produce the final answer from all collected context.

**Implementation:** `llm.astream()` — emits tokens in real-time. LangGraph's `stream_mode="messages"` captures these tokens and forwards them as SSE `token` events before the guardrails run. The returned message has a stable id for the turn (`pipeline/turn_messages.py`), so a new draft replaces the rejected one in the history.

```python
full_content = ""
async for chunk in llm.astream([system_msg, human_msg], config=config):
    if isinstance(chunk.content, str):
        full_content += chunk.content
```

The system prompt includes: user profile, recent conversation (last 5 turns), all collected context (RAG + market + web), and optional `feedback_message` if this is a guardrail retry.

**Returns:** `draft_answer`, `messages` (AIMessage), `feedback_message=None`

---

### 5.7 `output_guardrail` (`pipeline/safety.py`)

**Goal:** Block buy/sell advice, price targets, and factual hallucinations before the answer reaches the client.

**Implementation:** Single `gpt-4o-mini` call against the **full collected context** (RAG + market + web + user profile + earlier conversation). The draft itself is not part of the context. Returns:
```json
{
  "factual_consistent": bool,
  "unsupported_claims": ["claim..."],
  "safety_violation": bool,
  "safety_category": "buy_sell" | "price_target" | "portfolio_advice" | "prediction" | null,
  "safety_reason": "...",
  "feedback": "specific rewrite instruction or null"
}
```

**On violation:**
- `retry_count < output_guardrail_max_retries (2)` → writes `feedback_message`, increments `retry_count`, routes back to `synthesizer`
- `retry_count >= 2` → sets `output_rewritten=True` and replaces `draft_answer` with a safe fallback

In both cases the client gets a `replace` SSE event with the final text. If the guardrail call itself fails, the draft passes.

**Always passes:** Research questions describing Buffett's philosophy, presenting market data factually, framing analysis with appropriate uncertainty.

---

### 5.8 `faithfulness_guardrail` (`pipeline/safety.py`)

**Goal:** Determine whether the answer is grounded in retrieved Buffett letter passages.

**Runs only when** `rag_invoked=True` and the answer is not a fallback text. Early exit returns `grounded=None, sources=[]` otherwise. If RAG ran but returned no chunks, the result is `grounded=False` without a model call.

**Implementation:** LLM call (`gpt-4o-mini`) evaluates the answer against retrieved passages. Returns `{grounded: bool, score: float, unsupported_claims: list}`. The prompt asks for `grounded=true` when at least 70% of the claims are supported; the code uses the `grounded` value of the model. Fallback (if the call fails): at least two passages with a similarity of 0.40 or more.

**Strong hit threshold:** `FAITHFULNESS_SCORE_THRESHOLD = 0.40`

Calibrated for `text-embedding-3-small` — relevant Buffett letter passages score 0.35–0.55 cosine similarity, not 0.7–0.9. Sources filter: chunks with `similarity_score ≥ 0.40`, up to 5 returned.

**Returns:** `grounded: true/false/null`, `sources: list[{letter_year, passage, similarity_score, qdrant_point_id}]`

The answer is **never blocked** when `grounded=False` — this is a transparency flag, not a safety gate. The SSE `done` event carries `grounded: false` and `sources: []` so the client can show a disclaimer.

---

## 6. Real-Time Streaming

Streaming is implemented in `turn_service.py` using LangGraph's dual stream mode:

```python
async for typ, chunk in graph.astream(inputs, config, stream_mode=["messages", "values"]):
    if typ == "messages":
        msg_chunk, metadata = chunk
        # A node also emits the complete AIMessage that it returns: accept only chunks
        if metadata.get("langgraph_node") == "synthesizer" and isinstance(msg_chunk, AIMessageChunk):
            yield _sse({"type": "token", "content": msg_chunk.content})
    elif typ == "values":
        final_state = chunk
        # Emit progress events based on state transitions
```

**Progress events** fire based on state field appearances in `"values"` updates:
- `subagent_plan` appears → one `progress` event per enabled subagent
- `collected_context` appears (subagents done) → `progress` stage `"synthesizing"`

**Replace event** fires after the loop when the streamed text differs from the final answer: after a retry, a safe fallback, or a failure in the middle of the synthesis.

---

## 7. Short-Term Memory (Multi-Turn)

LangGraph persists `state["messages"]` to Postgres after each node via `AsyncPostgresSaver`. Key: `config["configurable"]["thread_id"]` = `str(chat_id)`.

On turn 2, the checkpointer restores the full message history. The orchestrator and the synthesizer format the last 5 turns into their prompts.

```
Turn 1: "How would Buffett evaluate Apple's moat?" → RAG subagent invoked
Turn 2: "Compare that to what he said about Coca-Cola in 1988."
         → messages restored → RAG subagent called with year filter [1988]
```

---

## 8. Long-Term Memory

`AsyncPostgresStore` with two namespaces: `("users", user_id, "interests")` has one item per ticker, and `("users", user_id, "profile")` has the item `meta` with name, preferences, topics and explicit memories. The prompts use only tracked companies and interests.

| Operation | When | Method |
|-----------|------|--------|
| Read | `load_memory` node | `store.asearch(namespace, query=state["query"])` |
| Write | background task of `persist_assistant_turn` (Stage 10) | `store.aput` per ticker and for `meta` |

The `LongTermMemoryService` in `app/modules/chat_history/long_term/` reads the profile and exposes it via `GET /users/{id}/memory/long-term`.

---

## 9. MCP Server Tools

The MCP server (`mcp_server/`) exposes tools in three groups:

| Group | Tools | Data source |
|-------|-------|-------------|
| **RAG** | `search_buffett_letters` | Qdrant `buffett_letters` (dense + BM25 candidates, ColBERT order) |
| **Market** | `get_stock_info/price/history`, `get_income_statement/balance_sheet/cashflow`, `get_earnings_estimate`, `get_institutional_holders`, `get_insider_transactions`, `get_stock_news`, `lookup_ticker` | yfinance |
| **Web** | `web_search`, `web_search_news`, `web_search_knowledge` | DuckDuckGo via SerpApi |
| **UI** | All `*_ui` variants | Renders DataTable for Cursor / Claude Code only |

Tools are filtered for each subagent by **tag** (`rag`, `market`, `web`). If the MCP client does not see tags, the name **allowlist** in `mcp/allowlists.py` applies. UI tools (`ui` tag) are always excluded from LangGraph agents.

**Market tool cache:** `_wrap_market_tool` in `mcp/wrappers.py` wraps market tools with a Postgres TTL cache (1 hour). The key is the ticker plus the tool name and its other arguments, so a balance sheet and an income statement have different entries. The payload is the tool output as it is, so the agent sees the same content on a hit. Errors and empty results are not cached.

---

## 10. Observability (Langfuse)

One trace per user message, if the Langfuse keys are set in `.env` or in the environment. The Langfuse `CallbackHandler` is passed in `config["callbacks"]` and automatically captures:

| Span type | What |
|-----------|------|
| `CHAIN` | Each LangGraph node (with latency) |
| `GENERATION` | Each LLM call (model, tokens, cost) |
| `AGENT` | ReAct subagent iterations |
| `TOOL` | Individual MCP tool calls |

Trace metadata: `userId` = user UUID, `sessionId` = chat UUID, `trace_name` = `"zimshire_turn"`.

The SDK sends the events in the background; the app flushes them at shutdown. `langfuse_trace_id` is stored on every assistant `messages` row for audit.

![Langfuse trace list](traces.png)

---

## 11. Package Layout

```
app/modules/agents/
  graph/
    state.py          # ZimShireState TypedDict
    builder.py        # build_graph(checkpointer, store) → CompiledGraph
    routing.py        # route_after_input/cache/output_guardrail
    schemas.py        # OrchestratorPlan, SubagentPlanItem, SubagentResult
  runtime/
    service.py        # init_graph, close_graph, get_graph, get_store
    mcp_client.py     # init_mcp_client: load the tools into the registry
    graph_factory.py  # build_checkpointer_and_store
  mcp/
    registry.py       # ToolRegistry, matches_agent
    allowlists.py     # AGENT_TOOL_ALLOWLIST, EXCLUDE_TAGS, AgentName
    wrappers.py       # get_agent_tools, _wrap_market_tool, format_tool_names_for_prompt
  pipeline/
    preflight.py      # input_guardrail, semantic_cache_check, load_memory
    planning.py       # orchestrator
    synthesis.py      # synthesizer
    safety.py         # output_guardrail, faithfulness_guardrail
    turn_messages.py  # stable message ids of the current turn
    research/
      runner.py       # run_subagents
      react.py        # run_react_subagent, extract_artifacts
      subagents.py    # run_rag/market/web_subagent
      registry.py     # SUBAGENT_REGISTRY
```
