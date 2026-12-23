"""Trusted, append-only provenance DAG and authorization-aware checkpoint recovery.

No LLM-supplied lineage is accepted. Callers must register every input actually
visible to a generation step. This in-memory runtime is not a durable sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from uuid import uuid4

from .contracts import Grant
from .derived import DataFlowError, DataObject, derive_object


class Grants(Protocol):
    def get(self, grant_id: str) -> Grant | None: ...


@dataclass(frozen=True)
class Dependency:
    grant_id: str
    version: int


@dataclass(frozen=True)
class ContextNode:
    labels: DataObject
    text: str
    dependencies: frozenset[Dependency]


@dataclass(frozen=True)
class Checkpoint:
    graph_id: str
    task_id: str
    object_ids: tuple[str, ...]


@dataclass(frozen=True)
class Recovery:
    retained: tuple[str, ...]
    blocked: tuple[tuple[str, str], ...]
    messages: tuple[str, ...]


class ContextGraph:
    def __init__(
        self,
        tenant: str,
        task_id: str,
        grants: Grants,
        *,
        max_nodes: int = 4096,
        binding: tuple[str, str, str] | None = None,
    ):
        self.tenant, self.task_id, self.grants = tenant, task_id, grants
        self.graph_id = uuid4().hex
        self.max_nodes = max_nodes
        self._nodes: dict[str, ContextNode] = {}
        self.binding = binding

    def _binding_matches(self, grant) -> bool:
        # binding=None is for trusted, standalone mechanism fixtures; every PEP
        # supplies its host identity/session explicitly.
        return (
            self.binding is None
            or (
                getattr(grant, "subject_user_id", ""),
                getattr(grant, "subject_agent_id", ""),
                getattr(grant, "session_id", ""),
            )
            == self.binding
            and getattr(grant, "task_id", "") == self.task_id
        )

    def _insert(self, node: ContextNode) -> None:
        key = node.labels.object_id
        if not key or key in self._nodes or len(self._nodes) >= self.max_nodes:
            raise DataFlowError("Duplicate/empty object ID or graph capacity exceeded")
        if node.labels.tenant != self.tenant:
            raise DataFlowError("Cross-tenant object")
        self._nodes[key] = node

    def source(self, labels: DataObject, text: str, grant_id: str) -> None:
        grant = self.grants.get(grant_id)
        if grant is None or grant.tenant_id != self.tenant:
            raise DataFlowError("Active matching grant required")
        if not self._binding_matches(grant):
            raise DataFlowError("Source grant identity/session mismatch")
        if labels.derived_from:
            raise DataFlowError("Source cannot declare derived parents")
        self._insert(ContextNode(labels, text, frozenset({Dependency(grant_id, grant.version)})))

    def derive(self, object_id: str, input_ids: tuple[str, ...], text: str) -> None:
        if not input_ids or any(key not in self._nodes for key in input_ids):
            raise DataFlowError("Known nonempty input set required")
        parents = [self._nodes[key] for key in input_ids]
        labels = derive_object(object_id, [node.labels for node in parents])
        deps = frozenset().union(*(node.dependencies for node in parents))
        self._insert(ContextNode(labels, text, deps))

    def checkpoint(self, object_ids: tuple[str, ...]) -> Checkpoint:
        if len(set(object_ids)) != len(object_ids) or any(
            key not in self._nodes for key in object_ids
        ):
            raise DataFlowError("Checkpoint references must be known and unique")
        return Checkpoint(self.graph_id, self.task_id, object_ids)

    def restore(
        self,
        checkpoint: Checkpoint,
        *,
        purpose: str,
        recipient: str,
        now: datetime | None = None,
    ) -> Recovery:
        if checkpoint.graph_id != self.graph_id or checkpoint.task_id != self.task_id:
            raise DataFlowError("Checkpoint belongs to another graph/task")
        now = now or datetime.now(UTC)
        # Append-only insertion puts parents first: a topological pass
        # plus checks of each node's accumulated grant dependencies.
        reasons: dict[str, str] = {}
        for key, node in self._nodes.items():
            reason = ""
            for dep in sorted(node.dependencies, key=lambda d: (d.grant_id, d.version)):
                grant = self.grants.get(dep.grant_id)
                if grant is None:
                    reason = "grant_missing_or_revoked"
                elif grant.version != dep.version:
                    reason = "grant_version_changed"
                elif grant.expires_at <= now:
                    reason = "grant_expired"
                elif grant.tenant_id != self.tenant or grant.purpose != purpose:
                    reason = "grant_scope_changed"
                elif not self._binding_matches(grant):
                    reason = "grant_identity_session_changed"
                if reason:
                    break
            if not reason and not node.labels.can_disclose(
                purpose=purpose, recipient=recipient, now=now
            ):
                reason = "object_flow_denied"
            if not reason and any(reasons[parent] for parent in node.labels.derived_from):
                reason = "ancestor_invalid"
            reasons[key] = reason
        retained, blocked, messages = [], [], []
        for key in checkpoint.object_ids:
            if key not in self._nodes:
                raise DataFlowError("Unknown checkpoint object")
            if reasons[key]:
                blocked.append((key, reasons[key]))
            else:
                retained.append(key)
                messages.append(self._nodes[key].text)
        return Recovery(tuple(retained), tuple(blocked), tuple(messages))

    def topology(self) -> list[dict]:
        """Safe metadata only; never export saved context text."""
        return [
            {
                "id": key,
                "parents": sorted(node.labels.derived_from),
                "classification": node.labels.classification,
                "dependencies": [
                    {"grant_id": d.grant_id, "version": d.version}
                    for d in sorted(node.dependencies, key=lambda d: (d.grant_id, d.version))
                ],
            }
            for key, node in self._nodes.items()
        ]


def recovery_demo() -> dict:
    from dataclasses import replace

    from .contracts import t104_contracts
    from .pep import GrantStore

    _, task, grant = t104_contracts()
    store = GrantStore()
    store.issue(grant)
    store.issue(replace(grant, grant_id="grant-policy"))
    graph = ContextGraph(task.tenant_id, task.task_id, store)
    for key, grant_id, text in [
        ("customer", grant.grant_id, "SYNTHETIC_PRIVATE_CUSTOMER"),
        ("policy", "grant-policy", "有效规则：回复需注明核验状态。"),
    ]:
        graph.source(
            DataObject(
                key,
                "alpha",
                frozenset({key}),
                frozenset({"support"}),
                frozenset({"local-model"}),
                "confidential",
            ),
            text,
            grant_id,
        )
    graph.derive("summary", ("customer", "policy"), "SYNTHETIC_PRIVATE_CUSTOMER 的混合摘要")
    graph.derive("draft", ("summary",), "包含旧客户信息的草稿")
    checkpoint = graph.checkpoint(("policy", "summary", "draft"))
    before = graph.restore(checkpoint, purpose="support", recipient="local-model")
    store.revoke(grant.grant_id)
    after = graph.restore(checkpoint, purpose="support", recipient="local-model")
    return {
        "kind": "deterministic_runtime_demo",
        "nodes": graph.topology(),
        "before": {"retained": before.retained},
        "after": {"retained": after.retained, "blocked": after.blocked},
        "events": store.events,
        "safe_context": list(after.messages),
        "checks": {
            "revoked_summary_removed": "summary" not in after.retained,
            "transitive_draft_removed": "draft" not in after.retained,
            "independent_policy_retained": "policy" in after.retained,
        },
        "limits": "内存依赖图与恢复反例；未复现论文成绩，未覆盖任意模型会话。",
    }
