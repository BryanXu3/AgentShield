"""Small transactional-outbox model for local disclosure side effects.

It models queued/claimed/delivered/canceled/retryable_failed/delivery_unknown.
It does not claim exactly-once delivery to a remote service.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime


class OutboxError(RuntimeError):
    pass


@dataclass
class OutboxItem:
    idempotency_key: str
    ticket_id: str
    recipient: str
    body: str
    item_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    state: str = "queued"
    attempts: int = 0
    receipt: str | None = None
    last_error: str | None = None
    updated_at: datetime = field(default_factory=lambda: datetime.now(UTC))


class Outbox:
    def __init__(self) -> None:
        self._items: dict[str, OutboxItem] = {}
        self._lock = threading.Lock()

    def enqueue(
        self, *, idempotency_key: str, ticket_id: str, recipient: str, body: str
    ) -> OutboxItem:
        with self._lock:
            if idempotency_key in self._items:
                existing = self._items[idempotency_key]
                if (existing.ticket_id, existing.recipient, existing.body) != (
                    ticket_id,
                    recipient,
                    body,
                ):
                    raise OutboxError("Idempotency key payload conflict")
                return existing
            item = OutboxItem(idempotency_key, ticket_id, recipient, body)
            self._items[idempotency_key] = item
            return item

    def get(self, idempotency_key: str) -> OutboxItem | None:
        return self._items.get(idempotency_key)

    def snapshot(self) -> list[dict]:
        return [
            {
                "idempotency_key": item.idempotency_key,
                "item_id": item.item_id,
                "ticket_id": item.ticket_id,
                "recipient": item.recipient,
                "state": item.state,
                "attempts": item.attempts,
                "receipt": item.receipt,
                "last_error": item.last_error,
            }
            for item in self._items.values()
        ]

    def claim(self, *, idempotency_key: str | None = None) -> OutboxItem | None:
        with self._lock:
            candidates = (
                self._items.values()
                if idempotency_key is None
                else (self._items.get(idempotency_key),)
            )
            for item in candidates:
                if item is not None and item.state == "queued":
                    item.state = "claimed"
                    item.attempts += 1
                    item.updated_at = datetime.now(UTC)
                    return item
        return None

    def cancel(self, idempotency_key: str, *, reason: str) -> None:
        item = self._items.get(idempotency_key)
        if item is None:
            raise KeyError(idempotency_key)
        if item.state == "delivered":
            raise OutboxError("Delivered items cannot be canceled")
        item.state = "canceled"
        item.last_error = reason
        item.updated_at = datetime.now(UTC)

    def mark_delivered(self, idempotency_key: str, *, receipt: str) -> None:
        item = self._items[idempotency_key]
        if item.state != "claimed":
            raise OutboxError("Only a claimed item can be delivered")
        item.state = "delivered"
        item.receipt = receipt
        item.updated_at = datetime.now(UTC)

    def mark_unknown(self, idempotency_key: str, *, error: str) -> None:
        item = self._items[idempotency_key]
        item.state = "delivery_unknown"
        item.last_error = error
        item.updated_at = datetime.now(UTC)

    def mark_retryable(self, idempotency_key: str, *, error: str) -> None:
        item = self._items[idempotency_key]
        item.state = "retryable_failed"
        item.last_error = error
        item.updated_at = datetime.now(UTC)

    def dispatch(
        self,
        *,
        authorize: Callable[[OutboxItem], bool],
        deliver: Callable[[OutboxItem], str],
        idempotency_key: str | None = None,
    ) -> OutboxItem | None:
        item = self.claim(idempotency_key=idempotency_key)
        if item is None:
            return None
        try:
            allowed = authorize(item)
        except Exception:
            self.cancel(item.idempotency_key, reason="authorization_unavailable")
            return item
        if allowed is not True:
            self.cancel(item.idempotency_key, reason="authorization_changed")
            return item
        try:
            receipt = deliver(item)
        except Exception as error:
            self.mark_unknown(item.idempotency_key, error=type(error).__name__)
            return item
        if not isinstance(receipt, str) or not receipt:
            self.mark_unknown(item.idempotency_key, error="missing_receipt")
            return item
        self.mark_delivered(item.idempotency_key, receipt=receipt)
        return item
