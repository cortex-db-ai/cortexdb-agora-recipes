"""The server with a stand-in agent and no CortexDB, for the web proxy smoke check."""

import os
import sys
from pathlib import Path

import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.setdefault("CALL_TOKEN_SECRET", "smoke-check-only-0123456789abcdef0123")
os.environ.setdefault("CORTEXDB_URL", "http://127.0.0.1:9")
os.environ.setdefault("CORTEXDB_SCOPE_ROOT", "org:smoke")


class FakeAgent:
    async def start(self, channel_name, agent_uid, user_uid, user_key=None, output_audio_codec=None):
        if not channel_name or agent_uid <= 0 or user_uid <= 0:
            raise ValueError("channelName, rtcUid and userUid are required")
        return {"agent_id": f"fake-agent-{agent_uid}", "channel_name": channel_name, "status": "started"}

    async def stop(self, agent_id):
        if not agent_id:
            raise ValueError("agentId is required")


if __name__ == "__main__":
    from server import create_app

    uvicorn.run(create_app(agent=FakeAgent()), host="127.0.0.1", port=int(os.getenv("PORT", "8000")))
