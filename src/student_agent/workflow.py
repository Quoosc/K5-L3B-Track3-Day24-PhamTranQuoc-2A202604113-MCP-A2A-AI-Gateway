from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .fallback import insufficient_evidence_output
from .resilience import ResilientGateway
from .trace import TraceWriter

TOOLS = {
    "get_order": ("order-agent", "order"),
    "get_order_items": ("order-agent", "item"),
    "get_payments": ("payment-agent", "payment"),
    "get_shipment": ("shipment-agent", "shipment"),
    "get_refunds": ("refund-agent", "refund"),
    "get_policy": ("policy-agent", "policy"),
}
DELIVERY = re.compile(r"\b(late|arriv\w*|deliver\w*|package|never received|shipping)\b")
REFUND_STATUS = re.compile(r"where is the refund|haven.t received my refund|refund status")
EXACT_DELAY = re.compile(r"\b(\d+) days? late\b")
ENTITY_FIELDS = ("order_ids", "item_ids", "seller_ids", "payment_references", "shipment_ids")
CENT = Decimal("0.01")


class EvidenceGap(Exception):
    """A source is present but cannot substantiate a decision."""


@dataclass(frozen=True)
class Finding:
    case_id: str
    actor: str
    tool: str
    query: str
    ref: str
    data: dict[str, Any]

    @property
    def found(self) -> bool:
        return self.data.get("found", True)


@dataclass
class Decision:
    issue: str
    cause: str
    status: str
    actions: list[str]
    parties: list[tuple[str, str | None]]
    lines: list[tuple[str, int, str]] = field(default_factory=list)
    verdict: str = "supported"
    confidence: float = 0.99


def ids(values: Iterable[str | None]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def cents(value: Any) -> int:
    return int(Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP) * 100)


def instant(value: str | None) -> datetime | None:
    if not value:
        return None
    result = datetime.fromisoformat(value)
    return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)


