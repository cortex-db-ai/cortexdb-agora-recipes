import asyncio
import json
import sys
from pathlib import Path

import bench
import seed_knowledge
from calls import Call

DATA = Path(__file__).resolve().parents[1] / "data" / "northstar_card.jsonl"


def test_config_and_health(running, cortex):
    client = running()
    data = client.get("/get_config?uid=4321&channel=c").json()["data"]
    assert data["uid"] == "4321" and data["channel_name"] == "c" and data["token"]
    assert client.get("/health").json() == {"status": "ok", "mode": "both"}
    assert client.post("/startAgent", json={"channelName": " ", "rtcUid": 1, "userUid": 2}).status_code == 400


def test_panel_needs_its_own_key(running, cortex):
    client = running()
    calls = client.app.state.calls
    call = calls.open(Call("call_1", None))
    calls.bind("agent_1", call)
    assert client.get("/memory/agent_1").status_code == 404
    assert client.get("/memory/agent_1", headers={"X-Panel-Key": "wrong"}).status_code == 404
    reply = client.get("/memory/agent_1", headers={"X-Panel-Key": call.panel_key})
    assert reply.json()["data"]["turns"] == []


def test_errors_do_not_leak(running, cortex, monkeypatch):
    client = running()

    async def fails(*args):
        raise RuntimeError("secret detail")

    client.app.state.agent.start = fails
    reply = client.post("/startAgent", json={"channelName": "c", "rtcUid": 1, "userUid": 2})
    assert reply.status_code == 500 and "secret detail" not in reply.text


def test_knowledge_file():
    rows = [json.loads(line) for line in DATA.read_text().splitlines()]
    assert len({row["id"] for row in rows}) == len(rows) == 40
    items = seed_knowledge.load(DATA)
    assert len({item["idempotency_key"] for item in items}) == 40
    assert all(len(item["text"]) < 300 for item in items)


def test_percentiles():
    assert [bench.percentile(list(range(1, 101)), p) for p in (50, 95, 99)] == [50, 95, 99]
    assert bench.percentile([7.0], 99) == 7.0


def test_seed_script_twice(cortex, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["seed_knowledge.py"])
    seed_knowledge.main()
    seed_knowledge.main()
    stored = cortex.memories["org:test/knowledge:northstar-card"]
    assert len(stored) == 40 and "40 items" in capsys.readouterr().out


def test_bench_labels_its_numbers(cortex, monkeypatch, capsys):
    monkeypatch.setenv("CORTEXDB_TOKEN", "do-not-print-me")
    monkeypatch.setattr(sys, "argv", ["bench.py", "--n", "3", "--warm", "1", "--fill", "5"])
    asyncio.run(bench.main())
    out = capsys.readouterr().out
    assert "127.0.0.1" in out and "Call sessions: yes" in out and out.count(" ms |") == 12
    assert "do-not-print-me" not in out


def test_bench_reports_no_number_when_requests_fail(cortex, monkeypatch, capsys):
    cortex.recall_status = 500
    monkeypatch.setattr(sys, "argv", ["bench.py", "--n", "3", "--warm", "0"])
    asyncio.run(bench.main())
    assert "not reported: 3 of 3 failed" in capsys.readouterr().out
