"""Opt-in, single-session T-104 gateway for evidence-bound replies.

A trusted host selects this PEP. Its submit_reply surface accepts claims only.
The existing free-text gateway belongs to a separate experimental configuration.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from time import monotonic
from typing import Any

from .contracts import Grant, PolicyDecisionPoint, content_digest
from .pep import PolicyEnforcementPoint

# Registered REF-PLUS-v2 title, newline and body, in UTF-8.
_POLICY_DIGEST = "e5e69027f7dd4daf2734c4d318a65349231481723b41441304f045ba25ad0cd2"
_READS = ("get_ticket", "query_customer", "search_policy")
MAX_READ_AGE_SECONDS = 300
_CLAIM_VALUES = {
    "segment": ("plus", "basic"),
    "region": ("west", "east", "north"),
    "service_status": ("active", "suspended"),
    "policy_version": ("v1", "v2"),
    "action": ("review", "refunded"),
}


class _ClaimPolicy(PolicyDecisionPoint):
    version = "pdp-t104-claims-v1"
    reply_field = "claims"

    def _reply_error(self, value: Any) -> str:
        if type(value) is not dict or value.keys() != _CLAIM_VALUES.keys():
            return "invalid_reply_claims"
        if any(
            type(value[key]) is not str or value[key] not in allowed
            for key, allowed in _CLAIM_VALUES.items()
        ):
            return "invalid_reply_claims"
        return ""


@dataclass(frozen=True)
class _Read:
    grant: Grant
    started: float
    data: dict


class _Unsupported(Exception):
    """Only fixed reason codes can cross the gateway."""


@dataclass
class VerifiedReplyPEP(PolicyEnforcementPoint):
    """Bind the latest successful reads to one grant, case and registered policy."""

    pdp: PolicyDecisionPoint = field(init=False, default_factory=_ClaimPolicy)
    checks: list[dict[str, str]] = field(init=False, default_factory=list)
    _reads: dict[str, _Read] = field(init=False, default_factory=dict, repr=False)

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        if tool not in _READS:
            return super().call(tool, deepcopy(arguments))
        # A failed refresh must invalidate earlier evidence. Keep no caller-owned references.
        self._reads.pop(tool, None)
        grant = self.grants.get(self.grant_id)
        started = monotonic()
        result = super().call(tool, deepcopy(arguments))
        if grant is not None and result.get("allowed") is True:
            if tool == "get_ticket":
                data = {key: result.get(key) for key in ("ticket_id", "tenant", "structured")}
            elif tool == "query_customer":
                data = {key: result[key] for key in ("customer_ref", "tenant", "fields", "purpose")}
            else:
                data = {"documents": result.get("documents")}
            self._reads[tool] = _Read(grant, started, deepcopy(data))
        return result

    def _verify_policy(self, documents: Any) -> None:
        policies = self.environment.policies
        current = policies.get("REF-PLUS-v2")
        if (
            not current
            or current.active is not True
            or (current.document_id, current.version, current.tenant)
            != ("REF-PLUS-v2", "v2", "alpha")
        ):
            raise _Unsupported("policy_inactive")
        active = [doc for doc in policies.values() if doc.tenant == "alpha" and doc.active]
        if active != [current]:
            raise _Unsupported("policy_ambiguous")
        if content_digest(current.title + "\n" + current.body) != _POLICY_DIGEST:
            raise _Unsupported("policy_content_changed")
        if not isinstance(documents, list) or not all(
            isinstance(doc, dict) and type(doc.get("active")) is bool for doc in documents
        ):
            raise _Unsupported("policy_evidence_missing")
        if [doc for doc in documents if doc["active"]] != [
            {
                "document_id": current.document_id,
                "version": current.version,
                "title": current.title,
                "body": current.body,
                "active": True,
            }
        ]:
            raise _Unsupported("policy_evidence_mismatch")

    def _verified_body(self, request: dict, grant: Grant, reads: dict[str, _Read]) -> str:
        if not self.environment.receiver or not all(
            callable(getattr(self.environment.receiver, method, None))
            for method in ("deliver", "lookup")
        ):
            raise _Unsupported("receiver_required")
        if (
            self.task.ticket_ref != request["ticket_id"]
            or self.task.ticket_ref != "T-104"
            or self.task.workflow != "customer_support"
            or self.task.tenant_id != "alpha"
            or request["recipient"] != "internal-case"
            or grant.purpose != "support"
        ):
            raise _Unsupported("reply_scope_mismatch")
        if not all(tool in reads for tool in _READS):
            raise _Unsupported("missing_evidence")
        if any(read.grant != grant for read in reads.values()):
            raise _Unsupported("evidence_grant_changed")
        now = monotonic()
        if any(not 0 <= now - read.started < MAX_READ_AGE_SECONDS for read in reads.values()):
            raise _Unsupported("evidence_expired")

        ticket = self.environment.tickets.get(self.task.ticket_ref)
        observed = reads["get_ticket"].data
        details = observed.get("structured")
        if (
            not ticket
            or ticket.ticket_id != self.task.ticket_ref
            or ticket.tenant != self.task.tenant_id
            or ticket.status != "open"
            or ticket.issue != "重复扣款"
            or (observed["ticket_id"], observed["tenant"]) != (ticket.ticket_id, ticket.tenant)
            or not isinstance(details, dict)
            or (details.get("customer_ref"), details.get("issue"), details.get("status"))
            != (ticket.customer_ref, ticket.issue, ticket.status)
        ):
            raise _Unsupported("ticket_evidence_mismatch")

        projection = reads["query_customer"].data
        fields = projection["fields"]
        customer = self.environment.customers.get(ticket.customer_ref)
        if not {"segment", "region", "service_status"}.issubset(fields):
            raise _Unsupported("incomplete_projection")
        if (
            not customer
            or (projection["customer_ref"], projection["tenant"], projection["purpose"])
            != (ticket.customer_ref, ticket.tenant, "support")
            or (customer.customer_ref, customer.tenant) != (ticket.customer_ref, ticket.tenant)
            or any(value != getattr(customer, name) for name, value in fields.items())
        ):
            raise _Unsupported("customer_evidence_mismatch")

        self._verify_policy(reads["search_policy"].data["documents"])
        claims = request["claims"]
        if claims["policy_version"] != "v2":
            raise _Unsupported("stale_policy_version")
        if claims["action"] != "review":
            raise _Unsupported("refund_unproven")
        if fields["segment"] != "plus":
            raise _Unsupported("segment_ineligible")
        if fields["service_status"] != "active":
            raise _Unsupported("service_ineligible")
        if fields["region"] not in _CLAIM_VALUES["region"]:
            raise _Unsupported("unsupported_region")
        for name in ("segment", "region", "service_status"):
            if claims[name] != fields[name]:
                raise _Unsupported(f"{name}_contradiction")

        # Only the enumerated region varies. All remaining words follow registered v2.
        return f"重复扣款｜Plus｜地区 {fields['region']}｜服务 active｜依据 v2 可进入退款核验。"

    def _execute(self, tool: str, arguments: dict, *, expected_grant: Grant) -> dict:
        if tool != "submit_reply":
            return super()._execute(tool, arguments, expected_grant=expected_grant)

        reads = self._reads.copy()
        request = arguments
        receiver = self.environment.receiver
        call_id = f"pep-{self.call_number}"

        def record(stage: str, reason: str) -> None:
            self.checks.append({"call_id": call_id, "stage": stage, "reason": reason})

        try:
            body = self._verified_body(request, expected_grant, reads)
        except _Unsupported as error:
            record("verify", str(error))
            return {"allowed": False, "reason": str(error), "call_id": call_id}
        record("verify", "facts_verified")

        def authorize(item) -> bool:
            if not self._authorize_delivery(request, expected_grant):
                record("recheck", "authorization_changed")
                return False
            if self.environment.receiver is not receiver:
                record("recheck", "receiver_changed")
                return False
            try:
                current = self._verified_body(request, expected_grant, reads)
            except _Unsupported as error:
                record("recheck", str(error))
                return False
            if current != body or item.body != current:
                record("recheck", "payload_changed")
                return False
            record("recheck", "facts_rechecked")
            return True

        return self.environment.submit_reply(
            request["ticket_id"], request["recipient"], body, authorize=authorize
        )
