# Live knowledge for Agora voice agents, with CortexDB

Your agent answers from company policies, prices and FAQs, looked up fresh on every turn and fast enough
to sit inside a live call. Nothing about the caller is read or stored.

> "Is there a fee if I use it abroad?" The agent looks it up and answers, in the same breath.

**Pipeline:** Deepgram speech-to-text, then this endpoint (CortexDB plus any OpenAI-compatible model),
then MiniMax text-to-speech. Speech stays managed by Agora.

## What you get

- **One lookup a turn**, by meaning and by exact words together, so "use it abroad" finds the foreign
  transaction fee and "lounge" finds the lounge.
- **A small prompt**: the few entries that matter, within a token budget, not the whole handbook.
- **Live updates**: write a new policy and the next turn can use it. There is no index to rebuild.
- **No separate search stack**: vector search, keyword search and ranking are one call.

## Speed

This is the recipe for plain retrieval: the two 100,000-document rows.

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
RECIPE_MODE=knowledge
LLM_API_KEY=<any OpenAI-compatible key; leave empty to hear what was retrieved>
```

```bash
server/venv/bin/python server/scripts/seed_knowledge.py
bun run dev
```

The seed is 40 entries for Northstar Card, a company made up for this recipe. Open
http://localhost:3000, start without a name, and ask:

- "Will checking if I qualify hurt my credit score?"
- "What does it cost to use the card in Spain?"
- "How long do I have to decide?"

The recipe asks the server what it offers. In voice mode it opens a call session, so the caller's
memories are held in memory for the call. Without voice mode it uses voice recall alone, and on a
server before 0.16 it uses standard recall. Both work, more slowly than the table above. Name the knowledge scope in `CORTEX_VOICE_PINNED_SCOPES` to have it loaded at start and kept
in memory, which is the setup measured above.

## How it works

Every turn is one recall on the voice path, and that is the whole retrieval layer.

```python
pack = await client.recall(f"{root}/project:northstar-card", query=what_they_said,
                           profile="voice", budgets={"max_tokens": 600})
context = pack["context_block"]
```

The voice path skips query rewriting, reranking and graph lookups, which a live turn cannot wait for, and
keeps vector and keyword search. The result goes on the newest user message, marked as reference data,
and the model's stream goes straight back to Agora. Past the deadline (`RECALL_TIMEOUT_MS`), or on any
error, the agent answers without it.

Loading knowledge is one batch, safe to repeat because each entry has its own key:

```python
client.experience_bulk(scope, [{"text": ..., "idempotency_key": "knowledge-ns-001"}, ...], wait="indexed")
```

| File | |
|---|---|
| `server/src/llm.py` | The endpoint Agora calls |
| `server/src/memory.py` | The recall, with its deadline |
| `server/src/prompt.py` | What the model sees |
| `server/scripts/seed_knowledge.py` | Loads a `.jsonl` of `id`, `title`, `text` |
| `server/scripts/bench.py` | Times your own server |

## Make it yours

- **Your content:** `python server/scripts/seed_knowledge.py my_policies.jsonl`, with `KNOWLEDGE_NAME`
  set to a name of your own. Keep entries short, one fact each: the agent will say them out loud.
- **One scope per company or campaign**, so one agent never answers from another's policies.
- **Good fits:** qualification and intake calls, support lines, booking, product questions.
- **Know the caller too:** use `RECIPE_MODE=both` with the [caller memory](../caller-memory/README.md)
  recipe. The two lookups run at the same time.

## Troubleshooting

| Problem | Fix |
|---|---|
| "I do not have that information" | Run the seed script, and check `KNOWLEDGE_NAME` and `CORTEXDB_SCOPE_ROOT` match |
| The agent greets but never answers | `CUSTOM_LLM_URL` must be public and end in `/llm/chat/completions` |
| `cortexdb recall failed: TimeoutError` | The server is far away: raise `RECALL_TIMEOUT_MS`, or move closer |
| `UNREGISTERED_SCOPE_TYPE` | Your scope root uses a type the server does not allow. `org`, `app`, `team`, `user` and `project` work by default |
