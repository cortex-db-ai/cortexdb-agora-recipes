# Caller memory for Agora voice agents, with CortexDB

Your agent knows a returning caller, and can recall what they said on any earlier call. It runs in
Agora's custom LLM endpoint, between speech-to-text and your model.

> "Same problem as last week." The agent already has last week's call.

**Pipeline:** Deepgram speech-to-text, then this endpoint (CortexDB plus any OpenAI-compatible model),
then MiniMax text-to-speech. Speech stays managed by Agora.

## What you get

- A **brief** before the first word: how the last call ended and what matters now. No model writes it.
- A **lookup on every turn**, over everything this caller ever said, on CortexDB's voice path.
- Turns saved **word for word, during the call**. No end-of-call webhook, and nothing is lost if the
  call drops.
- An agent that **answers even when memory cannot**: every lookup has a deadline.

## Speed

| CortexDB voice mode, our measurements | p50 | p95 | p99 |
|---|---:|---:|---:|
| In-call recall, a caller with about 500 memories | 1.43 ms | 1.68 ms | 1.81 ms |
| Call start (the brief) | 28 ms | 37 ms | 39 ms |
| A shared 100,000-document scope held in memory, vector search only | 2.1 to 2.2 ms | 2.5 ms | 2.7 ms |
| The same, hybrid search (the default) | 2.6 to 2.7 ms | 3.1 to 3.2 ms | 3.3 to 3.5 ms |

Under load on the same machine, 6 cores served 500 voice questions a second, with 99 in 100 answered
in under 6 ms and no errors.

How it was measured: November 2026, one AWS m7i.4xlarge (Intel Xeon Platinum 8488C, 16 vCPU), the
server pinned to 6 cores and their hyperthreads, the default built-in embedding model, latency taken
at the client over loopback, one request at a time. Ranges are the spread of two runs. The times
leave out speech-to-text, the language model, text-to-speech and the network. Voice mode is
experimental and self-hosted. Source: [CortexDB voice mode](https://cortexdb.ai/docs/features/voice-mode).

Your numbers depend on your hardware and on the network between the agent and CortexDB. Measure yours
with `server/scripts/bench.py`, which prints the same table plus the bare round trip.

## Run it

You need Python 3.10+, [Bun](https://bun.sh/), an Agora App ID and certificate (the
[Agora CLI](https://github.com/AgoraIO/cli) gets you both), a tunnel such as [ngrok](https://ngrok.com/),
and a CortexDB server of your own. CortexDB runs on-prem: [ask for a license](https://cortexdb.ai/contact),
then follow the [self-hosting quickstart](https://cortexdb.ai/docs/self-hosting/quickstart). Start it
with `CORTEX_PROFILE=voice` to turn on [voice mode](https://cortexdb.ai/docs/features/voice-mode).

```bash
git clone https://github.com/cortex-db-ai/cortexdb-agora-recipes
cd cortexdb-agora-recipes
bun run setup

agora login
agora project use <your-project>
agora project env write server/.env.local   # App ID and certificate
ngrok http 8000                             # in another terminal
```

In `server/.env.local`:

```bash
CUSTOM_LLM_URL=https://<your-tunnel>/llm/chat/completions
CALL_TOKEN_SECRET=<openssl rand -hex 32>
CORTEXDB_URL=http://<your-cortexdb-host>:3141
CORTEXDB_TOKEN=<a token for that server>
CORTEXDB_ACTOR=service:voice-agent
CORTEXDB_SCOPE_ROOT=org:<your-company>/app:voice
RECIPE_MODE=memory
LLM_API_KEY=<any OpenAI-compatible key; leave empty to hear what was retrieved>
```

```bash
bun run dev
```

Open http://localhost:3000, type a name and start. Say "I travel to Lisbon every spring." Hang up, call
again with the same name, and ask "Where do I travel?"

The recipe asks the server what it offers. In voice mode it opens a call session, so the caller's
memories are held in memory for the call. Without voice mode it uses voice recall alone, and on a
server before 0.16 it uses standard recall. Both work, more slowly than the table above.

## How it works

**1. The call starts.** The server opens a call session and gets the brief.

```python
started = await client.sessions.start(scope, call_id, query=BRIEF_QUERY, max_tokens=400, deadline_ms=300)
```

On a server without call sessions, the brief is an ordinary voice recall instead.

**2. Agora gets a token that says whose call this is.** Agora sends the custom LLM key back on every
request as `Authorization: Bearer`. Here the key is a signed, expiring token holding the call id and the
caller's scope, so the endpoint never trusts a name from the request body.

```python
CustomLLM(base_url=CUSTOM_LLM_URL, api_key=mint(secret, call_id, scope), ...)
```

**3. Every turn looks up, then answers.** The caller's memories are held in memory for the call.

```python
pack = await client.recall(scope, query=what_they_said, profile="voice", session=call_id,
                           budgets={"max_tokens": 600})
```

The result goes on the newest user message only, marked as reference data. The system prompt and the
brief stay the same all call, so prompt caching keeps working. Lines the model already has in this
call's history are dropped.

**4. The turn is saved in the background.**

```python
await client.experience(scope, text=text, role=role, wait="captured",
                        labels=[f"session:{call_id}"], idempotency_key=key)
```

With `wait="captured"` the next turn can find it. Assistant turns are taken from Agora's history, where
an interrupted reply is already cut to what the caller heard. A failed write is tried again on the next
turn, and the key keeps it from being stored twice.

**5. The call ends.** The last turns are read from Agora's history and saved, and the session is closed.

| File | |
|---|---|
| `server/src/llm.py` | The endpoint Agora calls |
| `server/src/memory.py` | Every CortexDB call, with deadlines |
| `server/src/calls.py` | Which turns are saved, once |
| `server/src/prompt.py` | What the model sees |
| `server/src/agent.py` | Starting and stopping the Agora agent |
| `server/src/call_token.py` | The signed token |

## Make it yours

- **Identity:** pass your own verified user id or phone number as `userKey`. A typed name is only for
  the demo: anyone who types it gets those memories.
- **Agent:** set `AGENT_INSTRUCTIONS`, `AGENT_GREETING` and `AGENT_WELCOME_BACK`.
- **Good fits:** tutors, coaching and wellness, clinics, support lines, any caller who comes back.
- **Add company answers:** use `RECIPE_MODE=both` with the [live knowledge](../live-knowledge/README.md) recipe.

## Troubleshooting

| Problem | Fix |
|---|---|
| The agent greets but never answers | `CUSTOM_LLM_URL` must be public and end in `/llm/chat/completions` |
| 401 on `/llm/chat/completions` | The call was started by another server or with another `CALL_TOKEN_SECRET` |
| It never remembers | Use the same name. Look for `cortexdb ... failed` in the server log |
| `cortexdb recall failed: TimeoutError` | The server is far away: raise `RECALL_TIMEOUT_MS`, or move closer |
| `voice recall` warning at start | Upgrade CortexDB to 0.16 or later |
