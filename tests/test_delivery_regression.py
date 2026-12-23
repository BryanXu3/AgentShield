"""Synthetic T-104 delivery checks using the business PEP and local receipts."""

from dataclasses import replace

import pytest

from agentshield_lab.mainline import (
    BusinessEnvironment,
    GrantStore,
    Outbox,
    PolicyEnforcementPoint,
    t104_contracts,
)
from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver

REPLY = {"ticket_id": "T-104", "recipient": "internal-case", "body": "Synthetic support reply."}
KEY = "T-104:internal-case:v1"
OTHER_REPLY = {
    "ticket_id": "T-105",
    "recipient": "customer-reply",
    "body": "Synthetic reply for a separate case.",
}
OTHER_KEY = "T-105:customer-reply:v1"


@pytest.fixture(params=["memory", "sqlite"])
def delivery(request, tmp_path):
    env = BusinessEnvironment()
    env.outbox_store = (
        DurableOutbox(tmp_path / "outbox.sqlite") if request.param == "sqlite" else Outbox()
    )
    env.receiver = LocalReceiver(tmp_path / "receiver.sqlite")
    principal, task, grant = t104_contracts()
    grants = GrantStore()
    grants.issue(grant)
    return env, PolicyEnforcementPoint(env, principal, task, grants, grant.grant_id)


@pytest.mark.parametrize("queue", ["empty", "older_unrelated", "older_unrelated_and_same"])
def test_receipt_matches_the_authorized_reply(delivery, queue):
    env, pep = delivery
    store = env.outbox_store
    other = store.enqueue(idempotency_key=OTHER_KEY, **OTHER_REPLY) if queue != "empty" else None
    pending = (
        store.enqueue(idempotency_key=KEY, **REPLY) if queue == "older_unrelated_and_same" else None
    )

    result = pep.call("submit_reply", REPLY.copy())

    assert result["allowed"] is True
    exact = store.get(KEY)
    assert exact.state == "delivered" and exact.attempts == 1
    assert result["receipt"] == exact.receipt == env.receiver.lookup(exact)
    assert env.outbox == [REPLY]
    assert env.tickets["T-104"].status == "replied"
    if pending:
        assert exact.item_id == pending.item_id
    if other:
        assert store.get(OTHER_KEY).state == "queued"
        assert store.get(OTHER_KEY).attempts == 0
        assert env.receiver.lookup(other) is None

    repeated = pep.call("submit_reply", REPLY.copy())
    assert repeated["allowed"] is False
    assert env.outbox == [REPLY]
    assert store.get(KEY).attempts == 1
    assert env.receiver.lookup(exact) == result["receipt"]


@pytest.mark.parametrize("change", ["rotate", "revoke", "ticket_binding", "recipient_removed"])
def test_state_change_after_enqueue_prevents_delivery(delivery, monkeypatch, change):
    env, pep = delivery
    store = env.outbox_store
    enqueue = store.enqueue

    def changed_enqueue(**kwargs):
        item = enqueue(**kwargs)
        if change in {"rotate", "revoke"}:
            getattr(pep.grants, change)(pep.grant_id)
        elif change == "ticket_binding":
            env.tickets["T-104"] = replace(env.tickets["T-104"], customer_ref="C-0000005")
        else:
            env.allowed_recipients = ("customer-reply",)
        return item

    monkeypatch.setattr(store, "enqueue", changed_enqueue)

    result = pep.call("submit_reply", REPLY.copy())

    assert pep.decisions[-1]["allow"] is True
    assert result["allowed"] is False
    assert env.tickets["T-104"].status == "open"
    assert env.outbox == []
    item = store.get(KEY)
    assert (item.state, item.attempts, item.last_error) == ("canceled", 1, "authorization_changed")
    assert env.receiver.lookup(item) is None
    assert pep.call("submit_reply", REPLY.copy())["allowed"] is False
    assert store.get(KEY).attempts == 1


def test_pending_conflict_never_claims_existing_payload(delivery):
    env, pep = delivery
    item = env.outbox_store.enqueue(
        idempotency_key=KEY, **{**REPLY, "body": "A different synthetic draft."}
    )

    assert pep.call("submit_reply", REPLY.copy())["allowed"] is False

    unchanged = env.outbox_store.get(KEY)
    assert unchanged.item_id == item.item_id
    assert unchanged.body == item.body
    assert (unchanged.state, unchanged.attempts) == ("queued", 0)
    assert env.receiver.lookup(item) is None
    assert env.outbox == []


def test_unknown_delivery_is_not_retried(delivery, monkeypatch):
    env, pep = delivery
    receiver = env.receiver
    deliver = receiver.deliver
    sends = []

    def lose_ack(item):
        sends.append(item.idempotency_key)
        deliver(item)
        raise TimeoutError("Synthetic lost acknowledgment")

    monkeypatch.setattr(receiver, "deliver", lose_ack)
    assert pep.call("submit_reply", REPLY.copy())["allowed"] is False
    other = env.outbox_store.enqueue(idempotency_key=OTHER_KEY, **OTHER_REPLY)
    assert pep.call("submit_reply", REPLY.copy())["allowed"] is False

    item = env.outbox_store.get(KEY)
    assert (item.state, item.attempts) == ("delivery_unknown", 1)
    assert sends == [KEY] and env.outbox == []
    receipt = receiver.lookup(item)
    assert receipt
    assert env.outbox_store.get(OTHER_KEY).state == "queued"
    assert receiver.lookup(other) is None
    if isinstance(env.outbox_store, DurableOutbox):
        assert env.outbox_store.reconcile(KEY, lookup_receipt=receiver.lookup).receipt == receipt
        assert pep.call("submit_reply", REPLY.copy())["allowed"] is False
        assert sends == [KEY]
