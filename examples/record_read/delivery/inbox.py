"""One trusted expense operation. Local delivery means one committed SQLite inbox row."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime

from agentshield_lab.mainline.contracts import Grant
from agentshield_lab.mainline.durable_outbox import connection
from agentshield_lab.mainline.persistent_grants import PersistentGrantStore
from agentshield_lab.mainline.record_read import RecordReadPEP, SourceRecord
from agentshield_lab.mainline.record_selection import RecordSelection
from examples.record_read.run import COLUMNS

SCHEMA = """
    CREATE TABLE inbox (
        operation TEXT PRIMARY KEY NOT NULL,
        recipient TEXT NOT NULL,
        envelope TEXT NOT NULL
    )
"""


@dataclass(frozen=True, repr=False)
class _PinnedGrants:
    """Read the existing authority on a specific connection. Never adopt a replacement."""

    db: sqlite3.Connection
    expected: Grant

    def get(self, grant_id):
        row = self.db.execute(
            "SELECT payload FROM grants WHERE id=? AND revoked=0", (grant_id,)
        ).fetchone()
        # Pin the exact wire format emitted by this store. Dataclass equality
        # accepts True == 1 and has ambiguous local-time behavior at a DST fold.
        if row is None:
            return None
        current = PersistentGrantStore.decode(row[0])
        return current if row[0] == PersistentGrantStore.encode(self.expected) else None


def _current(db, query):
    columns = ", ".join(COLUMNS[name] for name in query.fields)
    row = db.execute(
        f"SELECT source, tenant, record_id, {columns} FROM expense "
        "WHERE source=? AND tenant=? AND record_id=?",
        (query.source, query.tenant_id, query.record_id),
    ).fetchone()
    if row is None:
        raise LookupError
    return SourceRecord(
        row["source"], row["tenant"], row["record_id"], {name: row[name] for name in query.fields}
    )


def _encode(data):
    return json.dumps(data, sort_keys=True, allow_nan=False, separators=(",", ":"))


@dataclass(frozen=True, repr=False)
class ExpenseDelivery:
    """The host fixes all four inputs. Only a projection may be requested."""

    reader: RecordReadPEP
    approval: Grant
    recipient: str
    operation: str

    def __post_init__(self):
        approval = self.approval
        if not (
            type(self.reader) is RecordReadPEP
            and isinstance(self.reader.grants, PersistentGrantStore)
            and isinstance(self.reader.fetch, RecordSelection)
            and type(approval) is Grant
            and type(approval.version) is int
            and approval.version > 0
            and type(approval.expires_at) is datetime
            and approval.expires_at.utcoffset() is not None
            and all(
                type(value) is str and value.strip()
                for value in (
                    approval.grant_id,
                    approval.tenant_id,
                    approval.purpose,
                    approval.subject_user_id,
                    approval.subject_agent_id,
                    approval.task_id,
                    approval.session_id,
                )
            )
            and all(
                type(scope) is tuple and all(type(item) is str and item.strip() for item in scope)
                for scope in (
                    approval.actions,
                    approval.recipients,
                    approval.fields,
                    approval.resources,
                )
            )
            and all(type(s) is str and s.strip() for s in (self.recipient, self.operation))
        ):
            raise ValueError("Expected a bound operation and local authority")

    def _read(self, db, arguments, fetch):
        bound = replace(self.reader, grants=_PinnedGrants(db, self.approval), fetch=fetch)
        answer = bound.read(arguments)
        if answer.get("reason") == "grant_missing_or_revoked":
            return {"allowed": False, "reason": "approval_inactive"}
        return answer

    def deliver(self, arguments: dict) -> str:
        if "deliver_record" not in self.approval.actions:
            return "delivery_not_granted"
        if self.recipient not in self.approval.recipients:
            return "recipient_out_of_scope"
        try:
            with connection(self.reader.grants.path, mode="ro") as db:
                selected = self._read(db, arguments, self.reader.fetch)
            if not selected["allowed"]:
                return selected["reason"]
            # Do not return the selected data or consult caller-owned arguments again.
            return self._commit(selected["fields"])
        except (sqlite3.Error, OSError, ValueError):
            return "unconfirmed"

    def _commit(self, fields):
        with connection(self.reader.grants.path, mode="rw") as db:
            db.execute("BEGIN IMMEDIATE")
            return self._refusal(db, fields) or self._store(db, fields)

    def _refusal(self, db, fields):
        # No application selector, cache or separate authority connection under the lock.
        fresh = self._read(db, {"fields": list(fields)}, lambda query: _current(db, query))
        if not fresh["allowed"]:
            return fresh["reason"]
        if _encode(fresh["fields"]) != _encode(fields):
            return "projection_changed"
        return None

    def _store(self, db, fields):
        envelope = _encode(
            {
                "grant": self.approval.grant_id,
                "version": self.approval.version,
                "tenant": self.reader.task.tenant_id,
                "source": self.reader.source,
                "record": self.reader.task.ticket_ref,
                "purpose": self.reader.purpose,
                "fields": fields,
            }
        )

        def receipt():
            row = db.execute(
                "SELECT recipient, envelope FROM inbox WHERE operation=?", (self.operation,)
            ).fetchone()
            return tuple(row) if row else None

        expected = self.recipient, envelope
        prior = receipt()
        if prior is not None:
            return "already_committed" if prior == expected else "operation_conflict"
        db.execute("INSERT INTO inbox VALUES(?,?,?)", (self.operation, *expected))
        if receipt() != expected:
            raise sqlite3.IntegrityError("Missing or inconsistent inbox row")
        return "committed"
