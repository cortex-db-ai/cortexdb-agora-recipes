"""Measure your own CortexDB, from where your agent runs.

Times are client-observed, one request at a time, and include the network between this machine and
CortexDB. They leave out speech-to-text, the model and text-to-speech.

    python scripts/bench.py                  # measure what is there
    python scripts/bench.py --fill 500       # first give the bench caller 500 synthetic memories
    python scripts/bench.py --n 20 --pace 1  # slower, for a shared server
"""

from __future__ import annotations

import argparse
import asyncio
import math
import os
import platform
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable, List
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env.local", override=True)

from memory import BRIEF_QUERY, Memory  # noqa: E402
from settings import Settings  # noqa: E402

TOPICS = ["delivery address", "refund", "billing date", "travel plans", "phone upgrade", "appointment", "invoice"]
CALLER_QUESTIONS = [f"what did I say about my {topic}" for topic in TOPICS]
KNOWLEDGE_QUESTIONS = [
    "is there an annual fee",
    "will checking if I qualify hurt my credit score",
    "how long is the offer good for",
    "what does it cost to use the card abroad",
    "can I transfer a balance",
    "when are you open",
]


def percentile(values: List[float], pct: float) -> float:
    """Nearest rank."""
    return sorted(values)[max(0, math.ceil(pct / 100 * len(values)) - 1)]


async def measure(name: str, one: Callable[[int], Awaitable[Any]], n: int, warm: int, pace: float) -> str:
    times, errors = [], 0
    for index in range(warm + n):
        began = time.perf_counter()
        try:
            await one(index)
        except Exception as error:
            if index >= warm:
                errors += 1
            print(f"  {name}: {type(error).__name__} {getattr(error, 'error_code', '') or ''}", file=sys.stderr)
        else:
            if index >= warm:
                times.append((time.perf_counter() - began) * 1000)
        if pace:
            await asyncio.sleep(pace)
    if errors > n / 100 or not times:
        return f"| {name} | not reported: {errors} of {n} failed | | |"
    cells = " | ".join(f"{percentile(times, pct):.2f} ms" for pct in (50, 95, 99))
    return f"| {name} | {cells} |"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--n", type=int, default=200)
    parser.add_argument("--warm", type=int, default=10)
    parser.add_argument("--pace", type=float, default=0.0, help="seconds to wait between requests")
    parser.add_argument("--fill", type=int, default=0, help="write this many synthetic memories first")
    args = parser.parse_args()

    os.environ["RECIPE_MODE"] = "both"
    settings = Settings.from_env()
    memory, client = Memory(settings), None
    client = memory.client
    caller = settings.caller_scope("bench-caller")
    assert caller
    try:
        await memory.warm()
        try:
            version = (await client.version()).get("version")
        except Exception:
            version = "not shown by this server"
        await memory.recall(caller, "warm up")  # Learns whether voice recall is offered.
        for start in range(0, args.fill, 500):
            rows = [
                {
                    "text": f"Note {i}: the caller talked about their {TOPICS[i % len(TOPICS)]}, reference {1000 + i}.",
                    "idempotency_key": f"bench-{i}",
                }
                for i in range(start, min(start + 500, args.fill))
            ]
            await client.experience_bulk(caller, rows, wait="indexed")

        call_id = f"bench-{uuid.uuid4().hex[:12]}"
        if memory.sessions:
            await client.sessions.start(caller, call_id)
            for _ in range(40):
                if (await client.sessions.get(caller, call_id)).get("working_set", {}).get("state") == "ready":
                    break
                await asyncio.sleep(0.25)
        in_call = call_id if memory.sessions else None

        async def ping(_: int) -> None:
            await client.health()

        async def brief(_: int) -> None:
            if memory.sessions:
                started = f"bench-{uuid.uuid4().hex[:12]}"
                await client.sessions.start(caller, started, query=BRIEF_QUERY, max_tokens=400)
            else:
                await memory._recall(caller, BRIEF_QUERY)

        async def recall(i: int) -> None:
            question = CALLER_QUESTIONS[i % len(CALLER_QUESTIONS)]
            await memory._recall(caller, question, in_call)

        async def knowledge(i: int) -> None:
            question = KNOWLEDGE_QUESTIONS[i % len(KNOWLEDGE_QUESTIONS)]
            await memory._recall(settings.knowledge_scope, question)

        steps = [
            ("Round trip alone (health route)", ping),
            ("Call start (the brief)", brief),
            ("In-call recall", recall),
            ("Knowledge recall", knowledge),
        ]
        rows = [await measure(name, one, args.n, args.warm, args.pace) for name, one in steps]
        print(f"\nServer: {urlsplit(settings.cortex_url).hostname}, CortexDB {version}")
        print(f"Call sessions: {'yes (voice mode)' if memory.sessions else 'no (not in voice mode)'}")
        print(f"Voice recall: {'yes' if memory.voice else 'no (standard recall, before 0.16)'}")
        print(f"Client: {platform.platform()}, {args.n} requests each after {args.warm} warm-up, one at a time\n")
        print("| | p50 | p95 | p99 |\n|---|---:|---:|---:|")
        print("\n".join(rows))
    finally:
        await memory.aclose()


if __name__ == "__main__":
    asyncio.run(main())
