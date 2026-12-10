import asyncio
import json

from mcp import Client

from .server import URI, build_server


def test_discovery_review_resource_and_idempotent_flags(tmp_path):
    case_id = "CASE_TEST"
    seen = "test-ref-linked"
    unseen = "test-ref-unlinked"
    output = {
        "case_id": case_id, "assessment": {"primary_issue": "duplicate_charge"},
        "financial_resolution": {"currency": "BRL", "recommended_refund_brl": 12,
                                 "refund_lines": []},
        "root_cause_analysis": {"responsible_parties": []},
        "data_conflicts": [], "evidence_refs": [seen, unseen],
    }
    (tmp_path / "outputs").mkdir()
    (tmp_path / "traces").mkdir()
    original = json.dumps(output)
    path = tmp_path / "outputs" / f"{case_id}.json"
    path.write_text(original, encoding="utf-8")
    trace = {"case_id": case_id, "actor": "payment-agent", "event_type": "tool_result_consumed",
             "evidence_refs": [seen]}
    (tmp_path / "traces" / "trace.jsonl").write_text(json.dumps(trace) + "\n", encoding="utf-8")

    async def run():
        async with Client(build_server(tmp_path)) as client:
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert tools["review_case"].meta["ui"]["resourceUri"] == URI
            assert tools["flag_case"].meta["ui"]["visibility"] == ["app"]
            assert set(tools) == {"review_case", "flag_case", "list_cases", "list_flagged"}
            [resource] = (await client.read_resource(URI)).contents
            assert resource.mime_type == "text/html;profile=mcp-app"
            assert "ui/initialize" in resource.text
            review = await client.call_tool("review_case", {"case_id": case_id})
            assert not review.is_error
            assert review.content[0].text.startswith(case_id)
            assert review.structured_content["evidence_refs"] == [
                {"ref": seen, "actors": ["payment-agent"]},
                {"ref": unseen, "actors": ["không liên kết"]},
            ]
            invalid_case = await client.call_tool("review_case", {"case_id": "../secrets"})
            assert invalid_case.is_error
            invalid_reason = await client.call_tool("flag_case", {"case_id": case_id,
                                                                  "reason_code": "bad"})
            assert invalid_reason.is_error
            args = {"case_id": case_id, "reason_code": "CHECK_CAPTURE"}
            first, second = await asyncio.gather(
                client.call_tool("flag_case", args), client.call_tool("flag_case", args),
            )
            assert {first.structured_content["created"], second.structured_content["created"]} == {
                True, False,
            }
            flagged = await client.call_tool("list_flagged")
            assert flagged.structured_content == {"flags": [args]}
            cases = await client.call_tool("list_cases")
            assert cases.structured_content == {"case_ids": [case_id]}

    asyncio.run(run())
    assert path.read_text(encoding="utf-8") == original
    assert len((tmp_path / "review" / "flags.jsonl").read_text().splitlines()) == 1

