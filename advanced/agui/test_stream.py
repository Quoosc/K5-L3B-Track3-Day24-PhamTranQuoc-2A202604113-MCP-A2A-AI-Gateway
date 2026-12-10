import asyncio
import json
import shutil
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

from ag_ui.core import RunAgentInput
from starlette.testclient import TestClient

from .server import InvestigationApp, create_app

CASE_ID = "CASE_TEST"


class MockGateway:
    def __init__(self):
        self.calls = 0

    async def call(self, tool_name, *, case_id, **args):
        assert case_id == CASE_ID
        self.calls += 1
        if self.calls == 2:
            raise RuntimeError("503 service unavailable")
        domain, data = {
            "get_order": ("order", {"order_id": "order", "order_status": "canceled"}),
            "get_payments": ("payment", {"order_id": "order", "payments": [
                {"status": "captured", "payment_value": 19.75, "payment_reference": "pay"},
            ]}),
            "get_policy": ("policy", {"topic": "refund", "refund_line_entity": "order_id",
                                      "canceled_or_unavailable_after_payment": "Refund in full."}),
        }[tool_name]
        return {"domain": domain, "data": data, "evidence_ref": f"ev_test_{self.calls:024d}"}


def fixture_root(tmp_path, monkeypatch):
    (tmp_path / "inputs").mkdir()
    shutil.copytree(Path(__file__).resolve().parents[2] / "contracts", tmp_path / "contracts")
    (tmp_path / "case-set.json").write_text(json.dumps({
        "variant_id": "l3a", "case_set_version": "test",
        "case_ids": [CASE_ID, *(f"OTHER_{i:03d}" for i in range(99))],
    }), encoding="utf-8")
    for cid in json.loads((tmp_path / "case-set.json").read_text())["case_ids"]:
        (tmp_path / "inputs" / f"{cid}.json").write_text(json.dumps({
            "case_id": cid, "referenced_order_ids": ["order"], "customer_message": "Canceled",
        }), encoding="utf-8")
    monkeypatch.setenv("MCP_ENDPOINT", "http://127.0.0.1/test")
    monkeypatch.setenv("MCP_API_KEY", "sk-team-exampleFixtureOnly")
    return tmp_path


def payload(action, thread="thread", question=None):
    return {
        "threadId": thread, "runId": f"run-{action}",
        "forwardedProps": {"action": action, "case_id": CASE_ID}, "state": {},
        "tools": [], "context": [],
        "messages": [] if not question else [{"id": "user", "role": "user", "content": question}],
    }


def parse(sse):
    return [json.loads(line[6:]) for line in sse.splitlines() if line.startswith("data: ")]


def assert_envelope(events, terminal):
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] == terminal
    assert sum(e["type"] in {"RUN_FINISHED", "RUN_ERROR"} for e in events) == 1
    open_steps = set()
    tool_events = {}
    message_events = {}
    for e in events:
        if e["type"] == "STEP_STARTED":
            assert e["stepName"] not in open_steps
            open_steps.add(e["stepName"])
        if e["type"] == "STEP_FINISHED":
            open_steps.remove(e["stepName"])
        if "toolCallId" in e:
            tool_events.setdefault(e["toolCallId"], []).append(e["type"])
        if e["type"].startswith("TEXT_MESSAGE_"):
            message_events.setdefault(e["messageId"], []).append(e["type"])
    assert not open_steps
    for seen in tool_events.values():
        assert seen == ["TOOL_CALL_START", "TOOL_CALL_ARGS", "TOOL_CALL_END", "TOOL_CALL_RESULT"]
    for seen in message_events.values():
        assert seen == ["TEXT_MESSAGE_START", "TEXT_MESSAGE_CONTENT", "TEXT_MESSAGE_END"]


def test_investigate_replay_and_follow_up(tmp_path, monkeypatch):
    root = fixture_root(tmp_path, monkeypatch)
    raw = MockGateway()

    @asynccontextmanager
    async def connect(*args):
        yield raw

    with TestClient(create_app(root, connect=connect)) as client:
        response = client.post("/run", json=payload("investigate"))
        assert response.headers["content-type"].startswith("text/event-stream")
        events = parse(response.text)
        assert_envelope(events, "RUN_FINISHED")
        state = None
        for e in events:
            if e["type"] == "STATE_SNAPSHOT":
                state = e["snapshot"]
            elif e["type"] == "STATE_DELTA":
                for patch in e["delta"]:
                    if patch["op"] == "add":
                        assert patch["path"] == "/timeline/-"
                        state["timeline"].append(patch["value"])
                    else:
                        assert patch["op"] == "replace"
                        key = patch["path"][1:]
                        assert key in state
                        state[key] = patch["value"]
        assert state["status"] == "done"
        assert state["output"]["case_id"] == CASE_ID
        policy = json.loads((root / "contracts/scoring/scoring-policy-v2.json").read_text())
        assert set(policy["workflow_required_events"]) <= {
            e["event_type"] for e in state["timeline"]
        }
        assert Counter(e["type"] for e in events)["TOOL_CALL_RESULT"] == 3
        results = [json.loads(e["content"]) for e in events if e["type"] == "TOOL_CALL_RESULT"]
        assert sum(r["retries"] for r in results) == 1
        assert all("data" not in r for r in results)
        assert raw.calls == 4

        follow_up = payload("follow_up", question="Hoàn bao nhiêu?")
        events = parse(client.post("/run", json=follow_up).text)
        assert_envelope(events, "RUN_FINISHED")
        assert any("19.75 BRL" in e.get("delta", "") for e in events)
        assert raw.calls == 4
        wrong_thread = payload("follow_up", thread="other", question="Hoàn bao nhiêu?")
        assert_envelope(parse(client.post("/run", json=wrong_thread).text), "RUN_ERROR")
    assert (root / "traces/agui-trace.jsonl").is_file()
    assert not (root / "traces/trace.jsonl").exists()


def test_solver_exception_finishes_stream(tmp_path, monkeypatch):
    root = fixture_root(tmp_path, monkeypatch)

    async def broken(case, gateway, trace):
        raise NotImplementedError("secret test message")

    @asynccontextmanager
    async def connect(*args):
        yield MockGateway()

    async def run():
        agent = InvestigationApp(root, solver=broken, connect=connect)
        request = RunAgentInput.model_validate(payload("investigate"))
        return [line async for line in agent.events(request)]

    content = "".join(asyncio.run(run()))
    assert_envelope(parse(content), "RUN_ERROR")
    assert "secret test message" not in content

