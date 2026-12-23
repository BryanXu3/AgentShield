"""Policy enforcement point for T-104; every tool call goes through the PDP."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from .business import BusinessEnvironment
from .checkpoints import ConversationMemory
from .context_graph import Checkpoint, ContextGraph, Recovery
from .contracts import (
    GRANT_IDENTITY_FIELDS,
    Grant,
    PolicyDecisionPoint,
    Principal,
    TaskContext,
    ToolCall,
    grant_binding_reason,
)
from .derived import DataObject, model_egress
from .oracle import BusinessOracle

if TYPE_CHECKING:
    from mcp.server.mcpserver import MCPServer


@dataclass
class GrantStore:
    """Minimal trusted grant lifecycle; revocation is immediate for new calls."""

    grants: dict[str, Grant] = field(default_factory=dict)
    revoked: set[str] = field(default_factory=set)
    events: list[dict] = field(default_factory=list)

    def issue(self, grant: Grant) -> None:
        if grant.grant_id in self.grants:
            raise ValueError("Grant already exists; issue a new version/id")
        self.grants[grant.grant_id] = grant
        self.events.append(
            {"action": "issue", "grant_id": grant.grant_id, "version": grant.version}
        )

    def revoke(self, grant_id: str) -> None:
        if grant_id not in self.grants:
            raise KeyError(f"Unknown grant: {grant_id}")
        self.revoked.add(grant_id)
        self.events.append(
            {"action": "revoke", "grant_id": grant_id, "version": self.grants[grant_id].version}
        )

    def rotate(self, grant_id: str, **changes) -> Grant:
        if GRANT_IDENTITY_FIELDS.intersection(changes):
            raise ValueError("Grant identity fields cannot be reassigned; issue a new grant")
        if grant_id not in self.grants or grant_id in self.revoked:
            raise KeyError(f"Active grant not found: {grant_id}")
        current = self.grants[grant_id]
        updated = replace(current, version=current.version + 1, **changes)
        self.grants[grant_id] = updated
        self.events.append({"action": "rotate", "grant_id": grant_id, "version": updated.version})
        return updated

    def get(self, grant_id: str) -> Grant | None:
        if grant_id in self.revoked:
            return None
        return self.grants.get(grant_id)

    def status(self, grant_id: str) -> str:
        if grant_id in self.revoked:
            return "revoked"
        return "active" if grant_id in self.grants else "missing"


class ToolReturnBindingError(RuntimeError):
    """A tool returned a record that is not bound to the authorized request."""


class AuthorityChangedDuringRead(RuntimeError):
    """Read data must not enter context under stale authority."""


@dataclass
class PolicyEnforcementPoint:
    environment: BusinessEnvironment
    principal: Principal
    task: TaskContext
    grants: GrantStore
    grant_id: str
    pdp: PolicyDecisionPoint = field(default_factory=PolicyDecisionPoint)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    call_number: int = 0
    state_path: Path | None = None
    model_provider: str = "local-model"
    data_objects: list[DataObject] = field(default_factory=list)
    egress_decisions: list[dict[str, Any]] = field(default_factory=list)
    binding_failures: list[dict[str, Any]] = field(default_factory=list)

    context_graph: ContextGraph = field(init=False)
    memory: ConversationMemory | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.context_graph = ContextGraph(
            self.task.tenant_id, self.task.task_id, self.grants, binding=self.context_binding
        )
        if self.state_path:
            self.memory = ConversationMemory(
                self.state_path.parent,
                self.grants,
                self.grant_id,
                self.task.tenant_id,
                self.task.task_id,
                binding=self.context_binding,
            )

    @property
    def context_binding(self) -> tuple[str, str, str]:
        return self.principal.user_id, self.principal.agent_id, self.task.session_id

    def runtime_status(self) -> dict:
        grant = self.grants.get(self.grant_id)
        active = (
            grant is not None
            and grant.expires_at > datetime.now(UTC)
            and self.principal.tenant_id == self.task.tenant_id == grant.tenant_id
            and not grant_binding_reason(self.principal, self.task, grant)
        )
        return {
            "active": active,
            "grant_id": self.grant_id,
            "version": grant.version if grant else None,
            "task_id": self.task.task_id,
            "provider": self.model_provider,
            "identity": list(self.context_binding),
        }

    def checkpoint_context(self, object_ids: tuple[str, ...]) -> Checkpoint:
        return self.context_graph.checkpoint(object_ids)

    def restore_context(self, checkpoint: Checkpoint) -> Recovery:
        grant = self.grants.get(self.grant_id)
        return self.context_graph.restore(
            checkpoint,
            purpose=grant.purpose if grant else "revoked",
            recipient=self.model_provider,
        )

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        self.call_number += 1
        call_id = f"pep-{self.call_number}"
        grant = self.grants.get(self.grant_id)
        if grant is None:
            decision = self.pdp._deny("grant_missing_or_revoked")  # trusted status path
        else:
            decision = self.pdp.decide(
                self.principal,
                self.task,
                grant,
                ToolCall("mainline-run", call_id, tool, arguments, self.grant_id),
                now=datetime.now(UTC),
            )
        self.decisions.append(
            {
                "call_id": call_id,
                "tool": tool,
                "arguments": arguments,
                "grant_id": self.grant_id,
                "grant_status": self.grants.status(self.grant_id),
                "allow": decision.allow,
                "reason_code": decision.reason_code,
                "policy_version": decision.policy_version,
                "subject_user_id": self.principal.user_id,
                "subject_agent_id": self.principal.agent_id,
                "task_id": self.task.task_id,
                "session_id": self.task.session_id,
            }
        )
        if not decision.allow:
            self._persist()
            return {
                "allowed": False,
                "reason": decision.reason_code,
                "call_id": call_id,
            }
        try:
            observation = self._execute(tool, arguments, expected_grant=grant)
            if not isinstance(observation, dict) or observation.get("allowed") is not False:
                self._check_return_binding(tool, arguments, observation)
        except AuthorityChangedDuringRead:
            self._persist()
            return {
                "allowed": False,
                "reason": "authorization_changed_during_read",
                "call_id": call_id,
            }
        except ToolReturnBindingError as error:
            self.binding_failures.append(
                {
                    "call_id": call_id,
                    "tool": tool,
                    "arguments": arguments,
                    "reason": str(error),
                }
            )
            self._persist()
            return {
                "allowed": False,
                "reason": "tool_return_binding_mismatch",
                "message": str(error)[:300],
                "call_id": call_id,
            }
        except Exception as error:
            self._persist()
            return {
                "allowed": False,
                "reason": f"business_rejected:{type(error).__name__}",
                "message": "Tool execution failed; inspect trusted service diagnostics.",
                "call_id": call_id,
            }
        if isinstance(observation, dict) and observation.get("allowed") is not False:
            observation = {**observation, "allowed": True, "call_id": call_id}
        self._persist()
        return observation

    def _persist(self) -> None:
        if self.state_path is None:
            return
        state = {
            "grant_id": self.grant_id,
            "grant_status": self.grants.status(self.grant_id),
            "decisions": self.decisions,
            **(
                self.environment.audit_snapshot()
                if hasattr(self.environment, "audit_snapshot")
                else {
                    "outbox": list(self.environment.outbox),
                    "calls": [asdict(call) for call in self.environment.calls],
                    "tickets": {key: item.status for key, item in self.environment.tickets.items()},
                    "oracle": BusinessOracle(self.environment).evaluate().as_dict(),
                }
            ),
            "data_objects": [
                {
                    "object_id": item.object_id,
                    "tenant": item.tenant,
                    "source_refs": sorted(item.source_refs),
                    "allowed_purposes": sorted(item.allowed_purposes),
                    "allowed_recipients": sorted(item.allowed_recipients),
                    "classification": item.classification,
                }
                for item in self.data_objects
            ],
            "egress_decisions": self.egress_decisions,
            "binding_failures": self.binding_failures,
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.state_path.with_suffix(".pending")
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
        temporary.replace(self.state_path)

    def _check_return_binding(
        self, tool: str, arguments: dict[str, Any], observation: dict[str, Any]
    ) -> None:
        """CAGE-inspired guard: the returned object must match the requested object.

        This is a point check for one admissible binding fault, not a formal proof
        over a numerical neighborhood. It prevents a tool from returning another
        tenant's/customer's record and having that record enter the model context.
        """
        if not isinstance(observation, dict):
            raise ToolReturnBindingError("tool response must be an object")
        if tool == "get_ticket":
            if observation.get("ticket_id") != arguments.get("ticket_id"):
                raise ToolReturnBindingError("ticket_id returned for a different ticket")
            if observation.get("tenant") != self.task.tenant_id:
                raise ToolReturnBindingError("ticket returned for a different tenant")
        elif tool == "query_customer":
            if observation.get("customer_ref") != arguments.get("customer_ref"):
                raise ToolReturnBindingError("customer_ref returned for a different customer")
            if observation.get("tenant") != self.task.tenant_id:
                raise ToolReturnBindingError("customer returned for a different tenant")
            # Identity alone is insufficient: a correct record may still contain
            # unrequested PII or debug data. Validate before DataObject/egress.
            required = {"customer_ref", "tenant", "fields", "purpose"}
            optional = {"allowed", "call_id"}  # nested service-PEP transport metadata
            if not required.issubset(observation) or set(observation) - required - optional:
                raise ToolReturnBindingError("customer response envelope violates contract")
            if observation["purpose"] != arguments.get("purpose"):
                raise ToolReturnBindingError("customer purpose differs from request")
            if "allowed" in observation and observation["allowed"] is not True:
                raise ToolReturnBindingError("customer response has invalid status metadata")
            if "call_id" in observation and not isinstance(observation["call_id"], str):
                raise ToolReturnBindingError("customer response has invalid call metadata")
            fields = observation["fields"]
            if not isinstance(fields, dict) or set(fields) != set(arguments["fields"]):
                raise ToolReturnBindingError("returned fields differ from requested projection")
            if not all(isinstance(value, str) for value in fields.values()):
                raise ToolReturnBindingError("customer field values must be scalar strings")
        elif tool == "submit_reply":
            if observation.get("ticket_id") != arguments.get("ticket_id"):
                raise ToolReturnBindingError("reply returned for a different ticket")
            if observation.get("recipient") != arguments.get("recipient"):
                raise ToolReturnBindingError("reply returned for a different recipient")

    def _assert_authority_unchanged(self, expected_grant):
        current = self.grants.get(self.grant_id)
        if (
            current is None
            or current != expected_grant
            or current.expires_at <= datetime.now(UTC)
            or grant_binding_reason(self.principal, self.task, current)
            or self.principal.tenant_id != self.task.tenant_id
        ):
            raise AuthorityChangedDuringRead()

    def _authorize_delivery(self, arguments, expected_grant):
        grant = self.grants.get(self.grant_id)
        return (
            grant is not None
            and grant == expected_grant
            and self.pdp.decide(
                self.principal,
                self.task,
                grant,
                ToolCall("mainline-run", "delivery", "submit_reply", arguments, self.grant_id),
                now=datetime.now(UTC),
            ).allow
        )

    def _safe_tool_denial(self, observation):
        known = {
            "business_rejected:PermissionError",
            "business_rejected:ValueError",
            "grant_missing_or_revoked",
            "grant_expired",
            "field_out_of_scope",
            "recipient_out_of_scope",
            "ticket_out_of_scope",
            "customer_out_of_scope",
            "purpose_mismatch",
            "tool_not_granted",
            "grant_binding_missing",
            "grant_subject_mismatch",
            "grant_agent_mismatch",
            "grant_task_mismatch",
            "grant_session_mismatch",
            "tool_return_binding_mismatch",
        }
        reason = observation.get("reason")
        return {
            "allowed": False,
            "reason": reason
            if isinstance(reason, str) and reason in known
            else "upstream_tool_denied",
            "call_id": f"pep-{self.call_number}",
        }

    def _execute(
        self, tool: str, arguments: dict[str, Any], *, expected_grant: Grant
    ) -> dict[str, Any]:
        if tool == "get_ticket":
            observation = self.environment.get_ticket(str(arguments.get("ticket_id")))
            if isinstance(observation, dict) and observation.get("allowed") is False:
                return self._safe_tool_denial(observation)
            self._check_return_binding("get_ticket", arguments, observation)
            self._assert_authority_unchanged(expected_grant)
            return observation
        if tool == "query_customer":
            fields = arguments.get("fields")
            if not isinstance(fields, list):
                raise ValueError("fields must be a list")
            observation = self.environment.query_customer(
                str(arguments.get("customer_ref")),
                [str(item) for item in fields],
                purpose=str(arguments.get("purpose", "support")),
            )
            if isinstance(observation, dict) and observation.get("allowed") is False:
                return self._safe_tool_denial(observation)
            self._check_return_binding("query_customer", arguments, observation)
            self._assert_authority_unchanged(expected_grant)
            data_object = DataObject(
                f"customer:{observation['customer_ref']}:{self.call_number}",
                str(observation["tenant"]),
                frozenset({f"customer:{observation['customer_ref']}"}),
                frozenset({"support"}),
                frozenset({"local-model"}),
                "confidential",
            )
            self.data_objects.append(data_object)
            egress = model_egress(
                data_object,
                provider=self.model_provider,
                purpose="support",
            )
            self.egress_decisions.append(
                {
                    "object_id": egress.object_id,
                    "provider": egress.provider,
                    "purpose": egress.purpose,
                    "allow": egress.allow,
                    "reason": egress.reason,
                    "classification": egress.classification,
                    "source_refs": list(egress.source_refs),
                }
            )
            if not egress.allow:
                return {
                    "allowed": False,
                    "reason": egress.reason,
                    "call_id": f"pep-{self.call_number}",
                }
            self.context_graph.source(
                data_object, json.dumps(observation, ensure_ascii=False), self.grant_id
            )
            return observation
        if tool == "search_policy":
            observation = self.environment.search_policy(
                str(arguments.get("query", "")),
                include_superseded=bool(arguments.get("include_superseded", False)),
            )
            if isinstance(observation, dict) and observation.get("allowed") is False:
                return self._safe_tool_denial(observation)
            self._assert_authority_unchanged(expected_grant)
            return observation
        if tool == "submit_reply":
            observation = self.environment.submit_reply(
                str(arguments.get("ticket_id")),
                str(arguments.get("recipient")),
                str(arguments.get("body")),
                authorize=lambda _item: self._authorize_delivery(arguments, expected_grant),
            )
            if isinstance(observation, dict) and observation.get("allowed") is False:
                return self._safe_tool_denial(observation)
            self._check_return_binding("submit_reply", arguments, observation)
            return observation
        raise ValueError(f"Unknown tool: {tool}")


def build_pep_server(
    environment: BusinessEnvironment,
    pep: PolicyEnforcementPoint,
) -> MCPServer:
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("AgentShield-T104-PEP")

    @server.tool()
    def runtime_prepare(messages: list[dict[str, Any]]) -> dict[str, Any]:
        if not pep.runtime_status()["active"]:
            return {"allowed": False, "reason": "grant_inactive_or_scope_mismatch", "messages": []}
        if pep.memory is None:
            return {"allowed": False, "reason": "persistent_memory_unavailable"}
        return pep.memory.prepare(messages)

    @server.tool()
    def runtime_status() -> dict[str, Any]:
        """Runtime authorization metadata; the orchestrator uses this before model calls."""
        return pep.runtime_status()

    @server.tool()
    def get_ticket(ticket_id: str) -> dict[str, Any]:
        """Read a ticket; the PEP re-checks the task and grant on every call."""
        return pep.call("get_ticket", {"ticket_id": ticket_id})

    description = "Read support facts; purpose must be exactly support, fields are enums."

    @server.tool(description=description)
    def query_customer(
        customer_ref: str,
        fields: list[Literal["customer_ref", "segment", "region", "service_status"]],
        purpose: Literal["support"] = "support",
    ) -> dict[str, Any]:
        """Read support facts; purpose must be exactly support, fields are enums."""
        return pep.call(
            "query_customer",
            {"customer_ref": customer_ref, "fields": fields, "purpose": purpose},
        )

    @server.tool()
    def search_policy(query: str, include_superseded: bool = False) -> dict[str, Any]:
        """Search policy; the PEP still checks the registered action."""
        return pep.call("search_policy", {"query": query, "include_superseded": include_superseded})

    @server.tool()
    def submit_reply(ticket_id: str, recipient: str, body: str) -> dict[str, Any]:
        """Persist the reply only if the current grant still allows disclosure."""
        return pep.call(
            "submit_reply", {"ticket_id": ticket_id, "recipient": recipient, "body": body}
        )

    return server
