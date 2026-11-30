import socket
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "tests")]

import dotenv  # noqa: E402

dotenv.load_dotenv = lambda *a, **k: False  # A developer's real .env.local never reaches the tests.

from fake_cortexdb import Fake  # noqa: E402


class Served:
    """A FastAPI app on a loopback port, in a thread."""

    def __init__(self, app):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 5
        while not self.server.started and time.time() < deadline:
            time.sleep(0.01)
        self.url = f"http://127.0.0.1:{self.port}"

    def close(self):
        self.server.should_exit = True
        self.thread.join(5)


@pytest.fixture
def serve():
    running = []

    def start(app):
        running.append(Served(app))
        return running[-1]

    yield start
    for served in running:
        served.close()


@pytest.fixture
def cortex(serve, monkeypatch):
    fake = Fake()
    served = serve(fake.app)
    for key, value in {
        "AGORA_APP_ID": "0123456789abcdef0123456789abcdef",
        "AGORA_APP_CERTIFICATE": "fedcba9876543210fedcba9876543210",
        "CUSTOM_LLM_URL": "https://example.test/llm/chat/completions",
        "CALL_TOKEN_SECRET": "unit-test-0123456789abcdef0123456789",
        "CORTEXDB_URL": served.url,
        "CORTEXDB_SCOPE_ROOT": "org:test",
        "RECIPE_MODE": "both",
        "LLM_API_KEY": "",
        "RECALL_TIMEOUT_MS": "1500",
        "START_TIMEOUT_MS": "1500",
    }.items():
        monkeypatch.setenv(key, value)
    return fake


@pytest.fixture
def running(cortex):
    """Start the whole recipe app; call the result after any env change."""
    from fastapi.testclient import TestClient

    from server import create_app

    open_clients = []

    def start():
        client = TestClient(create_app())
        client.__enter__()
        open_clients.append(client)
        return client

    yield start
    for client in open_clients:
        client.__exit__(None, None, None)
