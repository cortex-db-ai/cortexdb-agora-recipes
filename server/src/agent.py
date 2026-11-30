"""Start and stop the Agora agent around one CortexDB call."""

from __future__ import annotations

import asyncio
import logging
import os
import uuid
from typing import Any, Dict, Optional

from agora_agent import Area, AsyncAgora
from agora_agent.agentkit import Agent as AgoraAgent
from agora_agent.agentkit.vendors import CustomLLM, DeepgramSTT, MiniMaxTTS

from call_token import mint
from calls import Call, Calls, history_messages
from memory import Memory
from settings import Settings

logger = logging.getLogger("uvicorn.error")


class Agent:
    def __init__(self, settings: Settings, memory: Memory, calls: Calls) -> None:
        self.settings, self.memory, self.calls = settings, memory, calls
        self.app_id = os.getenv("AGORA_APP_ID")
        self.app_certificate = os.getenv("AGORA_APP_CERTIFICATE")
        # Agora's cloud calls this URL, so it must be public: a tunnel in local development.
        self.llm_url = os.getenv("CUSTOM_LLM_URL")
        if not self.app_id or not self.app_certificate:
            raise ValueError("AGORA_APP_ID and AGORA_APP_CERTIFICATE are required")
        if not self.llm_url:
            raise ValueError("CUSTOM_LLM_URL is required, for example https://<tunnel>/llm/chat/completions")
        self.client = AsyncAgora(area=Area.US, app_id=self.app_id, app_certificate=self.app_certificate)
        self._sessions: Dict[str, Any] = {}

    async def start(
        self,
        channel_name: str,
        agent_uid: int,
        user_uid: int,
        user_key: Optional[str] = None,
        output_audio_codec: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not channel_name.strip() or agent_uid <= 0 or user_uid <= 0:
            raise ValueError("channelName, rtcUid and userUid are required")
        settings = self.settings
        call = Call(call_id=f"call_{uuid.uuid4().hex}", scope=settings.caller_scope(user_key))
        if call.scope:
            call.brief = await self.memory.start_call(call.scope, call.call_id)
        self.calls.open(call)
        greeting = settings.welcome_back if call.brief.known else settings.greeting

        session = self._session(call, greeting, channel_name, agent_uid, user_uid, output_audio_codec)
        agent_id = await session.start()
        self._sessions[agent_id] = session
        self.calls.bind(agent_id, call)
        return {
            "agent_id": agent_id,
            "channel_name": channel_name,
            "status": "started",
            "panel_key": call.panel_key,
        }

    def _session(
        self, call: Call, greeting: str, channel: str, agent_uid: int, user_uid: int, codec: Optional[str]
    ) -> Any:
        llm = CustomLLM(
            base_url=self.llm_url,
            # The whole trick: the "API key" is a signed token that says whose call this is.
            api_key=mint(self.settings.call_secret, call.call_id, call.scope),
            model="cortexdb-recipe",
            greeting_message=greeting,
            failure_message="Please wait a moment.",
            max_history=20,
        )
        parameters: Dict[str, Any] = {
            "audio_scenario": "chorus",
            "data_channel": "rtm",
            "enable_error_message": True,
            "enable_metrics": True,
        }
        if codec and codec.strip():
            parameters["output_audio_codec"] = codec.strip()
        agent = (
            AgoraAgent(
                client=self.client,
                instructions=self.settings.instructions,
                greeting=greeting,
                failure_message="Please wait a moment.",
                max_history=20,
                turn_detection={
                    "config": {
                        "speech_threshold": 0.5,
                        "start_of_speech": {
                            "mode": "vad",
                            "vad_config": {"interrupt_duration_ms": 160, "prefix_padding_ms": 300},
                        },
                        "end_of_speech": {"mode": "vad", "vad_config": {"silence_duration_ms": 480}},
                    }
                },
                advanced_features={"enable_rtm": True},
                parameters=parameters,
            )
            .with_stt(DeepgramSTT(model="nova-3", language="en"))
            .with_llm(llm)
            .with_tts(MiniMaxTTS(model="speech_2_6_turbo", voice_id="English_captivating_female1"))
        )
        return agent.create_async_session(
            channel=channel,
            agent_uid=str(agent_uid),
            remote_uids=[str(user_uid)],
            enable_string_uid=False,
            idle_timeout=30,
            expires_in=3600,
        )

    async def stop(self, agent_id: str) -> None:
        if not agent_id.strip():
            raise ValueError("agentId is required")
        session, call = self._sessions.pop(agent_id, None), self.calls.by_agent(agent_id)
        history = None
        try:
            if session:
                # Only a running agent has history, so read it before stopping.
                history = await _quietly("history", session.get_history(), 2)
                try:
                    await session.stop()
                    return
                except Exception as error:
                    logger.warning("session stop failed, stopping by id: %s", type(error).__name__)
            await self.client.stop_agent(agent_id)
        finally:
            if call:
                await _quietly("save", self.calls.save(call, history_messages(history)), 4)
                if call.scope and call.brief.session:
                    await self.memory.end_call(call.scope, call.call_id)
                self.calls.close(agent_id, call)


async def _quietly(step: str, work: Any, seconds: float) -> Any:
    try:
        return await asyncio.wait_for(work, seconds)
    except Exception as error:
        logger.warning("%s failed while ending the call: %s", step, type(error).__name__)
        return None
