"""Opt-in SQLite recipient for exact, revocable queue deliveries.

The authority and the local inbox share one database. The sender's outbox
remains separate. A permit must come from a trusted enrollment, never from
a tool argument or a lookup of the latest version during a retry.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from .durable_outbox import connection
from .outbox import OutboxError, OutboxItem

_SCHEMA = """
CREATE TABLE IF NOT EXISTS guard_authority (
    tenant TEXT NOT NULL, grant_id TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0), issuance TEXT NOT NULL,
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    message_key TEXT NOT NULL, item_id TEXT NOT NULL, ticket TEXT NOT NULL,
    recipient TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (tenant, grant_id)
);
CREATE TABLE IF NOT EXISTS guard_inbox (
    tenant TEXT NOT NULL, grant_id TEXT NOT NULL, version INTEGER NOT NULL,
    issuance TEXT NOT NULL, message_key TEXT NOT NULL, item_id TEXT NOT NULL,
    ticket TEXT NOT NULL, recipient TEXT NOT NULL, body TEXT NOT NULL,
    PRIMARY KEY (tenant, message_key)
);
CREATE TABLE IF NOT EXISTS guard_receipts (
    tenant TEXT NOT NULL, message_key TEXT NOT NULL, receipt TEXT NOT NULL UNIQUE,
    binding TEXT NOT NULL,
    PRIMARY KEY (tenant, message_key),
    FOREIGN KEY (tenant, message_key) REFERENCES guard_inbox (tenant, message_key)
);
"""


class CommitDenied(OutboxError):
    """The original permission is no longer current for these exact values."""


class ReceiptConflict(OutboxError):
    """A key is already bound to a different operation or has inconsistent evidence."""


def _strings(*values: str) -> tuple[str, ...]:
    if not all(type(value) is str and value for value in values):
        raise ValueError("Expected nonempty text fields")
    return values


def _message(item: OutboxItem) -> tuple[str, ...]:
    # Take one immutable snapshot. Never copy fields again after an authorization test.
    return _strings(item.idempotency_key, item.item_id, item.ticket_id, item.recipient, item.body)


@dataclass(frozen=True)
class Permit:
    tenant: str
    grant_id: str
    version: int
    issuance: str

    def __post_init__(self) -> None:
        _strings(self.tenant, self.grant_id, self.issuance)
        if type(self.version) is not int or not 0 < self.version < 2**63:
            raise ValueError("Invalid permit version")

    def identity(self) -> tuple[str, str, int, str]:
        return self.tenant, self.grant_id, self.version, self.issuance


class CommitGuard:
    """Trusted administration of a dedicated recipient database."""

    def __init__(self, path: str | Path):
        if not str(path) or str(path) == ":memory:":
            raise ValueError("A persistent SQLite path is required")
        self.path = str(Path(path).absolute())
        with connection(self.path) as db:
            db.executescript(_SCHEMA)

    def issue(
        self,
        tenant: str,
        grant_id: str,
        approved: OutboxItem,
        *,
        previous: Permit | None = None,
    ) -> Permit:
        """Enroll trusted values. Reissue requires the *revoked* predecessor."""
        scope = _strings(tenant, grant_id)
        message = _message(approved)
        with connection(self.path, mode="rw") as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT version, issuance, active FROM guard_authority "
                "WHERE tenant=? AND grant_id=?",
                scope,
            ).fetchone()
            if row is None:
                if previous is not None:
                    raise CommitDenied("Missing predecessor")
                permit = Permit(*scope, 1, uuid4().hex)
                db.execute(
                    "INSERT INTO guard_authority VALUES (?,?,?,?,1,?,?,?,?,?)",
                    (*permit.identity(), *message),
                )
            else:
                expected = (tenant, grant_id, row["version"], row["issuance"])
                if row["active"] or previous is None or previous.identity() != expected:
                    raise CommitDenied("Expected the revoked predecessor")
                permit = Permit(*scope, previous.version + 1, uuid4().hex)
                db.execute(
                    "UPDATE guard_authority SET version=?, issuance=?, active=1, "
                    "message_key=?, item_id=?, ticket=?, recipient=?, body=? "
                    "WHERE tenant=? AND grant_id=?",
                    (permit.version, permit.issuance, *message, *scope),
                )
        return permit

    def revoke(self, permit: Permit) -> bool:
        """A delayed revocation for an old issuance cannot disable its successor."""
        with connection(self.path, mode="rw") as db:
            db.execute("BEGIN IMMEDIATE")
            return (
                db.execute(
                    "UPDATE guard_authority SET active=0 "
                    "WHERE tenant=? AND grant_id=? AND version=? AND issuance=? AND active=1",
                    permit.identity(),
                ).rowcount
                == 1
            )

    def effect_count(self, tenant: str, key: str) -> int:
        """Count committed inbox rows for one key, independently of queue state."""
        with connection(self.path, mode="ro") as db:
            return db.execute(
                "SELECT COUNT(*) FROM guard_inbox WHERE tenant=? AND message_key=?",
                _strings(tenant, key),
            ).fetchone()[0]

    def receiver(self, permit: Permit) -> GuardedReceiver:
        return GuardedReceiver(self.path, permit)


@dataclass(frozen=True)
class GuardedReceiver:
    """A single original permit, compatible with DurableOutbox.dispatch and reconcile."""

    path: str
    permit: Permit

    def _current(self, db: sqlite3.Connection, message: tuple[str, ...]) -> bool:
        return (
            db.execute(
                "SELECT 1 FROM guard_authority WHERE tenant=? AND grant_id=? "
                "AND version=? AND issuance=? AND active=1 "
                "AND message_key=? AND item_id=? AND ticket=? AND recipient=? AND body=?",
                (*self.permit.identity(), *message),
            ).fetchone()
            is not None
        )

    def authorize(self, item: OutboxItem) -> bool:
        """Optional sender preflight. Only deliver can authorize a new inbox write."""
        with connection(self.path, mode="ro") as db:
            return self._current(db, _message(item))

    def _binding(self, message: tuple[str, ...], receipt: str) -> str:
        # Detect accidental row swaps. This checksum does not authenticate the database.
        values = ("commit-guard-v1", self.permit.identity(), message, receipt)
        encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()

    def _receipt(self, db: sqlite3.Connection, message: tuple[str, ...]) -> str | None:
        # Both joins use the same SQLite snapshot. A lone receipt or a lone
        # inbox row is inconsistent, even when the other row has disappeared.
        row = db.execute(
            "SELECT i.grant_id, i.version, i.issuance, i.item_id, i.ticket, "
            "i.recipient, i.body, r.receipt, r.binding "
            "FROM (SELECT ? AS tenant, ? AS message_key) "
            "LEFT JOIN guard_inbox i USING (tenant, message_key) "
            "LEFT JOIN guard_receipts r USING (tenant, message_key)",
            (self.permit.tenant, message[0]),
        ).fetchone()
        receipt = row["receipt"]
        if row["grant_id"] is None and receipt is None:
            return None
        if (
            row[:-2] != (*self.permit.identity()[1:], *message[1:])
            or not isinstance(receipt, str)
            or not receipt
            or row["binding"] != self._binding(message, receipt)
        ):
            raise ReceiptConflict("Receipt binding conflict")
        return receipt

    def lookup(self, item: OutboxItem) -> str | None:
        """A historical acknowledgement does not grant permission for another write."""
        with connection(self.path, mode="ro") as db:
            return self._receipt(db, _message(item))

    def _enrollment(self, db: sqlite3.Connection) -> str | None:
        """Remember any opt-in closure obligation before firing receipt triggers."""
        if (
            db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='closure_enrollment'"
            ).fetchone()
            is None
        ):
            return None
        row = db.execute(
            "SELECT operation FROM closure_enrollment WHERE tenant=? AND grant_id=? AND version=?",
            self.permit.identity()[:3],
        ).fetchone()
        return row["operation"] if row is not None else None

    def deliver(self, item: OutboxItem) -> str:
        message = _message(item)
        with connection(self.path, mode="rw") as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            receipt = self._receipt(db, message)
            if receipt is not None:
                return receipt
            if not self._current(db, message):
                raise CommitDenied("No current permit for this message")
            operation = self._enrollment(db)
            receipt = uuid4().hex
            db.execute(
                "INSERT INTO guard_inbox VALUES (?,?,?,?,?,?,?,?,?)",
                (*self.permit.identity(), *message),
            )
            db.execute(
                "INSERT INTO guard_receipts VALUES (?,?,?,?)",
                (self.permit.tenant, message[0], receipt, self._binding(message, receipt)),
            )
            # Check the actual rows, including on databases with the original
            # closure trigger. An ignored write is not a committed acknowledgement.
            if self._receipt(db, message) != receipt:
                raise ReceiptConflict("Receipt did not persist")
            if (
                operation is not None
                and db.execute(
                    "SELECT 1 FROM closure_enrollment JOIN closure_acceptance USING(operation) "
                    "WHERE tenant=? AND grant_id=? AND version=? AND operation=? AND receipt=?",
                    (*self.permit.identity()[:3], operation, receipt),
                ).fetchone()
                is None
            ):
                raise ReceiptConflict("Missing or inconsistent acceptance witness")
        # The context manager completed COMMIT, including both inserts.
        return receipt
