"""T07 outbox: idempotency, claim, revoke-before-send and uncertain delivery."""

from __future__ import annotations

import pytest

from agentshield_lab.mainline import Outbox, OutboxError


def item(outbox: Outbox):
    return outbox.enqueue(
        idempotency_key="T-104:internal-case:v1",
        ticket_id="T-104",
        recipient="internal-case",
        body="plus west",
    )


def test_enqueue_is_idempotent():
    outbox = Outbox()
    first = item(outbox)
    second = item(outbox)
    assert first.item_id == second.item_id
    assert len(outbox.snapshot()) == 1


def test_only_one_worker_claims_queued_item():
    outbox = Outbox()
    item(outbox)
    assert outbox.claim() is not None
    assert outbox.claim() is None


def test_authorization_change_cancels_without_calling_deliver():
    outbox = Outbox()
    item(outbox)
    called = []
    result = outbox.dispatch(
        authorize=lambda _: False,
        deliver=lambda _: called.append(True) or "receipt",
    )
    assert result is not None
    assert result.state == "canceled"
    assert result.last_error == "authorization_changed"
    assert called == []


def test_dispatch_records_receipt():
    outbox = Outbox()
    item(outbox)
    result = outbox.dispatch(authorize=lambda _: True, deliver=lambda _: "receipt-1")
    assert result is not None
    assert result.state == "delivered"
    assert result.receipt == "receipt-1"


def test_timeout_is_delivery_unknown_not_retried():
    outbox = Outbox()
    item(outbox)

    def timeout(_):
        raise TimeoutError("ack lost")

    result = outbox.dispatch(authorize=lambda _: True, deliver=timeout)
    assert result is not None
    assert result.state == "delivery_unknown"
    assert result.attempts == 1
    assert outbox.claim() is None


def test_generic_failure_is_unknown_without_proof_of_non_delivery():
    outbox = Outbox()
    item(outbox)

    def fail(_):
        raise RuntimeError("temporary")

    result = outbox.dispatch(authorize=lambda _: True, deliver=fail)
    assert result is not None
    assert result.state == "delivery_unknown"


def test_delivered_item_cannot_be_canceled():
    outbox = Outbox()
    key = item(outbox).idempotency_key
    outbox.dispatch(authorize=lambda _: True, deliver=lambda _: "receipt")
    with pytest.raises(OutboxError):
        outbox.cancel(key, reason="late")
