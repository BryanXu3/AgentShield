"""An explicit, trusted recipient administrator action for one approved operation.

Only a person or service authorized to withdraw this issuance may call this API.
No dispatch, receipt lookup or automatic queue recovery invokes it.
"""

from __future__ import annotations

from dataclasses import dataclass

from .commit_guard import Permit, _message
from .outbox import OutboxItem
from .receipt_closure import ReceiptClosure, Resolution, _require


@dataclass(frozen=True)
class StopResult:
    """changed means this call retired an active grant. Evidence can predate the call."""

    changed: bool
    resolution: Resolution


def stop_if_pending(
    ledger: ReceiptClosure, *, expected_permit: Permit, expected_item: OutboxItem
) -> StopResult:
    """Retire only this enrolled, still-pending issuance and commit its proof with it.

    Supply the independently approved original values. Never substitute a permit
    obtained by looking up the current grant. A prior delivery wins. A retired
    issuance can obtain its ordinary closure evidence without touching a successor.
    """
    _require(type(expected_permit) is Permit, "Expected the original permit")
    _require(type(expected_item) is OutboxItem, "Expected the approved queue item")
    permit = expected_permit
    message = _message(expected_item)
    with ledger._db(write=True) as db:
        # ReceiptClosure can read older, unenrolled positive receipts. This
        # administrative action always requires enrollment, even for a no-op.
        _require(ledger._registration(db, permit) is not None, "Missing exact enrollment")
        current = ledger._authority(db, permit, message)
        result = ledger._inspect(db, permit, message, record=True)
        changed = result.status == "pending"
        if changed:
            updated = db.execute(
                "UPDATE guard_authority SET active=0 "
                "WHERE tenant=? AND grant_id=? AND version=? AND issuance=? AND active=1 "
                "AND message_key=? AND item_id=? AND ticket=? AND recipient=? AND body=?",
                (*permit.identity(), *message),
            ).rowcount
            _require(updated == 1, "Could not retire the exact active issuance")
            current = current._replace(active=0)
            result = ledger._inspect(db, permit, message, record=True)
            _require(
                result.status == "closed"
                and result.proof is not None
                and result.proof.reason == "revoked",
                "No proof for this revocation",
            )

        # Check what actually landed, including a suppressed proof insert. Any
        # failure here rolls back the authority update as well as the evidence.
        _require(ledger._authority(db, permit, message) == current, "Unexpected authority change")
        _require(
            ledger._inspect(db, permit, message, record=False) == result,
            "Unstable recipient evidence",
        )
    return StopResult(changed, result)
