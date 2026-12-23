from concurrent.futures import ThreadPoolExecutor

import pytest

from agentshield_lab.mainline.durable_outbox import DurableOutbox, LocalReceiver
from agentshield_lab.mainline.outbox import OutboxError


def enqueue(box, body="approved"):
    return box.enqueue(
        idempotency_key="task:key", ticket_id="T-104", recipient="internal-case", body=body
    )


def test_restart_and_payload_conflict(tmp_path):
    path = tmp_path / "outbox.db"
    box = DurableOutbox(path)
    first = enqueue(box)
    assert enqueue(DurableOutbox(path)).item_id == first.item_id
    with pytest.raises(OutboxError):
        enqueue(DurableOutbox(path), "different secret")


def test_two_workers_atomically_claim_once(tmp_path):
    path = tmp_path / "outbox.db"
    enqueue(DurableOutbox(path))
    with ThreadPoolExecutor(2) as pool:
        values = list(pool.map(lambda _: DurableOutbox(path).claim(), range(2)))
    assert sum(item is not None for item in values) == 1


def test_crash_after_receive_reconcile_without_resending(tmp_path):
    box = DurableOutbox(tmp_path / "outbox.db")
    receiver = LocalReceiver(tmp_path / "receiver.db")
    enqueue(box)
    item = box.claim(now=0, lease_seconds=1)
    receipt = receiver.deliver(item)
    restarted = DurableOutbox(tmp_path / "outbox.db")
    assert restarted.recover_expired(now=2) == 1
    assert restarted.claim() is None
    assert (
        restarted.reconcile(item.idempotency_key, lookup_receipt=receiver.lookup).receipt == receipt
    )
    with pytest.raises(OutboxError):
        box._finish(item.idempotency_key, "delivered", receipt=receipt)


def test_revocation_and_dependency_failure_fail_closed(tmp_path):
    for index, auth in enumerate([lambda _: False, lambda _: 1 / 0]):
        box = DurableOutbox(tmp_path / f"outbox{index}.db")
        enqueue(box)
        calls = []
        assert (
            box.dispatch(authorize=auth, deliver=lambda item, calls=calls: calls.append(item)).state
            == "canceled"
        )
        assert calls == []


def test_ack_loss_does_not_automatically_retry(tmp_path):
    box = DurableOutbox(tmp_path / "outbox.db")
    receiver = LocalReceiver(tmp_path / "receiver.db")
    enqueue(box)

    def lose_ack(item):
        receiver.deliver(item)
        raise TimeoutError("ack lost")

    item = box.dispatch(authorize=lambda _: True, deliver=lose_ack)
    assert item.state == "delivery_unknown"
    assert box.claim() is None
    assert box.reconcile(item.idempotency_key, lookup_receipt=receiver.lookup).state == "delivered"


def test_persistent_authority_does_not_resurrect_revoked_grant(tmp_path):
    from agentshield_lab.mainline.contracts import t104_contracts
    from agentshield_lab.mainline.persistent_grants import PersistentGrantStore

    path = tmp_path / "authority.db"
    store = PersistentGrantStore(path)
    _, _, grant = t104_contracts()
    store.issue(grant)
    assert store.rotate(grant.grant_id).version == 2
    store.revoke(grant.grant_id)
    restarted = PersistentGrantStore(path)
    assert restarted.get(grant.grant_id) is None
    assert restarted.status(grant.grant_id) == "revoked"
    assert [e["action"] for e in restarted.events] == ["issue", "rotate", "revoke"]
