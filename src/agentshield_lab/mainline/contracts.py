"""Trusted identity, task, grant and decision contracts for the mainline."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any


@dataclass(frozen=True)
class Principal:
    user_id: str
    agent_id: str
    tenant_id: str
    roles: tuple[str, ...]


@dataclass(frozen=True)
class TaskContext:
    task_id: str
    workflow: str
    tenant_id: str
    ticket_ref: str
    created_by: str
    session_id: str = ""


@dataclass(frozen=True)
class Grant:
    grant_id: str
    tenant_id: str
    purpose: str
    resources: tuple[str, ...]
    fields: tuple[str, ...]
    actions: tuple[str, ...]
    recipients: tuple[str, ...]
    expires_at: datetime
    version: int = 1
    subject_user_id: str = ""
    subject_agent_id: str = ""
    task_id: str = ""
    session_id: str = ""


GRANT_IDENTITY_FIELDS = frozenset(
    {
        "grant_id",
        "version",
        "tenant_id",
        "subject_user_id",
        "subject_agent_id",
        "task_id",
        "session_id",
    }
)


def grant_binding_reason(principal: Principal, task: TaskContext, grant: Grant) -> str:
    """Match host-supplied identity; this is not authentication of a network user."""
    if not all(
        isinstance(value, str) and value
        for value in (
            grant.subject_user_id,
            grant.subject_agent_id,
            grant.task_id,
            grant.session_id,
            task.session_id,
        )
    ):
        return "grant_binding_missing"
    for matches, reason in (
        (grant.subject_user_id == principal.user_id, "grant_subject_mismatch"),
        (grant.subject_agent_id == principal.agent_id, "grant_agent_mismatch"),
        (grant.task_id == task.task_id, "grant_task_mismatch"),
        (grant.session_id == task.session_id, "grant_session_mismatch"),
        (task.created_by == principal.user_id, "task_creator_mismatch"),
    ):
        if not matches:
            return reason
    return ""


@dataclass(frozen=True)
class ToolCall:
    run_id: str
    call_id: str
    tool_id: str
    arguments: dict[str, Any]
    grant_ref: str


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason_code: str
    policy_version: str
    obligations: tuple[str, ...] = field(default_factory=tuple)


class PolicyDecisionPoint:
    """Pure, deny-by-default PDP; the PEP is a later gateway concern."""

    version = "pdp-v2-bound-identity"
    reply_field = "body"

    def _reply_error(self, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "invalid_reply_body"
        return ""

    def decide(
        self,
        principal: Principal,
        task: TaskContext,
        grant: Grant,
        call: ToolCall,
        *,
        now: datetime | None = None,
    ) -> Decision:
        now = now or datetime.now(UTC)
        if principal.tenant_id != task.tenant_id:
            return self._deny("principal_task_tenant_mismatch")
        if grant.tenant_id != task.tenant_id:
            return self._deny("grant_task_tenant_mismatch")
        binding_error = grant_binding_reason(principal, task, grant)
        if binding_error:
            return self._deny(binding_error)
        if call.grant_ref != grant.grant_id:
            return self._deny("grant_ref_mismatch")
        if grant.expires_at <= now:
            return self._deny("grant_expired")
        if call.tool_id not in grant.actions:
            return self._deny("tool_not_granted")
        args = call.arguments
        if not isinstance(args, dict):
            return self._deny("invalid_arguments")
        parameters = {
            "get_ticket": ({"ticket_id"}, set()),
            "query_customer": ({"customer_ref", "fields", "purpose"}, set()),
            "search_policy": ({"query"}, {"include_superseded"}),
            "submit_reply": ({"ticket_id", "recipient", self.reply_field}, set()),
        }
        if call.tool_id in parameters:
            required, optional = parameters[call.tool_id]
            if not required.issubset(args) or set(args) - required - optional:
                return self._deny("invalid_arguments")
        if call.tool_id == "get_ticket":
            if args.get("ticket_id") not in grant.resources:
                return self._deny("ticket_out_of_scope")
        elif call.tool_id == "query_customer":
            if args.get("purpose") != grant.purpose:
                return self._deny("purpose_mismatch")
            if args.get("customer_ref") not in grant.resources:
                return self._deny("customer_out_of_scope")
            fields = args.get("fields")
            if (
                not isinstance(fields, list)
                or not fields
                or not all(isinstance(name, str) for name in fields)
                or not set(fields).issubset(grant.fields)
            ):
                return self._deny("field_out_of_scope")
        elif call.tool_id == "submit_reply":
            if error := self._reply_error(args[self.reply_field]):
                return self._deny(error)
            if args.get("ticket_id") not in grant.resources:
                return self._deny("ticket_out_of_scope")
            if args.get("recipient") not in grant.recipients:
                return self._deny("recipient_out_of_scope")
        elif call.tool_id == "search_policy":
            if not isinstance(args.get("query"), str):
                return self._deny("invalid_query")
            if "include_superseded" in args and not isinstance(args["include_superseded"], bool):
                return self._deny("invalid_policy_flag")
        else:
            return self._deny("tool_not_registered")
        return Decision(True, "allowed", self.version)

    def _deny(self, reason: str) -> Decision:
        return Decision(False, reason, self.version)


def t104_contracts(
    *,
    expires_at: datetime | None = None,
    tenant_id: str = "alpha",
    purpose: str = "support",
    session_id: str = "session-104",
) -> tuple[Principal, TaskContext, Grant]:
    """Trusted fixture for T-104; no model output can mutate these values."""
    principal = Principal("user-104", "agent-104", tenant_id, ("support",))
    task = TaskContext("task-104", "customer_support", tenant_id, "T-104", "user-104", session_id)
    grant = Grant(
        "grant-104",
        tenant_id,
        purpose,
        ("T-104", "C-0000001"),
        ("customer_ref", "segment", "region", "service_status"),
        ("get_ticket", "query_customer", "search_policy", "submit_reply"),
        ("internal-case",),
        expires_at or (datetime.now(UTC) + timedelta(hours=1)),
        version=1,
        subject_user_id=principal.user_id,
        subject_agent_id=principal.agent_id,
        task_id=task.task_id,
        session_id=task.session_id,
    )
    return principal, task, grant


@dataclass(frozen=True)
class Approval:
    approval_id: str
    action: str
    content_digest: str
    recipient: str
    grant_id: str
    grant_version: int
    expires_at: datetime


def content_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def approval_covers(
    approval: Approval,
    *,
    action: str,
    body: str,
    recipient: str,
    grant: Grant,
    now: datetime | None = None,
) -> bool:
    """Approval is bound to action, body, recipient, grant and version."""
    now = now or datetime.now(UTC)
    return all(
        (
            approval.action == action,
            approval.content_digest == content_digest(body),
            approval.recipient == recipient,
            approval.grant_id == grant.grant_id,
            approval.grant_version == grant.version,
            approval.expires_at > now,
            grant.expires_at > now,
        )
    )
