"""The CortexDB side of the recipe: brief, recall, write, end.

Every read fails open. A voice turn must be answered whether or not memory is, so each call has its
own deadline, and any error means "no memory for this turn". Nothing here logs memory text.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from cortexdb.v1 import AsyncV1Client

from redact import redact
from settings import Settings

logger = logging.getLogger("uvicorn.error")

# On a server without call sessions, the brief is an ordinary voice recall with this question.
BRIEF_QUERY = "what the caller wanted last time, their preferences, and anything left open"


@dataclass
class Brief:
    """What is known when the call starts. `known` is None when memory could not say."""

    text: str = ""
    known: Optional[bool] = None
    last_call_at: Optional[str] = None
    session: bool = False


@dataclass
class Found:
    """One recall: what came back, and how long the caller waited for it."""

    ms: Optional[float] = None
    text: str = ""
    items: List[str] = field(default_factory=list)
    error: Optional[str] = None


class Memory:
    def __init__(self, settings: Settings, client: Optional[Any] = None) -> None:
        self.settings = settings
        self.client = client or AsyncV1Client(
            api_url=settings.cortex_url,
            actor=settings.cortex_actor,
            bearer=settings.cortex_token or None,
            timeout=10.0,
        )
        # None until the server has been asked.
        self.sessions: Optional[bool] = None
        self.voice: Optional[bool] = None

    async def warm(self) -> None:
        """Open the connection and learn what the server offers, before the first call."""
        try:
            capabilities = await asyncio.wait_for(self.client.capabilities(), 5)
        except Exception as error:
            self._log("capabilities", error)
            if 400 <= (getattr(error, "status", None) or 0) < 500:
                self.sessions = False  # A proxy in front hides the route: do not ask again.
            return
        self.sessions = "voice_sessions_v1" in capabilities
        self._set_voice("recall_profile_voice_v1" in capabilities)

    def _set_voice(self, offered: bool) -> None:
        self.voice = offered
        if not offered:
            logger.warning("CortexDB here has no voice recall, using the standard path. Upgrade to 0.16 or later")

    async def aclose(self) -> None:
        await self.client.aclose()

    async def start_call(self, scope: str, call_id: str) -> Brief:
        try:
            return await asyncio.wait_for(
                self._start_call(scope, call_id), self.settings.start_timeout_ms / 1000
            )
        except Exception as error:
            self._log("start_call", error)
            return Brief()

    async def _start_call(self, scope: str, call_id: str) -> Brief:
        if self.sessions is None:
            await self.warm()
        if self.sessions:
            try:
                started = await self.client.sessions.start(
                    scope, call_id, query=BRIEF_QUERY, max_tokens=400, deadline_ms=300
                )
            except Exception as error:
                if getattr(error, "error_code", None) != "VOICE_SESSIONS_DISABLED":
                    raise
                self.sessions = False
            else:
                brief = started.get("brief") or {}
                empty = brief.get("no_prior_history")
                return Brief(
                    text=brief.get("context_block") or "",
                    known=None if empty is None else not empty,
                    last_call_at=brief.get("last_session_at"),
                    session=True,
                )
        text = _text(await self._recall(scope, BRIEF_QUERY))
        return Brief(text=text, known=bool(text))

    async def recall(self, scope: str, query: str, session: Optional[str] = None) -> Found:
        """One turn's lookup on the voice path."""
        began = time.perf_counter()
        try:
            pack = await asyncio.wait_for(
                self._recall(scope, query, session if self.sessions else None),
                self.settings.recall_timeout_ms / 1000,
            )
        except Exception as error:
            self._log("recall", error)
            return Found(ms=_since(began), error=type(error).__name__)
        return Found(ms=_since(began), text=_text(pack), items=_items(pack))

    async def _recall(self, scope: str, query: str, session: Optional[str] = None) -> Any:
        budgets = {"max_tokens": self.settings.context_tokens}
        if self.voice is not False:
            extra: Dict[str, Any] = {"session": session} if session else {}
            try:
                return await self.client.recall(scope, query=query, profile="voice", budgets=budgets, **extra)
            except Exception as error:
                if getattr(error, "error_code", None) != "INVALID_BODY" or "profile" not in str(error):
                    raise
                self._set_voice(False)  # Older than 0.16.
        return await self.client.recall(scope, query=query, view="granular", budgets=budgets)

    async def write(self, scope: str, call_id: str, role: str, text: str, key: str) -> bool:
        """Store one turn word for word. True once CortexDB has it."""
        try:
            await asyncio.wait_for(
                self.client.experience(
                    scope,
                    text=redact(text),
                    role=role,
                    wait="captured",
                    labels=[f"session:{call_id}"],
                    idempotency_key=key,
                ),
                5,
            )
        except Exception as error:
            self._log("write", error)
            return False
        return True

    async def end_call(self, scope: str, call_id: str) -> None:
        try:
            await asyncio.wait_for(self.client.sessions.end(scope, call_id), 2)
        except Exception as error:
            self._log("end_call", error)

    @staticmethod
    def _log(step: str, error: BaseException) -> None:
        logger.warning(
            "cortexdb %s failed: %s %s", step, type(error).__name__, getattr(error, "error_code", "") or ""
        )


def _since(began: float) -> float:
    return round((time.perf_counter() - began) * 1000, 2)


def _text(pack: Any) -> str:
    return ((pack or {}).get("context_block") or "").strip()


def _items(pack: Any, limit: int = 3) -> List[str]:
    """The top memories, for the demo panel and the keyless mock."""
    out: List[str] = []
    for event in ((pack or {}).get("layers") or {}).get("events") or []:
        content = event.get("content")
        text = content.get("text") if isinstance(content, dict) else content
        if isinstance(text, str) and text.strip():
            out.append(text.strip()[:300])
        if len(out) == limit:
            break
    return out
