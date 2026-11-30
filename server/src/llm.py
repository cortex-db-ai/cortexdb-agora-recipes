"""The custom LLM endpoint Agora calls on every turn: POST /llm/chat/completions.

    verify the call token -> look up caller memory and company knowledge at the same time
    -> save the caller's words in the background -> stream the model's reply back
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx
from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict

import prompt
from call_token import BadToken, verify
from calls import Call, Calls
from memory import Found, Memory
from settings import Settings

logger = logging.getLogger("uvicorn.error")

SORRY = "Sorry, I lost my train of thought. Could you say that again?"
PASS_THROUGH = ("temperature", "top_p", "max_tokens", "tools", "tool_choice", "response_format", "stream_options")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="allow")  # Agora adds fields such as turn_id and timestamp.

    messages: List[Dict[str, Any]]
    stream: bool = True


def build_router(settings: Settings, memory: Memory, calls: Calls, http: httpx.AsyncClient) -> APIRouter:
    router = APIRouter()

    @router.post("/chat/completions")
    async def chat_completions(body: ChatRequest, authorization: str = Header(default="")):
        scheme, _, token = authorization.partition(" ")
        try:
            claims = verify(settings.call_secret, token.strip() if scheme.lower() == "bearer" else "")
        except BadToken:
            raise HTTPException(401, "Invalid call token") from None
        if not body.stream:
            raise HTTPException(400, "Only streaming is supported")

        call = calls.get(claims.call_id, claims.scope)
        newest = prompt.last_user(body.messages)
        question = prompt.text_of(body.messages[newest].get("content")).strip() if newest >= 0 else ""

        caller, knowledge = await asyncio.gather(
            _look_up(memory, claims.scope if settings.remembers else None, question, claims.call_id),
            _look_up(memory, settings.knowledge_scope if settings.retrieves else None, question),
        )
        if settings.remembers:
            calls.save_later(call, body.messages)  # After the lookup, so it cannot find itself.

        turn = {
            "recall_ms": caller.ms,
            "knowledge_ms": knowledge.ms,
            "first_token_ms": None,
            "items": [{"source": "caller", "text": t} for t in caller.items]
            + [{"source": "knowledge", "text": t} for t in knowledge.items],
        }
        call.turns = (call.turns + [turn])[-50:]

        if not settings.llm_api_key:
            chunks = _mock(caller, knowledge)
        else:
            payload = {key: getattr(body, key) for key in PASS_THROUGH if getattr(body, key, None) is not None}
            payload.update(
                model=settings.llm_model,
                stream=True,
                messages=prompt.build(body.messages, settings.instructions, call.brief, caller, knowledge),
            )
            chunks = _upstream(settings, http, payload, turn)
        return StreamingResponse(chunks, media_type="text/event-stream", headers={"Cache-Control": "no-cache"})

    return router


async def _look_up(memory: Memory, scope: Optional[str], question: str, session: Optional[str] = None) -> Found:
    if not scope or not question:
        return Found()
    return await memory.recall(scope, question, session)


async def _upstream(
    settings: Settings, http: httpx.AsyncClient, payload: Dict[str, Any], turn: Dict[str, Any]
) -> AsyncIterator[str]:
    """Pass the model's stream through untouched. Leaving this generator (Agora hangs up on a
    barge-in) closes the model request too."""
    began, spoke = time.perf_counter(), False
    try:
        async with http.stream(
            "POST",
            f"{settings.llm_base_url}/chat/completions",
            json=payload,
            headers={"Authorization": f"Bearer {settings.llm_api_key}"},
        ) as response:
            if response.status_code >= 400:
                logger.warning("model answered HTTP %s", response.status_code)
                raise httpx.HTTPError("model error")
            async for line in response.aiter_lines():
                if not line:
                    continue
                if not spoke:
                    turn["first_token_ms"], spoke = round((time.perf_counter() - began) * 1000), True
                yield line + "\n\n"
    except httpx.HTTPError as error:
        logger.warning("model request failed: %s", type(error).__name__)
        async for chunk in _say("" if spoke else SORRY):
            yield chunk


async def _mock(caller: Found, knowledge: Found) -> AsyncIterator[str]:
    """With no model key the agent says what it found, so the recipe runs with no LLM account."""
    parts = []
    if knowledge.items:
        parts.append(f"Here is what I found. {knowledge.items[0]}")
    if caller.items:
        parts.append(f"I also remember you said: {caller.items[0]}" if parts else f"I remember: {caller.items[0]}")
    async for chunk in _say(" ".join(parts) or "I have nothing on that yet, but I will remember you asked."):
        yield chunk


async def _say(text: str) -> AsyncIterator[str]:
    chunk_id = f"chatcmpl-{uuid.uuid4().hex[:12]}"
    words = text.split(" ") if text else []
    deltas: List[Dict[str, Any]] = [{"role": "assistant", "content": ""}] if words else []
    deltas += [{"content": word if i == 0 else f" {word}"} for i, word in enumerate(words)]
    for delta in deltas + [{}]:
        body = {
            "id": chunk_id,
            "object": "chat.completion.chunk",
            "created": int(time.time()),
            "model": "cortexdb-recipe",
            "choices": [{"index": 0, "delta": delta, "finish_reason": None if delta else "stop"}],
        }
        yield f"data: {json.dumps(body)}\n\n"
    yield "data: [DONE]\n\n"
