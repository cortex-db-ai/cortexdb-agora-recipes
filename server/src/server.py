"""One FastAPI server: Agora tokens, agent lifecycle, the custom LLM endpoint, the demo panel."""

from __future__ import annotations

import hmac
import logging
import os
import random
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

_server_dir = Path(__file__).resolve().parent.parent
load_dotenv(_server_dir / ".env.local", override=True)

from agora_agent.agentkit.token import generate_convo_ai_token  # noqa: E402

from agent import Agent  # noqa: E402
from calls import Calls  # noqa: E402
from llm import build_router  # noqa: E402
from memory import Memory  # noqa: E402
from settings import Settings  # noqa: E402

logger = logging.getLogger("uvicorn.error")


class StartRequest(BaseModel):
    channelName: str
    rtcUid: int
    userUid: int
    userKey: Optional[str] = None
    parameters: Optional[Dict[str, Any]] = None


class StopRequest(BaseModel):
    agentId: str


def create_app(
    settings: Optional[Settings] = None, memory: Optional[Memory] = None, agent: Optional[Any] = None
) -> FastAPI:
    settings = settings or Settings.from_env()
    memory = memory or Memory(settings)
    calls = Calls(memory)
    http = httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5))
    agent = agent or Agent(settings, memory, calls)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        await memory.warm()
        yield
        await calls.drain()
        await http.aclose()
        await memory.aclose()

    # No CORS: the browser only talks to the Next.js app, which forwards /api/* here.
    app = FastAPI(title="CortexDB recipes for Agora", version="1.0.0", lifespan=lifespan)
    app.state.agent, app.state.calls = agent, calls

    @app.get("/health")
    async def health():
        return {"status": "ok", "mode": settings.mode}

    @app.get("/get_config")
    async def get_config(channel: Optional[str] = None, uid: Optional[int] = None):
        user_uid = uid if uid and uid > 0 else random.randint(1000, 9999999)
        channel_name = channel or f"cortexdb-{int(time.time())}-{random.randint(1000, 9999)}"
        app_id = os.environ["AGORA_APP_ID"]
        token = generate_convo_ai_token(
            app_id=app_id,
            app_certificate=os.environ["AGORA_APP_CERTIFICATE"],
            channel_name=channel_name,
            uid=user_uid,
            token_expire=3600,
        )
        return _ok(
            {
                "app_id": app_id,
                "token": token,
                "uid": str(user_uid),
                "channel_name": channel_name,
                "agent_uid": str(random.randint(10000000, 99999999)),
            }
        )

    @app.post("/startAgent")
    async def start_agent(body: StartRequest):
        codec = (body.parameters or {}).get("output_audio_codec")
        return _ok(await _run(agent.start(body.channelName, body.rtcUid, body.userUid, body.userKey, codec)))

    @app.post("/stopAgent")
    async def stop_agent(body: StopRequest):
        await _run(agent.stop(body.agentId))
        return {"code": 0, "msg": "success"}

    @app.get("/memory/{agent_id}")
    async def memory_panel(agent_id: str, x_panel_key: str = Header(default="")):
        call = calls.by_agent(agent_id)
        if not call or not hmac.compare_digest(x_panel_key.encode(), call.panel_key.encode()):
            raise HTTPException(404, "No such call")
        return _ok(
            {
                "mode": settings.mode,
                "known": call.brief.known,
                "last_call_at": call.brief.last_call_at,
                "in_memory": call.brief.session,
                "turns": call.turns,
            }
        )

    app.include_router(build_router(settings, memory, calls, http), prefix="/llm")
    return app


def _ok(data: Any) -> Dict[str, Any]:
    return {"code": 0, "msg": "success", "data": data}


async def _run(work: Any) -> Any:
    try:
        return await work
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    except Exception as error:
        logger.exception("request failed")
        raise HTTPException(500, "The agent request failed. See the server log.") from error


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(create_app(), host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
