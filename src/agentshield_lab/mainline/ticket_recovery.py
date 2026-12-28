"""Recover one guarded T-104 claim using an independent, pre-dispatch approval.

Only the queue can change. The recipient is queried for retained evidence.
No transport, permit administration, renewal or ticket update is involved.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from time import time

from .commit_guard import Permit, _message
from .outbox import OutboxError, OutboxItem
from .receipt_closure import ClosureConflict, Resolution, _operation, _require
from .sender_resolution import SenderResolution
from .ticket_delivery import KEY, DeliveryApproval
from .ticket_inspection import _queue_item


@dataclass(frozen=True)
class ClaimRecovery:
    """expired records whether this invocation ended the original queue lease."""

    state: str
    expired: bool
    evidence: str


def _existing(ledger, permit, message) -> Resolution | None:
    """Use the recipient's read-only verifier. Never create a retirement proof."""
    operation = _operation(permit, message)
    with ledger._db(write=False) as db:
        enrollment = ledger._registration(db, permit)
        _require(
            enrollment is not None and enrollment["operation"] == operation,
            "Missing original enrollment",
        )
        current = ledger._authority(db, permit, message)
        retired = current.version != permit.version or not current.active
        prior = db.execute(
            "SELECT 1 FROM closure_proofs WHERE operation=?", (operation,)
        ).fetchone()
        if retired and enrollment["receipt"] is None and prior is None:
            # An administrator may have revoked without recording a closure yet.
            # A conflicting positive record must still block recovery.
            receipt, _ = ledger._receipt(db, permit, message)
            _require(receipt is None, "Missing acceptance witness")
            return None
        return ledger._inspect(db, permit, message, record=False)


def recover_ticket_claim(directory: Path, *, expected: DeliveryApproval) -> ClaimRecovery:
    """Check the original approval, expire only its elapsed claim and verify any outcome.

    Keep the independent approval before dispatch. Use the trusted host clock.
    An active claim stays untouched even if the recipient already committed.
    """
    _require(
        type(expected) is DeliveryApproval
        and type(expected.item) is OutboxItem
        and type(expected.permit) is Permit
        and expected.item.state == "awaiting_permit"
        and expected.item.attempts == 0
        and expected.item.receipt is None
        and expected.permit.tenant == "alpha"
        and expected.permit.version == 1,
        "Expected original T-104 approval",
    )
    message = _message(expected.item)
    folder = directory.absolute()
    sender = SenderResolution.reopen(folder / "queue.sqlite", folder / "recipient.sqlite")
    with sender.queue._db() as db:
        db.execute("BEGIN IMMEDIATE")
        item, permit, binding, proof = sender._read(db, KEY)
        _require(permit == expected.permit and _message(item) == message, "Approval mismatch")
        row = db.execute("SELECT * FROM deliveries WHERE key=?", (KEY,)).fetchone()
        try:
            _queue_item(row, bound=True)
        except ValueError as error:
            raise ClosureConflict("Invalid ticket queue record") from error
        expired = item.state == "claimed"
        if expired:
            now = time()
            _require(now is not None, "Host time unavailable")
            sender.queue._check_time(now)
            if row["lease"] > now:
                return ClaimRecovery("claimed", False, "unchecked")
            changed = sender.queue._expire_claim(
                db,
                key=KEY,
                item_id=item.item_id,
                owner=row["owner"],
                attempt=item.attempts,
                now=now,
            )
            item, saved, operation, _ = sender._read(db, KEY)
            _require(
                changed == 1
                and item.state == "delivery_unknown"
                and item.last_error == "worker_lease_expired"
                and saved == permit
                and operation == binding,
                "Claim expiry did not persist intact",
            )

        if item.state in {"delivered", "not_delivered"}:
            status = "delivered" if item.state == "delivered" else "closed"
            result = Resolution(status, item.receipt, proof)
            sender._verify(permit, item, result)
        elif item.state == "delivery_unknown":
            result = _existing(sender.ledger, permit, message)
            if result is None:
                return ClaimRecovery(item.state, expired, "none")
            item = sender._record(db, item, permit, result)
        else:
            raise OutboxError("Expected an existing T-104 attempt")
        evidence = (
            result.proof.reason if result.proof else "receipt" if result.receipt else "pending"
        )
        return ClaimRecovery(item.state, expired, evidence)
