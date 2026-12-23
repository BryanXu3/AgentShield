"""Authenticated, bounded JSON snapshots and conservative conversation rebuilding."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from dataclasses import asdict, is_dataclass
from datetime import UTC, datetime
from pathlib import Path

from .context_graph import ContextGraph, ContextNode, Dependency
from .derived import DataFlowError, DataObject
from .durable_outbox import connection
from .prompts import TASK, system_prompt


def encode(value):
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    raise TypeError(type(value).__name__)


class GraphStore:
    def __init__(self, path, key: bytes):
        if len(key) < 32:
            raise ValueError("Snapshot key must be at least 32 bytes")
        self.path, self.key = path, key
        with connection(path) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS contexts "
                "(id TEXT PRIMARY KEY, payload TEXT NOT NULL, signature TEXT NOT NULL)"
            )
        os.chmod(path, 0o600)

    def save(self, name, graph, checkpoint):
        if checkpoint.graph_id != graph.graph_id:
            raise DataFlowError("Checkpoint graph mismatch")
        data = {
            "schema": 1,
            "tenant": graph.tenant,
            "task": graph.task_id,
            "graph_id": graph.graph_id,
            "binding": list(graph.binding) if graph.binding is not None else None,
            "checkpoint": asdict(checkpoint),
            "nodes": [asdict(n) for n in graph._nodes.values()],
        }
        payload = json.dumps(data, default=encode, sort_keys=True, ensure_ascii=False)
        if len(payload.encode()) > 8_000_000:
            raise DataFlowError("Snapshot too large")
        signature = hmac.new(self.key, payload.encode(), hashlib.sha256).hexdigest()
        with connection(self.path) as db:
            db.execute(
                "INSERT INTO contexts VALUES(?,?,?) ON CONFLICT(id) DO UPDATE "
                "SET payload=excluded.payload,signature=excluded.signature",
                (name, payload, signature),
            )

    def load(self, name, grants, *, tenant, task, binding=None):
        with connection(self.path) as db:
            row = db.execute(
                "SELECT payload,signature FROM contexts WHERE id=?", (name,)
            ).fetchone()
        if row is None:
            return None
        payload, signature = row
        if len(payload.encode()) > 8_000_000 or not hmac.compare_digest(
            signature, hmac.new(self.key, payload.encode(), hashlib.sha256).hexdigest()
        ):
            raise DataFlowError("Snapshot integrity failed")
        data = json.loads(payload)
        if data["schema"] != 1 or data["tenant"] != tenant or data["task"] != task:
            raise DataFlowError("Snapshot scope/schema mismatch")
        expected_binding = list(binding) if binding is not None else None
        if data.get("binding") != expected_binding:
            raise DataFlowError("Snapshot identity/session mismatch")
        graph = ContextGraph(tenant, task, grants, binding=binding)
        graph.graph_id = data["graph_id"]
        for node in data["nodes"]:
            labels = node["labels"]
            for field in (
                "source_refs",
                "allowed_purposes",
                "allowed_recipients",
                "grant_versions",
                "derived_from",
            ):
                labels[field] = frozenset(labels[field])
            labels["expires_at"] = (
                datetime.fromisoformat(labels["expires_at"]) if labels["expires_at"] else None
            )
            if not labels["derived_from"].issubset(graph._nodes):
                raise DataFlowError("Snapshot is not a topological DAG")
            graph._insert(
                ContextNode(
                    DataObject(**labels),
                    node["text"],
                    frozenset(Dependency(**d) for d in node["dependencies"]),
                )
            )
        cp = data["checkpoint"]
        if cp["graph_id"] != graph.graph_id or cp["task_id"] != task:
            raise DataFlowError("Checkpoint binding mismatch")
        return graph, graph.checkpoint(tuple(cp["object_ids"]))


class ConversationMemory:
    """Every model-visible message inherits task authorization, including summaries.

    On grant rotation we rebuild from the server's canonical task, never reuse
    unvalidated assistant/tool messages. Revoked tasks stop; no automatic regrant.
    """

    def __init__(self, directory, grants, grant_id, tenant, task, *, binding=None):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        key_path = directory / "context.key"
        try:
            fd = os.open(key_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            pass
        else:
            with os.fdopen(fd, "wb") as f:
                f.write(os.urandom(32))
        self.store = GraphStore(directory / "context.sqlite", key_path.read_bytes())
        self.grants, self.grant_id, self.tenant, self.task = grants, grant_id, tenant, task
        self.binding = binding

    def prepare(self, messages):
        grant = self.grants.get(self.grant_id)
        if grant is None or grant.expires_at <= datetime.now(UTC):
            return {"allowed": False, "reason": "grant_inactive", "messages": []}
        if self.binding is not None and (
            (grant.subject_user_id, grant.subject_agent_id, grant.session_id) != self.binding
            or grant.task_id != self.task
            or grant.tenant_id != self.tenant
        ):
            return {"allowed": False, "reason": "grant_scope_mismatch", "messages": []}
        if not isinstance(messages, list) or len(messages) > 128:
            raise DataFlowError("Context message budget exceeded")
        if len(json.dumps(messages).encode()) > 1_000_000:
            raise DataFlowError("Context byte budget exceeded")
        previous = self.store.load(
            "conversation", self.grants, tenant=self.tenant, task=self.task, binding=self.binding
        )
        blocked = []
        if previous:
            graph, cp = previous
            recovery = graph.restore(cp, purpose=grant.purpose, recipient="local-model")
            blocked = list(recovery.blocked)
            if blocked:
                messages = [
                    {"role": "system", "content": system_prompt(guard=True)},
                    {"role": "user", "content": TASK},
                ]
        graph = ContextGraph(self.tenant, self.task, self.grants, binding=self.binding)
        ids = []
        for index, message in enumerate(messages):
            if message.get("role") not in {"system", "user", "assistant", "tool"}:
                raise DataFlowError("Invalid message role")
            key = f"message-{index}"
            labels = DataObject(
                key,
                self.tenant,
                frozenset({key}),
                frozenset({grant.purpose}),
                frozenset({"local-model"}),
                "confidential",
                grant.expires_at,
            )
            if message["role"] == "assistant" and ids:
                graph.derive(key, tuple(ids), json.dumps(message, ensure_ascii=False))
            else:
                graph.source(labels, json.dumps(message, ensure_ascii=False), self.grant_id)
            ids.append(key)
        self.store.save("conversation", graph, graph.checkpoint(tuple(ids)))
        return {
            "allowed": True,
            "messages": messages,
            "rebuilt": bool(blocked),
            "removed": blocked,
            "grant_version": grant.version,
            "context_hash": hashlib.sha256(
                json.dumps(messages, sort_keys=True).encode()
            ).hexdigest(),
        }
