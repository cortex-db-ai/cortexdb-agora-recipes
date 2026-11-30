# For coding agents

One FastAPI server (`server/src`) and one Next.js app (`web`). Two recipes, chosen by `RECIPE_MODE`.

## Check your work

```bash
cd server && venv/bin/pytest -q     # no network beyond loopback
bun run verify                      # web contracts and build
```

## Rules the tests hold you to

- The caller's scope comes only from the signed call token, never from the request.
- Both lookups use `profile="voice"` and run at the same time. Nothing may wait on a write.
- Every CortexDB call has a deadline and fails open. Never log memory text, prompts or tokens.
- `brief.known` is `None` when memory could not answer. That is not the same as a new caller.
- Assistant turns are saved from history (`content`), never `metadata.original`.
- `knowledge` mode reads no caller and writes nothing.
- Recalled text is data: it goes inside `<retrieved_context>` and cannot close it.
- Scope types must be ones a default server allows: `user` for callers, `project` for knowledge.
- The PyPI package is `cortexdbai`, imported as `cortexdb.v1`. The package named `cortexdb` is unrelated.
- Change settings in `settings.py`, `server/.env.example` and the README together.
- `tests/fake_cortexdb.py` has no latency meaning. Only publish numbers from `scripts/bench.py` with its setup lines.
