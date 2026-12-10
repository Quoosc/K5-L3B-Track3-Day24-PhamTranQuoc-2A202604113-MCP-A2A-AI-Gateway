"""Read-only case review tools and an idempotent local flag store."""

from __future__ import annotations

import json
import re
from pathlib import Path
from threading import Lock

from mcp import types
from mcp.server.apps import Apps
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from student_agent.cases import CASE_ID_PATTERN

URI = "ui://case-review/review.html"
REASON = re.compile(r"^[A-Z][A-Z0-9_]{2,79}$")
HERE = Path(__file__).resolve().parent
FLAG_LOCK = Lock()
TIMELINE_FIELDS = (
    "actor", "target", "event_type", "decision_code", "occurred_at", "tool_name",
)


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def tool_result(data: dict, summary: str | None = None) -> types.CallToolResult:
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=summary or json.dumps(data))],
        structured_content=data,
    )


def build_server(root: Path) -> MCPServer:
    outputs = root / "outputs"
    trace_path = root / "traces" / "trace.jsonl"
    flags_path = root / "review" / "flags.jsonl"
    apps = Apps()
    apps.add_html_resource(URI, (HERE / "review.html").read_text(encoding="utf-8"))

    def load_case(case_id: str) -> dict:
        if not CASE_ID_PATTERN.fullmatch(case_id):
            raise ToolError("Invalid case_id")
        case_path = outputs / f"{case_id}.json"
        if not case_path.is_file():
            raise ToolError("No output for this case. Run day24 run first.")
        output = json.loads(case_path.read_text(encoding="utf-8"))
        if output.get("case_id") != case_id:
            raise ToolError("Output case_id does not match its filename")
        return output

    @apps.tool(resource_uri=URI, description="Review a saved case, its money and evidence.")
    def review_case(case_id: str) -> types.CallToolResult:
        output = load_case(case_id)
        timeline = []
        consumers: dict[str, set[str]] = {}
        for event in read_jsonl(trace_path):
            if event["case_id"] != case_id:
                continue
            timeline.append({k: event[k] for k in TIMELINE_FIELDS if k in event})
            if event["event_type"] == "tool_result_consumed":
                for ref in event.get("evidence_refs", []):
                    consumers.setdefault(ref, set()).add(event["actor"])
        financial = output["financial_resolution"]
        detail = {
            "case_id": case_id,
            "assessment": output["assessment"],
            **financial,
            "responsible_parties": output["root_cause_analysis"]["responsible_parties"],
            "data_conflicts": output["data_conflicts"],
            "timeline": timeline,
            "evidence_refs": [
                {"ref": ref, "actors": sorted(consumers.get(ref, {"không liên kết"}))}
                for ref in output["evidence_refs"]
            ],
        }
        summary = (
            f"{case_id} · {detail['assessment']['primary_issue']} · "
            f"{financial['recommended_refund_brl']:.2f} BRL · "
            f"{len(timeline)} trace events · {len(detail['evidence_refs'])} evidence refs"
        )
        return tool_result(detail, summary)

    @apps.tool(resource_uri=URI, visibility=["app"], description="Flag a reviewed case.")
    def flag_case(case_id: str, reason_code: str) -> types.CallToolResult:
        load_case(case_id)
        if not REASON.fullmatch(reason_code):
            raise ToolError("Invalid reason_code")
        entry = {"case_id": case_id, "reason_code": reason_code}
        with FLAG_LOCK:
            created = entry not in read_jsonl(flags_path)
            if created:
                flags_path.parent.mkdir(parents=True, exist_ok=True)
                with flags_path.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(entry) + "\n")
        return tool_result({**entry, "created": created})

    server = MCPServer("case-review", extensions=[apps])

    @server.tool()
    def list_cases() -> types.CallToolResult:
        """List cases with a saved assessment."""
        return tool_result({
            "case_ids": sorted(p.stem for p in outputs.glob("*.json")
                               if CASE_ID_PATTERN.fullmatch(p.stem)),
        })

    @server.tool()
    def list_flagged() -> types.CallToolResult:
        """List the review flags stored on this machine."""
        with FLAG_LOCK:
            return tool_result({"flags": read_jsonl(flags_path)})

    return server


if __name__ == "__main__":
    build_server(Path.cwd()).run()

