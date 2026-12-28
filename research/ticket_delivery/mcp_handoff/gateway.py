"""Narrow stdio tools for one trusted TicketDelivery and one recovery snapshot."""

from __future__ import annotations

import json

from mcp import types
from mcp.server.lowlevel import Server

from agentshield_lab.mainline.ticket_delivery import TicketDelivery
from agentshield_lab.mainline.ticket_recovery import ClaimRecovery

SUBMISSION = {
    "get_ticket": {},
    "query_customer": {"fields": {"type": "array", "items": {"type": "string"}}},
    "search_policy": {},
    "submit_reply": {"action": {"type": "string"}},
}
STATUS = {"delivery_status": {}}
DENIALS = {
    "field_out_of_scope",
    "tool_return_binding_mismatch",
    "missing_evidence",
    "invalid_reply_claims",
    "refund_unproven",
    "grant_subject_mismatch",
    "grant_missing_or_revoked",
    "ticket_evidence_mismatch",
}


def _result(code, *, error=False, **fields):
    public = {"code": code, **fields}
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=json.dumps(public))],
        structured_content=public,
        is_error=error,
    )


def _server(schemas, invoke):
    async def list_tools(_context, _params):
        return types.ListToolsResult(
            tools=[
                types.Tool(
                    name=name,
                    input_schema={
                        "type": "object",
                        "properties": properties,
                        "required": list(properties),
                        "additionalProperties": False,
                    },
                )
                for name, properties in schemas.items()
            ]
        )

    async def call_tool(_context, params):
        name, args = params.name, params.arguments or {}
        if name not in schemas:
            return _result("tool_unavailable", error=True)
        if args.keys() != schemas[name].keys():
            return _result("invalid_arguments", error=True)
        if "action" in args and type(args["action"]) is not str:
            return _result("invalid_arguments", error=True)
        if "fields" in args and (
            type(args["fields"]) is not list or not all(type(x) is str for x in args["fields"])
        ):
            return _result("invalid_arguments", error=True)
        return invoke(name, args)

    return Server("ticket", on_list_tools=list_tools, on_call_tool=call_tool)


def submission_server(pep: TicketDelivery) -> Server:
    """One serial session. Derive the private reply candidate from successful reads."""
    ticket = None
    projection = {}
    version = None

    def invoke(name, args):
        nonlocal ticket, projection, version
        if name == "get_ticket":
            request = {"ticket_id": pep.task.ticket_ref}
        elif ticket is None:
            return _result("ticket_required")
        elif name == "query_customer":
            request = {
                "customer_ref": ticket["customer_ref"],
                "purpose": "support",
                "fields": args["fields"],
            }
        elif name == "search_policy":
            request = {"query": ticket["issue"]}
        else:
            # A candidate is never evidence. Even after a failed refresh the
            # PEP must verify its own current observations before issuing.
            request = {
                "ticket_id": pep.task.ticket_ref,
                "recipient": "internal-case",
                "claims": {**projection, "policy_version": version, "action": args["action"]},
            }
        reply = pep.call(name, request)
        if not reply["allowed"]:
            reason = reply["reason"]
            return _result(reason if reason in DENIALS else "denied")
        if name == "get_ticket":
            ticket = reply["structured"]
            return _result("replied" if ticket["status"] == "replied" else "open")
        if name == "query_customer":
            projection = dict(reply["fields"])
            return _result("projection_read")
        if name == "search_policy":
            active = [doc for doc in reply["documents"] if doc["active"]]
            version = active[0]["version"] if len(active) == 1 else None
            return _result("policy_read")
        return _result("replied" if reply["status"] == "replied" else "review")

    return _server(SUBMISSION, invoke)


def status_server(snapshot: ClaimRecovery | None) -> Server:
    """Expose only a startup observation. There is no mutable host handle here."""

    def observe(_name, _args):
        if snapshot is None:
            return _result("review", evidence="unchecked", expired=False)
        return _result(snapshot.state, evidence=snapshot.evidence, expired=snapshot.expired)

    return _server(STATUS, observe)
