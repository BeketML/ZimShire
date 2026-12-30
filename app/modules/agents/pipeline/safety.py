"""Safety pipeline nodes: output_guardrail, faithfulness_guardrail."""

from __future__ import annotations

import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig

from app.core.config import settings
from app.core.prompts import GUARDRAIL_FAITHFULNESS_PROMPT, GUARDRAIL_OUTPUT_PROMPT
from app.modules.agents.graph.state import ZimShireState
from app.modules.agents.pipeline.turn_messages import answer_message, human_message_id, without_current_answer
from app.modules.guardrails.gateways import write_guardrail_log
from app.services.llm import get_guardrail_model

logger = logging.getLogger(__name__)


# ── output_guardrail ─────────────────────────────────────────────────────────


async def output_guardrail(state: ZimShireState, config: RunnableConfig) -> dict:
    draft = state.get("draft_answer") or ""
    retry_count = state.get("retry_count", 0)
    mid = human_message_id(config)

    ctx = state.get("collected_context") or {}
    profile = state.get("user_profile") or {}
    history = "\n".join(
        f"{'User' if getattr(m, 'type', None) == 'human' else 'Assistant'}: {m.content}"
        # The draft is not evidence for itself
        for m in without_current_answer(state.get("messages", []), config)[-10:]
    )

    full_context = (
        f"=== RAG CONTEXT ===\n{ctx.get('rag', '(not used)')}\n\n"
        f"=== MARKET DATA ===\n{ctx.get('market', '(not used)')}\n\n"
        f"=== WEB SEARCH ===\n{ctx.get('web', '(not used)')}\n\n"
        f"=== USER PROFILE ===\n{json.dumps(profile)}\n\n"
        f"=== CONVERSATION ===\n{history}"
    )

    try:
        llm = get_guardrail_model()
        resp = await llm.ainvoke(
            [
                SystemMessage(content=GUARDRAIL_OUTPUT_PROMPT),
                HumanMessage(content=f"COLLECTED CONTEXT:\n{full_context}\n\nDRAFT ANSWER:\n{draft}"),
            ],
            config=config,
        )
        raw = resp.content.strip().replace("```json", "").replace("```", "").strip()
        check = json.loads(raw)
    except Exception as exc:
        logger.error("output_guardrail LLM call failed (%s) — passing through (fail-open)", exc, exc_info=True)
        await write_guardrail_log(message_id=mid, guardrail_type="output", result="passed")
        return {
            "output_blocked": False,
            "output_rewritten": False,
            "feedback_message": None,
            "checks_skipped": True,
        }

    any_violation = not check.get("factual_consistent", True) or check.get("safety_violation", False)

    if not any_violation:
        await write_guardrail_log(message_id=mid, guardrail_type="output", result="passed")
        return {"output_blocked": False, "output_rewritten": False, "feedback_message": None}

    if check.get("safety_violation"):
        reason = f"[{check.get('safety_category')}] {check.get('safety_reason', '')}"
    else:
        claims = "; ".join(check.get("unsupported_claims") or [])
        reason = f"[factual] Unsupported claims: {claims}"

    await write_guardrail_log(message_id=mid, guardrail_type="output", result="blocked", blocked_reason=reason)

    if retry_count < settings.output_guardrail_max_retries:
        return {
            "output_blocked": True,
            "output_blocked_reason": reason,
            "feedback_message": check.get("feedback"),
            "retry_count": retry_count + 1,
        }

    safe_text = (
        "ZimShire can help you research companies through Buffett's philosophy and public "
        "market data, but cannot provide investment recommendations or unverified claims. "
        "Try: 'How did Buffett evaluate Coca-Cola's moat?' or "
        "'What does Apple's P/E ratio suggest about margin of safety?'"
    )
    return {
        "output_blocked": True,
        "output_blocked_reason": reason,
        "output_rewritten": True,
        "answer_is_fallback": True,
        "draft_answer": safe_text,
        "messages": [answer_message(config, safe_text)],
        "feedback_message": None,
        "retry_count": retry_count + 1,
    }


# ── faithfulness_guardrail ───────────────────────────────────────────────────


async def faithfulness_guardrail(state: ZimShireState, config: RunnableConfig) -> dict:
    mid = human_message_id(config)

    # Nothing to check: no letters were searched, or the answer is a fixed fallback text
    if not state.get("rag_invoked") or state.get("answer_is_fallback"):
        await write_guardrail_log(message_id=mid, guardrail_type="faithfulness", result="passed")
        return {"grounded": None, "sources": []}

    chunks = state.get("rag_agent_chunks") or []
    if not chunks:
        await write_guardrail_log(
            message_id=mid,
            guardrail_type="faithfulness",
            result="blocked",
            blocked_reason="RAG invoked but returned no chunks",
        )
        return {"grounded": False, "sources": []}

    # Several searches in one turn can return the same passage: keep it once, with its best score
    unique: dict[str, dict] = {}
    for c in sorted(chunks, key=lambda c: c.get("similarity_score") or 0.0, reverse=True):
        unique.setdefault(str(c.get("qdrant_point_id", "")), c)
    chunks = list(unique.values())

    rag_answer = state.get("draft_answer") or ""
    passages = "\n\n".join(f"[{c.get('letter_year')}] {c.get('passage_snippet', '')}" for c in chunks)

    checks_skipped = bool(state.get("checks_skipped"))
    try:
        llm = get_guardrail_model()
        resp = await llm.ainvoke(
            [
                SystemMessage(content=GUARDRAIL_FAITHFULNESS_PROMPT),
                HumanMessage(
                    content=f"QUERY:\n{state.get('query', '')}\n\n"
                    f"RETRIEVED PASSAGES:\n{passages}\n\n"
                    f"SYNTHESIZED ANSWER:\n{rag_answer}"
                ),
            ],
            config=config,
        )
        raw = resp.content.strip().replace("```json", "").replace("```", "").strip()
        result = json.loads(raw)
        grounded = bool(result["grounded"])
        score = float(result["score"])
    except Exception as exc:
        logger.warning("faithfulness_guardrail LLM call failed (%s) — falling back to threshold check", exc)
        checks_skipped = True
        strong = [c for c in chunks if (c.get("similarity_score") or 0.0) >= settings.faithfulness_score_threshold]
        grounded = len(strong) >= settings.faithfulness_min_strong_hits
        score = len(strong) / len(chunks) if chunks else 0.0

    sources = [
        {
            "letter_year": c.get("letter_year"),
            "passage": c.get("passage_snippet", ""),
            "similarity_score": float(c.get("similarity_score") or 0.0),
            "qdrant_point_id": str(c.get("qdrant_point_id", "")),
        }
        for c in chunks
        if (c.get("similarity_score") or 0.0) >= settings.faithfulness_score_threshold
    ][:5]

    await write_guardrail_log(
        message_id=mid,
        guardrail_type="faithfulness",
        result="passed" if grounded else "blocked",
        confidence=score,
        blocked_reason=None if grounded else f"answer not supported by the letters, score {score:.2f}",
    )
    return {"grounded": grounded, "sources": sources if grounded else [], "checks_skipped": checks_skipped}
