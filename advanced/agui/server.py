"""AG-UI SSE around the lab solver, with read-only follow-up in each thread."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

from ag_ui.core import (
    BaseEvent,
    RunAgentInput,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    StateDeltaEvent,
    StateSnapshotEvent,
    StepFinishedEvent,
    StepStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallResultEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Route

from student_agent.cases import CASE_ID_PATTERN, load_case_set
from student_agent.config import Settings
from student_agent.contracts import Contracts
from student_agent.mcp_gateway import connect_gateway
from student_agent.resilience import GatewayError, ResilientGateway
from student_agent.trace import TraceWriter
from student_agent.workflow import solve_case

HERE = Path(__file__).resolve().parent
LOGGER = logging.getLogger(__name__)
MAX_THREADS = 128


class Stream:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[BaseEvent] = asyncio.Queue()

    def emit(self, event: BaseEvent) -> None:
        self.queue.put_nowait(event)

    def patch(self, op: str, path: str, value: Any) -> None:
        self.emit(StateDeltaEvent(delta=[{"op": op, "path": path, "value": value}]))

    def message(self, text: str) -> None:
        message_id = uuid4().hex
        self.emit(TextMessageStartEvent(message_id=message_id, role="assistant"))
        self.emit(TextMessageContentEvent(message_id=message_id, delta=text))
        self.emit(TextMessageEndEvent(message_id=message_id))


class ObservingGateway:
    def __init__(self, inner: ResilientGateway, stream: Stream):
        self.inner = inner
        self.stream = stream

    async def call(self, tool_name: str, *, case_id: str, **args: str) -> dict:
        return await self.observe(self.inner.call, tool_name, case_id, args)

    async def try_call(self, tool_name: str, *, case_id: str, **args: str):
        return await self.observe(self.inner.try_call, tool_name, case_id, args)

    async def observe(self, call, tool_name: str, case_id: str, args: dict):
        tool_id = uuid4().hex
        self.stream.emit(ToolCallStartEvent(tool_call_id=tool_id, tool_call_name=tool_name))
        safe_args = {"case_id": case_id}
        if "topic" in args:
            safe_args["topic"] = args["topic"]
        self.stream.emit(ToolCallArgsEvent(tool_call_id=tool_id, delta=json.dumps(safe_args)))
        before = self.inner.stats.retries
        summary: dict[str, Any] = {"error": "TOOL_ERROR"}
        try:
            result = await call(tool_name, case_id=case_id, **args)
            evidence = result if isinstance(result, dict) else result.evidence
            if evidence is not None:
                summary = {
                    "evidence_ref": evidence["evidence_ref"], "domain": evidence["domain"],
                    "found": evidence["data"].get("found", True),
                }
            else:
                summary = {"error": str(result.error_kind)}
            return result
        except GatewayError as exc:
            summary = {"error": str(exc.kind)}
            raise
        finally:
            summary["retries"] = self.inner.stats.retries - before
            self.stream.emit(ToolCallEndEvent(tool_call_id=tool_id))
            self.stream.emit(ToolCallResultEvent(
                tool_call_id=tool_id, message_id=uuid4().hex, content=json.dumps(summary),
            ))


class ObservingTrace:
    def __init__(self, inner: TraceWriter, stream: Stream):
        self.inner = inner
        self.stream = stream
        self.steps: dict[str, list[str]] = {}
        self.number = 0

    def emit(self, **kwargs: Any) -> dict:
        event = self.inner.emit(**kwargs)
        kind = event["event_type"]
        if kind == "task_assigned":
            self.number += 1
            target = event["target"]
            step = f"{target}/{self.number}"
            self.steps.setdefault(target, []).append(step)
            self.stream.emit(StepStartedEvent(step_name=step))
        if kind == "handoff" and self.steps.get(event["actor"]):
            self.stream.emit(StepFinishedEvent(step_name=self.steps[event["actor"]].pop()))
        fields = ("case_id", "event_type", "actor", "target", "tool_name", "decision_code",
                  "occurred_at", "evidence_refs")
        self.stream.patch("add", "/timeline/-", {k: event[k] for k in fields if k in event})
        return event

    def finish_steps(self) -> None:
        for steps in self.steps.values():
            while steps:
                self.stream.emit(StepFinishedEvent(step_name=steps.pop()))


def public_output(output: dict) -> dict:
    financial = output["financial_resolution"]
    return {
        "case_id": output["case_id"],
        "assessment": output["assessment"],
        "recommended_refund_brl": financial["recommended_refund_brl"],
        "parties": sorted({p["party_type"] for p in
                           output["root_cause_analysis"]["responsible_parties"]}),
        "evidence_refs": output["evidence_refs"],
        "actions": output["resolution_actions"],
    }


def answer(output: dict, question: str) -> str:
    question = question.casefold()
    if any(key in question for key in ("bằng chứng", "evidence", "ref?")):
        refs = output["evidence_refs"]
        return "Bằng chứng đã dùng gồm " + (", ".join(refs) if refs else "0 ref") + "."
    if any(key in question for key in ("chịu trách nhiệm", "trách nhiệm", "responsib")):
        parties = output["parties"]
        return "Bên chịu trách nhiệm theo kết quả là " + (", ".join(parties) or "không có") + "."
    amount = f"{output['recommended_refund_brl']:.2f} BRL"
    issue = output["assessment"]["primary_issue"]
    if any(key in question for key in ("bao nhiêu", "refund amount", "how much")):
        return f"Khoản hoàn được đề xuất là {amount}."
    return f"{output['case_id']} · {issue} · Hoàn đề xuất {amount}."


class InvestigationApp:
    def __init__(self, root: Path, *, solver=solve_case, connect=connect_gateway):
        self.root = root
        self.solver = solver
        self.connect = connect
        self.completed: dict[str, dict] = {}
        self.busy: set[str] = set()

    async def investigate(self, case_id: str, stream: Stream) -> dict:
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ValueError("Invalid case id")
        case = load_case_set(self.root).cases[case_id]
        settings = Settings.load(self.root)
        contracts = Contracts(self.root / "contracts" / "schemas")
        trace = ObservingTrace(
            TraceWriter(self.root / "traces" / "agui-trace.jsonl", contracts), stream,
        )
        trace.emit(case_id=case_id, event_type="case_received", actor="coordinator")
        try:
            async with self.connect(settings.mcp_endpoint, settings.team_api_key, contracts) as raw:
                resilient = ResilientGateway(raw)
                try:
                    output = await self.solver(case, ObservingGateway(resilient, stream), trace)
                finally:
                    resilient.forget_case(case_id)
            contracts.validate_output(output, "AG-UI case output")
            if output["case_id"] != case_id:
                raise ValueError("Wrong case id")
            trace.emit(case_id=case_id, event_type="case_finalized", actor="coordinator")
            return public_output(output)
        finally:
            trace.finish_steps()

    async def produce(self, body: RunAgentInput, stream: Stream) -> None:
        thread_id, run_id = body.thread_id, body.run_id
        stream.emit(RunStartedEvent(thread_id=thread_id, run_id=run_id))
        acquired = False
        try:
            command = body.forwarded_props
            if not isinstance(command, dict):
                raise ValueError("Missing action")
            action = command.get("action")
            if thread_id in self.busy:
                raise RuntimeError("Thread is already running")
            self.busy.add(thread_id)
            acquired = True
            if action == "investigate":
                case_id = command.get("case_id")
                if not isinstance(case_id, str):
                    raise ValueError("Missing case id")
                stream.emit(StateSnapshotEvent(
                    snapshot={"status": "running", "timeline": [], "output": None},
                ))
                self.completed.pop(thread_id, None)
                output = await self.investigate(case_id, stream)
                if len(self.completed) >= MAX_THREADS:
                    self.completed.pop(next(iter(self.completed)))
                self.completed[thread_id] = output
                stream.patch("replace", "/output", output)
                stream.patch("replace", "/status", "done")
                stream.message(answer(output, ""))
            elif action == "follow_up" and thread_id in self.completed:
                question = next((m.content for m in reversed(body.messages)
                                 if m.role == "user" and isinstance(m.content, str)), "")
                stream.message(answer(self.completed[thread_id], question))
            else:
                raise ValueError("Start an investigation on this thread")
        except Exception as exc:
            # Keep exception payloads, user content, and source records off the stream.
            LOGGER.warning("Investigation ended with %s", type(exc).__name__)
            stream.emit(RunErrorEvent(
                message="Phiên không hoàn tất. Kiểm tra case, gateway hoặc chạy lại điều tra.",
                code=type(exc).__name__,
            ))
        else:
            stream.emit(RunFinishedEvent(thread_id=thread_id, run_id=run_id))
        finally:
            if acquired:
                self.busy.discard(thread_id)

    async def events(self, body: RunAgentInput) -> AsyncIterator[str]:
        stream = Stream()
        task = asyncio.create_task(self.produce(body, stream))
        encoder = EventEncoder()
        try:
            while True:
                event = await stream.queue.get()
                yield encoder.encode(event)
                if isinstance(event, RunFinishedEvent | RunErrorEvent):
                    break
        finally:
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError):
                await task


def create_app(root: Path, *, solver=solve_case, connect=connect_gateway) -> Starlette:
    agent = InvestigationApp(root, solver=solver, connect=connect)

    async def index(request: Request) -> FileResponse:
        return FileResponse(HERE / "index.html", media_type="text/html")

    async def cases(request: Request) -> JSONResponse:
        return JSONResponse({"case_ids": load_case_set(root).case_ids})

    async def run(request: Request):
        try:
            body = RunAgentInput.model_validate(await request.json())
        except (ValueError, ValidationError):
            return JSONResponse({"error": "Invalid RunAgentInput"}, status_code=400)
        return StreamingResponse(agent.events(body), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache"})

    return Starlette(routes=[Route("/", index), Route("/cases", cases),
                             Route("/run", run, methods=["POST"])])


app = create_app(Path.cwd())

