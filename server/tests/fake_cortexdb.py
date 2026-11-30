"""The few CortexDB routes the recipe uses, for tests only. Not a memory engine: its timings mean nothing."""

import asyncio

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


ALLOWED = set("org dept team app user agent service ws project global system debug temp source".split())


class Fake:
    def __init__(self):
        self.capabilities = ["recall_profile_voice_v1", "voice_sessions_v1"]
        self.memories = {}
        self.recalls, self.starts, self.ends, self.writes = [], [], [], []
        self.keys = set()
        self.recall_status = self.write_status = self.start_status = 200
        self.delay = 0.0
        self.old = False  # A server before 0.16: no `profile` on recall.
        self.version_status = 200
        self.active = self.peak = 0
        self.app = self._app()

    def _app(self):
        app = FastAPI()

        def error(status, code):
            return JSONResponse({"error_code": code, "message": code, "retriable": False, "request_id": "r"}, status)

        @app.get("/v1/admin/version")
        async def version():
            if self.version_status != 200:
                return error(self.version_status, "POLICY_DENIED")
            return {"version": "test", "capabilities": self.capabilities}

        @app.get("/v1/admin/health")
        async def health():
            return {"status": "healthy"}

        @app.post("/v1/sessions")
        async def start(request: Request):
            body = await request.json()
            self.starts.append(body)
            if self.start_status == 409 or "voice_sessions_v1" not in self.capabilities:
                return error(409, "VOICE_SESSIONS_DISABLED")
            if self.start_status != 200:
                return error(self.start_status, "INTERNAL")
            texts = self.memories.get(body["scope"], [])
            return JSONResponse(
                {
                    "session": body["session"],
                    "scope": body["scope"],
                    "working_set": {"state": "ready", "pinned": False},
                    "brief": {
                        "no_prior_history": not texts,
                        "prior_sessions": len(texts),
                        "last_session_at": "2026-11-10T14:02:11Z" if texts else None,
                        "context_block": "\n".join(texts),
                        "items": [],
                        "current_values": [],
                        "partial": False,
                    },
                    "warnings": [],
                },
                201,
            )

        @app.post("/v1/sessions/{session}/end")
        async def end(session: str, scope: str):
            self.ends.append((scope, session))
            return JSONResponse(None, 204)

        @app.post("/v1/recall")
        async def recall(request: Request):
            body = await request.json()
            if self.old and "profile" in body:
                return JSONResponse(
                    {
                        "error_code": "INVALID_BODY",
                        "message": "unknown field `profile`, expected one of `scope`",
                        "retriable": False,
                        "request_id": "r",
                    },
                    422,
                )
            self.recalls.append(body)
            self.active += 1
            self.peak = max(self.peak, self.active)
            await asyncio.sleep(self.delay)
            self.active -= 1
            if self.recall_status != 200:
                return error(self.recall_status, "RECALL_OVERLOADED" if self.recall_status == 429 else "INTERNAL")
            texts = self.memories.get(body["scope"], [])
            events = [{"id": f"evt_{i}", "content": {"kind": "message", "text": t}} for i, t in enumerate(texts)]
            return {
                "pack_id": "p",
                "context_block": "\n".join(f"[2026-11-10 14:02 UTC] [user] {t}" for t in texts),
                "layers": {"events": events},
            }

        @app.get("/v1/sessions/{session}")
        async def get(session: str, scope: str):
            return {"session": session, "scope": scope, "working_set": {"state": "ready", "pinned": False}}

        @app.post("/v1/experience/bulk")
        async def bulk(request: Request, wait: str = ""):
            items = (await request.json())["items"]
            if any(not {p.split(":")[0] for p in i["scope"].split("/")} <= ALLOWED for i in items):
                return error(422, "UNREGISTERED_SCOPE_TYPE")
            for item in items:
                if item["idempotency_key"] not in self.keys:
                    self.keys.add(item["idempotency_key"])
                    self.memories.setdefault(item["scope"], []).append(item["content"]["text"])
            return {"batch_id": "b", "accepted": len(items), "event_ids": [], "results": []}

        @app.post("/v1/experience")
        async def experience(request: Request, wait: str = ""):
            body = await request.json()
            if self.write_status != 200:
                return error(self.write_status, "INTERNAL")
            if not {part.split(":")[0] for part in body["scope"].split("/")} <= ALLOWED:
                return error(422, "UNREGISTERED_SCOPE_TYPE")
            if body["idempotency_key"] not in self.keys:
                self.keys.add(body["idempotency_key"])
                self.writes.append({**body, "wait": wait})
            return JSONResponse({"event_id": "evt_1", "status": "captured"}, 202)

        return app
