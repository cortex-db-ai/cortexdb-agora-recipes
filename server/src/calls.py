"""What this process knows about live calls, and saving their turns."""

from __future__ import annotations

import asyncio
import hashlib
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from call_token import TTL_S
from memory import Brief, Memory
from prompt import text_of

# Agora marks messages the model did not write or the caller did not say.
NOT_CONVERSATION = {"greeting", "silence", "llm_failure", "command"}


@dataclass
class Call:
    call_id: str
    scope: Optional[str]
    brief: Brief = field(default_factory=Brief)
    panel_key: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    started: float = field(default_factory=time.monotonic)
    turns: List[Dict[str, Any]] = field(default_factory=list)
    saved: Set[Tuple[str, str, str]] = field(default_factory=set)  # role, turn id, text


class Calls:
    def __init__(self, memory: Memory) -> None:
        self.memory = memory
        self._by_id: Dict[str, Call] = {}
        self._by_agent: Dict[str, Call] = {}
        self._tasks: Set["asyncio.Task[None]"] = set()

    def open(self, call: Call) -> Call:
        cutoff = time.monotonic() - TTL_S
        self._by_id = {k: c for k, c in self._by_id.items() if c.started > cutoff}
        self._by_agent = {k: c for k, c in self._by_agent.items() if c.started > cutoff}
        self._by_id[call.call_id] = call
        return call

    def get(self, call_id: str, scope: Optional[str]) -> Call:
        """The call, or a fresh record for a valid token this process has not seen (a restart)."""
        return self._by_id.get(call_id) or self.open(Call(call_id, scope))

    def bind(self, agent_id: str, call: Call) -> None:
        self._by_agent[agent_id] = call

    def by_agent(self, agent_id: str) -> Optional[Call]:
        return self._by_agent.get(agent_id)

    def close(self, agent_id: str, call: Call) -> None:
        self._by_id.pop(call.call_id, None)
        self._by_agent.pop(agent_id, None)

    async def save(self, call: Call, messages: List[Dict[str, Any]]) -> None:
        """Write every turn of this call that is not stored yet.

        Assistant turns are taken from history, where Agora has already cut an interrupted reply to
        the part the caller heard. A failed write is left unmarked, so the next turn tries again.
        """
        if not call.scope:
            return
        pending = []
        for message in messages:
            role, text = message.get("role"), text_of(message.get("content")).strip()
            source = (message.get("metadata") or {}).get("source")
            if role not in ("user", "assistant") or not text or source in NOT_CONVERSATION:
                continue
            turn = (role, str(message.get("turn_id") or ""), text)
            # Without a turn id, the same words already saved from this call are the same turn.
            if turn in call.saved or (not turn[1] and any((s[0], s[2]) == (role, text) for s in call.saved)):
                continue
            call.saved.add(turn)
            pending.append(self._write(call, turn))
        await asyncio.gather(*pending)

    async def _write(self, call: Call, turn: Tuple[str, str, str]) -> None:
        key = hashlib.sha256("|".join((call.call_id, *turn)).encode()).hexdigest()
        if not await self.memory.write(call.scope or "", call.call_id, turn[0], turn[2], key):
            call.saved.discard(turn)

    def save_later(self, call: Call, messages: List[Dict[str, Any]]) -> None:
        task = asyncio.get_running_loop().create_task(self.save(call, messages))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def drain(self) -> None:
        if self._tasks:
            await asyncio.wait(list(self._tasks), timeout=6)


def history_messages(history: Any) -> List[Dict[str, Any]]:
    """Agora's GET history answer (`contents`) as plain message dicts."""
    if history is None:
        return []
    contents = history.get("contents") if isinstance(history, dict) else getattr(history, "contents", None)
    out = []
    for item in contents or []:
        if hasattr(item, "model_dump"):
            item = item.model_dump()
        if isinstance(item, dict):
            out.append({**item, "role": getattr(item.get("role"), "value", item.get("role"))})
    return out
