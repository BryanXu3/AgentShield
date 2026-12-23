"""Read-only consistency checks for one support reply and its local receipt."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .business import Ticket
from .outbox import OutboxError


@dataclass(frozen=True)
class ReplyReview:
    result: str
    queue: str
    receiver: str
    ticket: str


def inspect_reply(*, ticket: Ticket, recipient: str, store, receiver) -> ReplyReview:
    """Inspect a trusted business ticket in its own environment without mutating any store.

    The receiver must validate its recorded payload against the supplied item. A missing
    acknowledgment is never permission to resend. Diagnostics contain no message or receipt IDs.
    """
    key = f"{ticket.ticket_id}:{recipient}:v1"
    item = store.get(key)
    if item is None:
        status = "evidence_conflict" if ticket.status == "replied" else "no_queue_record"
        return ReplyReview(status, "not_queued", "not_checked", ticket.status)
    if (item.idempotency_key, item.ticket_id, item.recipient) != (key, ticket.ticket_id, recipient):
        return ReplyReview("evidence_conflict", "unbound", "not_checked", ticket.status)
    try:
        receipt = receiver.lookup(item)
    except OutboxError:
        return ReplyReview("evidence_conflict", item.state, "mismatch", ticket.status)
    except (OSError, sqlite3.Error):
        return ReplyReview("lookup_unavailable", item.state, "unavailable", ticket.status)
    if receipt is not None and (not isinstance(receipt, str) or not receipt.strip()):
        return ReplyReview("evidence_conflict", item.state, "malformed", ticket.status)
    seen = "absent" if receipt is None else "present"
    if item.state == "delivered":
        if not receipt or receipt != item.receipt:
            status = "evidence_conflict"
            if receipt:
                seen = "mismatch"
        elif ticket.status == "open":
            status = "ticket_sync_required"
        elif ticket.status == "replied":
            status = "consistent"
        else:
            status = "manual_review"
    elif item.state == "delivery_unknown":
        status = "receipt_available" if receipt else "unconfirmed"
    elif item.state == "canceled":
        status = "evidence_conflict" if receipt or ticket.status == "replied" else "canceled"
    else:
        status = "manual_review"
    return ReplyReview(status, item.state, seen, ticket.status)
