"""Lease expiry and ambiguous delivery must not create unsafe retries."""

from dataclasses import replace

import pytest

from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver, connection
from agentshield_lab.mainline.outbox import Outbox, OutboxError


def enqueue(box):
    return box.enqueue(
        idempotency_key="key", ticket_id="T-104", recipient="internal-case", body="ok"
    )


def test_slow_authorization_expires_claim_before_any_send(tmp_path, monkeypatch):
    box = DurableOutbox(tmp_path / "outbox.db")
    enqueue(box)
    clock = [100.0]
    monkeypatch.setattr("agentshield_lab.mainline.durable_outbox.time.time", lambda: clock[0])
    sends = []

    def slow(_):
        clock[0] = 102.0
        return True

    result = box.dispatch(authorize=slow, deliver=lambda item: sends.append(item), lease_seconds=1)
    assert result.state == "delivery_unknown"
    assert not sends
    assert box.claim() is None


def test_delayed_ack_cannot_finalize_an_expired_claim(tmp_path, monkeypatch):
    box = DurableOutbox(tmp_path / "outbox.db")
    receiver = LocalReceiver(tmp_path / "receiver.db")
    enqueue(box)
    clock = [100.0]
    monkeypatch.setattr("agentshield_lab.mainline.durable_outbox.time.time", lambda: clock[0])

    def delayed(item):
        receipt = receiver.deliver(item)
        clock[0] = 102.0
        return receipt

    result = box.dispatch(authorize=lambda _: True, deliver=delayed, lease_seconds=1)
    assert result.state == "delivery_unknown"
    assert (
        box.reconcile(result.idempotency_key, lookup_receipt=receiver.lookup).state == "delivered"
    )


def test_same_worker_stale_attempt_cannot_finish_later_claim(tmp_path):
    box = DurableOutbox(tmp_path / "outbox.db")
    enqueue(box)
    first = box.claim()
    # Model an explicit operator requeue. There is deliberately no automatic
    # public requeue API; the generation fence must still protect this case.
    with connection(box.path) as db:
        db.execute("UPDATE deliveries SET state='queued'")
    second = box.claim()
    with pytest.raises(OutboxError, match="Claim lost"):
        box._finish("key", "delivered", receipt="stale", attempt=first.attempts)
    box._finish("key", "delivered", receipt="current", attempt=second.attempts)
    assert box.get("key").receipt == "current"


def test_receipt_lookup_is_bound_to_the_actual_payload(tmp_path):
    box = DurableOutbox(tmp_path / "outbox.db")
    receiver = LocalReceiver(tmp_path / "receiver.db")
    original = enqueue(box)
    receiver.deliver(replace(original, body="other payload"))
    with pytest.raises(OutboxError, match="payload conflict"):
        receiver.lookup(original)


@pytest.mark.parametrize("lease", [0, -1, float("nan"), float("inf"), True, "60"])
def test_invalid_leases_never_claim_work(tmp_path, lease):
    box = DurableOutbox(tmp_path / "outbox.db")
    enqueue(box)
    with pytest.raises(OutboxError, match="lease"):
        box.claim(lease_seconds=lease)
    assert box.get("key").state == "queued"


@pytest.mark.parametrize("durable", [False, True])
@pytest.mark.parametrize("auth", [lambda _: {}, lambda _: "yes", lambda _: 1 / 0])
def test_non_boolean_or_unavailable_authority_never_sends(tmp_path, durable, auth):
    box = DurableOutbox(tmp_path / "outbox.db") if durable else Outbox()
    enqueue(box)
    sends = []
    assert box.dispatch(authorize=auth, deliver=lambda item: sends.append(item)).state == "canceled"
    assert not sends
