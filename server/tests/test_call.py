import asyncio

import pytest

from agent import Agent
from call_token import verify
from calls import Calls
from memory import Memory
from settings import Settings


class Session:
    def __init__(self, history=None, stop_fails=False):
        self.history, self.stop_fails, self.steps = history, stop_fails, []

    async def start(self):
        return "agent_1"

    async def get_history(self):
        self.steps.append("history")
        if self.history is None:
            raise RuntimeError("no history")
        return self.history

    async def stop(self):
        self.steps.append("stop")
        if self.stop_fails:
            raise RuntimeError("gone")


def on_a_call(work, session=None):
    async def main():
        settings = Settings.from_env()
        memory = Memory(settings)
        await memory.warm()
        calls = Calls(memory)
        agent = Agent(settings, memory, calls)
        built = {}
        real = agent._session

        def build(call, greeting, *rest):
            built.update(call=call, greeting=greeting, agora=real(call, greeting, *rest))
            return session or Session()

        agent._session = build
        try:
            return await work(agent, calls, built)
        finally:
            await memory.aclose()

    return asyncio.run(main())


def scope(who):
    return Settings.from_env().caller_scope(who)


async def start(agent, who):
    return await agent.start("channel", 10, 20, who)


def test_known_caller_is_welcomed_back(cortex):
    cortex.memories[scope("ada")] = ["Asked about a refund"]

    async def work(agent, calls, built):
        result = await start(agent, "Ada")
        assert built["greeting"].startswith("Welcome back")
        assert calls.by_agent(result["agent_id"]).brief.text == "Asked about a refund"
        assert built["call"].brief.session

    on_a_call(work)
    assert cortex.starts[0]["scope"] == scope("ada")
    assert cortex.starts[0]["brief"]["max_tokens"] == 400


def test_new_caller_is_not(cortex):
    async def work(agent, calls, built):
        await start(agent, "Ada")
        assert not built["greeting"].startswith("Welcome back")

    on_a_call(work)


@pytest.mark.parametrize("fault", ["status", "409", "cloud"])
def test_call_starts_whatever_the_server_offers(cortex, fault):
    cortex.memories[scope("ada")] = ["Asked about a refund"]
    if fault == "status":
        cortex.start_status = 500
    elif fault == "409":
        cortex.start_status = 409
    else:
        cortex.capabilities = ["recall_profile_voice_v1"]

    async def work(agent, calls, built):
        await start(agent, "Ada")
        return built["call"].brief

    brief = on_a_call(work)
    assert not brief.session
    if fault == "status":
        assert brief.known is None and brief.text == "", "unknown is not the same as new"
    else:
        assert brief.known and "refund" in brief.text, "the brief is a voice recall instead"
        assert cortex.recalls[0]["profile"] == "voice" and "session" not in cortex.recalls[0]


def test_slow_memory_does_not_hold_the_call(cortex, monkeypatch):
    monkeypatch.setenv("START_TIMEOUT_MS", "100")
    cortex.capabilities = ["recall_profile_voice_v1"]
    cortex.delay = 2

    async def work(agent, calls, built):
        loop = asyncio.get_running_loop()
        began = loop.time()
        await start(agent, "Ada")
        assert loop.time() - began < 1

    on_a_call(work)


def test_agora_gets_a_custom_llm_with_the_call_token(cortex):
    async def work(agent, calls, built):
        await start(agent, "Ada")
        return built["call"], built["agora"]

    call, agora = on_a_call(work)
    config = agora._agent.llm if hasattr(agora._agent, "llm") else agora._agent._llm
    claims = verify(Settings.from_env().call_secret, config["api_key"])
    assert (claims.call_id, claims.scope) == (call.call_id, scope("ada"))
    assert config["url"] == "https://example.test/llm/chat/completions"
    assert config["vendor"] == "custom", "so Agora sends turn ids and interruption details"


def test_end_of_call_saves_what_is_left(cortex):
    history = {
        "contents": [
            {"role": "assistant", "content": "Welcome back.", "metadata": {"source": "greeting"}},
            {"role": "user", "content": "thanks, bye"},
            {"role": "assistant", "content": "Goodbye Ada."},
        ]
    }
    session = Session(history)

    async def work(agent, calls, built):
        result = await start(agent, "Ada")
        await calls.save(built["call"], [{"role": "user", "content": "thanks, bye", "turn_id": 4}])
        await agent.stop(result["agent_id"])
        assert calls.by_agent(result["agent_id"]) is None

    on_a_call(work, session)
    assert session.steps == ["history", "stop"]
    assert [w["content"]["text"] for w in cortex.writes] == ["thanks, bye", "Goodbye Ada."]
    assert len(cortex.ends) == 1


def test_stop_survives_every_failure(cortex):
    stopped = []

    async def work(agent, calls, built):
        async def stop_agent(agent_id):
            stopped.append(agent_id)

        agent.client.stop_agent = stop_agent
        result = await start(agent, "Ada")
        cortex.write_status = 500
        await agent.stop(result["agent_id"])

    on_a_call(work, Session(None, stop_fails=True))
    assert stopped == ["agent_1"]


def test_server_before_voice_recall_still_works(cortex):
    cortex.old, cortex.capabilities = True, []
    cortex.memories[scope("ada")] = ["Asked about a refund"]

    async def work(agent, calls, built):
        await start(agent, "Ada")
        found = await agent.memory.recall(scope("ada"), "refund", built["call"].call_id)
        return built["call"].brief, found

    brief, found = on_a_call(work)
    assert brief.known and "refund" in found.text and not found.error
    assert all(r["view"] == "granular" and "session" not in r for r in cortex.recalls)


def test_server_behind_a_proxy_that_hides_its_version(cortex):
    """The recipe finds out from the first recall, once."""
    cortex.version_status, cortex.old = 403, True

    async def work(agent, calls, built):
        await start(agent, "Ada")
        assert agent.memory.sessions is False and agent.memory.voice is False

    on_a_call(work)
    assert len(cortex.recalls) == 1 and not cortex.starts
