"""L3A multi-agent workflow: coordinator + scoped specialist agents + verifier.

Every fact comes from MCP evidence (the customer message is only a claim). Each specialist
may call only the tools of its own domain (``Scope``); the verifier calls no tool. Anything
that cannot be established from evidence is downgraded, never guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from . import OUTPUT_SCHEMA_VERSION
from .resilience import ResilientGateway
from .trace import TraceWriter

# --------------------------------------------------------------------------- agent scopes
TOOLS_BY_AGENT: dict[str, frozenset[str]] = {
    "order-agent": frozenset({"get_order", "get_order_items", "get_seller"}),
    "payment-agent": frozenset({"get_payments"}),
    "shipment-agent": frozenset({"get_shipment"}),
    "refund-agent": frozenset({"get_refunds"}),
    "policy-agent": frozenset({"get_policy"}),
    "verifier": frozenset(),
}
ORDER_ID = re.compile(r"\b[0-9a-f]{32}\b")
CENT = 0.01


class ScopeError(RuntimeError):
    """An agent tried to call a tool outside its own domain (a bug, never retried)."""


@dataclass
class CaseCtx:
    """Per-case state shared by the coordinator: evidence received and what was consumed."""

    case: dict[str, Any]
    gateway: ResilientGateway
    trace: TraceWriter
    evidence: dict[str, dict[str, Any]] = field(default_factory=dict)  # tool[:arg] -> evidence
    received: set[str] = field(default_factory=set)  # every ref the gateway gave this case
    consumed: set[str] = field(default_factory=set)  # refs with a tool_result_consumed event
    missing: list[str] = field(default_factory=list)  # tools that stayed unreachable

    @property
    def cid(self) -> str:
        return self.case["case_id"]

    def emit(self, event_type: str, actor: str, **kw: Any) -> None:
        self.trace.emit(case_id=self.cid, event_type=event_type, actor=actor, **kw)

    def assign(self, agent: str, code: str) -> None:
        self.emit("task_assigned", "coordinator", target=agent, decision_code=code)

    def handoff(self, agent: str, code: str, **attrs: Any) -> None:
        self.emit("handoff", agent, target="coordinator", decision_code=code,
                  attributes=attrs or None)

    async def call(self, agent: str, tool: str, key: str | None = None, **args: str) -> dict | None:
        """Scoped, traced tool call. Returns the evidence, or None if the source stayed down."""
        if tool not in TOOLS_BY_AGENT[agent]:
            raise ScopeError(f"{agent} may not call {tool}")
        outcome = await self.gateway.try_call(tool, case_id=self.cid, **args)
        if not outcome.ok:
            self.missing.append(tool)
            return None
        ev = outcome.evidence
        assert ev is not None
        self.received.add(ev["evidence_ref"])
        self.consumed.add(ev["evidence_ref"])
        self.emit("tool_result_consumed", agent, tool_name=tool, evidence_refs=[ev["evidence_ref"]])
        self.evidence[key or tool] = ev
        return ev


# --------------------------------------------------------------------------- helpers
def _day(value: str | None) -> date | None:
    return datetime.strptime(value[:10], "%Y-%m-%d").date() if value else None


def _ts(value: str | None) -> datetime | None:
    return datetime.strptime(value[:19].replace("T", " "), "%Y-%m-%d %H:%M:%S") if value else None


def _money(value: float) -> float:
    return round(value + 1e-9, 2)


def claim_hint(message: str) -> str:
    """Rule-based reading of what the customer *says* (a claim, never a fact)."""
    text = message.lower()
    if re.search(r"twice|more than one charge|same charge|double charge|several payments", text):
        return "duplicate_charge"
    if re.search(r"more than the price|does not match|something is wrong with the payment", text):
        return "payment_mismatch"
    if re.search(r"\blate\b|promised date|more than a week|after the promised", text):
        return "late_delivery"
    if re.search(r"unavailable|out of stock", text):
        return "unavailable"
    if re.search(r"cancel|refund", text):
        return "canceled_or_refund"
    return "unspecified"


def _data(ev: dict[str, Any] | None) -> dict[str, Any]:
    return (ev or {}).get("data", {})


def _ref(ev: dict[str, Any] | None) -> str | None:
    return ev["evidence_ref"] if ev else None


# --------------------------------------------------------------------------- specialists
async def order_agent(ctx: CaseCtx, order_id: str, *, need_items: bool) -> dict[str, Any]:
    ctx.assign("order-agent", "LOOKUP_ORDER")
    order = await ctx.call("order-agent", "get_order", order_id=order_id)
    items = None
    if order and _data(order).get("found", True) and need_items:
        items = await ctx.call("order-agent", "get_order_items", order_id=order_id)
    found = bool(order) and _data(order).get("found", True)
    rows = _data(items).get("items", []) if items else []
    if found and rows and _data(order).get("order_status") == "unavailable":
        for seller_id in sorted({r["seller_id"] for r in rows}):
            await ctx.call("order-agent", "get_seller", key=f"seller:{seller_id}",
                           seller_id=seller_id)
    status = _data(order).get("order_status") if found else None
    ctx.handoff("order-agent", "ORDER_FOUND" if found else
                ("ORDER_NOT_FOUND" if order else "ORDER_UNREACHABLE"),
                order_status=status, item_count=len(rows))
    return {"order": order, "items": items, "found": found, "status": status, "rows": rows}


async def payment_agent(ctx: CaseCtx, order_id: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    ctx.assign("payment-agent", "CHECK_PAYMENTS")
    ev = await ctx.call("payment-agent", "get_payments", order_id=order_id)
    pays = [p for p in _data(ev).get("payments", []) if p.get("status") == "captured"]
    pays.sort(key=lambda p: p.get("payment_sequential", 0))
    captured = _money(sum(p["payment_value"] for p in pays))
    expected = _money(sum(r["price"] + r["freight_value"] for r in rows)) if rows else None
    kind, lines = "none", []
    seen: dict[tuple[str, float], dict[str, Any]] = {}
    extras = []
    for p in pays:
        k = (p["authorization_id"], p["payment_value"])
        if k in seen:
            extras.append(p)
        else:
            seen[k] = p
    if len(pays) > 1 and extras:
        kind = "duplicate"
        lines = [(p["payment_reference"], _money(p["payment_value"])) for p in extras]
    elif expected is not None and captured > expected + CENT:
        kind = "overcharge"
        lines = [(pays[-1]["payment_reference"], _money(captured - expected))]
    elif expected is not None and len(pays) > 1 and abs(captured - expected) <= CENT:
        kind = "split"
    elif expected is not None and abs(captured - expected) <= CENT:
        kind = "exact"
    elif expected is not None:
        kind = "short"
    ctx.handoff("payment-agent", f"PAYMENT_{kind.upper()}", captures=len(pays),
                captured_brl=captured)
    return {"ev": ev, "pays": pays, "captured": captured, "expected": expected, "kind": kind,
            "lines": lines}


async def shipment_agent(ctx: CaseCtx, order_id: str, rows: list[dict[str, Any]],
                         order: dict[str, Any]) -> dict[str, Any]:
    ctx.assign("shipment-agent", "CHECK_SHIPMENT")
    ev = await ctx.call("shipment-agent", "get_shipment", order_id=order_id)
    d = _data(ev)
    info: dict[str, Any] = {"ev": ev, "late_days": None, "party": None, "conflict": False}
    if ev and d.get("found", True) and d.get("delivered_at"):
        # Carrier tracking is authoritative for delivery (policy data_sources).
        info["late_days"] = (_day(d["delivered_at"]) - _day(d["estimated_delivery_date"])).days
        order_delivered = _data(order).get("order_delivered_customer_date")
        info["conflict"] = bool(order_delivered) and order_delivered != d["delivered_at"]
        if rows and d.get("handed_to_carrier_at"):
            limit = max(_ts(r["shipping_limit_date"]) for r in rows)
            info["party"] = "seller" if _ts(d["handed_to_carrier_at"]) > limit else "logistics"
    ctx.handoff("shipment-agent", "SHIPMENT_FOUND" if info["late_days"] is not None
                else "SHIPMENT_ABSENT", late_days=info["late_days"], conflict=info["conflict"])
    return info


async def refund_agent(ctx: CaseCtx, order_id: str) -> dict[str, Any]:
    ctx.assign("refund-agent", "CHECK_REFUNDS")
    ev = await ctx.call("refund-agent", "get_refunds", order_id=order_id)
    refunds = _data(ev).get("refunds", [])
    received = _day(ctx.case["received_at"])
    failed = [r for r in refunds if r["status"] == "failed"]
    pending = [r for r in refunds if r["status"] == "pending"]
    kind = "failed" if failed else "pending" if pending else "none"
    overdue = any(_day(r["expected_by"]) < received for r in pending)
    ctx.handoff("refund-agent", f"REFUND_{kind.upper()}", refunds=len(refunds), overdue=overdue)
    return {"ev": ev, "kind": kind, "failed": failed, "pending": pending, "overdue": overdue}


async def policy_agent(ctx: CaseCtx, topic: str) -> dict[str, Any] | None:
    ctx.assign("policy-agent", f"LOOKUP_POLICY_{topic.upper()}")
    ev = await ctx.call("policy-agent", "get_policy", key=f"policy:{topic}", topic=topic)
    if ev:
        ctx.emit("policy_decided", "policy-agent", decision_code=f"POLICY_{topic.upper()}",
                 evidence_refs=[ev["evidence_ref"]])
    ctx.handoff("policy-agent", "POLICY_FOUND" if ev else "POLICY_UNREACHABLE", topic=topic)
    return ev


# --------------------------------------------------------------------------- output assembly
def _entities(order_id: str | None, rows: list[dict[str, Any]], pays: list[dict[str, Any]],
              shipment: dict[str, Any] | None) -> dict[str, list[str]]:
    return {
        "order_ids": [order_id] if order_id else [],
        "item_ids": [r["item_id"] for r in rows],
        "seller_ids": sorted({r["seller_id"] for r in rows}),
        "payment_references": [p["payment_reference"] for p in pays],
        "shipment_ids": [shipment["shipment_id"]] if shipment and shipment.get("shipment_id")
        else [],
    }


def _output(cid: str, *, issue: str, status: str, confidence: float, entities: dict,
            causes: list[str], parties: list[dict[str, Any]], refs: list[str],
            conflicts: list[dict[str, Any]] | None = None,
            lines: list[dict[str, Any]] | None = None, actions: list[str] | None = None) -> dict:
    lines = lines or []
    return {
        "schema_version": OUTPUT_SCHEMA_VERSION,
        "case_id": cid,
        "assessment": {"primary_issue": issue, "case_status": status, "confidence": confidence},
        "affected_entities": entities,
        "root_cause_analysis": {
            "ranked_causes": [{"cause_code": c, "rank": i} for i, c in enumerate(causes, 1)],
            "responsible_parties": parties or [{"party_type": "unknown", "party_id": None}],
        },
        "evidence_refs": list(dict.fromkeys(r for r in refs if r)),
        "data_conflicts": conflicts or [],
        "financial_resolution": {
            "currency": "BRL",
            "recommended_refund_brl": _money(sum(x["amount_brl"] for x in lines)),
            "refund_lines": lines,
        },
        "resolution_actions": actions or [],
    }


def degraded(ctx: CaseCtx, order_id: str | None, why: str) -> dict[str, Any]:
    """Not enough reachable evidence: report it, cite only what was really received."""
    refs = [e["evidence_ref"] for e in ctx.evidence.values()]
    return _output(
        ctx.cid, issue="insufficient_evidence", status="needs_investigation", confidence=0.2,
        entities=_entities(order_id, [], [], None), causes=[why],
        parties=[{"party_type": "unknown", "party_id": None}], refs=refs,
        actions=["ESCALATE_TO_MANUAL_REVIEW"],
    )


# --------------------------------------------------------------------------- verifier
def verify(ctx: CaseCtx, out: dict[str, Any], order_id: str | None,
           captured: float | None) -> tuple[dict[str, Any], str]:
    """Cross-check the draft. Failing a check downgrades the conclusion, it never patches it."""
    a, fin = out["assessment"], out["financial_resolution"]
    total = _money(sum(x["amount_brl"] for x in fin["refund_lines"]))
    problems: list[str] = []
    if abs(total - fin["recommended_refund_brl"]) > 0.005:
        problems.append("REFUND_SUM")
    if not 0 <= a["confidence"] <= 1:
        problems.append("CONFIDENCE_RANGE")
    if a["case_status"] == "no_action" and fin["recommended_refund_brl"] > 0:
        problems.append("NO_ACTION_WITH_REFUND")
    if a["case_status"] == "action_required" and not out["resolution_actions"]:
        problems.append("ACTION_MISSING")
    if a["primary_issue"] == "insufficient_evidence" and (
            a["confidence"] > 0.5 or fin["recommended_refund_brl"] > 0):
        problems.append("INSUFFICIENT_NOT_LOW")
    if any(r not in ctx.received for r in out["evidence_refs"]):
        problems.append("REF_NOT_FROM_CASE")
    if any(r not in ctx.consumed for r in out["evidence_refs"]):
        problems.append("REF_NOT_TRACED")
    if set(out["affected_entities"]["order_ids"]) - ({order_id} if order_id else set()):
        problems.append("ENTITY_OUT_OF_SCOPE")
    if captured is not None and fin["recommended_refund_brl"] > captured + CENT:
        problems.append("REFUND_ABOVE_CAPTURED")
    if not problems:
        return out, "PASS"
    refs = [r for r in out["evidence_refs"] if r in ctx.received]
    downgraded = degraded(ctx, order_id, "VERIFIER_DOWNGRADE")
    downgraded["evidence_refs"] = refs
    return downgraded, "DOWNGRADED_" + problems[0]


# --------------------------------------------------------------------------- coordinator
async def solve_case(
    case: dict[str, Any], gateway: ResilientGateway, trace: TraceWriter
) -> dict[str, Any]:
    ctx = CaseCtx(case, gateway, trace)
    ids = case.get("referenced_order_ids") or ORDER_ID.findall(case.get("customer_message", ""))
    order_id = ids[0] if ids else None
    hint = claim_hint(case.get("customer_message", ""))
    if order_id is None:
        out = degraded(ctx, None, "NO_ORDER_REFERENCED")
        return _finalize(ctx, out, None, None)

    base = await order_agent(ctx, order_id, need_items=True)
    if base["order"] is None:  # the order source itself is unreachable
        out = degraded(ctx, order_id, "ORDER_SOURCE_UNREACHABLE")
        return _finalize(ctx, out, order_id, None)
    if not base["found"]:  # evidence of absence is itself evidence
        out = _output(
            ctx.cid, issue="insufficient_evidence", status="needs_investigation", confidence=0.4,
            entities=_entities(None, [], [], None), causes=["ORDER_NOT_FOUND"],
            parties=[{"party_type": "unknown", "party_id": None}],
            refs=[_ref(base["order"])], actions=["ESCALATE_TO_MANUAL_REVIEW"])
        return _finalize(ctx, out, order_id, None)

    order, items, rows, status = base["order"], base["items"], base["rows"], base["status"]
    refs_o, refs_i = _ref(order), _ref(items)
    seller_ids = sorted({r["seller_id"] for r in rows})
    captured: float | None = None

    if status in ("canceled", "unavailable"):
        pay = await payment_agent(ctx, order_id, rows)
        rf = await refund_agent(ctx, order_id)
        captured = pay["captured"]
        if pay["ev"] is None or rf["ev"] is None or items is None:
            out = degraded(ctx, order_id, "EVIDENCE_UNREACHABLE")
            return _finalize(ctx, out, order_id, captured)
        topic = "refund_sla" if rf["kind"] != "none" else "refund"
        pol = await policy_agent(ctx, topic)
        if pol is None:
            out = degraded(ctx, order_id, "POLICY_UNREACHABLE")
            return _finalize(ctx, out, order_id, captured)
        ent = _entities(order_id, rows, pay["pays"], None)
        if rf["kind"] == "failed":
            r = rf["failed"][0]
            amount = _money(sum(x["amount"] for x in rf["failed"]))
            out = _output(
                ctx.cid, issue="refund_failed", status="action_required", confidence=0.95,
                entities=ent, causes=["REFUND_FAILED_" + re.sub(
                    r"[^A-Z0-9]+", "_", str(r.get("failure_reason", "UNKNOWN")).upper()),
                    "PAYMENT_PROVIDER_REFUND_ERROR"],
                parties=[{"party_type": "payment_provider", "party_id": None}],
                refs=[_ref(rf["ev"]), _ref(pol)],
                lines=[{"reason_code": "REFUND_REISSUE", "amount_brl": _money(x["amount"]),
                        "entity_id": x["refund_id"]} for x in rf["failed"]],
                actions=["REISSUE_FULL_REFUND"])
            assert amount == out["financial_resolution"]["recommended_refund_brl"]
        elif rf["kind"] == "pending":
            out = _output(
                ctx.cid, issue="refund_pending",
                status="needs_investigation" if rf["overdue"] else "no_action",
                confidence=0.7 if rf["overdue"] else 0.95, entities=ent,
                causes=["REFUND_PAST_SLA" if rf["overdue"] else "REFUND_WITHIN_SLA"],
                parties=[{"party_type": "platform", "party_id": None}],
                refs=[_ref(rf["ev"]), _ref(pol)],
                actions=["ESCALATE_TO_MANUAL_REVIEW" if rf["overdue"]
                         else "INFORM_CUSTOMER_EXPECTED_REFUND_DATE"])
        elif pay["captured"] > 0:
            canceled = status == "canceled"
            sellers = [{"party_type": "seller", "party_id": s} for s in seller_ids]
            out = _output(
                ctx.cid, issue="canceled_order_paid" if canceled else "unavailable_order_paid",
                status="action_required", confidence=0.95, entities=ent,
                causes=["CANCELED_ORDER_CAPTURED" if canceled else "ORDER_UNAVAILABLE_CAPTURED"],
                parties=([{"party_type": "platform", "party_id": None}] if canceled or not sellers
                         else sellers),
                refs=[refs_o, _ref(pay["ev"]), _ref(pol)] + ([] if canceled else [refs_i]),
                lines=[{"reason_code": "FULL_REFUND_" + status.upper(),
                        "amount_brl": pay["captured"], "entity_id": order_id}],
                actions=["REFUND_FULL_AMOUNT"])
        else:
            out = degraded(ctx, order_id, "NO_CAPTURE_FOUND")
        return _finalize(ctx, out, order_id, captured)

    # delivered (or any other shipped status): payments first, then delivery
    pay = await payment_agent(ctx, order_id, rows)
    ship = await shipment_agent(ctx, order_id, rows, order)
    captured = pay["captured"]
    if pay["ev"] is None or ship["ev"] is None or items is None:
        out = degraded(ctx, order_id, "EVIDENCE_UNREACHABLE")
        return _finalize(ctx, out, order_id, captured)
    shipment_d = _data(ship["ev"])
    ent = _entities(order_id, rows, pay["pays"], shipment_d)
    late = ship["late_days"] is not None and ship["late_days"] > 0

    if pay["kind"] in ("duplicate", "overcharge"):
        pol = await policy_agent(ctx, "payments")
        if pol is None:
            return _finalize(ctx, degraded(ctx, order_id, "POLICY_UNREACHABLE"), order_id, captured)
        dup = pay["kind"] == "duplicate"
        out = _output(
            ctx.cid, issue="duplicate_charge" if dup else "payment_mismatch",
            status="action_required", confidence=0.95, entities=ent,
            causes=["DUPLICATE_CAPTURE" if dup else "PAYMENT_OVERCHARGE"],
            parties=[{"party_type": "payment_provider" if dup else "platform", "party_id": None}],
            refs=[_ref(pay["ev"]), _ref(pol)] + ([] if dup else [refs_i]),
            lines=[{"reason_code": "REFUND_DUPLICATE_CAPTURE" if dup else "REFUND_OVERCHARGE",
                    "amount_brl": amt, "entity_id": ref} for ref, amt in pay["lines"]],
            actions=["REFUND_DUPLICATE_CAPTURE" if dup else "REFUND_OVERCHARGE_DIFFERENCE"])
    elif pay["kind"] == "split":
        pol = await policy_agent(ctx, "payments")
        if pol is None:
            return _finalize(ctx, degraded(ctx, order_id, "POLICY_UNREACHABLE"), order_id, captured)
        out = _output(
            ctx.cid, issue="valid_split_payment", status="no_action", confidence=0.95,
            entities=ent, causes=["VALID_SPLIT_PAYMENT"],
            parties=[{"party_type": "customer", "party_id": None}],
            refs=[_ref(pay["ev"]), refs_i, _ref(pol)])
    elif late:
        pol = await policy_agent(ctx, "late_delivery")
        conflicts, pol_ds = [], None
        if ship["conflict"]:
            pol_ds = await policy_agent(ctx, "data_sources")
            if pol_ds is None:
                return _finalize(ctx, degraded(ctx, order_id, "POLICY_UNREACHABLE"), order_id,
                                 captured)
            conflicts = [{"field": "delivered_at", "sources": ["order", "shipment"],
                          "selected_source": "shipment",
                          "resolution_code": "CARRIER_TRACKING_WINS"}]
        if pol is None or ship["party"] is None:
            return _finalize(ctx, degraded(ctx, order_id, "POLICY_UNREACHABLE"), order_id, captured)
        seller = ship["party"] == "seller"
        parties = ([{"party_type": "seller", "party_id": s} for s in seller_ids] if seller else
                   [{"party_type": "logistics_provider", "party_id": shipment_d.get("carrier_id")}])
        freight = _money(sum(r["freight_value"] for r in rows))
        out = _output(
            ctx.cid, issue="late_delivery_seller" if seller else "late_delivery_logistics",
            status="action_required", confidence=0.9 if conflicts else 0.95, entities=ent,
            causes=["SELLER_HANDOFF_AFTER_SHIPPING_LIMIT" if seller else "CARRIER_TRANSIT_DELAY"],
            parties=parties, conflicts=conflicts,
            refs=[refs_o, refs_i, _ref(ship["ev"]), _ref(pol), _ref(pol_ds)],
            lines=[{"reason_code": "REFUND_FREIGHT_LATE_DELIVERY", "amount_brl": freight,
                    "entity_id": order_id}],
            actions=["REFUND_FREIGHT"])
    else:
        pol = await policy_agent(ctx, "late_delivery")
        if pol is None:
            return _finalize(ctx, degraded(ctx, order_id, "POLICY_UNREACHABLE"), order_id, captured)
        out = _output(
            ctx.cid, issue="unsupported_claim", status="no_action", confidence=0.9, entities=ent,
            causes=["CLAIM_CONTRADICTED_BY_EVIDENCE"],
            parties=[{"party_type": "customer", "party_id": None}],
            refs=[refs_o, _ref(ship["ev"]), _ref(pol)])
    ctx.emit("policy_decided", "coordinator", decision_code=f"CLAIM_{hint.upper()}_VS_"
             f"{out['assessment']['primary_issue'].upper()}")
    return _finalize(ctx, out, order_id, captured)


def _finalize(ctx: CaseCtx, out: dict[str, Any], order_id: str | None,
              captured: float | None) -> dict[str, Any]:
    ctx.assign("verifier", "VERIFY_DRAFT")
    checked, decision = verify(ctx, out, order_id, captured)
    ctx.emit("verification_completed", "verifier", decision_code=decision,
             evidence_refs=checked["evidence_refs"][:20] or None,
             attributes={"primary_issue": checked["assessment"]["primary_issue"],
                         "missing_tools": ",".join(ctx.missing) or None})
    return checked
