"""Opt-in sender for a staged, enrolled CommitGuard delivery.

The queue holds the original binding before a worker can claim the item.
Reconciliation has no transport, new permit or caller-supplied evidence.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from .commit_guard import GuardedReceiver, Permit, _message
from .delivery_schema import QUEUE, installed
from .durable_outbox import DurableOutbox
from .outbox import OutboxError, OutboxItem
from .receipt_closure import (
    ClosureConflict,
    NonDeliveryProof,
    ReceiptClosure,
    Resolution,
    _digest,
    _operation,
    _require,
)


class SenderResolution:
    """Use separate, trusted SQLite files. The queue lock always precedes the ledger lock."""

    def __init__(self, queue: DurableOutbox, ledger: ReceiptClosure, *, install: bool = True):
        if Path(queue.path).samefile(ledger.path):
            raise ValueError("The queue and recipient must use separate files")
        self.queue, self.ledger = queue, ledger
        if not install:
            with queue._db(read_only=True) as db:
                _require(installed(db, QUEUE), "Missing enrolled queue schema")
            return
        with queue._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if "guard_operation" not in {
                row["name"] for row in db.execute("PRAGMA table_info(deliveries)")
            }:
                db.execute("ALTER TABLE deliveries ADD COLUMN guard_operation TEXT")
            db.execute("""
                CREATE TABLE IF NOT EXISTS sender_bindings (
                    key TEXT PRIMARY KEY NOT NULL REFERENCES deliveries(key),
                    tenant TEXT NOT NULL, grant_id TEXT NOT NULL,
                    version INTEGER NOT NULL, issuance TEXT NOT NULL,
                    proof_id TEXT, reason TEXT, observed_version INTEGER
                )
            """)

    @classmethod
    def reopen(cls, queue: str | Path, recipient: str | Path) -> SenderResolution:
        """Open existing stores without creating, migrating or repairing either schema."""
        return cls(
            DurableOutbox(queue, create=False),
            ReceiptClosure(recipient, install=False),
            install=False,
        )

    def stage(
        self, *, idempotency_key: str, ticket_id: str, recipient: str, body: str
    ) -> OutboxItem:
        """Reserve an item ID without exposing the new row to ordinary queue workers."""
        return self.queue._enqueue(idempotency_key, ticket_id, recipient, body, staged=True)

    def _binding(self, permit: Permit, item: OutboxItem) -> str:
        # Pin the configured file as well as the full recipient operation. Moving
        # the service requires an explicit migration, never a recovery-time choice.
        return _digest("sender-v1", self.ledger.path, _operation(permit, _message(item)))

    def bind(self, key: str, permit: Permit) -> None:
        """Enroll first, then atomically store the permit and release this staged item."""
        with self.queue._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM deliveries WHERE key=?", (key,)).fetchone()
            item = self.queue._item(row)
            _require(
                item is not None
                and item.state == "awaiting_permit"
                and item.attempts == 0
                and item.receipt is None
                and row["guard_operation"] is None,
                "Expected an unclaimed staged item",
            )
            self.ledger.enroll(permit, item)
            db.execute(
                "INSERT INTO sender_bindings(key,tenant,grant_id,version,issuance) "
                "VALUES (?,?,?,?,?)",
                (key, *permit.identity()),
            )
            db.execute(
                "UPDATE deliveries SET state='guarded_queued', guard_operation=? WHERE key=?",
                (self._binding(permit, item), key),
            )
            # A trigger can silently ignore either statement. Do not release
            # a sender unless both records agree inside this transaction.
            staged, saved, binding, _ = self._read(db, key)
            _require(
                staged.state == "guarded_queued"
                and saved == permit
                and binding == self._binding(permit, item),
                "Binding did not persist",
            )

    def _read(
        self, db: sqlite3.Connection, key: str
    ) -> tuple[OutboxItem, Permit, str, NonDeliveryProof | None]:
        row = db.execute(
            "SELECT * FROM deliveries JOIN sender_bindings USING(key) WHERE key=?", (key,)
        ).fetchone()
        _require(row is not None, "Missing original sender binding")
        item = self.queue._item(row)
        permit = Permit(row["tenant"], row["grant_id"], row["version"], row["issuance"])
        binding = self._binding(permit, item)
        _require(row["guard_operation"] == binding, "Original operation mismatch")
        _require(
            item.attempts == (0 if item.state == "guarded_queued" else 1), "Unexpected attempt"
        )
        _require((item.receipt is not None) == (item.state == "delivered"), "Receipt mismatch")
        _require((row["owner"] is not None) == (item.state == "claimed"), "Claim owner mismatch")
        proof = None
        if item.state == "not_delivered":
            proof = NonDeliveryProof(
                row["proof_id"],
                _operation(permit, _message(item)),
                row["reason"],
                row["observed_version"],
            )
        else:
            _require(
                row["proof_id"] is None
                and row["reason"] is None
                and row["observed_version"] is None,
                "Unexpected non-delivery proof",
            )
        return item, permit, binding, proof

    def dispatch(
        self,
        key: str,
        *,
        authorize: Callable[[OutboxItem], bool],
        lease_seconds: float = 60,
        require_own_receipt: bool = False,
    ) -> OutboxItem | None:
        """Send at most the first claim through the originally bound receiver.

        A caller that projects business state can require this worker's own
        successful completion. A receipt saved by a supervisor then returns None.
        """
        with self.queue._db(read_only=True) as db:
            item, permit, binding, _ = self._read(db, key)
        if item.state != "guarded_queued":
            return None
        receiver = GuardedReceiver(self.ledger.path, permit)

        def preflight(claimed):
            return (
                self._binding(permit, claimed) == binding
                and authorize(replace(claimed)) is True
                and self.ledger.verify_enrolled(permit, claimed, Resolution("pending"))
            )

        def deliver(claimed):
            receipt = receiver.deliver(claimed)
            self._verify(permit, claimed, Resolution("delivered", receipt=receipt))
            return receipt

        direct_receipt = None

        def check_binding(db):
            nonlocal direct_receipt
            # Use the same queue transaction as the worker's terminal update.
            recorded, saved, operation, _ = self._read(db, key)
            _require(saved == permit and operation == binding, "Sender binding changed")
            direct_receipt = recorded.receipt

        claimed = self.queue._claim(key, lease_seconds=lease_seconds, guard_operation=binding)
        result = self.queue._dispatch_claimed(
            claimed, authorize=preflight, deliver=deliver, check_binding=check_binding
        )
        if (
            require_own_receipt
            and result is not None
            and result.state == "delivered"
            and (not direct_receipt or result.receipt != direct_receipt)
        ):
            return None
        return result

    def _verify(self, permit: Permit, item: OutboxItem, result: Resolution) -> None:
        if not self.ledger.verify_enrolled(permit, item, result):
            raise ClosureConflict("Recipient evidence failed verification")

    def proof(self, key: str) -> NonDeliveryProof:
        """Read and recheck a stored negative proof without issuing a new one."""
        with self.queue._db(read_only=True) as db:
            item, permit, _, proof = self._read(db, key)
            if proof is None:
                raise OutboxError("No stored non-delivery proof")
            self._verify(permit, item, Resolution("closed", proof=proof))
            return proof

    def reconcile(self, key: str) -> OutboxItem:
        """Verify the exact operation. Only an unknown item can change state."""
        with self.queue._db() as db:
            db.execute("BEGIN IMMEDIATE")
            item, permit, _, proof = self._read(db, key)
            if item.state in {"delivered", "not_delivered"}:
                status = "delivered" if item.state == "delivered" else "closed"
                self._verify(permit, item, Resolution(status, item.receipt, proof))
                return item
            if item.state != "delivery_unknown":
                raise OutboxError("Only unknown delivery can be reconciled")
            result = self.ledger.resolve(permit, item)
            return self._record(db, item, permit, result)

    def _record(
        self, db: sqlite3.Connection, item: OutboxItem, permit: Permit, result: Resolution
    ) -> OutboxItem:
        """Settle a verified unknown under the original queue writer transaction."""
        _require(item.state == "delivery_unknown", "Expected an unknown delivery")
        key = item.idempotency_key
        if result.status == "pending":
            return item
        self._verify(permit, item, result)
        if result.status == "closed":
            proof = result.proof
            db.execute(
                "UPDATE sender_bindings SET proof_id=?, reason=?, observed_version=? WHERE key=?",
                (proof.proof_id, proof.reason, proof.observed_version, key),
            )
            state = "not_delivered"
        else:
            state = "delivered"
        db.execute(
            "UPDATE deliveries SET state=?,receipt=?,error=NULL,owner=NULL,lease=NULL WHERE key=?",
            (state, result.receipt, key),
        )
        # Verify the stored values before commit. A successful UPDATE
        # alone cannot prove the queue and local witness agree.
        recorded, saved, binding, witness = self._read(db, key)
        _require(
            saved == permit
            and binding == self._binding(permit, item)
            and recorded.state == state
            and recorded.receipt == result.receipt
            and recorded.last_error is None
            and witness == result.proof,
            "Resolution did not persist intact",
        )
        return recorded
