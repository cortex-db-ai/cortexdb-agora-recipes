"""Everything the recipe reads from the environment, in one place."""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from typing import Optional

MODES = ("memory", "knowledge", "both")

PROMPTS = {
    "memory": (
        "You are a friendly voice assistant who knows the caller from earlier calls. "
        "Keep replies to one or two short sentences. Use what you remember when it helps, "
        "and say so plainly when you do not know something."
    ),
    "knowledge": (
        "You answer the phone for Northstar Card, a fictional company. "
        "Keep replies to one or two short sentences. Answer company questions only from the "
        "retrieved context. If it is not there, say you do not have that information."
    ),
    "both": (
        "You answer the phone for Northstar Card, a fictional company, and you know the caller "
        "from earlier calls. Keep replies to one or two short sentences. Answer company questions "
        "only from the retrieved context, and use what you remember about the caller when it helps. "
        "If something is in neither, say you do not know."
    ),
}


def _int(name: str, default: int, low: int, high: int) -> int:
    raw = (os.getenv(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if not low <= value <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return value


def _text(name: str, default: str = "") -> str:
    return (os.getenv(name) or "").strip() or default


@dataclass(frozen=True)
class Settings:
    mode: str
    call_secret: str
    caller_secret: str
    cortex_url: str
    cortex_token: str
    cortex_actor: str
    scope_root: str
    knowledge_name: str
    start_timeout_ms: int
    recall_timeout_ms: int
    context_tokens: int
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    instructions: str
    greeting: str
    welcome_back: str

    @classmethod
    def from_env(cls) -> "Settings":
        mode = _text("RECIPE_MODE", "both").lower()
        if mode not in MODES:
            raise ValueError("RECIPE_MODE must be memory, knowledge or both")
        secret = _text("CALL_TOKEN_SECRET")
        if len(secret) < 32 or "replace" in secret.lower():
            raise ValueError(
                "CALL_TOKEN_SECRET is required: at least 32 random characters "
                "(for example: openssl rand -hex 32)"
            )
        root = _text("CORTEXDB_SCOPE_ROOT").strip("/")
        url = _text("CORTEXDB_URL").rstrip("/")
        if not url or not root:
            raise ValueError("CORTEXDB_URL and CORTEXDB_SCOPE_ROOT are required")
        return cls(
            mode=mode,
            call_secret=secret,
            caller_secret=_text("CALLER_ID_SECRET", secret),
            cortex_url=url,
            cortex_token=_text("CORTEXDB_TOKEN"),
            cortex_actor=_text("CORTEXDB_ACTOR", "user:local"),
            scope_root=root,
            knowledge_name=_text("KNOWLEDGE_NAME", "northstar-card"),
            start_timeout_ms=_int("START_TIMEOUT_MS", 800, 50, 5000),
            recall_timeout_ms=_int("RECALL_TIMEOUT_MS", 250, 5, 5000),
            context_tokens=_int("CONTEXT_TOKENS", 600, 50, 4000),
            llm_base_url=_text("LLM_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            llm_api_key=_text("LLM_API_KEY"),
            llm_model=_text("LLM_MODEL", "gpt-4o-mini"),
            instructions=_text("AGENT_INSTRUCTIONS", PROMPTS[mode]),
            greeting=_text("AGENT_GREETING", "Hi there. How can I help?"),
            welcome_back=_text("AGENT_WELCOME_BACK", "Welcome back. How can I help today?"),
        )

    @property
    def remembers(self) -> bool:
        return self.mode in ("memory", "both")

    @property
    def retrieves(self) -> bool:
        return self.mode in ("knowledge", "both")

    # `user` and `project` are scope types every CortexDB server allows by default.
    @property
    def knowledge_scope(self) -> str:
        return f"{self.scope_root}/project:{self.knowledge_name}"

    def caller_scope(self, handle: Optional[str]) -> Optional[str]:
        """The caller's own scope. The handle is hashed, so it never appears in a scope name."""
        cleaned = " ".join((handle or "").casefold().split())
        if not self.remembers or not cleaned:
            return None
        digest = hmac.new(self.caller_secret.encode(), cleaned.encode(), hashlib.sha256).hexdigest()
        return f"{self.scope_root}/user:{digest[:24]}"