class Investigation:
    def __init__(self, case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter):
        self.case = case
        self.case_id = case["case_id"]
        self.gateway = gateway
        self.trace = trace
        self.findings: list[Finding] = []
        self.conflicts: list[dict] = []

    def emit(self, event_type: str, actor: str, **kwargs: Any) -> None:
        self.trace.emit(case_id=self.case_id, event_type=event_type, actor=actor, **kwargs)

    async def ask(self, tool: str, **args: str) -> Finding:
        actor, domain = TOOLS[tool]
        key, query = next(iter(args.items()))
        task = tool.upper() if key != "topic" else f"GET_POLICY_{query.upper()}"
        self.emit("task_assigned", "coordinator", target=actor, decision_code=task)
        response = await self.gateway.call(tool, case_id=self.case_id, **args)
        data = response["data"]
        if (
            response["domain"] != domain
            or not isinstance(data, dict)
            or data.get(key) != query
        ):
            self.emit("handoff", actor, target="coordinator", decision_code="INVALID_SOURCE_SCOPE")
            raise EvidenceGap("INVALID_SOURCE_SCOPE")
        finding = Finding(self.case_id, actor, tool, query, response["evidence_ref"], data)
        self.findings.append(finding)
        self.emit("tool_result_consumed", actor, tool_name=tool, evidence_refs=[finding.ref])
        self.emit(
            "handoff", actor, target="coordinator", evidence_refs=[finding.ref],
            decision_code=f"{task}_{'READY' if finding.found else 'ABSENT'}",
        )
        return finding

    async def policy(self, topic: str, *rules: str) -> dict:
        finding = await self.ask("get_policy", topic=topic)
        if not finding.found or any(not finding.data.get(rule) for rule in rules):
            raise EvidenceGap("MISSING_POLICY_RULE")
        self.emit(
            "policy_decided", finding.actor, evidence_refs=[finding.ref],
            decision_code=f"APPLY_{topic.upper()}",
        )
        return finding.data

    async def rows(self, tool: str, order_id: str, field_name: str) -> list[dict]:
        finding = await self.ask(tool, order_id=order_id)
        rows = finding.data.get(field_name)
        if not finding.found or not isinstance(rows, list):
            raise EvidenceGap(f"MISSING_{field_name.upper()}")
        if any(not isinstance(row, dict) or row.get("order_id", order_id) != order_id
               for row in rows):
            raise EvidenceGap(f"INVALID_{field_name.upper()}_SCOPE")
        return rows

    async def decide(self) -> Decision:
        order_ids = ids(self.case.get("referenced_order_ids", []))
        if len(order_ids) != 1:
            raise EvidenceGap("REQUIRE_ONE_SCOPED_ORDER")
        order_id = order_ids[0]
        order = await self.ask("get_order", order_id=order_id)
        if not order.found:
            raise EvidenceGap("ORDER_NOT_FOUND")
        status = order.data.get("order_status")
        if not status:
            raise EvidenceGap("MISSING_ORDER_STATUS")
        message = self.case.get("customer_message", "").lower()
        if status in {"canceled", "unavailable"}:
            if REFUND_STATUS.search(message):
                refunds = await self.rows("get_refunds", order_id, "refunds")
                if refunds:
                    return await self.refund_decision(refunds)
            return await self.closed_order_decision(order_id, status)
        if DELIVERY.search(message):
            return await self.delivery_decision(order)
        return await self.payment_decision(order_id)

    async def captures(self, order_id: str) -> list[dict]:
        rows = await self.rows("get_payments", order_id, "payments")
        captures = [p for p in rows if p.get("status") == "captured"]
        if not captures:
            raise EvidenceGap("NO_CAPTURE_EVIDENCE")
        if any(not p.get("payment_reference") or p.get("payment_value") is None for p in captures):
            raise EvidenceGap("INCOMPLETE_CAPTURE_EVIDENCE")
        return captures

    async def closed_order_decision(self, order_id: str, status: str) -> Decision:
        captures = await self.captures(order_id)
        total = sum(cents(p["payment_value"]) for p in captures)
        if total <= 0:
            raise EvidenceGap("NO_POSITIVE_CAPTURE")
        sellers = []
        if status == "unavailable":
            items = await self.rows("get_order_items", order_id, "items")
            sellers = ids(i.get("seller_id") for i in items)
        policy = await self.policy("refund", "canceled_or_unavailable_after_payment",
                                   "refund_line_entity")
        if policy["refund_line_entity"] != "order_id":
            raise EvidenceGap("UNKNOWN_REFUND_ENTITY")
        cause = f"{status.upper()}_ORDER_PAID"
        parties = [("seller", seller) for seller in sellers] or [("platform", None)]
        return Decision(
            f"{status}_order_paid", cause, "action_required", ["REFUND_FULL_CAPTURE"], parties,
            [(cause, total, order_id)],
        )

    async def payment_decision(self, order_id: str) -> Decision:
        captures = await self.captures(order_id)
        seen: set[tuple[str, int]] = set()
        duplicates = []
        for payment in captures:
            authorization = payment.get("authorization_id")
            if authorization:
                amount = cents(payment["payment_value"])
                signature = (authorization, amount)
                if signature in seen and amount > 0:
                    duplicates.append(("DUPLICATE_CAPTURE", amount, payment["payment_reference"]))
                seen.add(signature)
        if duplicates:
            await self.policy("payments", "duplicate_capture")
            return Decision(
                "duplicate_charge", "DUPLICATE_CAPTURE", "action_required",
                ["REFUND_DUPLICATE_CAPTURE"], [("payment_provider", None)], duplicates,
            )

        items = await self.rows("get_order_items", order_id, "items")
        if not items or any(
            i.get("price") is None or i.get("freight_value") is None for i in items
        ):
            raise EvidenceGap("MISSING_ITEM_TOTAL")
        expected = sum(cents(i["price"]) + cents(i["freight_value"]) for i in items)
        captured = sum(cents(p["payment_value"]) for p in captures)
        if captured > expected:
            await self.policy("payments", "overcharge")
            return Decision(
                "payment_mismatch", "OVERCHARGE", "action_required", ["REFUND_OVERCHARGE"],
                [("platform", None)], [("OVERCHARGE", captured - expected, order_id)],
            )
        if captured == expected:
            await self.policy("payments", "split_payment")
            if len(captures) > 1:
                if not all(p.get("authorization_id") for p in captures):
                    raise EvidenceGap("MISSING_CAPTURE_AUTHORIZATION")
                return Decision(
                    "valid_split_payment", "VALID_SPLIT_PAYMENT", "no_action",
                    ["EXPLAIN_SPLIT_PAYMENT"], [], verdict="unsupported",
                )
            return Decision(
                "unsupported_claim", "PAYMENT_MATCHES_ORDER", "no_action",
                ["EXPLAIN_PAYMENT_TOTAL"], [], verdict="unsupported",
            )
        raise EvidenceGap("UNEXPLAINED_CAPTURE_SHORTFALL")

    async def refund_decision(self, refunds: list[dict]) -> Decision:
        policy = await self.policy("refund_sla", "processing_days", "pending_within_sla",
                                   "failed_refund")
        if len(refunds) != 1:
            raise EvidenceGap("MULTIPLE_REFUND_RECORDS")
        refund = refunds[0]
        status = refund.get("status")
        if status == "failed" and refund.get("refund_id") and refund.get("amount") is not None:
            amount = cents(refund["amount"])
            if amount > 0:
                return Decision(
                    "refund_failed", "REFUND_PROCESSING_FAILED", "action_required",
                    ["REISSUE_REFUND"], [("payment_provider", None)],
                    [("FAILED_REFUND", amount, refund["refund_id"])],
                )
        if status == "pending":
            requested = instant(refund.get("requested_at"))
            received = instant(self.case.get("received_at"))
            deadline = instant(refund.get("expected_by"))
            if requested:
                policy_deadline = requested + timedelta(days=policy["processing_days"])
                deadline = min(deadline, policy_deadline) if deadline else policy_deadline
            if deadline and received and received <= deadline:
                return Decision(
                    "refund_pending", "REFUND_WITHIN_SLA", "no_action",
                    ["INFORM_REFUND_ETA"], [("platform", None)],
                )
        raise EvidenceGap("UNRESOLVED_REFUND_STATUS")

    async def delivery_decision(self, order: Finding) -> Decision:
        shipment = await self.ask("get_shipment", order_id=order.query)
        delivered = instant(shipment.data.get("delivered_at"))
        promised = instant(order.data.get("order_estimated_delivery_date"))
        if not shipment.found or not delivered or not promised:
            raise EvidenceGap("MISSING_DELIVERY_DATES")
        order_delivered = instant(order.data.get("order_delivered_customer_date"))
        if order_delivered and order_delivered != delivered:
            policy = await self.policy("data_sources", "delivery_date")
            if "shipment" not in policy["delivery_date"].lower():
                raise EvidenceGap("UNRESOLVED_DELIVERY_CONFLICT")
            self.conflicts.append({
                "field": "delivered_at", "sources": ["order", "shipment"],
                "selected_source": "shipment", "resolution_code": "PREFER_CARRIER_TRACKING",
            })
        await self.policy("late_delivery", "definition", "compensation", "responsibility")
        confidence = 0.96 if self.conflicts else 0.99
        if delivered.date() <= promised.date():
            return Decision(
                "unsupported_claim", "DELIVERY_ON_TIME", "no_action",
                ["EXPLAIN_DELIVERY_RECORD"], [], verdict="unsupported", confidence=confidence,
            )

        items = await self.rows("get_order_items", order.query, "items")
        limits = [instant(i.get("shipping_limit_date")) for i in items]
        handed = instant(shipment.data.get("handed_to_carrier_at"))
        if not handed or not limits or None in limits:
            raise EvidenceGap("MISSING_CARRIER_HANDOFF")
        if any(i.get("freight_value") is None for i in items):
            raise EvidenceGap("MISSING_FREIGHT")
        freight = sum(cents(i["freight_value"]) for i in items)
        lines = [("LATE_DELIVERY_FREIGHT", freight, order.query)] if freight > 0 else []
        actions = ["REFUND_SHIPPING"] if lines else ["INFORM_DELIVERY_DELAY"]
        delay = (delivered.date() - promised.date()).days
        message = self.case.get("customer_message", "").lower()
        stated = EXACT_DELAY.search(message)
        overstated = (stated and int(stated[1]) != delay) or (
            "more than a week late" in message and delay <= 7
        )
        verdict = "partially_supported" if overstated else "supported"
        if handed > max(limit for limit in limits if limit is not None):
            sellers = ids(i.get("seller_id") for i in items)
            if not sellers:
                raise EvidenceGap("MISSING_HANDOFF_SELLER")
            return Decision(
                "late_delivery_seller", "SELLER_LATE_HANDOFF", "action_required", actions,
                [("seller", seller) for seller in sellers], lines,
                verdict=verdict, confidence=confidence,
            )
        return Decision(
            "late_delivery_logistics", "CARRIER_DELIVERY_DELAY", "action_required", actions,
            [("logistics_provider", shipment.data.get("carrier_id"))], lines,
            verdict=verdict, confidence=confidence,
        )

    def entities(self) -> dict[str, list[str]]:
        sources = {f.tool: f.data for f in self.findings if f.found}
        items = sources.get("get_order_items", {}).get("items", [])
        payments = sources.get("get_payments", {}).get("payments", [])
        refunds = sources.get("get_refunds", {}).get("refunds", [])
        return dict(zip(ENTITY_FIELDS, (
            ids([sources.get("get_order", {}).get("order_id")]),
            ids(i.get("item_id") for i in items),
            ids(i.get("seller_id") for i in items),
            ids(p.get("payment_reference") for p in payments if p.get("status") == "captured")
            if payments else ids(r.get("payment_reference") for r in refunds),
            ids([sources.get("get_shipment", {}).get("shipment_id")]),
        ), strict=True))

    def render(self, decision: Decision) -> dict:
        refs = ids(f.ref for f in self.findings)
        return {
            "schema_version": OUTPUT_SCHEMA_VERSION,
            "case_id": self.case_id,
            "assessment": {
                "primary_issue": decision.issue, "case_status": decision.status,
                "confidence": decision.confidence,
            },
            "affected_entities": self.entities(),
            "claim_assessments": [{
                "claim_id": "customer_complaint", "verdict": decision.verdict,
                "confidence": decision.confidence, "evidence_refs": refs,
            }],
            "root_cause_analysis": {
                "ranked_causes": [{"cause_code": decision.cause, "rank": 1}],
                "responsible_parties": [
                    {"party_type": party, "party_id": party_id}
                    for party, party_id in decision.parties
                ],
            },
            "evidence_refs": refs,
            "data_conflicts": self.conflicts,
            "financial_resolution": {
                "currency": "BRL",
                "recommended_refund_brl": sum(line[1] for line in decision.lines) / 100,
                "refund_lines": [
                    {"reason_code": reason, "amount_brl": amount / 100, "entity_id": entity}
                    for reason, amount, entity in decision.lines
                ],
            },
            "resolution_actions": decision.actions,
        }

    def verify(self, result: dict, decision: Decision) -> None:
        findings = {f.ref: f for f in self.findings}
        refs = result["evidence_refs"]
        claim = result["claim_assessments"][0]
        if not refs or set(claim["evidence_refs"]) != set(refs) or any(
            ref not in findings or findings[ref].case_id != self.case_id
            or findings[ref].actor != TOOLS[findings[ref].tool][0] for ref in refs
        ):
            raise EvidenceGap("INVALID_CLAIM_EVIDENCE")
        required = {"get_order", "get_policy"}
        if decision.issue.startswith("refund_"):
            required.add("get_refunds")
        elif decision.cause == "DELIVERY_ON_TIME" or decision.issue.startswith("late_delivery_"):
            required.add("get_shipment")
            if decision.issue.startswith("late_delivery_"):
                required.add("get_order_items")
        else:
            required.add("get_payments")
            if decision.issue not in {"duplicate_charge", "canceled_order_paid"}:
                required.add("get_order_items")
        supporting = {findings[ref].tool for ref in refs if findings[ref].found}
        if not required <= supporting:
            raise EvidenceGap("MISSING_CLAIM_SOURCE")
        if result["affected_entities"] != self.entities():
            raise EvidenceGap("INVALID_ENTITY_SCOPE")
        entities = result["affected_entities"]
        refund_ids = {
            r.get("refund_id") for f in self.findings if f.tool == "get_refunds"
            for r in f.data.get("refunds", [])
        }
        refundable = {*entities["order_ids"], *entities["payment_references"], *refund_ids}
        financial = result["financial_resolution"]
        lines = financial["refund_lines"]
        total = cents(financial["recommended_refund_brl"])
        if (
            financial["currency"] != "BRL"
            or any(line["entity_id"] not in refundable or cents(line["amount_brl"]) <= 0
                   for line in lines)
            or total != sum(cents(line["amount_brl"]) for line in lines)
            or total != sum(line[1] for line in decision.lines)
        ):
            raise EvidenceGap("INVALID_REFUND_TOTAL_OR_ENTITY")
        if (
            (decision.status == "no_action" and total != 0)
            or (decision.status == "action_required" and not decision.actions)
            or len(decision.actions) != len(set(decision.actions))
            or any(p == "seller" and i not in entities["seller_ids"] for p, i in decision.parties)
            or not 0 <= decision.confidence <= 1
        ):
            raise EvidenceGap("INVALID_RESOLUTION")

    def insufficient(self, reason: str) -> dict:
        refs = ids(f.ref for f in self.findings)
        result = insufficient_evidence_output(self.case_id, reason=reason, evidence_refs=refs)
        result["claim_assessments"] = [{
            "claim_id": "customer_complaint", "verdict": "insufficient_evidence",
            "confidence": result["assessment"]["confidence"], "evidence_refs": refs,
        }]
        return result


async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    """Route a complaint, verify the evidence-backed resolution, and return the public output."""
    investigation = Investigation(case, gateway, trace)
    try:
        decision = await investigation.decide()
        result = investigation.render(decision)
        investigation.verify(result, decision)
    except EvidenceGap as exc:
        result = investigation.insufficient(str(exc))
        code = f"NEEDS_EVIDENCE_{exc}"
    else:
        code = "PASS"
    investigation.emit(
        "verification_completed", "verifier", decision_code=code,
        evidence_refs=result["evidence_refs"],
    )
    return result

