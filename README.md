# CortexDB recipes for Agora Conversational AI

Two recipes that plug [CortexDB](https://cortexdb.ai) into an Agora voice agent through Agora's custom
LLM endpoint. One server runs either or both.

| Recipe | What the agent can do | `RECIPE_MODE` |
|---|---|---|
| [Caller memory](recipes/caller-memory/README.md) | Know a returning caller, and recall what they said on any earlier call | `memory` |
| [Live knowledge](recipes/live-knowledge/README.md) | Answer from company policies and FAQs, looked up fresh on every turn | `knowledge` |
| Both | Both lookups at the same time, in the time of one | `both` (default) |

```mermaid
sequenceDiagram
    participant C as Caller
    participant A as Agora
    participant S as This server (/llm)
    participant D as CortexDB
    participant M as Your LLM
    C->>A: speech
    A->>S: text, with the call token
    par caller memory
        S->>D: voice recall, caller scope
    and company knowledge
        S->>D: voice recall, knowledge scope
    end
    S-)D: save the turn, in the background
    S->>M: prompt plus what was found
    M-->>S: token stream
    S-->>A: token stream
    A-->>C: speech
```

## Why it is built this way

- **No end-of-call step.** Turns are saved while the call runs, so a dropped call or an idle timeout
  does not lose what was said.
- **Word for word.** What is stored is what was said, not a summary that loses detail each time.
- **What the caller heard.** When a caller talks over the agent, Agora reports the part that was
  spoken. That part is stored, not the sentence the caller never heard.
- **A small prompt.** Each turn gets a few hundred tokens of the most relevant context, not the history.
- **Memory never blocks a call.** Each lookup has a deadline. Past it, or on any error, the agent
  answers without that lookup.
- **Callers stay apart.** The caller comes from a signed token that Agora passes back as the LLM key,
  never from the request. Each caller has a scope of their own.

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

Then in `server/.env.local`:

```bash
CUSTOM_LLM_URL=https://<your-tunnel>/llm/chat/completions
CALL_TOKEN_SECRET=<openssl rand -hex 32>
CORTEXDB_URL=http://<your-cortexdb-host>:3141
CORTEXDB_TOKEN=<a token for that server>
CORTEXDB_ACTOR=service:voice-agent
CORTEXDB_SCOPE_ROOT=org:<your-company>/app:voice
RECIPE_MODE=both
LLM_API_KEY=<any OpenAI-compatible key; leave empty to hear what was retrieved>
```

```bash
server/venv/bin/python server/scripts/seed_knowledge.py   # loads 40 made-up FAQ entries
bun run dev
```

Open http://localhost:3000, type a name, start, and ask "Is there a foreign transaction fee?" Tell the
agent something about yourself, hang up, and call again with the same name. The CortexDB panel shows
what each turn looked up and how long it took.

The recipe asks the server what it offers. In voice mode it opens a call session, so the caller's
memories are held in memory for the call. Without voice mode it uses voice recall alone, and on a
server before 0.16 it uses standard recall. Both work, more slowly than the table above.

## Settings

| Variable | Default | |
|---|---|---|
| `AGORA_APP_ID`, `AGORA_APP_CERTIFICATE` | required | Agora Console |
| `CUSTOM_LLM_URL` | required | Public URL of `/llm/chat/completions`. Agora's cloud calls it. |
| `CALL_TOKEN_SECRET` | required | Signs the call token. 32 characters or more. |
| `CALLER_ID_SECRET` | `CALL_TOKEN_SECRET` | Hashes caller names into scopes. Set it once and keep it: a new value means new, empty scopes. |
| `CORTEXDB_URL`, `CORTEXDB_SCOPE_ROOT` | required | Your server, and the scope everything is stored under |
| `CORTEXDB_TOKEN`, `CORTEXDB_ACTOR` | none, `user:local` | Credentials for that server |
| `RECIPE_MODE` | `both` | `memory`, `knowledge` or `both` |
| `KNOWLEDGE_NAME` | `northstar-card` | Which knowledge scope to read |
| `RECALL_TIMEOUT_MS` | `250` | Most a turn waits for lookups |
| `START_TIMEOUT_MS` | `800` | Most a call start waits for the brief |
| `CONTEXT_TOKENS` | `600` | Budget for each lookup |
| `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL` | OpenAI, empty, `gpt-4o-mini` | Any OpenAI-compatible model |
| `AGENT_INSTRUCTIONS`, `AGENT_GREETING`, `AGENT_WELCOME_BACK` | built in | What the agent says and how |

## Before production

- **Verify who is calling.** The demo trusts a typed name, so anyone who types it gets those memories.
  Pass `userKey` from your own login or a verified phone number.
- **Protect `/startAgent`.** The tunnel makes the whole demo server public. Put your own
  authentication in front of it and expose only `/llm` to Agora.
- **Live calls are tracked in one process.** To run several, route a call's requests to the process that
  started it. Otherwise lookups still work, but the brief is missing from the prompt.
- **Tell callers, and let them delete.** Card and Social Security numbers are masked before writing.
  Other personal data is not. Erase a caller with the
  [erasures API](https://cortexdb.ai/docs/api-reference/erasures) on their scope.
- **Your data stays with you.** Saved turns and memories sit on your CortexDB server. In voice mode
  the embedding model runs inside it, so no memory text leaves to be embedded. The text the model needs
  goes to the model you choose.
- **Keep CortexDB close.** Same host or same zone as this server.

## What has been tested

Automated tests cover the turn, the call and the scripts, through the real CortexDB SDK. Caller memory and
knowledge lookups have also been run against a live CortexDB server on the standard path, without a model.
Not yet run: a full voice call on Agora, and voice mode with call sessions on a live server, which the tests
cover against a stub. The speed table is CortexDB's own benchmark, not a measurement of this recipe.

## Develop

```bash
cd server && venv/bin/pip install -r requirements-dev.txt && venv/bin/pytest -q
bun run verify
```

Tests use the real CortexDB SDK over HTTP against a stub (`server/tests/fake_cortexdb.py`). The stub's
timings mean nothing.

Scopes: each caller is `<root>/user:<hash>` and knowledge is `<root>/project:<name>`.

MIT licensed. The web app and the server's shape come from Agora's recipes, see [NOTICE](NOTICE).
